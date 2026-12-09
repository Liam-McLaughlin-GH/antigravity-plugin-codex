from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


SKILLS = Path(__file__).resolve().parents[1] / "plugins/agy/skills"


class CommandTests(unittest.TestCase):
    def test_each_entry_point_opens_its_own_command(self):
        commands = "review fix ci support qa start list status result cancel resume check-head apply".split()
        with tempfile.TemporaryDirectory() as cwd:
            for command in commands:
                with self.subTest(command=command):
                    path = SKILLS / f"agy-{command}" / "run.py"
                    output = subprocess.check_output([sys.executable, path, "--help"], cwd=cwd, text=True)
                    self.assertIn(f".py {command} ", output)

    def test_investigate_accepts_an_idea_without_a_ticket_or_checkout(self):
        import importlib.util
        from unittest.mock import patch

        entry = SKILLS / "agy-investigate/run.py"
        spec = importlib.util.spec_from_file_location("investigate_command", entry)
        command = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(command)
        with tempfile.TemporaryDirectory() as state, patch.dict("os.environ", {"AGY_STATE_DIR": state}):
            with patch.object(sys, "argv", [str(entry), "Preview CSV imports?"]), patch.object(command.review, "run", return_value=True) as dispatch:
                self.assertEqual(command.main(), 0)
            import json
            job = dispatch.call_args.args[0]
            self.assertEqual(json.loads((job / "evidence.json").read_text()), {"idea": "Preview CSV imports?"})
            self.assertEqual(json.loads((job / "input.json").read_text())["action"], "investigate")
            roles = command.review.DAILY_ROLES["investigate"]
            self.assertEqual({family: role[0] for family, role in roles.items()}, {"neon": "high", "carbon": "high"})
