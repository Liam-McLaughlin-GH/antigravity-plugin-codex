import contextlib
import importlib.util
import io
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

SCRIPT = Path(__file__).resolve().parents[1] / "plugins/agy/skills/agy-pr-review/scripts/review.py"
spec = importlib.util.spec_from_file_location("review", SCRIPT)
runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)


class ReviewTests(unittest.TestCase):
    def test_missing_ambiguous_and_wrong_effort(self):
        rows = [("a", "Gemini 4 Neon (High)"), ("b", "Gemini 5 Neon (High)")]
        for family, effort in [("neon", "high"), ("carbon", "high"), ("neon", "medium")]:
            with self.assertRaises(ValueError):
                runner.select(rows, family, effort)

    def test_partial_retry_and_tampered_input(self):
        attempted = []
        def fake(args, **kwargs):
            if args == ["models"]:
                return subprocess.CompletedProcess(args, 0,
                    "n\tGemini 4 Neon (Medium)\nc\tGemini 4 Carbon (High)\n", "")
            model = args[args.index("--model") + 1]
            attempted.append(model)
            prompt = json.loads(kwargs["input"])["message"]["content"]
            self.assertIn("removed clamp", prompt)
            success = model == "n" or attempted.count("c") > 1
            event = {"event": "result", "result": {"status": "SUCCESS" if success else "ERROR",
                                                   "response": "Check negative inventory"}}
            return subprocess.CompletedProcess(args, 0, json.dumps(event), "")
        with tempfile.TemporaryDirectory() as tmp, patch.object(runner, "launch", fake):
            job = Path(tmp)
            data = b"removed clamp"
            (job / "change.diff").write_bytes(data)
            runner.save(job / "input.json", {"sha256": runner.hashlib.sha256(data).hexdigest()})
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertFalse(runner.run(job))
                self.assertTrue(runner.run(job))
                self.assertCountEqual(attempted, ["n", "c", "c"])
                (job / "change.diff").write_text("changed")
                with self.assertRaisesRegex(ValueError, "diff changed"):
                    runner.run(job)

    def test_missing_cli_and_failed_authentication(self):
        with patch.dict(runner.os.environ, {"SHELL": "/bin/sh", "PATH": ""}):
            with self.assertRaises(FileNotFoundError):
                runner.models()
        denied = subprocess.CompletedProcess(["agy", "models"], 1, "", "authentication failed")
        with patch.object(runner, "launch", return_value=denied):
            with self.assertRaisesRegex(ValueError, "authentication failed"):
                runner.models()
