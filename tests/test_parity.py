from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

REPO_ROOT = Path(__file__).resolve().parents[1]
VERIFY_PORT = REPO_ROOT / "scripts/verify_port"
PARITY_DOC = REPO_ROOT / "docs/parity.md"

PINNED_COMMANDS = ("ask", "delegate", "help", "image", "research", "review", "setup")


def make_upstream_checkout(root, extra_commands=()):
    upstream = Path(root) / "upstream"
    (upstream / "commands").mkdir(parents=True)
    (upstream / "agents").mkdir(parents=True)
    (upstream / "scripts").mkdir(parents=True)
    for cmd in (*PINNED_COMMANDS, *extra_commands):
        (upstream / "commands" / f"{cmd}.md").write_text(f"# {cmd}\n")
    (upstream / "agents" / "runner.md").write_text("# runner\n")
    (upstream / "scripts" / "agy-run.sh").write_text("#!/usr/bin/env bash\n")
    return upstream


def run_verify(*args):
    return subprocess.run(
        [sys.executable, str(VERIFY_PORT), *args],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
    )


class ParityTests(unittest.TestCase):
    def test_baseline_parity_doc_maps_pinned_upstream_and_deferrals(self):
        proc = run_verify()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        text = PARITY_DOC.read_text(encoding="utf-8")
        self.assertIn("1f88eebebc13001201a0034a354a02e4e7de9444", text)
        for cmd in PINNED_COMMANDS:
            self.assertIn(f"`commands/{cmd}.md`", text)
        self.assertIn("`agents/runner.md`", text)
        self.assertIn("`scripts/agy-run.sh`", text)
        self.assertIn("## Explicit Deferrals", text)

    def test_verify_port_passes_against_matching_upstream_checkout(self):
        with tempfile.TemporaryDirectory() as tmp:
            upstream = make_upstream_checkout(tmp)
            proc = run_verify("--upstream", str(upstream))
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn("OK: parity verified", proc.stdout)

    def test_verify_port_fails_on_added_unmapped_upstream_command(self):
        with tempfile.TemporaryDirectory() as tmp:
            upstream = make_upstream_checkout(tmp, extra_commands=("deploy",))
            proc = run_verify("--upstream", str(upstream))
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("Unmapped upstream command(s): commands/deploy.md", proc.stderr)

    def test_verify_port_fails_when_pinned_mapping_or_deferral_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            upstream = make_upstream_checkout(tmp)
            bad_parity = Path(tmp) / "parity.md"
            # Drop commands/setup.md row.
            lines = [
                line for line in PARITY_DOC.read_text(encoding="utf-8").splitlines()
                if "`commands/setup.md`" not in line
            ]
            bad_parity.write_text("\n".join(lines) + "\n", encoding="utf-8")
            proc = run_verify("--upstream", str(upstream), "--parity", str(bad_parity))
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("commands/setup.md", proc.stderr)

            # Drop agents/runner.md row.
            lines_no_runner = [
                line for line in PARITY_DOC.read_text(encoding="utf-8").splitlines()
                if "`agents/runner.md`" not in line
            ]
            bad_parity.write_text("\n".join(lines_no_runner) + "\n", encoding="utf-8")
            proc2 = run_verify("--upstream", str(upstream), "--parity", str(bad_parity))
            self.assertNotEqual(proc2.returncode, 0)
            self.assertIn("agents/runner.md", proc2.stderr)

    def test_verify_port_fails_for_invalid_upstream_checkout(self):
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "does-not-exist"
            proc = run_verify("--upstream", str(missing))
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("not found", proc.stderr)

            empty_dir = Path(tmp) / "empty"
            empty_dir.mkdir()
            proc2 = run_verify("--upstream", str(empty_dir))
            self.assertNotEqual(proc2.returncode, 0)
            self.assertIn("missing commands/", proc2.stderr)
