import importlib.util
import json
import os
from pathlib import Path
import signal
import stat
import subprocess
import sys
import tempfile
import time
import unittest

JOBS_SCRIPT = Path(__file__).resolve().parents[1] / "plugins/agy/skills/agy-pr-review/scripts/jobs.py"
spec = importlib.util.spec_from_file_location("jobs_runner", JOBS_SCRIPT)
jobs_mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(jobs_mod)

FAKE_AGY_BODY = """#!{python}
import fcntl
import json
import os
from pathlib import Path
import subprocess
import sys
import time

MODELS = (
    "neon-med\\tGemini 4 Neon (Medium)\\n"
    "neon-high\\tGemini 4 Neon (High)\\n"
    "carbon-high\\tGemini 4 Carbon (High)\\n"
)

def record_log(log_file, entry):
    if not log_file:
        return
    path = Path(log_file)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        handle.write(json.dumps(entry) + "\\n")
        handle.flush()
        fcntl.flock(handle, fcntl.LOCK_UN)

def bump_counter(counter_file, key):
    path = Path(counter_file)
    path.parent.mkdir(parents=True, exist_ok=True)
    lock_path = path.with_suffix(".lock")
    with lock_path.open("a+", encoding="utf-8") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        data = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {{}}
        data[key] = int(data.get(key, 0)) + 1
        path.write_text(json.dumps(data), encoding="utf-8")
        fcntl.flock(lock, fcntl.LOCK_UN)
        return data[key]

def current_git_head():
    proc = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        capture_output=True, text=True,
    )
    return proc.stdout.strip() if proc.returncode == 0 else None

def main():
    args = sys.argv[1:]
    if args == ["models"]:
        sys.stdout.write(MODELS)
        return 0

    model = args[args.index("--model") + 1]
    effort = args[args.index("--effort") + 1]
    raw_in = sys.stdin.read().strip()
    prompt = json.loads(raw_in)["message"]["content"] if raw_in else ""

    cfg_path = os.environ.get("FAKE_AGY_CONFIG")
    cfg = json.loads(Path(cfg_path).read_text(encoding="utf-8")) if cfg_path else {{}}
    rule = dict(cfg.get("default") or {{}})
    for candidate in cfg.get("rules") or []:
        token = candidate.get("match")
        if token and token in prompt:
            rule.update(candidate)
            break

    head_sha = current_git_head()
    record_log(cfg.get("log_file"), {{
        "model": model,
        "effort": effort,
        "cwd": os.getcwd(),
        "head": head_sha,
        "match": rule.get("match"),
        "prompt": prompt,
    }})

    child_proc = None
    try:
        pid_file = rule.get("spawn_child_pid_file")
        spawn_model = rule.get("spawn_child_model", "neon-med")
        if pid_file and model == spawn_model:
            ignore_term = bool(rule.get("ignore_sigterm"))
            child_code = (
                "import os, signal, sys, time; "
                + ("signal.signal(signal.SIGTERM, signal.SIG_IGN); " if ignore_term else "")
                + "tmp = sys.argv[1] + '.tmp'; "
                + "open(tmp, 'w').write(str(os.getpid())); "
                + "os.replace(tmp, sys.argv[1]); "
                + "time.sleep(60)"
            )
            child_proc = subprocess.Popen(
                [sys.executable, "-c", child_code, pid_file],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            deadline = time.monotonic() + 5.0
            while time.monotonic() < deadline and not Path(pid_file).is_file():
                time.sleep(0.02)

        started_dir = rule.get("started_dir")
        if started_dir:
            sdir = Path(started_dir)
            sdir.mkdir(parents=True, exist_ok=True)
            (sdir / f"{{model}}.started").write_text(str(os.getpid()), encoding="utf-8")

        wait_file = rule.get("wait_file")
        if wait_file:
            deadline = time.monotonic() + 30.0
            while time.monotonic() < deadline and not Path(wait_file).exists():
                time.sleep(0.02)

        fail_once = rule.get("fail_once_models") or []
        counter_file = cfg.get("counter_file")
        if model in fail_once and counter_file:
            count_key = f"{{rule.get('match') or 'default'}}:{{model}}"
            if bump_counter(counter_file, count_key) == 1:
                event = {{"event": "result", "result": {{"status": "ERROR", "response": "Transient model error"}}}}
                sys.stdout.write(json.dumps(event) + "\\n")
                return 1

        if model == "neon-high" and rule.get("fix_edits"):
            cwd = Path.cwd()
            (cwd / "inventory.py").write_text(
                "def remaining(stock, taken):\\n"
                "    return max(0, stock - taken)\\n",
                encoding="utf-8",
            )
            (cwd / "tests" / "test_regression.py").write_text(
                "import unittest\\n"
                "from inventory import remaining\\n\\n"
                "class RegressionTests(unittest.TestCase):\\n"
                "    def test_never_negative(self):\\n"
                "        self.assertEqual(remaining(2, 5), 0)\\n",
                encoding="utf-8",
            )

        tag = rule.get("match") or "default"
        event = {{
            "event": "result",
            "result": {{
                "status": "SUCCESS",
                "model": f"reported-{{model}}",
                "response": f"Verified {{tag}} by {{model}} at {{head_sha}}",
            }},
        }}
        sys.stdout.write(json.dumps(event) + "\\n")
        return 0
    finally:
        if child_proc is not None and child_proc.poll() is None:
            try:
                child_proc.terminate()
                child_proc.wait(timeout=1)
            except Exception:
                try:
                    child_proc.kill()
                except Exception:
                    pass

if __name__ == "__main__":
    sys.exit(main())
"""


def git(cwd, *args):
    return subprocess.check_output(
        ["git", *args],
        cwd=cwd,
        stderr=subprocess.PIPE,
    ).decode().strip()


def wait_for(predicate, timeout=10.0, interval=0.02, message="condition timed out"):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        val = predicate()
        if val:
            return val
        time.sleep(interval)
    raise AssertionError(message)


def make_two_head_repo(root):
    repo = Path(root) / "repo"
    repo.mkdir()
    git(repo, "init", "-b", "main")
    git(repo, "config", "user.name", "Test User")
    git(repo, "config", "user.email", "test@example.com")

    (repo / "inventory.py").write_text(
        "def remaining(stock, taken):\n"
        "    return max(0, stock - taken)\n",
        encoding="utf-8",
    )
    (repo / "tests").mkdir()
    (repo / "tests" / "test_inventory.py").write_text(
        "import unittest\n"
        "from inventory import remaining\n\n"
        "class InventoryTests(unittest.TestCase):\n"
        "    def test_positive(self):\n"
        "        self.assertEqual(remaining(5, 2), 3)\n",
        encoding="utf-8",
    )
    git(repo, "add", ".")
    git(repo, "commit", "-m", "base commit")
    base_sha = git(repo, "rev-parse", "HEAD")

    git(repo, "checkout", "-b", "head-a")
    (repo / "inventory.py").write_text(
        "# HEAD_A_MARKER\n"
        "def remaining(stock, taken):\n"
        "    return stock - taken\n",
        encoding="utf-8",
    )
    git(repo, "add", "inventory.py")
    git(repo, "commit", "-m", "head a regression")
    head_a = git(repo, "rev-parse", "HEAD")

    git(repo, "checkout", "-b", "head-b", "main")
    (repo / "inventory.py").write_text(
        "# HEAD_B_MARKER\n"
        "def remaining(stock, taken):\n"
        "    return stock - taken - 1\n",
        encoding="utf-8",
    )
    git(repo, "add", "inventory.py")
    git(repo, "commit", "-m", "head b regression")
    head_b = git(repo, "rev-parse", "HEAD")

    git(repo, "checkout", "head-a")
    return repo, base_sha, head_a, head_b


def install_fake_agy(root, config):
    bin_dir = Path(root) / "fake-bin"
    bin_dir.mkdir(exist_ok=True)
    agy_path = bin_dir / "agy"
    agy_path.write_text(FAKE_AGY_BODY.format(python=sys.executable), encoding="utf-8")
    os.chmod(agy_path, 0o755)

    cfg_path = Path(root) / "fake_agy_config.json"
    cfg_path.write_text(json.dumps(config, indent=2), encoding="utf-8")
    return bin_dir, cfg_path


def make_env(state_dir, bin_dir, cfg_path):
    return {
        **os.environ,
        "PATH": f"{bin_dir}:{os.environ.get('PATH', '')}",
        "SHELL": "/bin/sh",
        "AGY_STATE_DIR": str(state_dir),
        "FAKE_AGY_CONFIG": str(cfg_path),
    }


def run_cli(args, env, expect_rc=None):
    proc = subprocess.run(
        [sys.executable, str(JOBS_SCRIPT), *args],
        capture_output=True,
        text=True,
        env=env,
        timeout=30,
    )
    if expect_rc is not None and proc.returncode != expect_rc:
        raise AssertionError(
            f"CLI {args} returned {proc.returncode}, expected {expect_rc}\n"
            f"stdout:\n{proc.stdout}\nstderr:\n{proc.stderr}"
        )
    data = json.loads(proc.stdout) if proc.stdout.strip().startswith(("{", "[")) else None
    return proc, data


def read_log(log_file):
    path = Path(log_file)
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


class BackgroundJobsTests(unittest.TestCase):
    def test_status_during_launch_handshake(self):
        from unittest.mock import patch

        def observe(job_id, attempt_id, root):
            status = jobs_mod.get_status(job_id, state_dir=root)
            self.assertEqual(status["status"], "starting")

        with tempfile.TemporaryDirectory() as tmp, patch.object(jobs_mod, "_spawn_worker", observe):
            jobs_mod._create_and_start("review", {"repo": tmp, "head": "example"}, state_dir=tmp)

    def test_two_simultaneous_heads_cross_process_cancel_and_collect(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            repo, base_sha, head_a, head_b = make_two_head_repo(tmp_path)
            state_dir = tmp_path / "state"
            gate_a = tmp_path / "gate_a"
            gate_b = tmp_path / "gate_b"
            started_a = tmp_path / "started_a"
            started_b = tmp_path / "started_b"
            child_a_pid_file = tmp_path / "child_a.pid"
            log_file = tmp_path / "agy.log"

            bin_dir, cfg_path = install_fake_agy(tmp_path, {
                "log_file": str(log_file),
                "rules": [
                    {
                        "match": "HEAD_A_MARKER",
                        "started_dir": str(started_a),
                        "wait_file": str(gate_a),
                        "spawn_child_pid_file": str(child_a_pid_file),
                        "spawn_child_model": "neon-med",
                    },
                    {
                        "match": "HEAD_B_MARKER",
                        "started_dir": str(started_b),
                        "wait_file": str(gate_b),
                    },
                ],
            })
            env = make_env(state_dir, bin_dir, cfg_path)
            job_a_id = None
            job_b_id = None
            try:
                _, started_job_a = run_cli(
                    ["start", "review", "--repo", str(repo), "--base", base_sha, "--head", "head-a"],
                    env, expect_rc=0,
                )
                _, started_job_b = run_cli(
                    ["start", "review", "--repo", str(repo), "--base", base_sha, "--head", "head-b"],
                    env, expect_rc=0,
                )
                job_a_id = started_job_a["job_id"]
                job_b_id = started_job_b["job_id"]
                self.assertNotEqual(job_a_id, job_b_id)

                wait_for(lambda: (started_a / "neon-med.started").is_file() and child_a_pid_file.is_file(),
                         message="Job A worker and child did not start")
                wait_for(lambda: (started_b / "neon-med.started").is_file(),
                         message="Job B worker did not start")

                child_a_pid = int(child_a_pid_file.read_text(encoding="utf-8").strip())
                self.assertIsNotNone(jobs_mod.inspect_process(child_a_pid))

                # Private permissions on state root, jobs dir, job dirs, and files.
                self.assertEqual(stat.S_IMODE(state_dir.stat().st_mode), 0o700)
                self.assertEqual(stat.S_IMODE((state_dir / "jobs").stat().st_mode), 0o700)
                for jid in (job_a_id, job_b_id):
                    jdir = state_dir / "jobs" / jid
                    self.assertEqual(stat.S_IMODE(jdir.stat().st_mode), 0o700)
                    for fname in ("job.json", "input.json", "change.diff", "worker.log"):
                        self.assertEqual(stat.S_IMODE((jdir / fname).stat().st_mode), 0o600)

                # Fresh CLI process recovers both IDs and distinct process identities.
                _, listed = run_cli(["list"], env, expect_rc=0)
                by_id = {item["job_id"]: item for item in listed}
                self.assertEqual(set(by_id.keys()), {job_a_id, job_b_id})
                self.assertEqual(by_id[job_a_id]["head"], head_a)
                self.assertEqual(by_id[job_b_id]["head"], head_b)
                self.assertEqual(by_id[job_a_id]["status"], "running")
                self.assertEqual(by_id[job_b_id]["status"], "running")
                self.assertNotEqual(by_id[job_a_id]["process"]["pgid"], by_id[job_b_id]["process"]["pgid"])

                # Cancel Job A only; its worker and child die while Job B continues.
                _, cancelled_a = run_cli(["cancel", job_a_id], env, expect_rc=0)
                self.assertTrue(cancelled_a["cancelled"])
                self.assertEqual(cancelled_a["status"], "cancelled")
                self.assertIsNone(jobs_mod.inspect_process(by_id[job_a_id]["process"]["pid"]))
                self.assertIsNone(jobs_mod.inspect_process(child_a_pid))

                _, status_b = run_cli(["status", job_b_id], env, expect_rc=0)
                self.assertEqual(status_b["status"], "running")

                # Release Job B and collect results from separate CLI processes.
                gate_b.write_text("go\n", encoding="utf-8")
                _, result_b = run_cli(["result", job_b_id, "--wait", "--timeout", "15"], env, expect_rc=0)
                self.assertEqual(result_b["job_id"], job_b_id)
                self.assertEqual(result_b["status"], "succeeded")
                self.assertTrue(result_b["complete"])
                self.assertEqual(result_b["head"], head_b)
                self.assertEqual(result_b["input"]["head"], head_b)
                self.assertEqual(result_b["receipts"]["neon"]["head"], head_b)
                self.assertEqual(result_b["receipts"]["carbon"]["head"], head_b)
                self.assertIn("HEAD_B_MARKER", result_b["receipts"]["neon"]["result"]["response"])
                self.assertIn("HEAD_B_MARKER", result_b["receipts"]["carbon"]["result"]["response"])
                self.assertNotIn("HEAD_A_MARKER", result_b["receipts"]["neon"]["result"]["response"])
                for receipt_name in ("neon.json", "carbon.json"):
                    rpath = state_dir / "jobs" / job_b_id / receipt_name
                    self.assertEqual(stat.S_IMODE(rpath.stat().st_mode), 0o600)

                _, result_a = run_cli(["result", job_a_id], env, expect_rc=1)
                self.assertEqual(result_a["job_id"], job_a_id)
                self.assertEqual(result_a["status"], "cancelled")
                self.assertFalse(result_a["complete"])
                self.assertEqual(result_a["head"], head_a)
            finally:
                gate_a.write_text("go\n", encoding="utf-8")
                gate_b.write_text("go\n", encoding="utf-8")
                for jid in (job_a_id, job_b_id):
                    if jid:
                        run_cli(["cancel", jid, "--grace", "0.2"], env)

    def test_cancel_escalates_to_sigkill_for_stubborn_child_without_touching_other_job(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            repo, base_sha, _, _ = make_two_head_repo(tmp_path)
            state_dir = tmp_path / "state"
            gate_a = tmp_path / "gate_a"
            gate_b = tmp_path / "gate_b"
            started_a = tmp_path / "started_a"
            started_b = tmp_path / "started_b"
            stubborn_pid_file = tmp_path / "stubborn.pid"

            bin_dir, cfg_path = install_fake_agy(tmp_path, {
                "rules": [
                    {
                        "match": "HEAD_A_MARKER",
                        "started_dir": str(started_a),
                        "wait_file": str(gate_a),
                        "spawn_child_pid_file": str(stubborn_pid_file),
                        "spawn_child_model": "neon-med",
                        "ignore_sigterm": True,
                    },
                    {
                        "match": "HEAD_B_MARKER",
                        "started_dir": str(started_b),
                        "wait_file": str(gate_b),
                    },
                ],
            })
            env = make_env(state_dir, bin_dir, cfg_path)
            job_a_id = None
            job_b_id = None
            try:
                _, ja = run_cli(["start", "review", "--repo", str(repo), "--base", base_sha, "--head", "head-a"], env, expect_rc=0)
                _, jb = run_cli(["start", "review", "--repo", str(repo), "--base", base_sha, "--head", "head-b"], env, expect_rc=0)
                job_a_id, job_b_id = ja["job_id"], jb["job_id"]

                wait_for(lambda: (started_a / "neon-med.started").is_file() and stubborn_pid_file.is_file(),
                         message="Stubborn child did not start")
                wait_for(lambda: (started_b / "neon-med.started").is_file(),
                         message="Sibling job did not start")

                stubborn_pid = int(stubborn_pid_file.read_text(encoding="utf-8").strip())
                self.assertIsNotNone(jobs_mod.inspect_process(stubborn_pid))

                _, cancelled = run_cli(["cancel", job_a_id, "--grace", "0.3"], env, expect_rc=0)
                self.assertTrue(cancelled["cancelled"])
                self.assertEqual(cancelled["status"], "cancelled")
                self.assertIsNone(jobs_mod.inspect_process(stubborn_pid))

                # Sibling job is untouched and finishes cleanly.
                _, status_b = run_cli(["status", job_b_id], env, expect_rc=0)
                self.assertEqual(status_b["status"], "running")
                gate_b.write_text("go\n", encoding="utf-8")
                _, res_b = run_cli(["result", job_b_id, "--wait", "--timeout", "15"], env, expect_rc=0)
                self.assertEqual(res_b["status"], "succeeded")
            finally:
                gate_a.write_text("go\n", encoding="utf-8")
                gate_b.write_text("go\n", encoding="utf-8")
                for jid in (job_a_id, job_b_id):
                    if jid:
                        run_cli(["cancel", jid, "--grace", "0.2"], env)

    def test_frozen_input_before_start_returns_for_review_and_fix(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            repo, base_sha, head_a, _ = make_two_head_repo(tmp_path)
            state_dir = tmp_path / "state"
            gate_rev = tmp_path / "gate_rev"
            gate_fix = tmp_path / "gate_fix"
            log_file = tmp_path / "agy.log"

            bin_dir, cfg_path = install_fake_agy(tmp_path, {
                "log_file": str(log_file),
                "rules": [
                    {"match": "FROZEN_FIX_TASK_MARKER", "wait_file": str(gate_fix), "fix_edits": True},
                    {"match": "HEAD_A_MARKER", "wait_file": str(gate_rev)},
                ],
            })
            env = make_env(state_dir, bin_dir, cfg_path)
            rev_id = None
            fix_id = None
            try:
                # 1. Start review on head-a while models are gated.
                _, rev_job = run_cli(
                    ["start", "review", "--repo", str(repo), "--base", base_sha, "--head", "head-a"],
                    env, expect_rc=0,
                )
                rev_id = rev_job["job_id"]
                rev_dir = state_dir / "jobs" / rev_id
                self.assertTrue((rev_dir / "input.json").is_file())
                self.assertTrue((rev_dir / "change.diff").is_file())
                self.assertIn("HEAD_A_MARKER", (rev_dir / "change.diff").read_text(encoding="utf-8"))

                # 2. Start fix on head-a using --task-file while models are gated.
                task_file = tmp_path / "task.txt"
                task_file.write_text("FROZEN_FIX_TASK_MARKER: restore clamp", encoding="utf-8")
                test_cmd = f"{sys.executable} -m unittest discover -s tests"
                _, fix_job = run_cli(
                    [
                        "start", "fix", "--repo", str(repo), "--head", "head-a", "--base", base_sha,
                        "--task-file", str(task_file), "--criteria", "remaining(2, 5) == 0",
                        "--test-cmd", test_cmd,
                    ],
                    env, expect_rc=0,
                )
                fix_id = fix_job["job_id"]
                fix_dir = state_dir / "jobs" / fix_id
                frozen_fix = json.loads((fix_dir / "input.json").read_text(encoding="utf-8"))
                self.assertEqual(frozen_fix["head"], head_a)
                self.assertEqual(frozen_fix["task"], "FROZEN_FIX_TASK_MARKER: restore clamp")

                # Mutate task file, advance branch head-a, and dirty repo immediately after start returns.
                task_file.unlink()
                (repo / "inventory.py").write_text(
                    "# POST_START_COMMIT_MARKER\n"
                    "def remaining(stock, taken):\n"
                    "    return 42\n",
                    encoding="utf-8",
                )
                git(repo, "add", "inventory.py")
                git(repo, "commit", "-m", "post-start commit")
                moved_sha = git(repo, "rev-parse", "HEAD")
                self.assertNotEqual(moved_sha, head_a)
                (repo / "dirty.txt").write_text("DIRTY_AFTER_START\n", encoding="utf-8")

                # Release both gates and collect results.
                gate_rev.write_text("go\n", encoding="utf-8")
                gate_fix.write_text("go\n", encoding="utf-8")

                _, rev_res = run_cli(["result", rev_id, "--wait", "--timeout", "20"], env, expect_rc=0)
                self.assertEqual(rev_res["status"], "succeeded")
                self.assertEqual(rev_res["head"], head_a)

                _, fix_res = run_cli(["result", fix_id, "--wait", "--timeout", "20"], env, expect_rc=0)
                self.assertEqual(fix_res["status"], "succeeded")
                self.assertTrue(fix_res["complete"])
                self.assertEqual(fix_res["head"], head_a)
                self.assertEqual(fix_res["patch"]["added_files"], ["tests/test_regression.py"])
                self.assertEqual(fix_res["patch"]["tests_exit_state"], "passed")
                self.assertTrue(fix_res["summary"]["head_check"]["stale"])
                self.assertEqual(fix_res["summary"]["head_check"]["current_head"], moved_sha)

                entries = read_log(log_file)
                rev_prompts = [e["prompt"] for e in entries if e["model"] == "neon-med"]
                self.assertEqual(len(rev_prompts), 1)
                self.assertIn("HEAD_A_MARKER", rev_prompts[0])
                self.assertNotIn("POST_START_COMMIT_MARKER", rev_prompts[0])
                self.assertNotIn("DIRTY_AFTER_START", rev_prompts[0])

                fix_entries = [e for e in entries if e["model"] == "neon-high"]
                self.assertEqual(len(fix_entries), 1)
                self.assertEqual(fix_entries[0]["head"], head_a)
                self.assertIn("FROZEN_FIX_TASK_MARKER", fix_entries[0]["prompt"])

                # Source repo remains at moved_sha with dirty file intact.
                self.assertEqual(git(repo, "rev-parse", "HEAD"), moved_sha)
                self.assertTrue((repo / "dirty.txt").is_file())
            finally:
                gate_rev.write_text("go\n", encoding="utf-8")
                gate_fix.write_text("go\n", encoding="utf-8")
                for jid in (rev_id, fix_id):
                    if jid:
                        run_cli(["cancel", jid, "--grace", "0.2"], env)

    def test_process_identity_interrupted_crash_reboot_and_pid_reuse_safety(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            repo, base_sha, _, _ = make_two_head_repo(tmp_path)
            state_dir = tmp_path / "state"
            gate = tmp_path / "gate"
            started = tmp_path / "started"

            bin_dir, cfg_path = install_fake_agy(tmp_path, {
                "default": {"started_dir": str(started), "wait_file": str(gate)},
            })
            env = make_env(state_dir, bin_dir, cfg_path)
            decoy = None
            job_id = None
            try:
                _, started_job = run_cli(
                    ["start", "review", "--repo", str(repo), "--base", base_sha, "--head", "head-a"],
                    env, expect_rc=0,
                )
                job_id = started_job["job_id"]
                wait_for(lambda: (started / "neon-med.started").is_file(), message="Worker did not reach agy")

                # 1. Abrupt worker crash (SIGKILL process group) -> status/list report interrupted.
                pgid = started_job["process"]["pgid"]
                os.killpg(pgid, signal.SIGKILL)
                wait_for(lambda: not jobs_mod.pgid_live_pids(pgid), message="Killed pgid still alive")

                _, st_crash = run_cli(["status", job_id], env, expect_rc=0)
                self.assertEqual(st_crash["status"], "interrupted")
                self.assertEqual(st_crash["interrupted_reason"], "process_not_running")

                _, listed = run_cli(["list", "--status", "interrupted"], env, expect_rc=0)
                self.assertEqual([item["job_id"] for item in listed], [job_id])

                # 2. Spawn unrelated decoy process and test reboot & PID reuse safety.
                decoy = subprocess.Popen(
                    [sys.executable, "-c", "import time; time.sleep(60)"],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )
                job_json = state_dir / "jobs" / job_id / "job.json"
                meta = json.loads(job_json.read_text(encoding="utf-8"))

                # Reboot simulation: stale boot_id pointing at live decoy PID.
                meta["status"] = "running"
                meta["finished_at"] = None
                meta["interrupted_reason"] = None
                meta["process"] = {
                    "pid": decoy.pid,
                    "pgid": decoy.pid,
                    "start_time": "Mon Jan 1 00:00:00 2020",
                    "command": "old-worker",
                    "boot_id": "boottime:1",
                    "attempt_id": "old-attempt",
                }
                jobs_mod.save_json_private(job_json, meta)

                _, st_reboot = run_cli(["status", job_id], env, expect_rc=0)
                self.assertEqual(st_reboot["status"], "interrupted")
                self.assertEqual(st_reboot["interrupted_reason"], "reboot")
                self.assertIsNone(decoy.poll())

                # Same-boot PID reuse simulation: current boot_id, live decoy PID, mismatched start_time.
                meta["status"] = "running"
                meta["finished_at"] = None
                meta["interrupted_reason"] = None
                meta["process"]["boot_id"] = jobs_mod.get_boot_id()
                jobs_mod.save_json_private(job_json, meta)

                _, cancel_reused = run_cli(["cancel", job_id], env, expect_rc=1)
                self.assertFalse(cancel_reused["cancelled"])
                self.assertEqual(cancel_reused["status"], "interrupted")
                self.assertEqual(cancel_reused["interrupted_reason"], "start_time_mismatch")
                # Unrelated decoy process MUST remain alive!
                self.assertIsNone(decoy.poll())

                # Same-second PID reuse simulation: matching boot_id & start_time, mismatched command/attempt_id.
                decoy_info = jobs_mod.inspect_process(decoy.pid)
                self.assertIsNotNone(decoy_info)
                meta["status"] = "running"
                meta["finished_at"] = None
                meta["interrupted_reason"] = None
                meta["process"]["start_time"] = decoy_info["start_time"]
                jobs_mod.save_json_private(job_json, meta)

                _, cancel_cmd_mismatch = run_cli(["cancel", job_id], env, expect_rc=1)
                self.assertFalse(cancel_cmd_mismatch["cancelled"])
                self.assertEqual(cancel_cmd_mismatch["status"], "interrupted")
                self.assertEqual(cancel_cmd_mismatch["interrupted_reason"], "command_mismatch")
                self.assertIsNone(decoy.poll())
            finally:
                gate.write_text("go\n", encoding="utf-8")
                if decoy is not None and decoy.poll() is None:
                    decoy.kill()
                    decoy.wait(timeout=5)
                if job_id:
                    run_cli(["cancel", job_id, "--grace", "0.2"], env)

    def test_resume_reuses_successful_family_for_review_and_fix(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            repo, base_sha, _, _ = make_two_head_repo(tmp_path)
            state_dir = tmp_path / "state"
            log_file = tmp_path / "agy.log"
            counter_file = tmp_path / "counter.json"

            bin_dir, cfg_path = install_fake_agy(tmp_path, {
                "log_file": str(log_file),
                "counter_file": str(counter_file),
                "rules": [
                    {
                        "match": "RETRY_FIX_TASK",
                        "fail_once_models": ["carbon-high"],
                        "fix_edits": True,
                    },
                    {
                        "match": "HEAD_A_MARKER",
                        "fail_once_models": ["carbon-high"],
                    },
                ],
            })
            env = make_env(state_dir, bin_dir, cfg_path)

            # 1. Review job: Neon succeeds, Carbon fails once -> resume runs ONLY Carbon.
            _, rev_started = run_cli(
                ["start", "review", "--repo", str(repo), "--base", base_sha, "--head", "head-a"],
                env, expect_rc=0,
            )
            rev_id = rev_started["job_id"]
            _, rev_first = run_cli(["result", rev_id, "--wait", "--timeout", "15"], env, expect_rc=1)
            self.assertEqual(rev_first["status"], "failed")
            self.assertTrue(rev_first["families"]["neon"]["success"])
            self.assertFalse(rev_first["families"]["carbon"]["success"])

            _, rev_resumed = run_cli(["resume", rev_id], env, expect_rc=0)
            self.assertTrue(rev_resumed["resumed"])
            _, rev_second = run_cli(["result", rev_id, "--wait", "--timeout", "15"], env, expect_rc=0)
            self.assertEqual(rev_second["status"], "succeeded")
            self.assertTrue(rev_second["complete"])
            self.assertEqual(rev_second["attempts"], 2)

            # Idempotent resume on already succeeded job invokes neither model.
            _, rev_noop = run_cli(["resume", rev_id], env, expect_rc=0)
            self.assertFalse(rev_noop["resumed"])

            rev_models = [e["model"] for e in read_log(log_file) if e["match"] == "HEAD_A_MARKER"]
            self.assertEqual(rev_models.count("neon-med"), 1)
            self.assertEqual(rev_models.count("carbon-high"), 2)

            # 2. Fix job: Neon succeeds and writes patch, Carbon fails once -> resume reuses Neon.
            test_cmd = f"{sys.executable} -m unittest discover -s tests"
            _, fix_started = run_cli(
                [
                    "start", "fix", "--repo", str(repo), "--head", "head-a", "--base", base_sha,
                    "--task", "RETRY_FIX_TASK: restore clamp", "--test-cmd", test_cmd,
                ],
                env, expect_rc=0,
            )
            fix_id = fix_started["job_id"]
            _, fix_first = run_cli(["result", fix_id, "--wait", "--timeout", "20"], env, expect_rc=1)
            self.assertEqual(fix_first["status"], "failed")
            self.assertTrue(fix_first["families"]["neon"]["success"])
            self.assertFalse(fix_first["families"]["carbon"]["success"])
            self.assertTrue((state_dir / "jobs" / fix_id / "patch.diff").is_file())

            _, fix_resumed = run_cli(["resume", fix_id], env, expect_rc=0)
            self.assertTrue(fix_resumed["resumed"])
            _, fix_second = run_cli(["result", fix_id, "--wait", "--timeout", "20"], env, expect_rc=0)
            self.assertEqual(fix_second["status"], "succeeded")
            self.assertTrue(fix_second["complete"])
            self.assertEqual(fix_second["attempts"], 2)
            self.assertEqual(fix_second["patch"]["added_files"], ["tests/test_regression.py"])
            self.assertEqual(fix_second["patch"]["tests_exit_state"], "passed")

            fix_models = [e["model"] for e in read_log(log_file) if e["match"] == "RETRY_FIX_TASK"]
            self.assertEqual(fix_models.count("neon-high"), 1)
            self.assertEqual(fix_models.count("carbon-high"), 2)

            # 3. Tampered frozen diff is rejected on resume.
            rev_meta_path = state_dir / "jobs" / rev_id / "job.json"
            rev_meta = json.loads(rev_meta_path.read_text(encoding="utf-8"))
            rev_meta["status"] = "failed"
            jobs_mod.save_json_private(rev_meta_path, rev_meta)
            (state_dir / "jobs" / rev_id / "change.diff").write_text("tampered\n", encoding="utf-8")
            proc_tampered, _ = run_cli(["resume", rev_id], env, expect_rc=1)
            self.assertIn("Saved diff changed", proc_tampered.stderr)


if __name__ == "__main__":
    unittest.main()
