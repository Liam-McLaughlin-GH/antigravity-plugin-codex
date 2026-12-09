---
name: agy-fix
description: Implement a ticket or PR fix with Neon high and have Carbon high review its complete patch.
---

Record the source head. Inspect added files and test results, then independently verify the patch.

    python3 <skill-directory>/run.py --head HEAD --task TASK --test-cmd COMMAND

Use --help for the accepted inputs. Inspect the returned receipt or job state before reporting completion.
