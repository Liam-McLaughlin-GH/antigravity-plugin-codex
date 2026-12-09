#!/usr/bin/env python3
from pathlib import Path
import os
import sys

runtime = Path(__file__).resolve().parent.parent / "agy-pr-review" / "scripts"
script = "review.py" if len(sys.argv) == 2 and Path(sys.argv[1]).is_dir() else "jobs.py"
os.execv(sys.executable, [sys.executable, str(runtime / script), "resume", *sys.argv[1:]])
