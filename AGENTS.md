# AGENTS.md

## Workflow

- Before starting, restate the goal and make only the minimum change that meets it.
- First check whether any code has become unnecessary and whether the code can be kept small.
- After a change, always verify that it actually works.
- Fix the root cause of a bug, not the symptom.
- Make reversible changes without asking, and explain why you chose them. Ask for confirmation only before irreversible operations, such as deleting data, pushing, merging, or force-pushing.

## Commit Provenance

Follow https://github.com/Tiryoh/commit-provenance/blob/main/commit-provenance.md for commit provenance.
When AI assisted a commit, add one line per harness and model at the end of the message:

```text
Assisted-by: harness=<harness-id>/<version> model=<provider>/<model-id>
```

Run `prek install` once after cloning to enable the `commit-msg` hook that checks this format.
