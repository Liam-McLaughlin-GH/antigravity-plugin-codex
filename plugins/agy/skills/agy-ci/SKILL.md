---
name: agy-ci
description: Diagnose a failing CI job against its base run with Neon and Carbon.
---

Gather the branch and base job logs and revisions. Run the check that distinguishes the two causes.

    python3 <skill-directory>/run.py --evidence PACKET

Use --help for the accepted inputs. Inspect the returned receipt or job state before reporting completion.
