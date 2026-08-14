#!/usr/bin/env python3
"""Generate CHECKS.md, the single published list of every AVR check.

Every other surface (this repo's README, ai-visible-web-architecture,
chudi.dev/framework) must LINK to CHECKS.md rather than restate the list.
Restating is what produced five disagreeing taxonomies in the first place.

Two code sources, both read verbatim:
  1. citability.dev free scanner  -> lib/scan-checks.ts   (the live 18 checks)
  2. this repo's audit scripts    -> scripts/*.py         (the deep sections)

Output is deterministic: no timestamps, no run ids. A non-empty `git diff`
on CHECKS.md therefore means a check actually changed, which is the alarm.

Usage:
    python3 scripts/generate_checks_md.py [--citability-repo PATH] [--check]

    --check  exit 1 if CHECKS.md is stale instead of rewriting it (for CI)
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
DEFAULT_CITABILITY = Path.home() / "Projects" / "citability-dev"

AXIS_NAMES = {
    "V": "AI Visibility",
    "R": "AI Recommendability",
    "C": "AI Citability",
}


def die(msg: str) -> None:
    """Fail loudly. A partial CHECKS.md is worse than none."""
    print(f"ERROR: {msg}", file=sys.stderr)
    sys.exit(1)


def parse_live_scanner(scan_checks_ts: Path) -> list[dict]:
    """Parse the live free-scan registry out of citability-dev/lib/scan-checks.ts.

    Each check is a `checks.push({ ... })` block carrying name/slug/axis/evidence/why.
    """
    if not scan_checks_ts.is_file():
        die(f"live scanner source not found: {scan_checks_ts}")

    src = scan_checks_ts.read_text(encoding="utf-8")

    # The declared slug order is the authoritative ordering + count.
    slug_list = re.search(
        r"export const SCAN_CHECK_SLUGS\s*=\s*\[(.*?)\]\s*as const", src, re.S
    )
    if not slug_list:
        die("SCAN_CHECK_SLUGS not found in scan-checks.ts")
    declared = re.findall(r'"([a-z0-9_]+)"', slug_list.group(1))

    # Anchor on each `slug:` and read the neighbouring fields. Blocks are NOT
    # split on `})` because several `detail:` template literals contain that
    # exact sequence (e.g. `${b.status})`), which silently truncates the block.
    # Field order in every block is: name, slug, pass, detail, evidence, axis, why.
    found: dict[str, dict] = {}
    for m in re.finditer(r'slug:\s*"([a-z0-9_]+)"', src):
        slug = m.group(1)
        before, after = src[: m.start()], src[m.end() : m.end() + 2000]

        name = re.findall(r'name:\s*"([^"]+)"', before)
        axis = re.search(r'axis:\s*"([^"]+)"', after)
        evidence = re.search(r'evidence:\s*"([^"]+)"', after)
        why = re.search(r'why:\s*"([^"]+)"', after)
        if not (name and axis and evidence):
            continue
        found[slug] = {
            "slug": slug,
            "name": name[-1],  # nearest `name:` preceding this slug
            "axis": axis.group(1),
            "evidence": evidence.group(1),
            "why": why.group(1) if why else "",
        }

    # Tier assignment lives in a THIRD place in the same repo: lib/avr-status.ts
    # decides the AI-READY / FOUNDATION-READY verdict from it. A slug absent from
    # TIER_MAP is scored and shown but does not gate the verdict, which is a fact
    # worth publishing rather than leaving buried.
    tiers = parse_tier_map(scan_checks_ts.parent / "avr-status.ts")
    for c in found.values():
        c["tier"] = tiers.get(c["slug"])

    missing = [s for s in declared if s not in found]
    if missing:
        die(f"slugs declared in SCAN_CHECK_SLUGS but never pushed: {missing}")
    orphans = [s for s in found if s not in declared]
    if orphans:
        die(f"checks pushed but absent from SCAN_CHECK_SLUGS: {orphans}")

    return [found[s] for s in declared]


def parse_tier_map(avr_status_ts: Path) -> dict[str, int]:
    """Parse TIER_MAP out of citability-dev/lib/avr-status.ts."""
    if not avr_status_ts.is_file():
        die(f"tier map source not found: {avr_status_ts}")
    body = re.search(
        r"export const TIER_MAP:[^{]*\{(.*?)\n\}", avr_status_ts.read_text("utf-8"), re.S
    )
    if not body:
        die("TIER_MAP not found in avr-status.ts")
    return {k: int(v) for k, v in re.findall(r"^\s*([a-z0-9_]+):\s*(\d),", body.group(1), re.M)}


def parse_audit_scripts(scripts_dir: Path) -> tuple[dict[str, list[str]], list[dict]]:
    """Parse the deep-audit sections out of this repo's Python.

    Returns (numbered_checks_by_section, standalone_section_modules).
    Only checks that exist in code are returned. Nothing is inferred.
    """
    if not scripts_dir.is_dir():
        die(f"scripts dir not found: {scripts_dir}")

    numbered: dict[str, set[str]] = {}
    standalone: dict[str, dict] = {}

    for py in sorted(scripts_dir.glob("*.py")):
        text = py.read_text(encoding="utf-8", errors="replace")

        # Only files that DECLARE a section own checks. report_generator.py is a
        # renderer, and its --self-check fixture contains `"check": "..."` ids that
        # are not checks; harvesting them invented a 1.2_crawlability and a
        # 2.4_semantic_html that no audit runs.
        if re.search(r'"section"\s*:\s*"\d+_[a-z0-9_]+"', text):
            for check_id in re.findall(r'"check"\s*:\s*"(\d+\.\d+_[a-z0-9_]+)"', text):
                numbered.setdefault(check_id.split(".")[0], set()).add(check_id)

        # Two declaration styles, both read from code:
        #   dict literal   -> "section_id": "..."      (the section_*.py modules)
        #   module constant-> SECTION_ID = "..."       (the older scripts)
        sid = re.search(r'"section_id"\s*:\s*"([a-z0-9_]+)"', text) or re.search(
            r'^SECTION_ID\s*=\s*"([a-z0-9_]+)"', text, re.M
        )
        sname = re.search(r'"section_name"\s*:\s*"([^"]+)"', text) or re.search(
            r'^SECTION_NAME\s*=\s*"([^"]+)"', text, re.M
        )
        if sid and sname:
            if sid.group(1) in standalone:
                die(
                    f"duplicate section id {sid.group(1)!r} in {py.name} and "
                    f"{standalone[sid.group(1)]['file']}"
                )
            standalone[sid.group(1)] = {
                "id": sid.group(1),
                "name": sname.group(1),
                "file": py.name,
            }

    if not numbered:
        die("no numbered checks found in scripts/*.py")

    ordered = {k: sorted(v) for k, v in sorted(numbered.items())}
    return ordered, [standalone[k] for k in sorted(standalone)]


ACRONYMS = {"Seo": "SEO", "Ai": "AI", "Html": "HTML", "Json": "JSON", "Url": "URL"}


def titlecase(raw: str) -> str:
    """Title-case a snake_case identifier, keeping known acronyms upper."""
    return " ".join(ACRONYMS.get(w, w) for w in raw.replace("_", " ").title().split())


def section_titles(scripts_dir: Path) -> dict[str, str]:
    """Read the numbered section names from code, not from prose."""
    titles: dict[str, str] = {}
    for py in scripts_dir.glob("*.py"):
        text = py.read_text(encoding="utf-8", errors="replace")
        for sec in re.findall(r'"section"\s*:\s*"(\d+)_([a-z0-9_]+)"', text):
            titles[sec[0]] = titlecase(sec[1])
    return titles


def render(live: list[dict], numbered: dict, standalone: list[dict], titles: dict) -> str:
    out: list[str] = []
    w = out.append

    w("# AVR Checks")
    w("")
    w("<!-- GENERATED FILE. Do not edit by hand. -->")
    w("<!-- Regenerate: python3 scripts/generate_checks_md.py -->")
    w("")
    w("This is the only place the AVR check list is written down. Every other")
    w("surface links here. If a check is not on this page, it does not exist in")
    w("code, and no site may report a score for it.")
    w("")
    w("Two engines run AVR checks. They are listed separately because they are")
    w("separate programs, not two views of one program.")
    w("")

    # --- Engine 1 -----------------------------------------------------------
    verified = sum(1 for c in live if c["evidence"] == "verified")
    emerging = sum(1 for c in live if c["evidence"] == "emerging")
    w(f"## Engine 1: free scan ({len(live)} checks)")
    w("")
    w("Runs on citability.dev/scan. Source: `lib/scan-checks.ts` in the")
    w("citability-dev repository. Deterministic HTTP and HTML probes only, no")
    w("LLM calls, so every result is reproducible by anyone.")
    w("")
    w(f"{verified} verified, {emerging} emerging. Scored on three axes: "
      + ", ".join(f"{k} = {v}" for k, v in AXIS_NAMES.items()) + ".")
    w("")
    w("| # | Check | Slug | Tier | Axis | Evidence |")
    w("|---|---|---|---|---|---|")
    for i, c in enumerate(live, 1):
        w(f"| {i} | {c['name']} | `{c['slug']}` | {c['tier'] or 'none'} "
          f"| {c['axis']} | {c['evidence']} |")
    w("")
    untiered = [c["slug"] for c in live if not c["tier"]]
    w("Tier comes from `TIER_MAP` in `lib/avr-status.ts`, which is what decides the")
    w("NOT-READY / FOUNDATION-READY / INFRASTRUCTURE-READY / AI-READY verdict:")
    w("Tier 1 must all pass, then Tier 2 must all pass, then the citation score")
    w("must clear its threshold.")
    w("")
    w(f"{len(untiered)} checks carry no tier: "
      + ", ".join(f"`{s}`" for s in untiered) + ".")
    w("They are measured and reported but do not move the verdict. That is a")
    w("deliberate gap, not an oversight, and it is stated here so no report")
    w("implies otherwise.")
    w("")

    # --- Engine 2 -----------------------------------------------------------
    total_numbered = sum(len(v) for v in numbered.values())
    w(f"## Engine 2: deep audit ({total_numbered} numbered checks, "
      f"{len(standalone)} section modules)")
    w("")
    w("Runs from this repository's `scripts/`. Used for paid audits and for the")
    w("chudi.dev deploy gate.")
    w("")
    for sec, checks in numbered.items():
        title = titles.get(sec, f"Section {sec}")
        w(f"### Section {sec}: {title} ({len(checks)} checks)")
        w("")
        for cid in checks:
            num, _, slug = cid.partition("_")
            w(f"- `{num}` {titlecase(slug)}")
        w("")

    w(f"### Standalone section modules ({len(standalone)})")
    w("")
    w("Each runs independently and emits its own verdict. They are not folded")
    w("into the numbered sections above.")
    w("")
    w("| Section | Name | Script |")
    w("|---|---|---|")
    for s in standalone:
        w(f"| `{s['id']}` | {s['name']} | `scripts/{s['file']}` |")
    w("")

    # --- The rule -----------------------------------------------------------
    w("## Why this file exists")
    w("")
    w("Before this file, the check list was restated by hand in five places: this")
    w("repository's README and FRAMEWORK.md, the GitHub repository description,")
    w("the ai-visible-web-architecture repository, and the chudi.dev/framework")
    w("page. They disagreed on the number of sections (13 vs 8 vs 3), the number")
    w("of checks (14 vs 15 vs 18), and the framework version (v1.1.0 vs v1.2).")
    w("One page reported a passing score for three checks that had never been")
    w("written.")
    w("")
    w("A restated list drifts. A linked list cannot. Do not restate this list.")
    w("")

    return "\n".join(out) + "\n"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--citability-repo", type=Path, default=DEFAULT_CITABILITY)
    ap.add_argument("--check", action="store_true",
                    help="exit 1 if CHECKS.md is stale instead of rewriting")
    args = ap.parse_args()

    live = parse_live_scanner(args.citability_repo / "lib" / "scan-checks.ts")
    numbered, standalone = parse_audit_scripts(REPO / "scripts")
    titles = section_titles(REPO / "scripts")

    content = render(live, numbered, standalone, titles)
    target = REPO / "CHECKS.md"

    if args.check:
        current = target.read_text(encoding="utf-8") if target.is_file() else ""
        if current != content:
            die("CHECKS.md is stale. Run: python3 scripts/generate_checks_md.py")
        print("CHECKS.md is current.")
        return

    target.write_text(content, encoding="utf-8")
    print(f"Wrote {target} ({len(live)} live checks, "
          f"{sum(len(v) for v in numbered.values())} numbered, "
          f"{len(standalone)} section modules)")


if __name__ == "__main__":
    main()
