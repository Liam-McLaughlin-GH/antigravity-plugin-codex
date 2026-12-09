#!/usr/bin/env python3
from pathlib import Path
import os
import sys

runtime = Path(__file__).resolve().parent.parent / "agy-pr-review" / "scripts"
script = "review.py"
os.execv(sys.executable, [sys.executable, str(runtime / script), "check-head", *sys.argv[1:]])
