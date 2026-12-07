# Upstream Parity

- Upstream repository: `simplybychris/antigravity-plugin-cc`
- Pinned commit: `1f88eebebc13001201a0034a354a02e4e7de9444`

## Command and Runner Mapping

| Upstream path | Status | Codex invocation | Tests | Deliberate differences / notes |
| --- | --- | --- | --- | --- |
| `commands/ask.md` | adapted | `python3 plugins/agy/skills/agy-pr-review/scripts/review.py {ci,support,qa} --evidence <json>` | `tests/test_daily_actions.py` | Substantive questions run paired Neon + Carbon analysis against scoped evidence packets rather than a single-model `/agy:ask` prompt. |
| `commands/delegate.md` | mapped | `python3 plugins/agy/skills/agy-pr-review/scripts/review.py fix --head <ref> --task <task> [--criteria ...] [--test-cmd ...]`, `resume`, `check-head`, `apply` | `tests/test_fix.py` | Neon (high) edits in a disposable checkout with no remotes; Carbon (high) reviews the complete `patch.diff` including added files; Codex checks head freshness before applying. |
| `commands/help.md` | mapped | `python3 plugins/agy/skills/agy-pr-review/scripts/review.py --help` and `<action> --help`; `plugins/agy/skills/agy-pr-review/SKILL.md` | `tests/test_daily_actions.py` | Local CLI help with per-action model assignments, required evidence fields, and synthetic fixture examples; no model call required. |
| `commands/image.md` | deferred | Deferred (not implemented) | `tests/test_parity.py` | Explicit deferral per `PORT-PLAN.md`: image generation is deferred until requested. |
| `commands/research.md` | deferred | Scoped troubleshooting mapped to `review.py support --evidence <json>` and `review.py ci --evidence <json>`; standalone research deferred | `tests/test_daily_actions.py`, `tests/test_parity.py` | Explicit deferral per `PORT-PLAN.md`: standalone open-ended research is deferred until requested; scoped investigation uses `support` and `ci`. |
| `commands/review.md` | mapped | `python3 plugins/agy/skills/agy-pr-review/scripts/review.py review --base <base> --head <head>` plus `--staged` and `--unstaged`; `review.py qa --evidence <json>` | `tests/test_review.py`, `tests/test_daily_actions.py`, `tests/test_fix.py` | Enforces paired Neon (medium) + Carbon (high) independent review on immutable range, staged, or unstaged diffs with SHA-256 verification and partial retry. |
| `commands/setup.md` | mapped | Codex plugin install (`README.md`) + `agy models` auth check + runtime model validation in `review.py:select_models` | `tests/test_review.py`, `tests/test_fix.py` | Local installation and strict runtime model/effort validation with no silent default fallback instead of a Claude slash command. |
| `agents/runner.md` | mapped | `plugins/agy/skills/agy-pr-review/scripts/review.py` (`run`, `run_review`, `run_fix`, `run_evidence_action`, `resume`) and `plugins/agy/skills/agy-pr-review/SKILL.md` | `tests/test_review.py`, `tests/test_fix.py`, `tests/test_daily_actions.py` | Replaces Claude Code subagent runner and notifications with local `flock`-locked jobs, receipts, and resumable state under `~/.local/state/agy-codex/`. |
| `scripts/agy-run.sh` | mapped | `plugins/agy/skills/agy-pr-review/scripts/review.py` (`launch`, `models`, `select`, `select_models`, `invoke_model`) | `tests/test_review.py`, `tests/test_fix.py`, `tests/test_daily_actions.py` | Python runner using interactive `zsh -ic 'agy "$@"'` on zsh and single-turn NDJSON `stream-json` stdin/stdout with explicit `--model` and `--effort`. |

## Explicit Deferrals

- `commands/image.md`: Standalone image generation is deferred until explicitly requested; Codex plugin focuses on code review, scoped fixes, CI diagnosis, support investigation, and feature QA.
- `commands/research.md`: Standalone open-ended research is deferred until explicitly requested; structured troubleshooting and causal investigation are covered by `review.py support` and `review.py ci`.

## Daily Actions Beyond Upstream

- `review.py review --staged` / `--unstaged`: Reviews only staged index changes or only unstaged working-tree changes, rejecting empty diffs and excluding untracked files.
- `review.py ci --evidence tests/fixtures/ci_evidence.json`: Neon (medium) identifies the first branch failure vs base run; Carbon (high) proposes the smallest discriminating check.
- `review.py support --evidence tests/fixtures/support_evidence.json`: Neon (high) traces the symptom through source context; Carbon (high) tests alternative explanations and identifies the resolving observation.
- `review.py qa --evidence tests/fixtures/qa_evidence.json`: Neon (medium) derives user journeys; Carbon (high) audits browser, request, persistence, and provider checks for mismatches and gaps.
