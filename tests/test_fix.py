import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

SCRIPT = Path(__file__).resolve().parents[1] / "plugins/agy/skills/agy-pr-review/scripts/review.py"
spec = importlib.util.spec_from_file_location("review_runner", SCRIPT)
runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)

MODELS_OUTPUT = (
    "neon-med\tGemini 4 Neon (Medium)\n"
    "neon-high\tGemini 4 Neon (High)\n"
    "carbon-high\tGemini 4 Carbon (High)\n"
)


def git(cwd, *args):
    return subprocess.check_output(
        ["git", *args],
        cwd=cwd,
        stderr=subprocess.PIPE,
    ).decode().strip()


def make_fixture_repo(root):
    repo = Path(root) / "source-repo"
    repo.mkdir()
    git(repo, "init", "-b", "main")
    git(repo, "config", "user.name", "Test User")
    git(repo, "config", "user.email", "test@example.com")

    (repo / "README.md").write_text("Inventory service\n")
    (repo / "inventory.py").write_text(
        "def remaining(stock, taken):\n"
        "    return max(0, stock - taken)\n"
    )
    (repo / "tests").mkdir()
    (repo / "tests" / "test_inventory.py").write_text(
        "import unittest\n"
        "from inventory import remaining\n\n"
        "class InventoryTests(unittest.TestCase):\n"
        "    def test_positive(self):\n"
        "        self.assertEqual(remaining(5, 2), 3)\n"
    )
    git(repo, "add", ".")
    git(repo, "commit", "-m", "initial commit")
    base_sha = git(repo, "rev-parse", "HEAD")

    git(repo, "checkout", "-b", "fix-branch")
    # Seed regression: remove negative clamp.
    (repo / "inventory.py").write_text(
        "def remaining(stock, taken):\n"
        "    return stock - taken\n"
    )
    git(repo, "add", "inventory.py")
    git(repo, "commit", "-m", "seed regression removing clamp")
    head_sha = git(repo, "rev-parse", "HEAD")

    # Add unrelated dirty tracked, staged, and untracked files.
    (repo / "README.md").write_text("Inventory service\nunrelated dirty edit\n")
    (repo / "staged.txt").write_text("unrelated staged content\n")
    git(repo, "add", "staged.txt")
    (repo / "scratch_notes.txt").write_text("unrelated untracked note\n")

    return repo, base_sha, head_sha


def make_clean_checkout(source_repo, commit_sha, dest):
    git(dest.parent, "clone", "--no-checkout", "--no-hardlinks", "--quiet", str(source_repo), str(dest))
    git(dest, "-c", "advice.detachedHead=false", "checkout", "--detach", "--quiet", commit_sha)
    return dest


class FixActionTests(unittest.TestCase):
    def test_model_selection_missing_identical_and_unsupported_effort(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, _, _ = make_fixture_repo(tmp)
            state = Path(tmp) / "state"
            job = runner.prepare_fix(repo, "HEAD", task="Restore clamp", state_dir=state)

            bad_lists = [
                # Missing Carbon
                "neon-high\tGemini 4 Neon (High)\n",
                # Unsupported effort (only Medium Neon advertised, Fix needs High)
                "neon-med\tGemini 4 Neon (Medium)\ncarbon-high\tGemini 4 Carbon (High)\n",
                # Identical model IDs for Neon and Carbon
                "same-id\tGemini 4 Neon (High)\nsame-id\tGemini 4 Carbon (High)\n",
            ]
            for advertised in bad_lists:
                def fake_models(args, **kwargs):
                    return subprocess.CompletedProcess(args, 0, advertised, "")

                with patch.object(runner, "launch", fake_models), contextlib.redirect_stdout(io.StringIO()):
                    with self.assertRaises(ValueError):
                        runner.run(job)

    def test_milestone2_end_to_end_review_fix_new_file_apply_and_immutable_checkout(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, base_sha, head_sha = make_fixture_repo(tmp)
            state = Path(tmp) / "state"
            seen_cwds = {}
            carbon_prompts = []

            def fake_launch(args, **kwargs):
                if args == ["models"]:
                    return subprocess.CompletedProcess(args, 0, MODELS_OUTPUT, "")
                model = args[args.index("--model") + 1]
                effort = args[args.index("--effort") + 1]
                prompt = json.loads(kwargs["input"])["message"]["content"]
                cwd = Path(kwargs["cwd"])

                if model == "neon-med":
                    self.assertEqual(effort, "medium")
                    self.assertIn("--mode", args)
                    self.assertIn("return stock - taken", prompt)
                    self.assertNotIn("unrelated dirty edit", prompt)
                    event = {"event": "result", "result": {"status": "SUCCESS", "response": "Regression: clamp removed."}}
                    return subprocess.CompletedProcess(args, 0, json.dumps(event), "")

                if model == "neon-high":
                    self.assertEqual(effort, "high")
                    self.assertNotIn("--mode", args)
                    seen_cwds["neon"] = cwd.resolve()
                    # Disposable checkout must be separate, at head_sha, with no dirty files and no origin remote.
                    self.assertNotEqual(cwd.resolve(), repo.resolve())
                    self.assertEqual(git(cwd, "rev-parse", "HEAD"), head_sha)
                    self.assertFalse((cwd / "scratch_notes.txt").exists())
                    self.assertFalse((cwd / "staged.txt").exists())
                    self.assertEqual((cwd / "README.md").read_text(), "Inventory service\n")
                    self.assertEqual(git(cwd, "remote"), "")

                    # Modify existing file and add a new regression test file.
                    (cwd / "inventory.py").write_text(
                        "def remaining(stock, taken):\n"
                        "    return max(0, stock - taken)\n"
                    )
                    (cwd / "tests" / "test_regression.py").write_text(
                        "import unittest\n"
                        "from inventory import remaining\n\n"
                        "class RegressionTests(unittest.TestCase):\n"
                        "    def test_never_negative(self):\n"
                        "        self.assertEqual(remaining(2, 5), 0)\n"
                    )
                    event = {
                        "event": "result",
                        "result": {
                            "status": "SUCCESS",
                            "model": "reported-neon",
                            "response": "Restored negative clamp and added tests/test_regression.py.",
                        },
                    }
                    return subprocess.CompletedProcess(args, 0, json.dumps(event), "")

                if model == "carbon-high":
                    self.assertEqual(effort, "high")
                    self.assertIn("--mode", args)
                    if "Review the following complete git patch" in prompt:
                        seen_cwds["carbon"] = cwd.resolve()
                        carbon_prompts.append(prompt)
                        self.assertNotEqual(cwd.resolve(), repo.resolve())
                        self.assertEqual(git(cwd, "rev-parse", "HEAD"), head_sha)
                        self.assertEqual(git(cwd, "remote"), "")
                    event = {
                        "event": "result",
                        "result": {
                            "status": "SUCCESS",
                            "model": "reported-carbon",
                            "response": "Patch restores clamp and covers negative inventory.",
                        },
                    }
                    return subprocess.CompletedProcess(args, 0, json.dumps(event), "")

                raise AssertionError(f"Unexpected model {model}")

            with patch.object(runner, "launch", fake_launch), contextlib.redirect_stdout(io.StringIO()):
                # 1. Paired review still works on dirty fixture repo.
                review_job = runner.prepare(base_sha, head_sha, repo=repo, state_dir=state)
                self.assertTrue(runner.run(review_job))

                # 2. Paired fix runs Neon (high) then Carbon (high).
                test_cmd = f"{sys.executable} -m unittest discover -s tests -v"
                fix_job = runner.prepare_fix(
                    repo=repo,
                    head="HEAD",
                    base=base_sha,
                    task="Restore negative inventory clamp in remaining().",
                    criteria="remaining(2, 5) returns 0 and all tests pass.",
                    test_commands=[test_cmd],
                    state_dir=state,
                )
                self.assertTrue(runner.run(fix_job))

            # Separate disposable checkouts for Neon and Carbon.
            self.assertNotEqual(seen_cwds["neon"], seen_cwds["carbon"])

            # Verify Carbon received the complete patch including the new file and test output.
            self.assertEqual(len(carbon_prompts), 1)
            self.assertIn("tests/test_regression.py", carbon_prompts[0])
            self.assertIn("new file mode", carbon_prompts[0])
            self.assertIn("max(0, stock - taken)", carbon_prompts[0])
            self.assertIn("test_never_negative", carbon_prompts[0])
            self.assertIn("exit_code=0 exit_state=passed", carbon_prompts[0])

            # Verify patch manifest and receipts.
            manifest = json.loads((fix_job / "patch.json").read_text())
            self.assertEqual(manifest["added_files"], ["tests/test_regression.py"])
            self.assertEqual(manifest["modified_files"], ["inventory.py"])
            self.assertEqual(manifest["deleted_files"], [])
            self.assertEqual(manifest["changed_paths"], ["inventory.py", "tests/test_regression.py"])
            self.assertEqual(manifest["tests_exit_state"], "passed")
            self.assertEqual(len(manifest["test_results"]), 1)
            self.assertEqual(manifest["test_results"][0]["exit_code"], 0)
            self.assertEqual(manifest["test_results"][0]["exit_state"], "passed")
            self.assertIn("test_never_negative", manifest["test_results"][0]["stderr"])

            neon_receipt = json.loads((fix_job / "neon.json").read_text())
            carbon_receipt = json.loads((fix_job / "carbon.json").read_text())
            self.assertEqual(neon_receipt["requested"], {"family": "neon", "effort": "high"})
            self.assertEqual(neon_receipt["model"], "neon-high")
            self.assertEqual(neon_receipt["resolved_name"], "Gemini 4 Neon (High)")
            self.assertEqual(neon_receipt["result"]["model"], "reported-neon")
            self.assertEqual(neon_receipt["exit_state"], "success")
            self.assertEqual(neon_receipt["head"], head_sha)
            self.assertEqual(carbon_receipt["requested"], {"family": "carbon", "effort": "high"})
            self.assertEqual(carbon_receipt["patch_sha256"], manifest["sha256"])

            summary = json.loads((fix_job / "summary.json").read_text())
            self.assertTrue(summary["complete"])
            self.assertFalse(summary["head_check"]["stale"])

            # Verify original input checkout and branch are completely untouched.
            self.assertEqual(git(repo, "symbolic-ref", "--short", "HEAD"), "fix-branch")
            self.assertEqual(git(repo, "rev-parse", "HEAD"), head_sha)
            self.assertEqual((repo / "README.md").read_text(), "Inventory service\nunrelated dirty edit\n")
            self.assertEqual((repo / "staged.txt").read_text(), "unrelated staged content\n")
            self.assertEqual((repo / "scratch_notes.txt").read_text(), "unrelated untracked note\n")
            self.assertIn("return stock - taken", (repo / "inventory.py").read_text())
            self.assertFalse((repo / "tests" / "test_regression.py").exists())
            raw_status = subprocess.check_output(
                ["git", "status", "--porcelain"], cwd=repo, stderr=subprocess.PIPE
            ).decode()
            status_lines = set(raw_status.splitlines())
            self.assertEqual(status_lines, {" M README.md", "A  staged.txt", "?? scratch_notes.txt"})

            # Apply returned patch in a clean checkout and run tests independently.
            clean_checkout = make_clean_checkout(repo, head_sha, Path(tmp) / "clean-checkout")
            applied = runner.apply_patch(fix_job, clean_checkout)
            self.assertTrue(applied["applied"])
            self.assertEqual(applied["added_files"], ["tests/test_regression.py"])
            self.assertTrue((clean_checkout / "tests" / "test_regression.py").exists())

            independent = subprocess.run(
                [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-v"],
                cwd=clean_checkout,
                capture_output=True,
                text=True,
            )
            self.assertEqual(independent.returncode, 0, independent.stderr)
            self.assertIn("test_never_negative", independent.stderr)
            self.assertIn("test_positive", independent.stderr)

    def test_failed_second_run_and_idempotent_partial_retry(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, _, head_sha = make_fixture_repo(tmp)
            state = Path(tmp) / "state"
            calls = []

            def fake_launch(args, **kwargs):
                if args == ["models"]:
                    return subprocess.CompletedProcess(args, 0, MODELS_OUTPUT, "")
                model = args[args.index("--model") + 1]
                calls.append(model)
                cwd = Path(kwargs["cwd"])
                if model == "neon-high":
                    (cwd / "inventory.py").write_text("def remaining(stock, taken):\n    return max(0, stock - taken)\n")
                    (cwd / "tests" / "test_added.py").write_text(
                        "import unittest\nfrom inventory import remaining\n"
                        "class AddedTests(unittest.TestCase):\n"
                        "    def test_clamp(self):\n"
                        "        self.assertEqual(remaining(1, 3), 0)\n"
                    )
                    event = {"event": "result", "result": {"status": "SUCCESS", "response": "Fixed and tested."}}
                    return subprocess.CompletedProcess(args, 0, json.dumps(event), "")
                if model == "carbon-high":
                    ok = calls.count("carbon-high") > 1
                    event = {
                        "event": "result",
                        "result": {
                            "status": "SUCCESS" if ok else "ERROR",
                            "response": "Looks solid." if ok else "Transient error",
                        },
                    }
                    return subprocess.CompletedProcess(args, 0 if ok else 1, json.dumps(event), "")
                raise AssertionError(model)

            fix_job = runner.prepare_fix(
                repo=repo,
                head="HEAD",
                task="Fix clamp",
                test_commands=[f"{sys.executable} -m unittest discover -s tests"],
                state_dir=state,
            )
            clean_checkout = make_clean_checkout(repo, head_sha, Path(tmp) / "clean")

            with patch.object(runner, "launch", fake_launch), contextlib.redirect_stdout(io.StringIO()):
                # First run: Neon succeeds, Carbon fails -> incomplete pair.
                self.assertFalse(runner.run(fix_job))
                with self.assertRaisesRegex(ValueError, "incomplete fix job"):
                    runner.apply_patch(fix_job, clean_checkout)

                # Second run: retries Carbon ONLY without repeating Neon's write.
                self.assertTrue(runner.run(fix_job))
                self.assertEqual(calls, ["neon-high", "carbon-high", "carbon-high"])

                # Third run: completely idempotent, invokes neither model.
                self.assertTrue(runner.run(fix_job))
                self.assertEqual(calls, ["neon-high", "carbon-high", "carbon-high"])

            applied = runner.apply_patch(fix_job, clean_checkout)
            self.assertTrue(applied["applied"])

    def test_tampered_input_and_tampered_patch_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, _, head_sha = make_fixture_repo(tmp)
            state = Path(tmp) / "state"

            def fake_launch(args, **kwargs):
                if args == ["models"]:
                    return subprocess.CompletedProcess(args, 0, MODELS_OUTPUT, "")
                model = args[args.index("--model") + 1]
                cwd = Path(kwargs["cwd"])
                if model == "neon-high":
                    (cwd / "inventory.py").write_text("def remaining(stock, taken):\n    return max(0, stock - taken)\n")
                    event = {"event": "result", "result": {"status": "SUCCESS", "response": "Fixed"}}
                    return subprocess.CompletedProcess(args, 0, json.dumps(event), "")
                event = {"event": "result", "result": {"status": "ERROR", "response": "Retry later"}}
                return subprocess.CompletedProcess(args, 1, json.dumps(event), "")

            fix_job = runner.prepare_fix(repo=repo, head="HEAD", task="Fix clamp", state_dir=state)
            with patch.object(runner, "launch", fake_launch), contextlib.redirect_stdout(io.StringIO()):
                self.assertFalse(runner.run(fix_job))
                (fix_job / "patch.diff").write_text("tampered patch\n")
                with self.assertRaisesRegex(ValueError, "Saved patch changed"):
                    runner.run(fix_job)

                # Tamper input.json
                info = json.loads((fix_job / "input.json").read_text())
                info["task"] = "Tampered task"
                runner.save(fix_job / "input.json", info)
                with self.assertRaisesRegex(ValueError, "Saved input changed"):
                    runner.run(fix_job)

    def test_stale_head_check_and_refusal_to_apply(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, _, head_sha = make_fixture_repo(tmp)
            state = Path(tmp) / "state"

            def fake_launch(args, **kwargs):
                if args == ["models"]:
                    return subprocess.CompletedProcess(args, 0, MODELS_OUTPUT, "")
                model = args[args.index("--model") + 1]
                cwd = Path(kwargs["cwd"])
                if model == "neon-high":
                    (cwd / "inventory.py").write_text("def remaining(stock, taken):\n    return max(0, stock - taken)\n")
                event = {"event": "result", "result": {"status": "SUCCESS", "response": "Done"}}
                return subprocess.CompletedProcess(args, 0, json.dumps(event), "")

            fix_job = runner.prepare_fix(repo=repo, head="HEAD", task="Fix clamp", state_dir=state)
            with patch.object(runner, "launch", fake_launch), contextlib.redirect_stdout(io.StringIO()):
                self.assertTrue(runner.run(fix_job))

            # Fresh before branch moves.
            fresh = runner.check_head(fix_job)
            self.assertFalse(fresh["stale"])
            self.assertEqual(fresh["recorded_head"], head_sha)
            self.assertEqual(fresh["current_head"], head_sha)

            with self.assertRaisesRegex(ValueError, "clean target"):
                runner.apply_patch(fix_job, repo)

            # Target at a different commit is rejected even before source moves.
            base_sha = git(repo, "rev-parse", "main")
            wrong_target = make_clean_checkout(repo, base_sha, Path(tmp) / "wrong-target")
            with self.assertRaises(runner.StaleHeadError):
                runner.apply_patch(fix_job, wrong_target)

            # Advance fix-branch in source repo -> stale head detected.
            (repo / "extra.txt").write_text("new commit on branch\n")
            git(repo, "add", "extra.txt")
            git(repo, "commit", "-m", "advance branch")
            moved_sha = git(repo, "rev-parse", "HEAD")

            stale = runner.check_head(fix_job)
            self.assertTrue(stale["stale"])
            self.assertEqual(stale["recorded_head"], head_sha)
            self.assertEqual(stale["current_head"], moved_sha)

            pinned = runner.prepare_fix(repo=repo, head=head_sha, task="Fix clamp", state_dir=state)
            self.assertFalse(runner.check_head(pinned)["stale"])
            self.assertTrue(runner.check_head(pinned, ref="refs/heads/deleted")["stale"])

            clean_at_old_head = make_clean_checkout(repo, head_sha, Path(tmp) / "clean-old")
            with self.assertRaises(runner.StaleHeadError):
                runner.apply_patch(fix_job, clean_at_old_head)

    def test_failed_verification_test_and_empty_patch(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, _, _ = make_fixture_repo(tmp)
            state = Path(tmp) / "state"
            carbon_called = []

            def fake_broken_fix(args, **kwargs):
                if args == ["models"]:
                    return subprocess.CompletedProcess(args, 0, MODELS_OUTPUT, "")
                model = args[args.index("--model") + 1]
                if model == "carbon-high":
                    carbon_called.append(model)
                cwd = Path(kwargs["cwd"])
                if model == "neon-high":
                    (cwd / "inventory.py").write_text("def remaining(stock, taken):\n    return -999\n")
                event = {"event": "result", "result": {"status": "SUCCESS", "response": "Edited"}}
                return subprocess.CompletedProcess(args, 0, json.dumps(event), "")

            job1 = runner.prepare_fix(
                repo=repo,
                head="HEAD",
                task="Fix clamp",
                test_commands=[f"{sys.executable} -m unittest discover -s tests"],
                state_dir=state,
            )
            with patch.object(runner, "launch", fake_broken_fix), contextlib.redirect_stdout(io.StringIO()):
                self.assertFalse(runner.run(job1))

            self.assertEqual(carbon_called, [])
            neon1 = json.loads((job1 / "neon.json").read_text())
            manifest1 = json.loads((job1 / "patch.json").read_text())
            self.assertFalse(neon1["success"])
            self.assertEqual(neon1["exit_state"], "tests_failed")
            self.assertEqual(manifest1["tests_exit_state"], "failed")
            self.assertNotEqual(manifest1["test_results"][0]["exit_code"], 0)
            self.assertIn("FAIL", manifest1["test_results"][0]["stderr"])

            def fake_empty_fix(args, **kwargs):
                if args == ["models"]:
                    return subprocess.CompletedProcess(args, 0, MODELS_OUTPUT, "")
                event = {"event": "result", "result": {"status": "SUCCESS", "response": "No changes"}}
                return subprocess.CompletedProcess(args, 0, json.dumps(event), "")

            job2 = runner.prepare_fix(repo=repo, head="HEAD", task="Fix clamp", state_dir=state)
            with patch.object(runner, "launch", fake_empty_fix), contextlib.redirect_stdout(io.StringIO()):
                self.assertFalse(runner.run(job2))
            neon2 = json.loads((job2 / "neon.json").read_text())
            self.assertEqual(neon2["exit_state"], "empty_patch")
            self.assertFalse((job2 / "carbon.json").exists())

    def test_neon_commits_in_disposable_checkout_still_captured(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, _, head_sha = make_fixture_repo(tmp)
            state = Path(tmp) / "state"

            def fake_committing_neon(args, **kwargs):
                if args == ["models"]:
                    return subprocess.CompletedProcess(args, 0, MODELS_OUTPUT, "")
                model = args[args.index("--model") + 1]
                cwd = Path(kwargs["cwd"])
                if model == "neon-high":
                    git(cwd, "config", "user.name", "Neon")
                    git(cwd, "config", "user.email", "neon@example.com")
                    (cwd / "inventory.py").write_text("def remaining(stock, taken):\n    return max(0, stock - taken)\n")
                    git(cwd, "add", "inventory.py")
                    git(cwd, "commit", "-m", "local disposable commit")
                    (cwd / "tests" / "test_committed_plus_new.py").write_text(
                        "import unittest\nfrom inventory import remaining\n"
                        "class T(unittest.TestCase):\n"
                        "    def test_zero(self):\n"
                        "        self.assertEqual(remaining(0, 4), 0)\n"
                    )
                event = {"event": "result", "result": {"status": "SUCCESS", "response": "Done"}}
                return subprocess.CompletedProcess(args, 0, json.dumps(event), "")

            job = runner.prepare_fix(repo=repo, head="HEAD", task="Fix clamp", state_dir=state)
            with patch.object(runner, "launch", fake_committing_neon), contextlib.redirect_stdout(io.StringIO()):
                self.assertTrue(runner.run(job))

            manifest = json.loads((job / "patch.json").read_text())
            self.assertEqual(manifest["changed_paths"], ["inventory.py", "tests/test_committed_plus_new.py"])
            self.assertEqual(manifest["added_files"], ["tests/test_committed_plus_new.py"])
            # Original repo HEAD must remain unchanged.
            self.assertEqual(git(repo, "rev-parse", "HEAD"), head_sha)

            clean = make_clean_checkout(repo, head_sha, Path(tmp) / "clean")
            runner.apply_patch(job, clean)
            proc = subprocess.run(
                [sys.executable, "-m", "unittest", "discover", "-s", "tests"],
                cwd=clean, capture_output=True, text=True,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_cli_fix_resume_check_head_and_apply(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, _, head_sha = make_fixture_repo(tmp)
            state = Path(tmp) / "state"
            calls = []

            def fake_launch(args, **kwargs):
                if args == ["models"]:
                    return subprocess.CompletedProcess(args, 0, MODELS_OUTPUT, "")
                model = args[args.index("--model") + 1]
                calls.append(model)
                cwd = Path(kwargs["cwd"])
                if model == "neon-high":
                    (cwd / "inventory.py").write_text("def remaining(stock, taken):\n    return max(0, stock - taken)\n")
                    (cwd / "tests" / "test_cli.py").write_text(
                        "import unittest\nfrom inventory import remaining\n"
                        "class CliTests(unittest.TestCase):\n"
                        "    def test_cli(self):\n"
                        "        self.assertEqual(remaining(1, 5), 0)\n"
                    )
                    event = {"event": "result", "result": {"status": "SUCCESS", "response": "Fixed"}}
                    return subprocess.CompletedProcess(args, 0, json.dumps(event), "")
                ok = calls.count("carbon-high") > 1
                event = {"event": "result", "result": {"status": "SUCCESS" if ok else "ERROR", "response": "Reviewed"}}
                return subprocess.CompletedProcess(args, 0 if ok else 1, json.dumps(event), "")

            env_patch = patch.dict(os.environ, {"AGY_STATE_DIR": str(state)})
            with env_patch, patch.object(runner, "launch", fake_launch):
                out = io.StringIO()
                with contextlib.redirect_stdout(out):
                    rc = runner.main([
                        "fix", "--repo", str(repo), "--head", "HEAD",
                        "--task", "Restore clamp",
                        "--test-cmd", f"{sys.executable} -m unittest discover -s tests",
                    ])
                self.assertEqual(rc, 1)
                job_dir = Path(out.getvalue().strip().splitlines()[0])

                # Resume succeeds without re-running Neon.
                with contextlib.redirect_stdout(io.StringIO()):
                    rc2 = runner.main(["resume", str(job_dir)])
                self.assertEqual(rc2, 0)
                self.assertEqual(calls, ["neon-high", "carbon-high", "carbon-high"])

                # check-head returns 0 when fresh.
                chk_out = io.StringIO()
                with contextlib.redirect_stdout(chk_out):
                    rc_chk = runner.main(["check-head", str(job_dir)])
                self.assertEqual(rc_chk, 0)
                self.assertFalse(json.loads(chk_out.getvalue())["stale"])

                # apply succeeds on clean checkout.
                clean = make_clean_checkout(repo, head_sha, Path(tmp) / "cli-clean")
                app_out = io.StringIO()
                with contextlib.redirect_stdout(app_out):
                    rc_app = runner.main(["apply", str(job_dir), "--target", str(clean)])
                self.assertEqual(rc_app, 0)
                self.assertTrue(json.loads(app_out.getvalue())["applied"])

                # Move branch -> check-head returns 1.
                (repo / "moved.txt").write_text("moved\n")
                git(repo, "add", "moved.txt")
                git(repo, "commit", "-m", "move head")
                stale_out = io.StringIO()
                with contextlib.redirect_stdout(stale_out):
                    rc_stale = runner.main(["check-head", str(job_dir)])
                self.assertEqual(rc_stale, 1)
                self.assertTrue(json.loads(stale_out.getvalue())["stale"])
