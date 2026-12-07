# Antigravity for Codex

Let a developer hand a PR fix to Antigravity from Codex, continue other work, and return to a patch and test evidence tied to the original PR head.

## Baseline

- Port [simplybychris/antigravity-plugin-cc at 1f88eeb](https://github.com/simplybychris/antigravity-plugin-cc/tree/1f88eebebc13001201a0034a354a02e4e7de9444). Preserve the upstream MIT notice when adapting its Bash runner and tests. Record changes against this revision.
- Follow pstack-codex's standalone repo, portable skills, tests, and executable parity check. Package the port as a Codex plugin with a marketplace manifest and one discoverable agy skill.
- Develop against the existing macOS agy on PATH and Codex CLI 0.174.0. Discover models at runtime. Verify authentication with a deliberately requested live smoke test. Keep credentials, runtime logs and job data outside Git.
- Keep the core provider-independent. Codex resolves PRs, provides relevant repo instructions, verifies results, and handles GitHub or Bitbucket through the user's existing tools.

## Delivery order

| Milestone | Work | Acceptance |
| --- | --- | --- |
| 1. Install and ask | Add the marketplace and plugin manifests, skill, setup/help, Bash adapter and fake-agy tests. Port model resolution, prompt forwarding and error propagation. Preserve the user's configured model by default. | Install from a local checkout into a fresh Codex session on macOS. Discover the skill and complete a real one-shot request. Pass tests for missing binary, unavailable model, multiline prompts and failed authentication. |
| 2. Delegate a PR fix | Resolve the intended checkout and committed head. Give each worker a separate disposable checkout at the recorded SHA, a bounded task and explicit completion criteria. Return the patch including added files, changed paths, test commands, output and exit state. | Use a fixture with unrelated dirty files. Have agy modify an existing file and add a test. Apply the returned changes in a clean checkout and run the test independently. Verify the original checkout and branch are untouched. |
| 3. Run jobs in the background | Replace Claude's runner and notification lifecycle with a local job runner supporting start, list, status, result and cancel. Keep per-job metadata and output in private user-local storage. Track subprocess identity, termination and interrupted jobs. Make the skill usable directly from a terminal or Herdr without requiring Herdr. | Run two PR jobs at distinct heads. Reopen Codex, recover both IDs, cancel one, collect the other, and verify each result belongs to the correct job. Report interrupted work after reboot. |
| 4. Review and upstream parity | Support PR reviews against an explicit merge base and head plus staged and unstaged reviews. Port research prompts, image output, help and setup behavior. Map each upstream command and the runner to its Codex invocation, test and any deliberate difference in docs/parity.md. | Run adapted upstream tests plus fixture tests for diff selection, empty diff, image paths and missing artifacts. Require scripts/verify_port to fail for unmapped commands. Mark live image/research checks separately from fixture coverage. |
| 5. Prove the Showpass workflow and release | Use one authorized low-risk PR. Codex reads the ticket, PR and CI, dispatches a fix, checks the current remote head before applying, and independently runs focused tests. Document local install, upgrade and removal. | Record the dispatched SHA, returned patch, independently verified test result and final PR head. Exercise the stale-head path on a fixture. Verify a fresh install from the tagged source on macOS. Publish under the chosen GitHub visibility. |

## First usable release

Milestones 1–3 deliver asynchronous PR implementation. Milestones 4–5 complete upstream parity and release verification. Keep pushing, updating PR descriptions, commenting, merging, and deploying under the parent Codex workflow and its existing authorization. Keep organization-specific credentials, paths and provider rules out of the portable plugin.

## Example request after installation

> Delegate the fix for this PR's failing test to agy. Start from the current PR head. While it runs, check the remaining review threads. When it finishes, inspect the complete patch, rerun the focused tests, and tell me whether the head moved.

