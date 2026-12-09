import contextlib
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = REPO_ROOT / "plugins/agy/skills/agy-pr-review/scripts/review.py"
FIXTURES = REPO_ROOT / "tests/fixtures"

spec = importlib.util.spec_from_file_location("review_daily", SCRIPT)
runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)

MODELS_OUTPUT = (
    "neon-med\tGemini 4 Neon (Medium)\n"
    "neon-high\tGemini 4 Neon (High)\n"
    "carbon-high\tGemini 4 Carbon (High)\n"
)


def git(cwd, *args):
    return subprocess.check_output(["git", *args], cwd=cwd, stderr=subprocess.PIPE).decode().strip()


def init_repo(root):
    repo = Path(root) / "repo"
    repo.mkdir()
    git(repo, "init", "-b", "main")
    git(repo, "config", "user.name", "Test User")
    git(repo, "config", "user.email", "test@example.com")
    (repo / "committed.py").write_text("value = 1\n")
    (repo / "dual.py").write_text("line1 = 'base'\nline2 = 'base'\n")
    (repo / "unstaged_only.py").write_text("flag = False\n")
    git(repo, "add", ".")
    git(repo, "commit", "-m", "base")
    base_sha = git(repo, "rev-parse", "HEAD")

    git(repo, "checkout", "-b", "feature")
    (repo / "committed.py").write_text("value = 2  # committed change\n")
    git(repo, "add", "committed.py")
    git(repo, "commit", "-m", "feature commit")
    head_sha = git(repo, "rev-parse", "HEAD")
    return repo, base_sha, head_sha


class DailyActionTests(unittest.TestCase):
    def test_replay_ci_support_qa_fixtures_roles_receipts_and_outcomes(self):
        cases = [
            (
                "ci",
                FIXTURES / "ci_evidence.json",
                {"neon": ("neon-med", "medium"), "carbon": ("carbon-high", "high")},
                "test_negative_stock",
                {
                    "neon": "First failure in unit-tests on branch vs passing base: AssertionError: -3 != 0.",
                    "carbon": "Branch regression in inventory.py; discriminating check: run test_negative_stock on base vs branch.",
                },
            ),
            (
                "support",
                FIXTURES / "support_evidence.json",
                {"neon": ("neon-high", "high"), "carbon": ("carbon-high", "high")},
                "SUP-1042",
                {
                    "neon": "Observed TypeError at pricing.py:48 when lookup_discount returns None for expired SPRING20.",
                    "carbon": "Alternative Redis null-cache hypothesis resolved by checking Redis TTL/value for SPRING20.",
                },
            ),
            (
                "qa",
                FIXTURES / "qa_evidence.json",
                {"neon": ("neon-med", "medium"), "carbon": ("carbon-high", "high")},
                "INSUFFICIENT_STOCK",
                {
                    "neon": "Journeys cover shopper checkout banner, 409 response, DB clamp, and single low_stock.v1 webhook.",
                    "carbon": "Gap: verify concurrent orders do not emit duplicate provider webhooks or leave negative persistence state.",
                },
            ),
        ]
        for action, fixture, expected_models, needle, responses in cases:
            with self.subTest(action=action), tempfile.TemporaryDirectory() as tmp:
                state = Path(tmp) / "state"
                seen = {}

                def fake_launch(args, **kwargs):
                    if args == ["models"]:
                        return subprocess.CompletedProcess(args, 0, MODELS_OUTPUT, "")
                    model = args[args.index("--model") + 1]
                    effort = args[args.index("--effort") + 1]
                    prompt = json.loads(kwargs["input"])["message"]["content"]
                    family = "neon" if model.startswith("neon") else "carbon"
                    seen[family] = (model, effort, prompt, args)
                    event = {
                        "event": "result",
                        "result": {
                            "status": "SUCCESS",
                            "model": f"reported-{model}",
                            "response": responses[family],
                        },
                    }
                    return subprocess.CompletedProcess(args, 0, json.dumps(event), "")

                with patch.dict(os.environ, {"AGY_STATE_DIR": str(state)}), patch.object(runner, "launch", fake_launch):
                    out = io.StringIO()
                    with contextlib.redirect_stdout(out):
                        rc = runner.main([action, "--evidence", str(fixture)])
                self.assertEqual(rc, 0)
                job = Path(out.getvalue().strip().splitlines()[0])

                expected_sha = hashlib.sha256((job / "evidence.json").read_bytes()).hexdigest()
                summary = json.loads((job / "summary.json").read_text())
                self.assertEqual(summary["action"], action)
                self.assertTrue(summary["complete"])
                self.assertEqual(summary["input_sha256"], expected_sha)

                for family, (exp_model, exp_effort) in expected_models.items():
                    model, effort, prompt, cli_args = seen[family]
                    self.assertEqual((model, effort), (exp_model, exp_effort))
                    self.assertIn("--mode", cli_args)
                    self.assertIn(needle, prompt)

                    rec = json.loads((job / f"{family}.json").read_text())
                    self.assertEqual(rec["action"], action)
                    self.assertEqual(rec["input_sha256"], expected_sha)
                    self.assertEqual(rec["requested"], {"family": family, "effort": exp_effort})
                    self.assertEqual(rec["model"], exp_model)
                    self.assertEqual(rec["effort"], exp_effort)
                    self.assertEqual(rec["exit_state"], "success")
                    self.assertTrue(rec["success"])
                    self.assertEqual(rec["result"]["model"], f"reported-{exp_model}")
                    self.assertEqual(rec["result"]["response"], responses[family])
                    self.assertEqual(rec["artifacts"]["evidence"], str(job / "evidence.json"))
                    self.assertEqual(rec["artifacts"]["receipt"], str(job / f"{family}.json"))

                verified = runner.verify_complete(job)
                self.assertEqual(verified["action"], action)
                self.assertEqual(verified["input_sha256"], expected_sha)

    def test_daily_action_partial_retry_and_incomplete_artifacts(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / "state"
            calls = []

            def fake_launch(args, **kwargs):
                if args == ["models"]:
                    return subprocess.CompletedProcess(args, 0, MODELS_OUTPUT, "")
                model = args[args.index("--model") + 1]
                calls.append(model)
                ok = model == "neon-med" or calls.count("carbon-high") > 1
                event = {
                    "event": "result",
                    "result": {
                        "status": "SUCCESS" if ok else "ERROR",
                        "response": "Discriminating check: rerun unit-tests on base" if ok else "",
                    },
                }
                return subprocess.CompletedProcess(args, 0 if ok else 1, json.dumps(event), "")

            job = runner.prepare_evidence("ci", FIXTURES / "ci_evidence.json", state_dir=state)
            with patch.object(runner, "launch", fake_launch), contextlib.redirect_stdout(io.StringIO()):
                # First run: Neon succeeds, Carbon fails -> incomplete pair.
                self.assertFalse(runner.run(job))
                summary = json.loads((job / "summary.json").read_text())
                self.assertFalse(summary["complete"])
                self.assertTrue(summary["neon_success"])
                self.assertFalse(summary["carbon_success"])
                with self.assertRaisesRegex(ValueError, "Incomplete carbon"):
                    runner.verify_complete(job)

                # Retry invokes ONLY Carbon, preserving Neon receipt.
                self.assertTrue(runner.run(job))
                self.assertCountEqual(calls, ["neon-med", "carbon-high", "carbon-high"])
                self.assertEqual(calls.count("neon-med"), 1)

                # Third run is idempotent (no new model calls).
                self.assertTrue(runner.run(job))
                self.assertEqual(len(calls), 3)

                # Tampered evidence fails both run() and verify_complete().
                (job / "evidence.json").write_text('{"tampered": true}\n')
                with self.assertRaisesRegex(ValueError, "Saved evidence changed"):
                    runner.run(job)
                with self.assertRaisesRegex(ValueError, "Saved evidence changed"):
                    runner.verify_complete(job)

                # Missing evidence artifact fails cleanly.
                (job / "evidence.json").unlink()
                with self.assertRaisesRegex(ValueError, "Missing saved evidence"):
                    runner.run(job)

    def test_distinct_required_evidence_fields_and_cross_action_rejection(self):
        # Cross-action rejection using valid fixtures of other actions.
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / "state"
            with self.assertRaisesRegex(ValueError, "ticket_id"):
                runner.prepare_evidence("support", FIXTURES / "ci_evidence.json", state_dir=state)
            with self.assertRaisesRegex(ValueError, "branch_sha"):
                runner.prepare_evidence("ci", FIXTURES / "support_evidence.json", state_dir=state)
            with self.assertRaisesRegex(ValueError, "ticket"):
                runner.prepare_evidence("qa", FIXTURES / "ci_evidence.json", state_dir=state)

            # Missing nested CI fields.
            ci_data = json.loads((FIXTURES / "ci_evidence.json").read_text())
            del ci_data["branch_run"]["failure_log"]
            bad_ci = Path(tmp) / "bad_ci.json"
            bad_ci.write_text(json.dumps(ci_data))
            with self.assertRaisesRegex(ValueError, "branch_run.failure_log"):
                runner.prepare_evidence("ci", bad_ci, state_dir=state)

            # Missing Support alternatives list.
            sup_data = json.loads((FIXTURES / "support_evidence.json").read_text())
            sup_data["alternatives"] = []
            bad_sup = Path(tmp) / "bad_sup.json"
            bad_sup.write_text(json.dumps(sup_data))
            with self.assertRaisesRegex(ValueError, "alternatives"):
                runner.prepare_evidence("support", bad_sup, state_dir=state)

            # Missing each required QA surface (browser, request, persistence, provider).
            for surface in ("browser", "request", "persistence", "provider"):
                qa_data = json.loads((FIXTURES / "qa_evidence.json").read_text())
                qa_data["checks"][surface] = "   "
                bad_qa = Path(tmp) / f"bad_qa_{surface}.json"
                bad_qa.write_text(json.dumps(qa_data))
                with self.assertRaisesRegex(ValueError, f"checks.{surface}"):
                    runner.prepare_evidence("qa", bad_qa, state_dir=state)

    def test_distinct_cli_help_per_action(self):
        helps = {}
        for action in ("review", "ci", "support", "qa"):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                with self.assertRaises(SystemExit) as ctx:
                    runner.main([action, "--help"])
            self.assertEqual(ctx.exception.code, 0)
            helps[action] = buf.getvalue()

        # All four help outputs are distinct and document their specific fields/fixtures.
        self.assertEqual(len(set(helps.values())), 4)
        self.assertIn("--staged", helps["review"])
        self.assertIn("--unstaged", helps["review"])
        self.assertIn("branch_run", helps["ci"])
        self.assertIn("ci_evidence.json", helps["ci"])
        self.assertIn("alternatives", helps["support"])
        self.assertIn("support_evidence.json", helps["support"])
        for surface in ("browser", "request", "persistence", "provider"):
            self.assertIn(surface, helps["qa"])
        self.assertIn("qa_evidence.json", helps["qa"])


class StagedUnstagedReviewTests(unittest.TestCase):
    def test_staged_unstaged_and_range_included_excluded_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, base_sha, head_sha = init_repo(tmp)
            state = Path(tmp) / "state"

            # Staged new file + staged hunk in dual.py
            (repo / "staged_new.py").write_text("staged_only = 'YES_STAGED_NEW'\n")
            (repo / "dual.py").write_text("line1 = 'STAGED_HUNK'\nline2 = 'base'\n")
            git(repo, "add", "staged_new.py", "dual.py")

            # Unstaged hunk in dual.py + unstaged tracked file + untracked file
            (repo / "dual.py").write_text("line1 = 'STAGED_HUNK'\nline2 = 'UNSTAGED_HUNK'\n")
            (repo / "unstaged_only.py").write_text("flag = True  # UNSTAGED_TRACKED\n")
            (repo / "untracked.txt").write_text("UNTRACKED_SECRET\n")

            staged_job = runner.prepare(repo=repo, state_dir=state, mode="staged")
            staged_diff = (staged_job / "change.diff").read_text()
            staged_info = json.loads((staged_job / "input.json").read_text())
            self.assertEqual(staged_info["diff_mode"], "staged")
            self.assertEqual(sorted(staged_info["changed_files"]), ["dual.py", "staged_new.py"])
            self.assertIn("YES_STAGED_NEW", staged_diff)
            self.assertIn("STAGED_HUNK", staged_diff)
            self.assertNotIn("UNSTAGED_HUNK", staged_diff)
            self.assertNotIn("UNSTAGED_TRACKED", staged_diff)
            self.assertNotIn("UNTRACKED_SECRET", staged_diff)
            self.assertNotIn("committed change", staged_diff)

            unstaged_job = runner.prepare(repo=repo, state_dir=state, mode="unstaged")
            unstaged_diff = (unstaged_job / "change.diff").read_text()
            unstaged_info = json.loads((unstaged_job / "input.json").read_text())
            self.assertEqual(unstaged_info["diff_mode"], "unstaged")
            self.assertEqual(sorted(unstaged_info["changed_files"]), ["dual.py", "unstaged_only.py"])
            self.assertIn("UNSTAGED_HUNK", unstaged_diff)
            self.assertIn("UNSTAGED_TRACKED", unstaged_diff)
            self.assertNotIn("YES_STAGED_NEW", unstaged_diff)
            self.assertNotIn("UNTRACKED_SECRET", unstaged_diff)
            self.assertNotIn("committed change", unstaged_diff)

            range_job = runner.prepare(base_sha, head_sha, repo=repo, state_dir=state)
            range_diff = (range_job / "change.diff").read_text()
            range_info = json.loads((range_job / "input.json").read_text())
            self.assertEqual(range_info["diff_mode"], "range")
            self.assertEqual(range_info["changed_files"], ["committed.py"])
            self.assertIn("committed change", range_diff)
            self.assertNotIn("YES_STAGED_NEW", range_diff)
            self.assertNotIn("UNSTAGED_TRACKED", range_diff)
            self.assertNotIn("UNTRACKED_SECRET", range_diff)

            # End-to-end CLI execution of --staged and --unstaged records receipts and succeeds.
            seen_prompts = []

            def fake_launch(args, **kwargs):
                if args == ["models"]:
                    return subprocess.CompletedProcess(args, 0, MODELS_OUTPUT, "")
                seen_prompts.append(json.loads(kwargs["input"])["message"]["content"])
                event = {"event": "result", "result": {"status": "SUCCESS", "response": "Reviewed diff."}}
                return subprocess.CompletedProcess(args, 0, json.dumps(event), "")

            with patch.dict(os.environ, {"AGY_STATE_DIR": str(state)}), patch.object(runner, "launch", fake_launch):
                out_s = io.StringIO()
                with contextlib.redirect_stdout(out_s):
                    self.assertEqual(runner.main(["review", "--staged", "--repo", str(repo)]), 0)
                cli_staged_job = Path(out_s.getvalue().strip().splitlines()[0])
                self.assertEqual(runner.verify_complete(cli_staged_job)["action"], "review")

                out_u = io.StringIO()
                with contextlib.redirect_stdout(out_u):
                    self.assertEqual(runner.main(["review", "--unstaged", "--repo", str(repo)]), 0)
                cli_unstaged_job = Path(out_u.getvalue().strip().splitlines()[0])
                self.assertEqual(runner.verify_complete(cli_unstaged_job)["action"], "review")

            self.assertEqual(len(seen_prompts), 4)
            self.assertTrue(any("Diff scope: staged." in p for p in seen_prompts))
            self.assertTrue(any("Diff scope: unstaged." in p for p in seen_prompts))

    def test_empty_diffs_and_invalid_review_flags(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, _, head_sha = init_repo(tmp)
            state = Path(tmp) / "state"
            # Untracked file alone must still produce empty staged and unstaged diffs.
            (repo / "only_untracked.txt").write_text("ignored\n")

            with self.assertRaisesRegex(ValueError, "Empty staged diff"):
                runner.prepare(repo=repo, state_dir=state, mode="staged")
            with self.assertRaisesRegex(ValueError, "Empty unstaged diff"):
                runner.prepare(repo=repo, state_dir=state, mode="unstaged")
            with self.assertRaisesRegex(ValueError, "Empty PR diff"):
                runner.prepare(head_sha, head_sha, repo=repo, state_dir=state)

            with self.assertRaisesRegex(ValueError, "Cannot combine --staged"):
                runner.prepare(base="main", head="HEAD", repo=repo, state_dir=state, mode="staged")
            with self.assertRaisesRegex(ValueError, "Both --base and --head"):
                runner.prepare(base="main", repo=repo, state_dir=state, mode="range")
            with self.assertRaisesRegex(ValueError, "Specify --base/--head"):
                runner.main(["review", "--repo", str(repo)])

    def test_staged_review_on_unborn_head(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "fresh"
            repo.mkdir()
            git(repo, "init", "-b", "main")
            (repo / "first.py").write_text("x = 1\n")
            git(repo, "add", "first.py")
            job = runner.prepare(repo=repo, state_dir=Path(tmp) / "state", mode="staged")
            info = json.loads((job / "input.json").read_text())
            self.assertIsNone(info["head"])
            self.assertEqual(info["changed_files"], ["first.py"])
