---
name: agy-investigate
description: Explore an idea or planning decision with independent Gemini Neon and Carbon assessments through agy.
---

Start with the user's idea. Read relevant sources in scope and summarize the context and constraints. A ticket or PR is optional.

    python3 <skill-directory>/run.py "the idea or question" --context "observations and constraints"

Read neon.json and carbon.json in the printed receipt directory. Compare the options, verify factual claims against the available sources, and identify the next check that would change the decision. Keep the investigation read-only. Report incomplete runs and use agy-resume with the receipt path to retry.
