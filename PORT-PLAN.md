# Antigravity for Codex

Use Antigravity for PR review, implementation, CI diagnosis, support investigation and QA. Codex supplies the evidence, delegates to both models, resolves disagreements and owns the final action.

## Baseline

- Port [simplybychris/antigravity-plugin-cc at 1f88eeb](https://github.com/simplybychris/antigravity-plugin-cc/tree/1f88eebebc13001201a0034a354a02e4e7de9444). Preserve the upstream MIT notice when adapting its Bash runner and tests. Record changes against this revision.
- Follow pstack-codex's standalone repo, portable skills, tests, and executable parity check. Package the port as a Codex plugin with a marketplace manifest and one discoverable agy skill.
- Develop against the existing macOS agy on PATH and Codex CLI 0.174.0. Discover models at runtime. Verify authentication with a deliberately requested live smoke test. Keep credentials, runtime logs and job data outside Git.
- Keep the core provider-independent. Codex resolves PRs, provides relevant repo instructions, verifies results, and handles GitHub or Bitbucket through the user's existing tools.

## Actions and model assignments

Every substantive action requires a completed Neon run and a completed Carbon run. Use medium thinking for bounded inspection and high thinking for causal diagnosis, ambiguous behavior, or risky changes. These assignments are workflow choices, not claims about relative model ability.

| Action | Neon assignment | Carbon assignment | Codex delivers |
| --- | --- | --- | --- |
| Review a PR | Medium: trace the changed behavior and affected callers at the specified base and head. | High: independently look for a realistic regression and a test that would expose it. | Verify each candidate against source or a test. Report actionable findings with lines and affected behavior. |
| Fix a PR or ticket | High: implement the scoped fix and focused tests in a disposable checkout. | High: inspect the actual returned patch, challenge boundary cases and identify missing coverage. | Collect added files, run checks independently, recheck remote head, then update the authorized branch and PR description. |
| Diagnose failing CI | Medium: identify the first meaningful failure and compare its signature with the recorded base run. | High: trace a plausible cause and propose the smallest check distinguishing a branch regression from an existing failure. | Run that check and record exact job, SHA and result. During routine polling, call the models again only for new failure evidence. |
| Investigate DEV SUPPORT | High: trace the symptom through source using a scoped evidence packet. | High: independently test an alternative explanation and identify the missing observation that would settle it. | Use the authorized browser, database or provider to obtain that observation. Draft the workaround and distinguish observed impact from inference. |
| Build or audit feature QA | Medium: derive user journeys and expected results from the ticket and diff. | High: identify an observable mismatch that a happy-path assertion could miss. Inspect resulting evidence for gaps. | Execute the agreed matrix, record build and actors, and report exactly which UI, request, persistence and delivery checks ran. |

For independent analysis, send both models the original inputs before sharing conclusions. For patch review, wait for the writer and pass its complete diff to the reviewer. Codex resolves disagreement with the cheapest discriminating check and preserves uncertainty when evidence is unavailable. Status, cancellation, help and installation are ordinary local operations.

## Model selection and acceptance

Pass explicit model and effort values on each invocation. Resolve Neon and Carbon to two distinct IDs advertised by the authenticated CLI. If either is absent or ambiguous, expose the model list and require a verified mapping before marking the job ready. Never silently substitute a default model or lower effort. Store requested and resolved names, effort, input SHA or evidence identifier, exit state and artifact paths per run. Distinguish requested settings from any model or effort metadata actually returned.

On the development Mac the CLI exposes both flags, but model discovery requested sign-in during planning. Confirm availability with authenticated discovery and four small smoke calls covering both models at both efforts. Fixture tests must cover missing models, identical IDs, unsupported effort, a failed second run, and retrying that run without repeating a successful write. A partial pair is an incomplete result.

## Delivery order

| Milestone | Work | Acceptance |
| --- | --- | --- |
| 1. Install and ask | Add the marketplace and plugin manifests, skill, setup/help, Bash adapter and fake-agy tests. Port model resolution, prompt forwarding and error propagation. Enforce the paired model contract above. | Install from a local checkout into a fresh Codex session on macOS. Discover the skill and complete the four model/effort smoke calls. Pass tests for missing binary, unavailable model, multiline prompts and failed authentication. |
| 2. Ship PR review and fix actions | Resolve the intended checkout and committed head. Give each worker a separate disposable checkout at the recorded SHA, a bounded task and explicit completion criteria. Return the patch including added files, changed paths, test commands, output and exit state. | Use a fixture with unrelated dirty files. Run a paired review against a seeded regression. Then have Neon modify an existing file and add a test, and Carbon review the complete patch. Apply the returned changes in a clean checkout and run the test independently. Verify the original checkout and branch are untouched. |
| 3. Run jobs in the background | Replace Claude's runner and notification lifecycle with a local job runner supporting start, list, status, result and cancel. Keep per-job metadata and output in private user-local storage. Track subprocess identity, termination and interrupted jobs. Make the skill usable directly from a terminal or Herdr without requiring Herdr. | Run two PR jobs at distinct heads. Reopen Codex, recover both IDs, cancel one, collect the other, and verify each result belongs to the correct job. Report interrupted work after reboot. |
| 4. CI, support, QA and upstream parity | Replay CI diagnosis, support investigation and QA planning against small synthetic evidence packets with known outcomes. Extend PR review to staged and unstaged diffs. Map upstream research to investigation where useful; defer standalone research and image generation until requested. Map each upstream command and the runner to its Codex invocation, test and any deliberate difference in docs/parity.md. | Run adapted upstream tests plus fixture tests for diff selection, empty diff, missing evidence and incomplete artifacts. Require scripts/verify_port to fail for unmapped commands. Record deferred upstream features explicitly. |
| 5. Prove the Showpass workflow and release | Use one authorized low-risk PR. Codex reads the ticket, PR and CI, dispatches a fix, checks the current remote head before applying, and independently runs focused tests. Document local install, upgrade and removal. | Record the dispatched SHA, returned patch, independently verified test result and final PR head. Exercise the stale-head path on a fixture. Verify a fresh install from the tagged source on macOS. Publish under the chosen GitHub visibility. |

## First usable release

Milestones 1–3 deliver asynchronous PR implementation. Milestones 4–5 deliver the remaining daily actions, document parity and verify release readiness. Keep pushing, updating PR descriptions, commenting, merging, and deploying under the parent Codex workflow and its existing authorization. Keep organization-specific credentials, paths and provider rules out of the portable plugin.

## Example request after installation

> Delegate the fix for this PR's failing test to agy. Start from the current PR head. While it runs, check the remaining review threads. When it finishes, inspect the complete patch, rerun the focused tests, and tell me whether the head moved.

