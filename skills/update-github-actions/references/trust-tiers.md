# Deciding the tier

Material for Step 2 of SKILL.md, where the script has raised `REVIEW` on a reference.
When in doubt, drop to tier 3 (commit SHA). Tier 3 is inconvenient, not dangerous.

## Contents

- [Decision flow](#decision-flow)
- [Investigating a publisher](#investigating-a-publisher)
- [What is not evidence](#what-is-not-evidence)
- [Orgs already classified](#orgs-already-classified)
- [Cases that split opinion](#cases-that-split-opinion)
- [The incidents behind this policy](#the-incidents-behind-this-policy)

## Decision flow

1. Is the owner `actions` or `github`? → **tier 1**
2. Is the owner your own organization (the owner of `origin`, or one you passed explicitly)?
   → **tier 1**
3. Is the owner **the provider of the product, service, or language runtime the action drives**
   (the relationship `docker/*` has to Docker, `aws-actions/*` to AWS, `astral-sh/*` to uv and
   ruff)? → **tier 2**
4. Otherwise → **tier 3**

Step 3 is about who owns the *product*, not who wrote the action. An action that drives Terraform
is tier 2 if the owner is `hashicorp`, and tier 3 if it's a convenient wrapper somebody else built.

## Investigating a publisher

```bash
gh api users/<owner> --jq '{type, name, blog, company, description}'
gh api repos/<owner>/<repo> --jq '{full_name, description, homepage, archived, fork, stargazers_count, pushed_at}'
gh api repos/<owner>/<repo>/releases/latest --jq '{tag_name, published_at, author: .author.login}'
```

What to look at:

- `type: User` means a personal account. Almost certainly tier 3.
- Does the org's `blog` or `description` point at the product's official domain? And even when the
  domain belongs to a vendor, separate "the vendor of the product" from "a company that makes
  GitHub Actions".
- `archived: true` deserves attention. An unmaintained action can still be pinned, but report that
  it is no longer maintained.
- Releases that stopped long ago, or a project that moves tags instead of cutting releases, means
  tag movement is routine there. Drop to tier 3.

## What is not evidence

- **A verified org domain (`is_verified`).** The compromised `tj-actions` org had
  `is_verified: true`.
- **The Marketplace "Verified creator" badge.** It attests to the publisher's identity, not to how
  they manage repository permissions or tags.
- **Star counts and download numbers.** The more popular an action is, the more a compromise pays
  off, and the more attractive a target it is. If anything this argues for tier 3.
- **"Everyone uses it."** Wide blast radius is not a safety property.

## Orgs already classified

The orgs the script treats as tier 2 (`VENDOR_OFFICIAL`), abbreviated:

`docker` / `aws-actions` / `azure` / `microsoft` / `google-github-actions` / `google` /
`hashicorp` / `astral-sh` / `pnpm` / `denoland` / `oven-sh` / `ruby` / `gradle` /
`golangci` / `goreleaser` / `sigstore` / `slackapi` / `cloudflare` / `supabase` /
`vercel` / `codecov` / `sonarsource` / `snyk` / `datadog` / `grafana` / `mongodb` /
`redis` / `pulumi` / `fastly` / `jetbrains` / `dart-lang` / `swift-actions` / `erlef` /
`rust-lang` / `elastic` / `helm` / `kubernetes-sigs` / `buildpacks`

This is a starting point, not a survey. Legitimate vendor orgs missing from it are common, so
adding to `VENDOR_OFFICIAL` in `scripts/resolve_actions.py` is expected. When you do, add a display
name to `VENDOR_LABEL` as well so the generated comment reads well (`aws-actions` → "AWS official").
The reverse doesn't hold either: being on the list is not automatically enough — see below.

## Cases that split opinion

| Example | Tier | Why |
|---------|------|-----|
| A small action under the `actions` org, like `actions/labeler` | 1 | Judge by org. Anything under GitHub's orgs is tier 1 |
| `github/codeql-action` | 1 | GitHub itself |
| `docker/login-action` | 2 | Docker, the company |
| `aws-actions/amazon-ecr-login` | 2 | AWS itself |
| `kubernetes-sigs/*` | 2 | An official subgroup of the Kubernetes project |
| `tj-actions/*`, `stefanzweifel/*`, `peter-evans/*` | 3 | Not product vendors. Run by individuals or communities |
| `softprops/action-gh-release` | 3 | Widely used, but a personal repository |
| A repository under a vendor org with `fork: true` | 3 | A fork's tags are managed separately from upstream. Different provenance |
| A fork under your own organization | 1 | It is under your organization's control |
| An action belonging to an external contractor's org | 3 | If you don't hold the permissions, it isn't first-party |

## The incidents behind this policy

- **`tj-actions/changed-files`, March 2025.** An attacker repointed several existing tags at a
  malicious commit. Consumers had changed nothing, yet the next run printed in-memory secrets into
  the workflow log. Every repository using the action was affected; only those pinned to a SHA
  were not.
- **`reviewdog/action-setup`, March 2025.** A linked case in the same window, spreading through a
  dependency of a dependency.

Two lessons: **famous does not mean safe**, and **a tag is not a unit of trust**. Tier 2 pins to a
patch version precisely to avoid stepping on a movable tag like `v3`, on the assumption that a
vendor moving a specific tag such as `v3.6.0` after publishing it is, in practice, unheard of.
Where that assumption looks shaky for a publisher, use tier 3.
