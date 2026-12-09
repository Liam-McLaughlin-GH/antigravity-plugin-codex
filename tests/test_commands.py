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
