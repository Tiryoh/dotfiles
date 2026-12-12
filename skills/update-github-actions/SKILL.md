---
name: update-github-actions
description: >
  Update GitHub Actions references to their latest stable versions and pin them according to a
  three-tier trust policy (GitHub-official and first-party actions stay on a major tag with a
  comment naming the publisher; vendor-official third-party actions are pinned to an exact patch
  version; everything else is pinned to a full commit SHA with a `# vX.Y.Z` comment).
  Use this whenever the user wants to update a workflow, bump or upgrade action versions, pin or
  SHA-pin actions, harden CI against supply-chain attacks, review a Dependabot or Renovate pull
  request, or take stock of what `.github/workflows` and `action.yml` files reference — even when
  they never say the word "pin".
---

# Updating and pinning GitHub Actions

## Why trust tiers instead of one rule

In `uses: foo/bar@v1`, the `v1` is a **mutable reference**. Tags can be moved, so if an attacker
takes over the publisher's repository, arbitrary code runs on your next CI execution without you
changing anything — and it reaches `secrets` and `GITHUB_TOKEN`. In March 2025 the tags of
`tj-actions/changed-files` were rewritten retroactively and secrets were printed into the logs of
every repository that used it.

Pinning everything to a SHA is the obvious answer, and it fails for a human reason: every update
becomes a 40-character diff nobody can read, so the practice decays into either "ignore the
updates" or "put the readable tag back". So **vary the strength of the pin with the trust you
place in the publisher.** That is what the three tiers are for. The comment on each line records
*why* that form was chosen, so the next person doesn't "clean up" a SHA back into `@v4`.

## The three tiers

| Tier | Applies to | Form | Example |
|------|-----------|------|---------|
| 1 | GitHub itself (`actions/*`, `github/*`) and **your own organization's** actions and reusable workflows | Major tag only, **with a comment naming the publisher** | `uses: actions/checkout@v5 # GitHub official`<br>`uses: your-org/shared-actions/.github/actions/build@main # your-org first-party` |
| 2 | Third-party actions published by **the vendor of the product they wrap** | Exact patch version plus the vendor's name | `uses: docker/setup-buildx-action@v3.11.1 # Docker official` |
| 3 | Everything else (individuals, community projects, unknown provenance) | **Full 40-character commit SHA plus a `# vX.Y.Z` comment** | `uses: peter-evans/create-pull-request@5f6978f… # v8.1.1` |

Points that decide the tier:

- The tier-2 test is "**is this org the vendor of the product the action wraps?**" `docker/*` is
  Docker, `aws-actions/*` is AWS. A verified org domain (`is_verified`) proves nothing here —
  the compromised `tj-actions` org was verified too.
- First-party defaults to the owner of `origin`. A first-party reference deliberately tracking a
  branch (`@main`) can stay that way — tier 1 does not need a stronger pin. Still add the comment.
- **When in doubt, drop to tier 3**, the strictest form. Read `references/trust-tiers.md` for how
  to investigate a publisher and for the list of orgs already classified.
- The `# vX.Y.Z` shape of a tier-3 comment matters: Dependabot and Renovate read that format to
  update the SHA for you. Invent your own wording and automatic updates stop silently.

## Procedure

Everything mechanical belongs to `scripts/resolve_actions.py`; your job is the judgment.
It has four subcommands: `plan` (take stock and resolve), `notes` (gather breaking-change
evidence), `apply` (rewrite exactly what the plan says), and `verify` (detect policy violations,
with an exit code). You should not be counting versions with `gh api` or rewriting lines with
`sed` by hand.

### Step 1 — Take stock and build a plan

Check that `gh` is authenticated and the working tree is clean, then run the bundled script. It
collects every `uses:` in `.github/workflows/*.y{a,}ml` and in every `action.y{a,}ml` in the
repository, classifies each one, resolves the latest version and SHA through `gh api`, and writes
a plan as JSON plus a table.

```bash
PLAN=$(mktemp /tmp/actions-plan-XXXXXX.json)
python3 "$SKILL_DIR/scripts/resolve_actions.py" plan --root . -o "$PLAN"
```

Take the plan's path from `mktemp`. A fixed path like `/tmp/actions-plan.json` gets overwritten
when another session runs at the same time, and then **you apply another repository's changes to
this one** (this happened during development, not in theory).

`$SKILL_DIR` is the directory holding this SKILL.md. Claude Code prints it as
"Base directory for this skill:" when the skill loads — use that value rather than assuming a path.

**The default is to upgrade to the latest stable version and pin that.** Even when the user only
says "pin it", pinning an old version burns a known-vulnerable release into the repository, which
is not what they asked for. `softprops/action-gh-release@v1`, for instance, resolves to v0.1.15
from November 2022 while the latest is v3.0.2 — a floating major tag can point years into the
past. The script flags this as `STALE` and prints a warning; when it does, upgrade.

- Use `--no-upgrade` only when behaviour genuinely must not change. Even then it advances to the
  newest patch inside the current major and warns that this is not the latest.
  **If you can't write down a reason for not upgrading, upgrade.**
- Use `--first-party your-org another-org` to treat orgs beyond `origin`'s owner as first-party.
- The language of the comments written into the workflows is detected from the repository's
  existing comments and commit log (`--lang ja|en` to force it).

### Step 2 — Review the classification (this part is yours)

The script puts unknown owners in the strictest tier and raises `REVIEW` to hand you the decision.
For each `REVIEW` line, investigate the publisher using the procedure in
`references/trust-tiers.md`, settle the tier, and edit `tier` / `target_uses` / `target_comment`
in the plan JSON. Lines whose existing comment would be overwritten are also flagged, so decide
whether that comment can go or should be preserved as `# v8.1.1 (remove once X lands)`.

Do not promote to tier 2 casually. The only justification is being the product's vendor; star
counts and popularity are not evidence — a widely used action is a more attractive target.

### Step 3 — Check breaking changes on major bumps

A line whose `change` is `major` can break CI by version alone, and neglected workflows jump
several majors at once, so skipping this step is how you end up with "the update turned CI red".
Gathering the evidence is machine work:

```bash
python3 "$SKILL_DIR/scripts/resolve_actions.py" notes --plan "$PLAN"
```

For each affected line this prints:

- the `with:` keys the step actually passes
- **inputs it passes that no longer exist in the new version** (a guaranteed breakage)
- inputs that became required and are not being passed
- release notes for major releases and for any release that mentions a breaking change
  (not every patch in between)

Judgment starts here. When an input has been removed you have three options:

1. **Migrate the input.** If upstream documents a 1:1 rename (`config-inline` →
   `buildkitd-config-inline`, `git-token` → `branch-token`), changing `with:` is correct. This is
   not scope creep; it is what makes the upgrade you chose actually work. Keep it in the same
   commit as the pin — splitting them leaves an intermediate commit with broken CI.
2. **Hold the version.** If migrating needs a judgment call (the value itself has to change, say),
   use the `hold:` mechanism in Step 4.5.
3. **Drop to the previous major.** If being on the newest release doesn't matter much, edit
   `target_uses` in the plan.

Any of the three is fine. **Silently upgrading into a breakage is not.** Record the decision and
its reason in your report. Even with no change in inputs, incompatibilities that never show up as
an input name — runtime changes (Node version, runner requirements), artifact semantics — are only
visible in the notes. The `actions/upload-artifact` v3 → v4 change in same-name artifact handling
is the classic example.

### Step 4 — Apply

```bash
python3 "$SKILL_DIR/scripts/resolve_actions.py" apply --plan "$PLAN"
```

`apply` treats the plan as the single source of truth and replaces only the lines it names. If a
line no longer matches what it looked like when the plan was built, that line is skipped with a
warning — if you see one, start again from Step 1.

### Step 4.5 — Holding a reference you can't upgrade

Some references break when upgraded because the new version demands different `with:` keys —
`slackapi/slack-github-action` from v2 on requires `webhook` plus `webhook-type`, or `method` plus
`token`, so a call passing only `payload` fails. Pin such a reference to the newest release inside
its current major and **write the reason in the comment on the `uses:` line.**

```yaml
- uses: slackapi/slack-github-action@v1.27.1 # Slack official / hold: v2 requires webhook-type and friends
```

With `hold:` present, both `plan` and `verify` take the line out of policy evaluation and instead
report it every run as a deliberate hold. A marker with no reason after it does not count as one.
Without this, a line where someone made the right call gets reported as a violation forever, until
somebody deletes the reason along with it and the old version quietly stays.
**A hold only means something once it is written down.**

### Step 4.6 — Never upgrade one half of a pair

Some actions come in pairs where the producer and the consumer have to agree on a format:
`upload-artifact` and `download-artifact`, for one. Upgrade one side alone and verifying
compatibility starts with "what version is the other side on?". If the counterpart is in the same
repository you can upgrade both together, but **when the counterpart lives outside the repository
— in a shared org action, or in another workflow you don't control — that verification gets
expensive.** Concretely: `actions/download-artifact` made a digest mismatch an error by default in
v8, and if the matching `upload-artifact` sits in an organization-wide action, whether it still
works is something only a CI run can tell you.

So **a pair whose counterpart isn't in this repository keeps its version and gets a comment.**
The script detects this and writes the `hold:` itself, so normally you do nothing.

```yaml
- uses: actions/download-artifact@v4 # GitHub official / hold: counterpart actions/upload-artifact lives outside this repo; compatibility unverified
```

To upgrade anyway, check the other side's version for real and decide by hand, then record what
you found (which repository, which version) in your report. Upgrading without checking just moves
the breakage to CI.

The pairs are listed as `PAIRS` in `scripts/resolve_actions.py` (artifact upload/download, cache
save/restore, Pages upload/deploy). Add any pair you notice that isn't there.

### Step 5 — Verify

```bash
python3 "$SKILL_DIR/scripts/resolve_actions.py" verify --root . --git
```

`verify` reports policy violations — a pin form that doesn't match the tier, a missing comment, an
old version left pinned — and with `--git` it also checks that the diff touches nothing but
`uses:` lines. It exits 1 when anything is wrong, so it can live in CI. **Fix things until it
exits 0.** Deliberate holds, and `REVIEW` on lines that already satisfy the policy, are printed
for information and not counted as violations.

If you migrated an input, `--git` will of course list that line as a change outside `uses:` and
exit 1. That is not a fault: say "intended change" in your report and move on. Drop `--git` to see
policy violations alone.

Then look at it yourself:

1. Read `git diff`. `verify` passing doesn't prove you pinned what you meant to pin.
2. Run `actionlint` if `command -v actionlint` finds it.
3. The real check is a workflow run. In a repository with CI, don't say it works until a pull
   request has proved it.

### Step 6 — Report

Use this shape. Grouping by tier lets a reviewer see why each form was chosen without walking the
diff line by line.

```
## Summary
- N references / N updated / N held

### Tier 1: GitHub-official and first-party (major tag)
- actions/checkout: v4 → v5  # GitHub official

### Tier 2: vendor-official (patch pin)
- docker/setup-qemu-action: v3 → v3.6.0  # Docker official

### Tier 3: SHA pin
- peter-evans/create-pull-request: v6 → 5f6978f… # v8.1.1

## Breaking changes on major bumps (checked)
- actions/upload-artifact v3 → v4: same-name artifacts can no longer be overwritten.
  This workflow uses unique names, so no impact.

## Held / needs a decision
- some-org/foo@v1: no releases or tags, SHA unresolvable. Needs discussion.
```

### Step 7 — Commit and pull request

**When a reference that was on a major tag becomes patch- or SHA-pinned for the first time, say in
the commit message and the pull request body that this is a supply-chain hardening change.** The
plan's `first_time_pin` field and the "first-time pin" count in the summary tell you when that
applies. A diff with no stated reason reads as pointless obfuscation to whoever sees it next, and
gets reverted.

Match the project's conventions for the language and format of commit messages and PR bodies.
Look at `.github/pull_request_template.md`, `CONTRIBUTING.md`, `CLAUDE.md` / `AGENTS.md`, and the
recent commit log to decide on Conventional Commits, and on English or another language. If a
dedicated PR-creation skill is available, follow its conventions for the body.

Example commit message:

```
chore(ci): update GitHub Actions and pin them against supply-chain attacks

Tags can be moved after the fact, so a tag reference means that the moment a publisher is
compromised, CI secrets are reachable (tj-actions/changed-files, 2025-03). Pin strength now
varies with how much the publisher is trusted.

- actions/*: GitHub-official, kept on major tags
- docker/*, aws-actions/*: vendor-official, pinned to exact patch versions
- peter-evans/*: pinned to a commit SHA with a version comment
```

When a change mixes in many major bumps, offer to split it: `--no-upgrade` for **one commit that
only corrects the pin form**, then the version upgrades in a separate commit. Keeping the
mechanical, behaviour-preserving diff apart from the one that can break things makes both review
and rollback easier.

Pushing and opening a pull request reach outside the repository, so unless you were explicitly
asked to, report the diff and get confirmation first.

## Traps

- **Don't pin an old version.** A floating major tag (`@v1`) can point at a commit from years ago.
  Real case: `softprops/action-gh-release@v1` is v0.1.15 from November 2022; the latest is v3.0.2.
  Swapping that for its SHA pins three-and-a-half-year-old code and calls it hardened. Pinning
  preserves "which code", so **decide which code you're preserving first.**
- **Write the full 40-character SHA.** Short SHAs can collide eventually, and some tooling can't
  resolve them.
- **Don't replace a first-party `@main` with a SHA.** Tracking the branch is the intended design;
  pinning it stops fixes in the shared action from propagating.
- **`uses: ./…` local references and `docker://` are out of scope.** The former lives in this
  repository, so there is nothing to pin.
- **Don't invent your own tier-3 comment format.** Stray from `# v1.2.3` and Dependabot and
  Renovate can no longer update it, so the SHA you pinned stays old forever.
- **Some repositories publish no major tag.** If `@v3` doesn't exist, use the full tag even in
  tier 1 (the script says so in its notes).
- **Actions in private repositories often have no tags at all.** If nothing resolves, hold and
  report it.
- **Never upgrade one half of a pair.** Per Step 4.6, hold when the counterpart is outside the
  repository. "No inputs were removed" is not proof of compatibility — some pairs break on
  agreements that never appear as an input name, like artifact digest verification.

## Out of scope

Tightening `permissions:`, revisiting `pull_request_target`, pinning `FROM` in a Dockerfile, and
pinning `container:` / `services:` images are not this skill's job. Point them out at the end of
your report if they look necessary, but don't change them — mixing those diffs in makes the change
unreviewable.
