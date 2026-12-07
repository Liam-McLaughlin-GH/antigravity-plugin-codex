# Antigravity for Codex

Ask Codex to review a PR with Gemini Neon (medium) and Carbon (high). Each model reads the same committed diff independently. Codex checks their findings against the source and tests.

## Install

Requires Git, Python 3, a plugin-capable Codex CLI and an authenticated Antigravity CLI with both model variants. On zsh the runner invokes your interactive shell's agy command so existing project selection and authentication wrappers work. Run `agy models` in that shell to check access.

    codex plugin marketplace add Liam-McLaughlin-GH/antigravity-plugin-codex
    codex plugin add agy@agy-codex

From a persistent checkout, run `./scripts/link-skill` to register the short name. Open a new Codex chat and ask:

> Use $agy-pr-review on this PR. Verify each finding against the current head and tell me which ones need a fix.

Receipts under `~/.local/state/agy-codex/` contain the reviewed diff and model responses. The skill can resume an interrupted job from its receipt directory. A review covers committed text changes. Codex inspects surrounding code, binary changes and caller behavior separately.

Run the adapter tests with `python3 -m unittest discover -s tests`. See the [port plan](PORT-PLAN.md) for the implementation and QA workflows planned after review.
