---
name: agy-pr-review
description: Delegate paired PR diff review and scoped PR fixes to Gemini Neon and Carbon through Antigravity, then verify findings and patches in Codex.
---

Resolve the PR's repository, base SHA and head SHA using the provider. Fetch the commits if needed. From the checkout, run the script relative to this installed skill's directory:

    python3 <skill-directory>/scripts/review.py review --base <base-sha> --head <head-sha>

To delegate a scoped fix (Neon at high effort implements in a disposable checkout; Carbon at high effort reviews the complete patch including added files in a separate disposable checkout):

    python3 <skill-directory>/scripts/review.py fix --head <head-ref-or-sha> --task "<bounded task>" --criteria "<completion criteria>" --test-cmd "<verification command>"

The runner prints its receipt directory before starting the models. Review gives each model the same merge-base diff. Fix leaves the original checkout untouched, captures added and modified files in `patch.diff`, records changed paths and test output/exit state in `patch.json`, and checks whether the head moved. Keep the shell job running while doing independent work. After an interruption or partial failure, resume without repeating a completed step:

    python3 <skill-directory>/scripts/review.py resume <receipt-directory>

Before applying a completed fix patch, recheck the head and apply into a clean checkout:

    python3 <skill-directory>/scripts/review.py check-head <receipt-directory>
    python3 <skill-directory>/scripts/review.py apply <receipt-directory> --target <clean-checkout>

Read `neon.json`, `carbon.json`, and (for fix jobs) `patch.diff`, `patch.json`, and `summary.json` in the receipt directory. Each receipt records requested settings, resolved model, effort, input SHA, exit state, artifacts, and CLI result. An incomplete pair requires reporting which run failed. Treat reviews as hypotheses. Verify candidate findings and patches independently against the head checkout, call sites, or focused tests. Check the provider head again before claiming current-head coverage or updating a branch. Report concrete findings, evidence and remaining gaps. Keep provider writes within the user's authorization. When available, use avoid-ai-writing in composition mode for the final prose.
