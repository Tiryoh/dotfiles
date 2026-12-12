#!/usr/bin/env python3
"""Take stock of GitHub Actions references, plan updates, and apply them.

`plan`   scans workflows and composite actions, resolves each target ref through the gh API
         following the three-tier trust policy, and writes a JSON plan plus a table.
`notes`  gathers evidence for judging a major bump: passed `with:` keys that no longer exist
         upstream, plus release notes for majors and releases mentioning breaking changes.
`apply`  rewrites files exactly as the plan says, treating the plan as the source of truth.
`verify` reports policy violations and exits non-zero, so it can run in CI.

Classification is meant to be settled by a human or an LLM, so lines needing a decision are
marked needs_review instead of guessed at.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from typing import Any

# Orgs operated by GitHub itself; their major-tag hygiene can be trusted.
GITHUB_OFFICIAL = {"actions", "github"}

# Orgs run by the vendor of the product the action wraps.
# A verified org domain (is_verified) proves nothing: tj-actions was verified too.
VENDOR_OFFICIAL = {
    "docker", "aws-actions", "azure", "microsoft", "google-github-actions",
    "google", "hashicorp", "astral-sh", "pnpm", "denoland", "oven-sh",
    "ruby", "gradle", "golangci", "goreleaser", "sigstore", "slackapi",
    "cloudflare", "supabase", "vercel", "codecov", "sonarsource", "snyk",
    "datadog", "grafana", "mongodb", "redis", "pulumi", "fastly",
    "jetbrains", "dart-lang", "swift-actions", "erlef", "rust-lang",
    "elastic", "hetzner", "buildpacks", "helm", "kubernetes-sigs",
}

VENDOR_LABEL = {
    "aws-actions": "AWS", "azure": "Azure", "google-github-actions": "Google Cloud",
    "google": "Google", "hashicorp": "HashiCorp", "astral-sh": "Astral",
    "docker": "Docker", "denoland": "Deno", "oven-sh": "Bun", "pnpm": "pnpm",
    "ruby": "Ruby", "gradle": "Gradle", "golangci": "golangci-lint",
    "goreleaser": "GoReleaser", "sigstore": "Sigstore", "slackapi": "Slack",
    "cloudflare": "Cloudflare", "codecov": "Codecov", "sonarsource": "SonarSource",
    "datadog": "Datadog", "grafana": "Grafana", "mongodb": "MongoDB",
    "pulumi": "Pulumi", "jetbrains": "JetBrains", "dart-lang": "Dart",
    "rust-lang": "Rust", "elastic": "Elastic", "helm": "Helm",
    "microsoft": "Microsoft", "snyk": "Snyk", "redis": "Redis",
    "supabase": "Supabase", "vercel": "Vercel", "fastly": "Fastly",
}

TIER1, TIER2, TIER3 = "tier1-official", "tier2-vendor", "tier3-sha"

# Pairs where producer and consumer must agree on a format or protocol.
# Upgrading one side alone leaves compatibility unverifiable when the other lives elsewhere.
# Real case: download-artifact v8 makes a digest mismatch an error by default, and when the
# matching upload-artifact sits in a shared org action, only a CI run can tell you if it works.
# Values list the references that count as the counterpart. More than one is allowed because
# a single action (actions/cache) sometimes plays both roles.
PAIRS: dict[str, tuple[str, ...]] = {
    "actions/download-artifact": ("actions/upload-artifact",),
    "actions/upload-artifact": ("actions/download-artifact",),
    "actions/cache/restore": ("actions/cache/save", "actions/cache"),
    "actions/cache/save": ("actions/cache/restore", "actions/cache"),
    "actions/deploy-pages": ("actions/upload-pages-artifact",),
    "actions/upload-pages-artifact": ("actions/deploy-pages",),
}

USES_RE = re.compile(
    r"""^(?P<pre>\s*(?:-\s+)?uses:\s*)(?P<q>['"]?)(?P<ref>[^\s'"#]+)(?P<q2>['"]?)(?P<mid>[ \t]*)(?:\#(?P<comment>.*))?$"""
)
SEMVER_RE = re.compile(r"^v?(\d+)(?:\.(\d+))?(?:\.(\d+))?(?:[-+](?P<pre>.+))?$")
SHA_RE = re.compile(r"^[0-9a-f]{40}$")
# Exclude only what is clearly unrelated. Composite action dirs can be named anything, so
# excluding generic names like dist/build would miss .github/actions/build/action.yml.
SKIP_DIRS = {".git", "node_modules", "vendor", ".worktrees"}

# An explicit hold for a reference that cannot be upgraded. Canonical form is `hold: reason`,
# but prose is accepted too: ignoring a reason that is right there is how people end up
# deleting the reason itself. A marker with no reason does not count as a hold.
HOLD_MARK = re.compile(r"(hold|据え置き|据置き|pin-hold)", re.I)
HOLD_STRICT = re.compile(r"(?:hold|据え置き|据置き)\s*[:：]\s*(?P<why>.+)$", re.I)


def hold_reason(comment: str | None) -> str | None:
    """Extract the hold reason from a comment, or None when no reason is given."""
    if not comment or not HOLD_MARK.search(comment):
        return None
    m = HOLD_STRICT.search(comment)
    if m:
        return m.group("why").strip()
    # Prose like "held because ...": treat it as a reason when >=10 chars remain
    rest = comment.strip()
    return rest if len(HOLD_MARK.sub("", rest).strip(" 　()（）/、。:：")) >= 10 else None


def sh(cmd: list[str]) -> tuple[int, str]:
    p = subprocess.run(cmd, capture_output=True, text=True)
    return p.returncode, (p.stdout or p.stderr).strip()


_api_cache: dict[str, Any] = {}


def gh_api(path: str) -> Any:
    if path in _api_cache:
        return _api_cache[path]
    code, out = sh(["gh", "api", "-H", "Accept: application/vnd.github+json", path])
    val = None if code != 0 else json.loads(out)
    _api_cache[path] = val
    return val


def major_only_target(ref: str | None) -> bool:
    return bool(ref and re.match(r"^v?\d+$", ref))


def parse_semver(tag: str) -> tuple[int, int, int, str] | None:
    m = SEMVER_RE.match(tag.strip())
    if not m:
        return None
    return (int(m.group(1)), int(m.group(2) or 0), int(m.group(3) or 0), m.group("pre") or "")


def find_files(root: str) -> list[str]:
    out: list[str] = []
    wf = os.path.join(root, ".github", "workflows")
    if os.path.isdir(wf):
        for f in sorted(os.listdir(wf)):
            if f.endswith((".yml", ".yaml")):
                out.append(os.path.join(wf, f))
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for f in sorted(filenames):
            if f in ("action.yml", "action.yaml"):
                out.append(os.path.join(dirpath, f))
    return out


def detect_owner(root: str) -> str | None:
    code, out = sh(["git", "-C", root, "remote", "get-url", "origin"])
    if code != 0:
        return None
    m = re.search(r"[:/]([^/:]+)/[^/]+?(?:\.git)?$", out.strip())
    return m.group(1) if m else None


def repo_meta(owner: str, repo: str) -> dict[str, Any]:
    """Latest stable version plus whether a major alias tag exists, from tags and latest release."""
    tags = gh_api(f"repos/{owner}/{repo}/tags?per_page=100") or []
    names = {t["name"]: t["commit"]["sha"] for t in tags if isinstance(t, dict)}
    rel = gh_api(f"repos/{owner}/{repo}/releases/latest")
    rel_tag = rel.get("tag_name") if isinstance(rel, dict) else None

    candidates = []
    for name in list(names) + ([rel_tag] if rel_tag else []):
        sv = parse_semver(name)
        if sv and not sv[3]:  # skip pre-releases
            candidates.append((sv[:3], name))
    latest_full = None
    if candidates:
        # prefer three-component tags: the form that can be patch-pinned
        full = [c for c in candidates if re.match(r"^v?\d+\.\d+\.\d+$", c[1])]
        latest_full = max(full or candidates)[1]
    return {"tags": names, "release_tag": rel_tag, "latest": latest_full or rel_tag}


def version_tag_for_sha(meta: dict[str, Any], sha: str, fallback: str) -> str:
    """The most specific version tag on that SHA; exposes what a floating tag really points at."""
    same = [name for name, s2 in meta["tags"].items()
            if s2 == sha and re.match(r"^v?\d+\.\d+\.\d+$", name)]
    if same:
        return max(same, key=lambda n: [int(x) for x in re.findall(r"\d+", n)])
    return fallback


def latest_in_major(meta: dict[str, Any], major: int) -> str | None:
    """Newest patch inside the same major, for fixing the pin form without changing behaviour."""
    cand = [n for n in meta["tags"]
            if re.match(r"^v?\d+\.\d+\.\d+$", n) and (parse_semver(n) or (None,))[0] == major]
    if not cand:
        return None
    return max(cand, key=lambda n: [int(x) for x in re.findall(r"\d+", n)])


def sha_for(owner: str, repo: str, tag: str, meta: dict[str, Any]) -> str | None:
    if tag in meta["tags"]:
        return meta["tags"][tag]
    c = gh_api(f"repos/{owner}/{repo}/commits/{tag}")
    return c.get("sha") if isinstance(c, dict) else None


def classify(owner: str, first_party: set[str]) -> tuple[str, str, bool]:
    """Return (tier, rationale, needs_review). Unknown owners fall to the strictest tier."""
    low = owner.lower()
    if low in GITHUB_OFFICIAL:
        return TIER1, "GitHub org", False
    if low in {o.lower() for o in first_party}:
        return TIER1, "first-party", False
    if low in VENDOR_OFFICIAL:
        return TIER2, "the product vendor org", False
    o = gh_api(f"users/{owner}")
    kind = o.get("type") if isinstance(o, dict) else None
    if kind == "Organization":
        return TIER3, "unknown org (vendor or not? needs a decision)", True
    return TIER3, "individual or community", False


def comment_for(tier: str, owner: str, target_tag: str | None, lang: str) -> str:
    ja = lang == "ja"
    if tier == TIER1:
        if owner.lower() in GITHUB_OFFICIAL:
            return "GitHub公式" if ja else "GitHub official"
        return f"{owner}自組織" if ja else f"{owner} first-party"
    if tier == TIER2:
        label = VENDOR_LABEL.get(owner.lower(), owner)
        return f"{label}公式" if ja else f"{label} official"
    return target_tag or ""


def detect_lang(paths: list[str], root: str) -> str:
    """Decide comment language per repository; per file the wording drifts."""
    blob = []
    for path in paths:
        try:
            blob.append(open(path, encoding="utf-8").read())
        except OSError:
            pass
    code, out = sh(["git", "-C", root, "log", "-30", "--format=%s"])
    if code == 0:
        blob.append(out)
    return "ja" if re.search(r"[぀-ヿ一-鿿]", "\n".join(blob)) else "en"


def present_action_paths(files: list[str]) -> set[str]:
    """Action paths referenced anywhere in the repo, used to find the counterpart of a pair."""
    found = set()
    for path in files:
        for line in open(path, encoding="utf-8").read().splitlines():
            m = USES_RE.match(line)
            if not m:
                continue
            raw = m.group("ref")
            if raw.startswith(("./", "docker://")):
                continue
            found.add(raw.rsplit("@", 1)[0] if "@" in raw else raw)
    return found


def held_action_paths(files: list[str]) -> set[str]:
    """Action paths held with a reason, used to carry a hold over to the other side of a pair."""
    found = set()
    for path in files:
        for line in open(path, encoding="utf-8").read().splitlines():
            m = USES_RE.match(line)
            if not m or "@" not in m.group("ref"):
                continue
            if hold_reason((m.group("comment") or "").strip() or None):
                found.add(m.group("ref").rsplit("@", 1)[0])
    return found


def build_plan(root: str, first_party: set[str], upgrade: bool, lang_opt: str) -> list[dict]:
    entries: list[dict] = []
    files = find_files(root)
    present = present_action_paths(files)
    held_paths = held_action_paths(files)
    lang = lang_opt if lang_opt != "auto" else detect_lang(files, root)
    for path in files:
        with open(path, encoding="utf-8") as f:
            lines = f.read().splitlines()
        for i, line in enumerate(lines, start=1):
            m = USES_RE.match(line)
            if not m:
                continue
            raw = m.group("ref")
            rel = os.path.relpath(path, root)
            if raw.startswith("./") or raw.startswith("docker://"):
                continue
            if "@" not in raw:
                entries.append({
                    "file": rel, "line": i, "line_text": line, "uses": raw,
                    "tier": None, "tier_reason": "no ref given", "needs_review": True,
                    "change": "manual", "target_ref": None, "target_comment": None,
                })
                continue
            target_path, cur_ref = raw.rsplit("@", 1)
            parts = target_path.split("/")
            if len(parts) < 2:
                continue
            owner, repo = parts[0], parts[1]
            subpath = "/".join(parts[2:])
            cur_comment = (m.group("comment") or "").strip() or None

            held = hold_reason(cur_comment)
            tier, reason, needs_review = classify(owner, first_party)
            meta = repo_meta(owner, repo)
            latest = meta["latest"]

            cur_sv = parse_semver(cur_ref)
            is_sha = bool(SHA_RE.match(cur_ref))
            is_branch = not cur_sv and not is_sha
            if upgrade:
                base_tag = latest
            elif cur_sv:
                base_tag = latest_in_major(meta, cur_sv[0]) or cur_ref
            elif is_sha:
                base_tag = cur_comment or latest
            else:
                base_tag = latest
            base_sv = parse_semver(base_tag or "") if base_tag else None

            note, target_ref, target_comment = [], None, None
            candidates = PAIRS.get(target_path, ())
            partner = candidates[0] if candidates else None
            ja = lang == "ja"
            pair_held = None
            if not held and candidates:
                held_partners = [c for c in candidates if c in held_paths]
                if not any(c in present for c in candidates):
                    # Counterpart is outside the repo: upgrading pushes verification elsewhere.
                    names = " / ".join(candidates)
                    pair_held = (f"対の {names} がこのリポジトリ内に無く互換性を確認できない"
                                 if ja else
                                 f"counterpart {names} lives outside this repo; compatibility unverified")
                elif held_partners:
                    # Upgrading this side while the counterpart is held would split the pair
                    names = " / ".join(held_partners)
                    pair_held = (f"対の {names} が据え置き中のため揃える"
                                 if ja else
                                 f"counterpart {names} is held; kept in step with it")
            if pair_held:
                held = pair_held
                if not cur_comment:
                    cur_comment = f"{comment_for(tier, owner, cur_ref, lang)} / hold: {held}"
                elif not HOLD_MARK.search(cur_comment):
                    cur_comment = f"{cur_comment} / hold: {held}"
                pair_note = True
            else:
                pair_note = False
            if held:
                # A line held with a reason is out of policy evaluation, not re-litigated
                entries.append({
                    "file": rel, "line": i, "line_text": line, "uses": raw,
                    "action_path": target_path,
                    # rewrite only to add the comment; the version stays put
                    "target_uses": (f"{target_path}@{cur_ref}" if pair_note else None),
                    "pair_partner": partner if pair_note else None,
                    "owner": owner, "repo": repo, "subpath": subpath,
                    "current_ref": cur_ref, "current_comment": cur_comment,
                    "tier": tier, "tier_reason": reason, "latest_tag": latest,
                    "target_ref": (cur_ref if pair_note else None),
                    "target_comment": (cur_comment if pair_note else None),
                    "target_version": cur_ref,
                    "change": ("comment" if pair_note else "none"),
                    "needs_review": bool(pair_note and (is_sha and len(cur_ref) != 40)),
                    "held": True,
                    "hold_reason": held, "stale": False,
                    "first_time_pin": False,
                    "notes": [f"held: {held} (latest is {latest})"],
                    "release_url": f"https://github.com/{owner}/{repo}/releases",
                })
                continue
            if tier == TIER1 and is_branch and owner.lower() not in GITHUB_OFFICIAL:
                # First-party deliberately tracking a branch; the policy leaves it alone.
                # GitHub's own dev branches can change incompatibly, so they fall through to a major tag.
                target_ref, target_comment = cur_ref, comment_for(tier, owner, None, lang)
                note.append("keeping branch tracking")
            elif tier == TIER1:
                major = f"v{base_sv[0]}" if base_sv else None
                if major and (major in meta["tags"] or f"{base_sv[0]}" in meta["tags"]):
                    target_ref = major if major in meta["tags"] else f"{base_sv[0]}"
                else:
                    target_ref = base_tag
                    note.append("no major alias tag, using the full tag")
                target_comment = comment_for(tier, owner, None, lang)
            elif tier == TIER2:
                target_ref = base_tag
                if base_tag and not re.match(r"^v?\d+\.\d+\.\d+$", base_tag):
                    note.append("no patch-level tag available (needs a look)")
                    needs_review = True
                target_comment = comment_for(tier, owner, None, lang)
            else:
                tag = base_tag
                sha = sha_for(owner, repo, tag, meta) if tag else None
                if sha:
                    real = version_tag_for_sha(meta, sha, tag)
                    if real != tag:
                        note.append(f"{tag} actually points at {real}")
                    target_ref, target_comment = sha, comment_for(tier, owner, real, lang)
                else:
                    note.append("could not resolve a SHA from the tag")
                    needs_review = True

            if target_ref is None:
                note.append("no release or tag resolved; needs manual handling")
                needs_review = True

            change = "none"
            # A SHA pin carries no version in the ref, so the `# vX.Y.Z` comment stands in for it
            cur_ver = cur_sv or (parse_semver(cur_comment) if is_sha and cur_comment else None)
            if target_ref and target_ref != cur_ref:
                if is_sha or (cur_sv and base_sv and cur_sv[:3] != base_sv[:3]):
                    tsv = base_sv
                    if cur_ver and tsv:
                        change = ("major" if tsv[0] != cur_ver[0]
                                  else "minor" if tsv[1] != cur_ver[1]
                                  else "patch" if tsv[2] != cur_ver[2] else "repin")
                    else:
                        change = "repin"
                else:
                    change = "repin"
            elif (target_comment or "") != (cur_comment or ""):
                change = "comment"

            if cur_comment and not re.match(r"^v?\d", cur_comment) and not re.search(
                    r"(公式|自組織|official|first-party)", cur_comment):
                note.append(f"this would overwrite the existing comment: '{cur_comment}'")
                needs_review = True

            latest_sv = parse_semver(latest or "")
            pinned_ver = None
            if tier == TIER3:
                pinned_ver = parse_semver((target_comment or "").strip())
            elif target_ref:
                pinned_ver = parse_semver(target_ref)
            stale = False
            if latest_sv and pinned_ver and not (tier == TIER1 and is_branch):
                depth = 1 if (tier == TIER1 and major_only_target(target_ref)) else 3
                stale = pinned_ver[:depth] != latest_sv[:depth]
            target_version = ((target_comment or "").strip() if tier == TIER3 else target_ref)
            if stale:
                note.append(f"latest is {latest} (about to pin a stale version)")

            loose_before = is_branch or bool(cur_sv and cur_sv[1] == 0 and cur_sv[2] == 0
                                             and not re.match(r"^v?\d+\.\d+", cur_ref))
            tight_after = bool(target_ref and (SHA_RE.match(target_ref)
                                               or re.match(r"^v?\d+\.\d+\.\d+$", target_ref)))
            first_time_pin = bool(loose_before and tight_after and tier in (TIER2, TIER3))

            entries.append({
                "file": rel, "line": i, "line_text": line, "uses": raw,
                "action_path": target_path,
                "target_uses": f"{target_path}@{target_ref}" if target_ref else None,
                "first_time_pin": first_time_pin, "stale": stale,
                "target_version": target_version,
                "owner": owner, "repo": repo, "subpath": subpath,
                "current_ref": cur_ref, "current_comment": cur_comment,
                "tier": tier, "tier_reason": reason,
                "latest_tag": latest, "target_ref": target_ref,
                "target_comment": target_comment, "change": change,
                "needs_review": needs_review, "notes": note,
                "release_url": f"https://github.com/{owner}/{repo}/releases",
            })
    return entries


def render_table(entries: list[dict]) -> str:
    rows = [("FILE:LINE", "USES", "TIER", "CURRENT", "TARGET", "CHANGE", "!")]
    for e in entries:
        tgt = e.get("target_ref") or "-"
        if len(tgt) == 40:
            tgt = tgt[:12] + "…"
        rows.append((
            f"{e['file']}:{e['line']}",
            (f"{e.get('owner','?')}/{e.get('repo','?')}" + ("/…" if e.get("subpath") else "")),
            (e.get("tier") or "?").replace("tier", "T").split("-")[0],
            str(e.get("current_ref") or "-")[:20],
            f"{tgt}" + (f"  # {e['target_comment']}" if e.get("target_comment") else ""),
            e.get("change", "?"),
            ("STALE " if e.get("stale") else "") + ("REVIEW" if e.get("needs_review") else ""),
        ))
    w = [max(len(r[i]) for r in rows) for i in range(len(rows[0]))]
    out = []
    for n, r in enumerate(rows):
        out.append("  ".join(c.ljust(w[i]) for i, c in enumerate(r)).rstrip())
        if n == 0:
            out.append("  ".join("-" * w[i] for i in range(len(w))))
    return "\n".join(out)


def cmd_plan(args: argparse.Namespace) -> int:
    first_party = set(args.first_party or [])
    if not args.no_auto_first_party:
        owner = detect_owner(args.root)
        if owner:
            first_party.add(owner)
    entries = build_plan(args.root, first_party, not args.no_upgrade, args.lang)
    plan = {
        "root": os.path.abspath(args.root),
        "first_party": sorted(first_party),
        "upgrade": not args.no_upgrade,
        "entries": entries,
    }
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(plan, f, ensure_ascii=False, indent=2)
    print(render_table(entries))
    changed = [e for e in entries if e.get("change") not in ("none", None)]
    review = [e for e in entries if e.get("needs_review")]
    pins = [e for e in entries if e.get("first_time_pin")]
    kinds: dict[str, int] = {}
    for e in changed:
        kinds[e["change"]] = kinds.get(e["change"], 0) + 1
    print(f"\n{len(entries)} references / {len(changed)} to change / {len(review)} need review")
    print("by kind: " + (", ".join(f"{k}={v}" for k, v in sorted(kinds.items())) or "(none)"))
    print(f"first-time pins (major-only -> patch/SHA): {len(pins)}"
          + ("  <- say in the commit and PR that this is supply-chain hardening" if pins else ""))
    held = [e for e in entries if e.get("held")]
    pairs = [e for e in held if e.get("pair_partner")]
    if pairs:
        print(f"\nheld because the pair counterpart is outside this repo: {len(pairs)}"
              " (upgrading one side pushes compatibility checks into another repo)")
        for e in pairs:
            print(f"  - {e['owner']}/{e['repo']}@{e['current_ref']} <- no {e['pair_partner']} here"
                  f" / latest {e.get('latest_tag')}")
    if held:
        print(f"\nheld with a reason: {len(held)} (excluded from policy evaluation)")
        for e in held:
            print(f"  - {e['owner']}/{e['repo']}@{e['current_ref']}: {e['hold_reason']}"
                  f" / latest {e.get('latest_tag')}")
    stale = [e for e in entries if e.get("stale")]
    if stale:
        print(f"\n[!] {len(stale)} reference(s) are about to be pinned at a stale version."
              " Pinning a stale version pins its known vulnerabilities."
              " If you cannot write down why not to upgrade, upgrade:")
        for e in stale:
            print(f"  - {e['owner']}/{e['repo']}: "
                  f"{e.get('target_version') or e.get('target_ref') or '?'} -> latest {e.get('latest_tag')}")
    print(f"treated as first-party: {', '.join(plan['first_party']) or '(none)'}")
    print(f"plan: {args.out}")
    return 0


def cmd_apply(args: argparse.Namespace) -> int:
    with open(args.plan, encoding="utf-8") as f:
        plan = json.load(f)
    root = plan["root"]
    by_file: dict[str, list[dict]] = {}
    for e in plan["entries"]:
        if not e.get("target_uses"):
            continue
        by_file.setdefault(e["file"], []).append(e)

    applied, skipped = 0, []
    for rel, items in by_file.items():
        path = os.path.join(root, rel)
        with open(path, encoding="utf-8") as f:
            lines = f.read().splitlines(keepends=True)
        for e in items:
            idx = e["line"] - 1
            if idx >= len(lines) or lines[idx].rstrip("\r\n") != e["line_text"]:
                skipped.append(f"{rel}:{e['line']} skipped: the line changed since the plan")
                continue
            m = USES_RE.match(e["line_text"])
            q = m.group("q") or ""
            newline = f"{m.group('pre')}{q}{e['target_uses']}{q}"
            if e.get("target_comment"):
                newline += f" # {e['target_comment']}"
            eol = lines[idx][len(lines[idx].rstrip("\r\n")):]
            if newline == e["line_text"]:
                continue
            lines[idx] = newline + eol
            applied += 1
        with open(path, "w", encoding="utf-8") as f:
            f.write("".join(lines))
    print(f"updated {applied} line(s)")
    for s in skipped:
        print(f"warning: {s}")
    return 0



# --- gathering evidence for breaking-change review ---------------------------

def gh_content(owner: str, repo: str, path: str, ref: str) -> str | None:
    d = gh_api(f"repos/{owner}/{repo}/contents/{path}?ref={ref}")
    if isinstance(d, dict) and d.get("content"):
        import base64
        return base64.b64decode(d["content"]).decode("utf-8", "replace")
    return None


def declared_inputs(owner: str, repo: str, subpath: str, ref: str) -> dict[str, bool] | None:
    """Input names that version accepts, mapped to whether required. None when unreadable."""
    try:
        import yaml
    except ImportError:
        return None
    if subpath.endswith((".yml", ".yaml")):
        cands, key = [subpath], "workflow_call"
    else:
        base = (subpath + "/") if subpath else ""
        cands, key = [base + "action.yml", base + "action.yaml"], None
    for c in cands:
        text = gh_content(owner, repo, c, ref)
        if not text:
            continue
        try:
            doc = yaml.safe_load(text) or {}
        except Exception:
            return None
        if key:
            on = doc.get("on") or doc.get(True) or {}
            ins = ((on.get("workflow_call") or {}).get("inputs")) or {}
        else:
            ins = doc.get("inputs") or {}
        return {k: bool((v or {}).get("required")) if isinstance(v, dict) else False
                for k, v in ins.items()}
    return None


def passed_inputs(path: str, line_no: int) -> list[str]:
    """The with: keys the step actually passes, read textually rather than through YAML."""
    lines = open(path, encoding="utf-8").read().splitlines()
    if line_no > len(lines):
        return []
    step_indent = len(lines[line_no - 1]) - len(lines[line_no - 1].lstrip())
    keys: list[str] = []
    in_with, key_indent = False, None
    for ln in lines[line_no:]:
        if not ln.strip():
            continue
        ind = len(ln) - len(ln.lstrip())
        if ind < step_indent or (ind == step_indent and ln.lstrip().startswith("- ")):
            break
        stripped = ln.strip()
        if not in_with:
            if re.match(r"^with:\s*$", stripped):
                in_with = True
            continue
        if key_indent is None:
            key_indent = ind
        if ind < key_indent:
            break
        if ind == key_indent:
            m = re.match(r"^([A-Za-z0-9_.\-]+)\s*:", stripped)
            if m:
                keys.append(m.group(1))
    return keys


BREAKING_RE = re.compile(r"break(ing)?|非互換|破壊的|no longer|removed|migration", re.I)


def releases_between(owner: str, repo: str, from_major: int | None, to_tag: str,
                     only_significant: bool = True) -> list[dict]:
    """Only releases that matter: majors, plus any that mention a breaking change."""
    rels = gh_api(f"repos/{owner}/{repo}/releases?per_page=100") or []
    to_sv = parse_semver(to_tag) or (99, 0, 0, "")
    out = []
    for r in rels:
        if not isinstance(r, dict) or r.get("draft") or r.get("prerelease"):
            continue
        sv = parse_semver(r.get("tag_name") or "")
        if not sv or sv[3]:
            continue
        if from_major is not None and sv[0] <= from_major:
            continue
        if sv[0] > to_sv[0]:
            continue
        body = r.get("body") or ""
        significant = (sv[1] == 0 and sv[2] == 0) or bool(BREAKING_RE.search(body))
        if only_significant and not significant:
            continue
        out.append({"tag": r["tag_name"], "name": r.get("name") or "", "body": body,
                    "why": "major" if (sv[1] == 0 and sv[2] == 0) else "mentions breaking"})
    return sorted(out, key=lambda r: [int(x) for x in re.findall(r"\d+", r["tag"])])


def cmd_notes(args: argparse.Namespace) -> int:
    with open(args.plan, encoding="utf-8") as f:
        plan = json.load(f)
    root = plan["root"]
    targets = [e for e in plan["entries"]
               if e.get("change") == "major" or (args.all and e.get("change") not in ("none", None))]
    if not targets:
        print("No major bumps.")
        return 0
    for e in targets:
        owner, repo, sub = e["owner"], e["repo"], e.get("subpath", "")
        cur, tgt = e["current_ref"], e.get("target_ref")
        tgt_tag = (e.get("target_comment") or tgt) if SHA_RE.match(tgt or "") else tgt
        print("=" * 78)
        print(f"{owner}/{repo}{('/' + sub) if sub else ''}  {cur} → {tgt_tag}"
              f"   ({e['file']}:{e['line']})")
        passed = passed_inputs(os.path.join(root, e["file"]), e["line"])
        print(f"with: keys passed: {', '.join(passed) if passed else '(none)'}")
        old = declared_inputs(owner, repo, sub, cur)
        new = declared_inputs(owner, repo, sub, tgt_tag or cur)
        if new is None:
            print("input comparison: could not read the new version (check by hand)")
        else:
            gone = [k for k in passed if k not in new]
            print(f"[!] passed but gone in the new version: {', '.join(gone) if gone else '(none)'}")
            req = [k for k, v in new.items() if v and k not in passed]
            print(f"[!] now required but not passed: {', '.join(req) if req else '(none)'}")
            if old:
                removed = [k for k in old if k not in new]
                added = [k for k in new if k not in old]
                print(f"(fyi) inputs removed: {', '.join(removed) or 'none'}")
                print(f"(fyi) inputs added: {', '.join(added) or 'none'}")
        cur_sv = parse_semver(cur)
        rels = releases_between(owner, repo, cur_sv[0] if cur_sv else None, tgt_tag or "",
                                only_significant=not args.all_releases)
        if not rels:
            print("no major releases and none mentioning a breaking change")
        for r in rels:
            body = re.sub(r"\n{3,}", "\n\n", r["body"]).strip()
            print(f"\n--- {r['tag']} [{r.get('why', '')}] {r['name']}".rstrip())
            print(body[:args.max_body] + ("…" if len(body) > args.max_body else ""))
        print()
    return 0


# --- verification ------------------------------------------------------------

def git_diff_touches_only_uses(root: str, base: str | None) -> list[str]:
    cmd = ["git", "-C", root, "diff", "--unified=0"]
    if base:
        cmd.append(base)
    code, out = sh(cmd)
    if code != 0:
        return [f"cannot run git diff: {out}"]
    bad = []
    for line in out.splitlines():
        if line.startswith(("+++", "---", "@@")) or not line[:1] in ("+", "-"):
            continue
        if "uses:" not in line:
            bad.append(line.strip())
    return bad


def cmd_verify(args: argparse.Namespace) -> int:
    first_party = set(args.first_party or [])
    if not args.no_auto_first_party:
        owner = detect_owner(args.root)
        if owner:
            first_party.add(owner)
    entries = build_plan(args.root, first_party, True, args.lang)
    viol, notes_only = [], []
    held = [e for e in entries if e.get("held")]
    for e in entries:
        if e.get("held"):
            continue
        why, info = [], []
        if e.get("stale"):
            why.append(f"stale version (latest {e.get('latest_tag')})")
        if e.get("change") not in ("none", None):
            why.append(f"does not match the policy [{e['change']}] -> {e.get('target_uses')}"
                       + (f" # {e['target_comment']}" if e.get("target_comment") else ""))
        elif not e.get("target_ref"):
            # Passing an unresolved line makes a broken API indistinguishable from a clean verify
            why.append("target ref could not be resolved (check gh auth, rate limits, network)")
        if e.get("needs_review"):
            detail = "; ".join(e.get("notes") or []) or e.get("tier_reason", "")
            # Already in the policy form, so the judgment shows in the form: informational only
            (info if not why else why).append(f"needs a decision: {detail}")
        if why:
            viol.append((e, why))
        elif info:
            notes_only.append((e, info))
    for e, why in viol:
        print(f"{e['file']}:{e['line']} {e.get('uses')}")
        for w in why:
            print(f"    - {w}")
    for e, info in notes_only:
        print(f"{e['file']}:{e['line']} {e.get('uses')}")
        for w in info:
            print(f"    - fyi (policy already satisfied): {w}")
    for e in held:
        print(f"{e['file']}:{e['line']} {e.get('uses')}")
        print(f"    - held (not counted as a violation): {e['hold_reason']} / latest {e.get('latest_tag')}")
    extra = git_diff_touches_only_uses(args.root, args.base) if args.git else []
    for line in extra:
        print(f"change outside a uses: line: {line}")
    print(f"\n{len(entries)} references / {len(viol)} violation(s) / {len(held)} held with a reason"
          + (f" / {len(extra)} line(s) changed outside uses:" if args.git else ""))
    return 1 if (viol or extra) else 0


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)

    pl = sub.add_parser("plan", help="take stock and build an update plan")
    pl.add_argument("--root", default=".")
    pl.add_argument("-o", "--out", default="actions-plan.json")
    pl.add_argument("--first-party", nargs="*", help="owners to treat as first-party (default: the owner of origin)")
    pl.add_argument("--no-auto-first-party", action="store_true")
    pl.add_argument("--no-upgrade", action="store_true",
                    help="fix only the pin form without upgrading. Use this only when behaviour must not "
                         "change, since pinning a stale version pins its known vulnerabilities")
    pl.add_argument("--lang", default="auto", choices=["auto", "ja", "en"], help="language of the comments written into the workflows")
    pl.set_defaults(func=cmd_plan)

    ap = sub.add_parser("apply", help="rewrite the files exactly as the plan says")
    ap.add_argument("--plan", default="actions-plan.json")
    ap.set_defaults(func=cmd_apply)

    nt = sub.add_parser("notes", help="gather breaking-change evidence for major bumps")
    nt.add_argument("--plan", default="actions-plan.json")
    nt.add_argument("--all", action="store_true", help="include non-major updates as well")
    nt.add_argument("--all-releases", action="store_true",
                    help="show every intervening patch release (default: majors and breaking only)")
    nt.add_argument("--max-body", type=int, default=1200, help="max characters of release-note body to print")
    nt.set_defaults(func=cmd_notes)

    vf = sub.add_parser("verify", help="check for remaining policy violations (exit code 1 when any)")
    vf.add_argument("--root", default=".")
    vf.add_argument("--first-party", nargs="*")
    vf.add_argument("--no-auto-first-party", action="store_true")
    vf.add_argument("--lang", default="auto", choices=["auto", "ja", "en"])
    vf.add_argument("--git", action="store_true", help="also check that git diff touches nothing but uses: lines")
    vf.add_argument("--base", help="ref to compare against (default: working tree vs HEAD)")
    vf.set_defaults(func=cmd_verify)

    args = p.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
