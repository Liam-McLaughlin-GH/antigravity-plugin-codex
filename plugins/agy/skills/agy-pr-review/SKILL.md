---
name: agy-pr-review
description: Delegate an independent PR diff review to Gemini Neon at medium effort and Carbon at high effort through Antigravity, then verify findings in Codex.
---

Resolve the PR's repository, base SHA and head SHA using the provider. Fetch the commits if needed. From the checkout, run the script relative to this installed skill's directory:

    python3 <skill-directory>/scripts/review.py review --base <base-sha> --head <head-sha>

The runner prints its receipt directory before starting the models. Each receives the same merge-base diff. Keep the shell job running while doing independent work. After an interruption, resume with the printed directory:

    python3 <skill-directory>/scripts/review.py resume <receipt-directory>

Read neon.json and carbon.json in the receipt directory. Each contains the requested model, effort and CLI result. An incomplete pair requires reporting which run failed. Treat reviews as hypotheses. Verify candidate findings against the head checkout, call sites or a focused test. Check the provider head again before claiming current-head coverage. Report concrete findings, evidence and remaining gaps. Keep provider writes within the user's authorization. When available, use avoid-ai-writing in composition mode for the final prose.
