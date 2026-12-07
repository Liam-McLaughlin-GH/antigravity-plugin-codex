"""Manage background Antigravity PR review and fix jobs via sibling review.py."""
import argparse
from datetime import datetime, timezone
import fcntl
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import secrets
import select
import signal
import subprocess
import sys
import time

JOBS_SCRIPT = Path(__file__).resolve()
REVIEW_SCRIPT = JOBS_SCRIPT.with_name("review.py")

ACTIVE_STATUSES = {"starting", "running", "cancelling"}
TERMINAL_STATUSES = {"succeeded", "failed", "cancelled", "interrupted"}
JOB_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,127}$")

_REVIEW_MOD = None


def load_review_module():
    global _REVIEW_MOD
    if _REVIEW_MOD is None:
        spec = importlib.util.spec_from_file_location("_agy_sibling_review", REVIEW_SCRIPT)
        if spec is None or spec.loader is None:
            raise RuntimeError(f"Unable to load sibling review module at {REVIEW_SCRIPT}")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        _REVIEW_MOD = mod
    return _REVIEW_MOD


def utc_now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def ensure_private_dir(path):
    path = Path(path)
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(path, 0o700)
    return path


def state_root(state_dir=None):
    if state_dir is not None:
        root = Path(state_dir)
    elif os.environ.get("AGY_STATE_DIR"):
        root = Path(os.environ["AGY_STATE_DIR"])
    else:
        root = Path.home() / ".local/state/agy-codex"
    return ensure_private_dir(root)


def jobs_root(state_dir=None):
    return ensure_private_dir(state_root(state_dir) / "jobs")


def new_job_id(action):
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dt%H%M%Sz")
    return f"{action}-{stamp}-{secrets.token_hex(6)}"


def validate_job_id(job_id):
    if not isinstance(job_id, str) or not JOB_ID_RE.fullmatch(job_id):
        raise ValueError(f"Invalid job ID: {job_id!r}")
    return job_id


def resolve_job_dir(job_id, state_dir=None):
    validate_job_id(job_id)
    root = jobs_root(state_dir).resolve()
    job_dir = (root / job_id).resolve()
    if job_dir.parent != root or not (job_dir / "job.json").is_file():
        raise ValueError(f"Unknown job ID: {job_id}")
    return job_dir


def save_bytes_private(path, data):
    path = Path(path)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{secrets.token_hex(4)}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
    except Exception:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def save_json_private(path, obj):
    save_bytes_private(path, (json.dumps(obj, indent=2) + "\n").encode("utf-8"))


def load_json(path):
    path = Path(path)
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def load_job_meta(job_dir):
    meta = load_json(Path(job_dir) / "job.json")
    if not isinstance(meta, dict):
        raise ValueError(f"Corrupt or missing job metadata in {job_dir}")
    return meta


def get_boot_id():
    boot_id_path = Path("/proc/sys/kernel/random/boot_id")
    if boot_id_path.is_file():
        try:
            val = boot_id_path.read_text(encoding="utf-8").strip()
            if val:
                return val
        except OSError:
            pass
    try:
        proc = subprocess.run(
            ["sysctl", "-n", "kern.boottime"],
            capture_output=True, text=True, timeout=5,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            match = re.search(r"sec\s*=\s*(\d+)", proc.stdout)
            if match:
                return f"boottime:{match.group(1)}"
            return proc.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        pass
    return None


def inspect_process(pid):
    if not isinstance(pid, int) or pid <= 0:
        return None
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return None
    except PermissionError:
        return {"pid": pid, "pgid": None, "stat": None, "start_time": None, "command": None, "alive": True, "owned": False}
    try:
        proc = subprocess.run(
            ["ps", "-ww", "-p", str(pid), "-o", "pgid=", "-o", "stat=", "-o", "lstart=", "-o", "command="],
            capture_output=True, text=True, timeout=5,
            env={**os.environ, "LC_ALL": "C"},
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    lines = [line.strip() for line in proc.stdout.splitlines() if line.strip()]
    if not lines:
        return None
    parts = lines[0].split(None, 7)
    if len(parts) < 8:
        return None
    try:
        pgid = int(parts[0])
    except ValueError:
        return None
    stat = parts[1]
    start_time = " ".join(parts[2:7])
    command = parts[7]
    return {
        "pid": pid,
        "pgid": pgid,
        "stat": stat,
        "start_time": start_time,
        "command": command,
        "alive": not stat.startswith("Z"),
        "owned": True,
    }


def pgid_live_pids(pgid):
    if not isinstance(pgid, int) or pgid <= 1:
        return []
    try:
        os.killpg(pgid, 0)
    except ProcessLookupError:
        return []
    except PermissionError:
        pass
    try:
        proc = subprocess.run(
            ["ps", "-e", "-o", "pid=", "-o", "pgid=", "-o", "stat="],
            capture_output=True, text=True, timeout=5,
            env={**os.environ, "LC_ALL": "C"},
        )
    except (OSError, subprocess.SubprocessError):
        return [pgid]
    if proc.returncode != 0:
        return [pgid]
    live = []
    for line in proc.stdout.splitlines():
        parts = line.split()
        if len(parts) < 3:
            continue
        try:
            pid_val, pgid_val = int(parts[0]), int(parts[1])
        except ValueError:
            continue
        if pgid_val == pgid and not parts[2].startswith("Z"):
            live.append(pid_val)
    return live


def verify_process_identity(recorded, job_id=None, current_boot_id=None):
    if not isinstance(recorded, dict) or not isinstance(recorded.get("pid"), int):
        return False, "missing_process_metadata"
    boot_now = current_boot_id if current_boot_id is not None else get_boot_id()
    if recorded.get("boot_id") and boot_now and recorded["boot_id"] != boot_now:
        return False, "reboot"
    live = inspect_process(recorded["pid"])
    if live is None:
        return False, "process_not_running"
    if not live.get("owned", True):
        return False, "pid_reused_other_user"
    if not live.get("alive", False):
        return False, "process_zombie"
    if recorded.get("pgid") is not None and live.get("pgid") != recorded["pgid"]:
        return False, "pgid_mismatch"
    if recorded.get("start_time") and live.get("start_time") and live["start_time"] != recorded["start_time"]:
        return False, "start_time_mismatch"
    cmd = live.get("command") or ""
    if recorded.get("attempt_id") and recorded["attempt_id"] not in cmd:
        return False, "command_mismatch"
    if job_id and job_id not in cmd:
        return False, "command_mismatch"
    return True, "running"


def _open_lock(job_dir):
    lock_path = Path(job_dir) / "worker.lock"
    fd = os.open(lock_path, os.O_RDWR | os.O_CREAT, 0o600)
    os.chmod(lock_path, 0o600)
    return fd


def _is_worker_lock_free(job_dir):
    fd = _open_lock(job_dir)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except BlockingIOError:
            return False
    finally:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        except OSError:
            pass
        os.close(fd)


def family_summary(job_dir):
    job_dir = Path(job_dir)
    out = {}
    for family in ("neon", "carbon"):
        data = load_json(job_dir / f"{family}.json")
        if isinstance(data, dict):
            out[family] = {
                "exists": True,
                "success": bool(data.get("success")),
                "exit_state": data.get("exit_state"),
                "model": data.get("model"),
                "effort": data.get("effort"),
            }
        else:
            out[family] = {"exists": False, "success": False, "exit_state": "pending"}
    return out


def is_job_complete(job_dir, info=None):
    job_dir = Path(job_dir)
    if info is None:
        info = load_json(job_dir / "input.json")
    if not isinstance(info, dict):
        return False
    neon = load_json(job_dir / "neon.json")
    carbon = load_json(job_dir / "carbon.json")
    if not (isinstance(neon, dict) and neon.get("success") is True):
        return False
    if not (isinstance(carbon, dict) and carbon.get("success") is True):
        return False
    action = info.get("action", "review")
    if action == "review":
        diff_path = job_dir / "change.diff"
        if not diff_path.is_file():
            return False
        return hashlib.sha256(diff_path.read_bytes()).hexdigest() == info.get("sha256")
    if action == "fix":
        try:
            rev = load_review_module()
            _, manifest = rev.load_verified_patch(job_dir, expected_sha256=neon.get("patch_sha256"))
        except (ValueError, OSError):
            return False
        return carbon.get("patch_sha256") == manifest.get("sha256")
    return False


def summarize_failure(job_dir, exit_code):
    job_dir = Path(job_dir)
    failed = []
    for family in ("neon", "carbon"):
        receipt = load_json(job_dir / f"{family}.json")
        if isinstance(receipt, dict) and not receipt.get("success"):
            detail = receipt.get("error") or receipt.get("exit_state") or "failed"
            failed.append(f"{family}: {detail}")
    if failed:
        return "; ".join(failed)
    return f"Action runner exited with code {exit_code}"


def build_status_payload(job_dir, job):
    job_dir = Path(job_dir)
    payload = dict(job)
    payload["job_dir"] = str(job_dir)
    payload["log_path"] = str(job_dir / "worker.log")
    payload["families"] = family_summary(job_dir)
    payload["complete"] = is_job_complete(job_dir)
    return payload


def build_result_payload(job_dir, job):
    job_dir = Path(job_dir)
    info = load_json(job_dir / "input.json") or {}
    action = info.get("action", job.get("action", "review"))
    payload = build_status_payload(job_dir, job)
    payload["input"] = info
    payload["receipts"] = {
        "neon": load_json(job_dir / "neon.json"),
        "carbon": load_json(job_dir / "carbon.json"),
    }
    artifacts = {
        "job": str(job_dir / "job.json"),
        "input": str(job_dir / "input.json"),
        "log": str(job_dir / "worker.log"),
        "neon": str(job_dir / "neon.json"),
        "carbon": str(job_dir / "carbon.json"),
    }
    if action == "review":
        payload["diff_path"] = str(job_dir / "change.diff")
        payload["diff_sha256"] = info.get("sha256")
        artifacts["diff"] = str(job_dir / "change.diff")
    elif action == "fix":
        payload["summary"] = load_json(job_dir / "summary.json")
        payload["patch"] = load_json(job_dir / "patch.json")
        patch_file = job_dir / "patch.diff"
        payload["patch_path"] = str(patch_file) if patch_file.is_file() else None
        artifacts["patch"] = str(patch_file)
        artifacts["manifest"] = str(job_dir / "patch.json")
        artifacts["summary"] = str(job_dir / "summary.json")
    payload["artifacts"] = artifacts
    return payload


def freeze_review_input(base, head="HEAD", repo=None):
    rev = load_review_module()
    repo_path = rev.resolve_repo(repo)
    base_sha = rev.resolve_commit(base, cwd=repo_path)
    head_sha = rev.resolve_commit(head, cwd=repo_path)
    head_ref = rev.resolve_head_ref(head, cwd=repo_path)
    ancestor = rev.git("merge-base", base_sha, head_sha, cwd=repo_path).decode().strip()
    diff = rev.git("diff", "--no-ext-diff", "--no-textconv", "--no-color", ancestor, head_sha, "--", cwd=repo_path)
    if not diff:
        raise ValueError("Empty PR diff")
    info = {
        "action": "review",
        "repo": str(repo_path),
        "base": base_sha,
        "head": head_sha,
        "head_ref": head_ref,
        "merge_base": ancestor,
        "sha256": hashlib.sha256(diff).hexdigest(),
    }
    return info, diff


def freeze_fix_input(task, head="HEAD", base=None, repo=None, criteria="", test_commands=None):
    if not (task or "").strip():
        raise ValueError("Fix task must be non-empty")
    rev = load_review_module()
    repo_path = rev.resolve_repo(repo)
    head_sha = rev.resolve_commit(head, cwd=repo_path)
    head_ref = rev.resolve_head_ref(head, cwd=repo_path)
    base_sha = rev.resolve_commit(base, cwd=repo_path) if base else None
    merge_base = rev.git("merge-base", base_sha, head_sha, cwd=repo_path).decode().strip() if base_sha else None
    info = {
        "action": "fix",
        "repo": str(repo_path),
        "head": head_sha,
        "head_ref": head_ref,
        "base": base_sha,
        "merge_base": merge_base,
        "task": task,
        "criteria": criteria or "",
        "test_commands": list(test_commands or []),
    }
    info["input_sha256"] = rev.compute_input_sha256(info)
    return info


def verify_frozen_input(job_dir, info):
    job_dir = Path(job_dir)
    action = info.get("action", "review")
    if action == "review":
        diff_path = job_dir / "change.diff"
        if not diff_path.is_file():
            raise ValueError("Missing frozen diff")
        if hashlib.sha256(diff_path.read_bytes()).hexdigest() != info.get("sha256"):
            raise ValueError("Saved diff changed")
    elif action == "fix":
        rev = load_review_module()
        if info.get("input_sha256") != rev.compute_input_sha256(info):
            raise ValueError("Saved input changed")
    else:
        raise ValueError(f"Unknown action: {action}")


def _read_ready_pipe(read_fd, timeout):
    buf = bytearray()
    deadline = time.monotonic() + timeout
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("Timed out waiting for background worker to start")
        readable, _, _ = select.select([read_fd], [], [], remaining)
        if not readable:
            raise TimeoutError("Timed out waiting for background worker to start")
        chunk = os.read(read_fd, 4096)
        if not chunk:
            break
        buf.extend(chunk)
        if b"\n" in buf:
            break
    return bytes(buf).decode("utf-8", "replace").strip()


def _spawn_worker(job_id, attempt_id, root, timeout=15.0):
    read_fd, write_fd = os.pipe()
    try:
        cmd = [
            sys.executable,
            str(JOBS_SCRIPT),
            "_launch",
            "--job-id", job_id,
            "--attempt", attempt_id,
            "--state-dir", str(root),
            "--ready-fd", str(write_fd),
        ]
        launcher = subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            pass_fds=(write_fd,),
            close_fds=True,
        )
        os.close(write_fd)
        write_fd = -1
        _, stderr_bytes = launcher.communicate(timeout=timeout)
        if launcher.returncode != 0:
            detail = stderr_bytes.decode("utf-8", "replace").strip()
            raise RuntimeError(f"Failed to launch background worker: {detail or launcher.returncode}")
        msg = _read_ready_pipe(read_fd, timeout=timeout)
        if msg != "ready":
            raise RuntimeError(f"Background worker failed to initialize: {msg or 'no ready signal'}")
    finally:
        if write_fd >= 0:
            try:
                os.close(write_fd)
            except OSError:
                pass
        try:
            os.close(read_fd)
        except OSError:
            pass


def _create_and_start(action, info, diff_bytes=None, state_dir=None):
    root = state_root(state_dir)
    jroot = ensure_private_dir(root / "jobs")
    job_id = new_job_id(action)
    attempt_id = secrets.token_hex(6)
    job_dir = ensure_private_dir(jroot / job_id)
    now = utc_now()
    if diff_bytes is not None:
        save_bytes_private(job_dir / "change.diff", diff_bytes)
    save_json_private(job_dir / "input.json", info)
    meta = {
        "job_id": job_id,
        "action": action,
        "status": "starting",
        "created_at": now,
        "updated_at": now,
        "started_at": None,
        "finished_at": None,
        "cancelled_at": None,
        "attempts": 1,
        "attempt_id": attempt_id,
        "repo": info["repo"],
        "head": info["head"],
        "head_ref": info.get("head_ref"),
        "base": info.get("base"),
        "merge_base": info.get("merge_base"),
        "input_sha256": info.get("input_sha256") or info.get("sha256"),
        "exit_code": None,
        "error": None,
        "interrupted_reason": None,
        "process": None,
        "history": [],
    }
    with (job_dir / "launch.lock").open("a") as launch:
        fcntl.flock(launch, fcntl.LOCK_EX)
        save_json_private(job_dir / "job.json", meta)
        _spawn_worker(job_id, attempt_id, root)
    return build_status_payload(job_dir, load_job_meta(job_dir))


def start_review(base, head="HEAD", repo=None, state_dir=None):
    info, diff = freeze_review_input(base=base, head=head, repo=repo)
    return _create_and_start("review", info, diff_bytes=diff, state_dir=state_dir)


def start_fix(task, head="HEAD", base=None, repo=None, criteria="", test_commands=None, state_dir=None):
    info = freeze_fix_input(
        task=task, head=head, base=base, repo=repo,
        criteria=criteria, test_commands=test_commands,
    )
    return _create_and_start("fix", info, diff_bytes=None, state_dir=state_dir)


def reconcile_job(job_id, state_dir=None, current_boot_id=None):
    job_dir = resolve_job_dir(job_id, state_dir=state_dir)
    job = load_job_meta(job_dir)
    if job.get("status") not in ACTIVE_STATUSES:
        return job

    if job.get("status") == "starting":
        with (job_dir / "launch.lock").open("a") as launch:
            try:
                fcntl.flock(launch, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return job

    lock_fd = _open_lock(job_dir)
    try:
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            lock_acquired = True
        except BlockingIOError:
            lock_acquired = False

        if not lock_acquired:
            return load_job_meta(job_dir)

        job = load_job_meta(job_dir)
        if job.get("status") not in ACTIVE_STATUSES:
            return job

        now = utc_now()
        proc_meta = job.get("process")
        matched, reason = verify_process_identity(
            proc_meta, job_id=job["job_id"], current_boot_id=current_boot_id,
        )
        if job.get("status") == "cancelling" or (job_dir / "cancel.requested").is_file():
            pgid = proc_meta.get("pgid") if isinstance(proc_meta, dict) else None
            if not matched or not pgid_live_pids(pgid):
                job["status"] = "cancelled"
                job["cancelled_at"] = job.get("cancelled_at") or now
                job["finished_at"] = job.get("finished_at") or now
                job["updated_at"] = now
                save_json_private(job_dir / "job.json", job)
            return job

        if matched:
            reason = "worker_lock_released"
        job["status"] = "interrupted"
        job["interrupted_reason"] = reason
        job["error"] = f"Job interrupted ({reason})"
        job["finished_at"] = job.get("finished_at") or now
        job["updated_at"] = now
        save_json_private(job_dir / "job.json", job)
        return job
    finally:
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_UN)
        except OSError:
            pass
        os.close(lock_fd)


def list_jobs(state_dir=None, status=None, current_boot_id=None):
    jroot = jobs_root(state_dir)
    items = []
    for entry in jroot.iterdir():
        if not entry.is_dir() or not (entry / "job.json").is_file():
            continue
        if not JOB_ID_RE.fullmatch(entry.name):
            continue
        job = reconcile_job(entry.name, state_dir=state_dir, current_boot_id=current_boot_id)
        if status and job.get("status") != status:
            continue
        items.append(build_status_payload(entry, job))
    items.sort(key=lambda item: (item.get("created_at") or "", item.get("job_id") or ""), reverse=True)
    return items


def get_status(job_id, state_dir=None, current_boot_id=None):
    job_dir = resolve_job_dir(job_id, state_dir=state_dir)
    job = reconcile_job(job_id, state_dir=state_dir, current_boot_id=current_boot_id)
    return build_status_payload(job_dir, job)


def get_result(job_id, state_dir=None, wait=False, timeout=None, poll_interval=0.05, current_boot_id=None):
    job_dir = resolve_job_dir(job_id, state_dir=state_dir)
    deadline = (time.monotonic() + timeout) if timeout is not None else None
    while True:
        job = reconcile_job(job_id, state_dir=state_dir, current_boot_id=current_boot_id)
        if not wait or job.get("status") not in ACTIVE_STATUSES:
            return build_result_payload(job_dir, job)
        if deadline is not None and time.monotonic() >= deadline:
            return build_result_payload(job_dir, job)
        time.sleep(poll_interval)


def cancel_job(job_id, state_dir=None, grace_seconds=2.0, current_boot_id=None):
    job_dir = resolve_job_dir(job_id, state_dir=state_dir)
    job = reconcile_job(job_id, state_dir=state_dir, current_boot_id=current_boot_id)
    if job.get("status") == "cancelled":
        return {**build_status_payload(job_dir, job), "cancelled": True, "already_cancelled": True}
    if job.get("status") not in ACTIVE_STATUSES:
        return {**build_status_payload(job_dir, job), "cancelled": False, "already_terminal": True}

    proc_meta = job.get("process")
    matched, reason = verify_process_identity(
        proc_meta, job_id=job["job_id"], current_boot_id=current_boot_id,
    )
    if not matched:
        job = reconcile_job(job_id, state_dir=state_dir, current_boot_id=current_boot_id)
        return {
            **build_status_payload(job_dir, job),
            "cancelled": job.get("status") == "cancelled",
            "signal_skipped_reason": reason,
        }

    pgid = proc_meta["pgid"]
    if not isinstance(pgid, int) or pgid <= 1 or pgid == os.getpgrp():
        raise ValueError(f"Refusing to signal unsafe process group: {pgid}")

    save_bytes_private(job_dir / "cancel.requested", (utc_now() + "\n").encode("utf-8"))
    try:
        os.killpg(pgid, signal.SIGTERM)
    except ProcessLookupError:
        pass

    deadline = time.monotonic() + max(0.0, grace_seconds)
    while time.monotonic() < deadline:
        if not pgid_live_pids(pgid) and _is_worker_lock_free(job_dir):
            break
        time.sleep(0.05)

    if pgid_live_pids(pgid) or not _is_worker_lock_free(job_dir):
        try:
            os.killpg(pgid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        kill_deadline = time.monotonic() + 3.0
        while time.monotonic() < kill_deadline:
            if not pgid_live_pids(pgid) and _is_worker_lock_free(job_dir):
                break
            time.sleep(0.05)

    lock_fd = _open_lock(job_dir)
    try:
        fcntl.flock(lock_fd, fcntl.LOCK_EX)
        job = load_job_meta(job_dir)
        if job.get("status") != "succeeded":
            now = utc_now()
            job["status"] = "cancelled"
            job["cancelled_at"] = job.get("cancelled_at") or now
            job["finished_at"] = job.get("finished_at") or now
            job["updated_at"] = now
            save_json_private(job_dir / "job.json", job)
    finally:
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_UN)
        except OSError:
            pass
        os.close(lock_fd)

    return {**build_status_payload(job_dir, job), "cancelled": job.get("status") == "cancelled"}


def resume_job(job_id, state_dir=None, current_boot_id=None):
    root = state_root(state_dir)
    job_dir = resolve_job_dir(job_id, state_dir=root)
    job = reconcile_job(job_id, state_dir=root, current_boot_id=current_boot_id)
    if job.get("status") in ACTIVE_STATUSES:
        raise ValueError(f"Job {job_id} is currently {job.get('status')}")
    info = load_json(job_dir / "input.json")
    if not isinstance(info, dict):
        raise ValueError(f"Missing frozen input for job {job_id}")
    verify_frozen_input(job_dir, info)

    if job.get("status") == "succeeded" and is_job_complete(job_dir, info):
        return {**build_status_payload(job_dir, job), "resumed": False}

    with (job_dir / "launch.lock").open("a") as launch:
        fcntl.flock(launch, fcntl.LOCK_EX)
        lock_fd = _open_lock(job_dir)
        try:
            try:
                fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise ValueError(f"Job {job_id} is currently running") from exc

            job = load_job_meta(job_dir)
            if job.get("status") in ACTIVE_STATUSES:
                raise ValueError(f"Job {job_id} is currently {job.get('status')}")

            (job_dir / "cancel.requested").unlink(missing_ok=True)
            history = list(job.get("history") or [])
            history.append({
                "attempt": job.get("attempts"),
                "attempt_id": job.get("attempt_id"),
                "status": job.get("status"),
                "exit_code": job.get("exit_code"),
                "finished_at": job.get("finished_at"),
                "interrupted_reason": job.get("interrupted_reason"),
            })
            now = utc_now()
            attempt_id = secrets.token_hex(6)
            job["attempts"] = int(job.get("attempts") or 0) + 1
            job["attempt_id"] = attempt_id
            job["status"] = "starting"
            job["updated_at"] = now
            job["started_at"] = None
            job["finished_at"] = None
            job["cancelled_at"] = None
            job["exit_code"] = None
            job["error"] = None
            job["interrupted_reason"] = None
            job["process"] = None
            job["history"] = history
            save_json_private(job_dir / "job.json", job)
        finally:
            try:
                fcntl.flock(lock_fd, fcntl.LOCK_UN)
            except OSError:
                pass
            os.close(lock_fd)

        _spawn_worker(job_id, attempt_id, root)
    return {**build_status_payload(job_dir, load_job_meta(job_dir)), "resumed": True}


def _notify_ready(ready_fd, message):
    if ready_fd is None:
        return
    try:
        os.write(ready_fd, (message + "\n").encode("utf-8"))
    except OSError:
        pass
    try:
        os.close(ready_fd)
    except OSError:
        pass


def _run_launch(job_id, attempt_id, state_dir, ready_fd):
    root = state_root(state_dir)
    job_dir = resolve_job_dir(job_id, state_dir=root)
    log_path = job_dir / "worker.log"
    log_fd = os.open(log_path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    os.chmod(log_path, 0o600)
    worker_cmd = [
        sys.executable,
        str(JOBS_SCRIPT),
        "_worker",
        "--job-id", job_id,
        "--attempt", attempt_id,
        "--state-dir", str(root),
        "--ready-fd", str(ready_fd),
    ]
    try:
        subprocess.Popen(
            worker_cmd,
            stdin=subprocess.DEVNULL,
            stdout=log_fd,
            stderr=subprocess.STDOUT,
            start_new_session=True,
            pass_fds=(ready_fd,),
            close_fds=True,
        )
    finally:
        os.close(log_fd)
        os.close(ready_fd)
    os._exit(0)


def _run_worker(job_id, attempt_id, state_dir, ready_fd=None):
    os.umask(0o077)
    signal.signal(signal.SIGHUP, signal.SIG_IGN)
    root = state_root(state_dir)
    job_dir = resolve_job_dir(job_id, state_dir=root)

    lock_fd = _open_lock(job_dir)
    try:
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            _notify_ready(ready_fd, "error:worker lock already held")
            return 1

        pid = os.getpid()
        pgid = os.getpgrp()
        inspected = inspect_process(pid)
        proc_meta = {
            "pid": pid,
            "pgid": pgid,
            "start_time": inspected["start_time"] if inspected else None,
            "command": inspected["command"] if inspected else None,
            "boot_id": get_boot_id(),
            "attempt_id": attempt_id,
        }
        now = utc_now()
        job = load_job_meta(job_dir)
        job["status"] = "running"
        job["started_at"] = now
        job["updated_at"] = now
        job["attempt_id"] = attempt_id
        job["process"] = proc_meta
        save_json_private(job_dir / "job.json", job)

        _notify_ready(ready_fd, "ready")
        ready_fd = None

        cancel_state = {"received": False}
        child_holder = {"proc": None}

        def _handle_term(signum, frame):
            cancel_state["received"] = True
            child = child_holder["proc"]
            if child is not None and child.poll() is None:
                try:
                    child.terminate()
                except OSError:
                    pass

        signal.signal(signal.SIGTERM, _handle_term)

        env = {**os.environ, "AGY_STATE_DIR": str(root)}
        proc = subprocess.Popen(
            [sys.executable, str(REVIEW_SCRIPT), "resume", str(job_dir)],
            stdin=subprocess.DEVNULL,
            env=env,
        )
        child_holder["proc"] = proc
        if cancel_state["received"] and proc.poll() is None:
            try:
                proc.terminate()
            except OSError:
                pass
        rc = proc.wait()

        now = utc_now()
        job = load_job_meta(job_dir)
        was_cancelled = cancel_state["received"] or (job_dir / "cancel.requested").is_file()
        if was_cancelled:
            final_status = "cancelled"
            job["cancelled_at"] = job.get("cancelled_at") or now
            job["error"] = None
        elif rc == 0 and is_job_complete(job_dir):
            final_status = "succeeded"
            job["error"] = None
        else:
            final_status = "failed"
            job["error"] = summarize_failure(job_dir, rc)
        job["status"] = final_status
        job["exit_code"] = rc
        job["finished_at"] = now
        job["updated_at"] = now
        save_json_private(job_dir / "job.json", job)
        return 0 if final_status == "succeeded" else 1
    except Exception as exc:
        if ready_fd is not None:
            _notify_ready(ready_fd, f"error:{exc}")
            ready_fd = None
        try:
            job = load_job_meta(job_dir)
            now = utc_now()
            job["status"] = "failed"
            job["error"] = str(exc)
            job["finished_at"] = now
            job["updated_at"] = now
            save_json_private(job_dir / "job.json", job)
        except Exception:
            pass
        return 1
    finally:
        if ready_fd is not None:
            _notify_ready(ready_fd, "error:worker exited unexpectedly")
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_UN)
        except OSError:
            pass
        os.close(lock_fd)


def _add_state_dir_arg(parser):
    parser.add_argument("--state-dir", type=Path, default=argparse.SUPPRESS)


def build_parser():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state-dir", type=Path, default=None)
    sub = parser.add_subparsers(dest="command", required=True)

    start_p = sub.add_parser("start")
    _add_state_dir_arg(start_p)
    start_sub = start_p.add_subparsers(dest="start_action", required=True)

    rev = start_sub.add_parser("review")
    _add_state_dir_arg(rev)
    rev.add_argument("--base", required=True)
    rev.add_argument("--head", default="HEAD")
    rev.add_argument("--repo", type=Path, default=None)

    fix = start_sub.add_parser("fix")
    _add_state_dir_arg(fix)
    fix.add_argument("--head", default="HEAD")
    fix.add_argument("--base", default=None)
    fix.add_argument("--repo", type=Path, default=None)
    task_group = fix.add_mutually_exclusive_group(required=True)
    task_group.add_argument("--task")
    task_group.add_argument("--task-file", type=Path)
    fix.add_argument("--criteria", default="")
    fix.add_argument("--test-cmd", action="append", default=[])

    lst = sub.add_parser("list")
    _add_state_dir_arg(lst)
    lst.add_argument("--status", default=None)

    st = sub.add_parser("status")
    _add_state_dir_arg(st)
    st.add_argument("job_id")

    res = sub.add_parser("result")
    _add_state_dir_arg(res)
    res.add_argument("job_id")
    res.add_argument("--wait", action="store_true")
    res.add_argument("--timeout", type=float, default=None)

    can = sub.add_parser("cancel")
    _add_state_dir_arg(can)
    can.add_argument("job_id")
    can.add_argument("--grace", type=float, default=2.0)

    rsm = sub.add_parser("resume")
    _add_state_dir_arg(rsm)
    rsm.add_argument("job_id")

    launch_p = sub.add_parser("_launch")
    launch_p.add_argument("--job-id", required=True)
    launch_p.add_argument("--attempt", required=True)
    launch_p.add_argument("--state-dir", type=Path, required=True)
    launch_p.add_argument("--ready-fd", type=int, required=True)

    worker_p = sub.add_parser("_worker")
    worker_p.add_argument("--job-id", required=True)
    worker_p.add_argument("--attempt", required=True)
    worker_p.add_argument("--state-dir", type=Path, required=True)
    worker_p.add_argument("--ready-fd", type=int, default=None)

    return parser


def main(argv=None):
    options = build_parser().parse_args(argv)
    if options.command == "_launch":
        return _run_launch(options.job_id, options.attempt, options.state_dir, options.ready_fd)
    if options.command == "_worker":
        return _run_worker(options.job_id, options.attempt, options.state_dir, options.ready_fd)

    if options.command == "start":
        if options.start_action == "review":
            payload = start_review(
                base=options.base,
                head=options.head,
                repo=options.repo,
                state_dir=options.state_dir,
            )
        else:
            task = options.task_file.read_text(encoding="utf-8") if options.task_file else options.task
            payload = start_fix(
                task=task,
                head=options.head,
                base=options.base,
                repo=options.repo,
                criteria=options.criteria,
                test_commands=options.test_cmd,
                state_dir=options.state_dir,
            )
        print(json.dumps(payload, indent=2))
        return 0

    if options.command == "list":
        payload = list_jobs(state_dir=options.state_dir, status=options.status)
        print(json.dumps(payload, indent=2))
        return 0

    if options.command == "status":
        payload = get_status(options.job_id, state_dir=options.state_dir)
        print(json.dumps(payload, indent=2))
        return 0

    if options.command == "result":
        payload = get_result(
            options.job_id,
            state_dir=options.state_dir,
            wait=options.wait,
            timeout=options.timeout,
        )
        print(json.dumps(payload, indent=2))
        return 0 if payload.get("status") == "succeeded" and payload.get("complete") else 1

    if options.command == "cancel":
        payload = cancel_job(
            options.job_id,
            state_dir=options.state_dir,
            grace_seconds=options.grace,
        )
        print(json.dumps(payload, indent=2))
        return 0 if payload.get("cancelled") else 1

    if options.command == "resume":
        payload = resume_job(options.job_id, state_dir=options.state_dir)
        print(json.dumps(payload, indent=2))
        return 0

    return 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ValueError, OSError, RuntimeError, TimeoutError, subprocess.SubprocessError) as error:
        sys.exit(str(error))
