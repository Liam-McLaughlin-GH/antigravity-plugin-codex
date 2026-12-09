# Antigravity for Codex

Invoke each command by its own skill name. For idea exploration and planning, start with `$agy-investigate`. Codex verifies the model results and owns Git and provider writes.

## Install

From a checkout of the revision you want to use, run:

```sh
codex plugin marketplace add "$PWD"
codex plugin add agy@agy-codex
./scripts/link-skill
```

Open a new Codex chat. The last command registers the short names. For an upgrade, switch the checkout to the desired revision, rerun `codex plugin add agy@agy-codex` and `./scripts/link-skill`, then open a fresh chat.

Requires Git, Python 3, a plugin-capable Codex CLI and an authenticated Antigravity CLI. Run `agy models` in your shell to confirm Neon and Carbon are available. On zsh the runner uses the interactive shell so existing authentication wrappers work.
### Examples

| Request to Codex | Result to inspect |
| --- | --- |
| `$agy-review Review this PR at its current head.` | Two independent reviews of the committed diff. Codex checks each finding. |
| `$agy-fix Fix remaining(2, 3) returning -1. Add a regression test.` | A complete patch with the changed function, new test, test output and Carbon’s assessment. |
| `$agy-ci Diagnose this failing unit-test job against its base run.` | The first meaningful failure, the base comparison and a check that distinguishes a branch regression. |
| `$agy-support Investigate this expired-discount error using the attached evidence.` | Competing causes and the observation that would settle which one happened. |
| `$agy-qa Build a QA matrix for the low-stock webhook.` | Separate checks for the browser, outgoing request, stored state and provider delivery. |
| `$agy-investigate Explore whether organizers should be able to retry failed webhooks.` | Independent Neon and Carbon assessments of the idea, assumptions and next checks. |

Use `$agy-start`, `$agy-list`, `$agy-status`, `$agy-result`, `$agy-cancel` and `$agy-resume` for jobs. Use `$agy-check-head` and `$agy-apply` for a returned fix. The existing `$agy-pr-review` name still reviews PRs.

## Terminal

Each installed skill has its own terminal entry point. The fix action prints a private receipt directory. It contains the complete patch, changed paths, test commands, output, exit codes and model responses.

```sh
SKILLS="${CODEX_HOME:-$HOME/.codex}/skills"
python3 "$SKILLS/agy-fix/run.py" --head HEAD \
  --task 'Clamp remaining inventory at zero and add a regression test' \
  --test-cmd 'python3 -m unittest discover -v'
python3 "$SKILLS/agy-review/run.py" --staged
python3 "$SKILLS/agy-review/run.py" --unstaged
python3 "$SKILLS/agy-start/run.py" review --base main --head HEAD
python3 "$SKILLS/agy-list/run.py"
```

Use `jobs.py status ID`, `result ID`, `cancel ID` or `resume ID` for a background job. For a foreground fix, use `review.py resume RECEIPT`. Before applying, fetch the PR head and compare it to the recorded SHA. Run `review.py apply RECEIPT --target CLEAN_CHECKOUT` to apply the reviewed patch. Test commands execute locally, so use commands and repositories you trust.

## Verification

```sh
python3 -m unittest discover -s tests
python3 scripts/verify_install --current-rev HEAD --old-rev 2618239
scripts/verify_port --upstream /path/to/antigravity-plugin-cc
```

See [upstream parity](docs/parity.md) for command mappings and deferred features.

## Remove

```sh
./scripts/link-skill --remove
codex plugin remove agy@agy-codex
codex plugin marketplace remove agy-codex
```
