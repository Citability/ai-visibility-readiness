"""W1a freeze check, repo B (plan-v11 s2). Frozen in commit 1.

    python3 scripts/w1a_freeze_check.py <commit1-sha>

Fails (exit 1) unless, comparing HEAD with commit 1:
  1. the config, inventory test, generator and this script are byte-identical;
  2. every (file, line_text, disposition) keep:* entry at HEAD already existed
     at commit 1. keep -> change is allowed; change -> keep and new keeps are not.
"""
import json
import subprocess
import sys

FROZEN = [
    "tests/fixtures/w1a_inventory_config.json",
    "tests/test_w1a_inventory.py",
    "scripts/w1a_inventory.py",
    "scripts/w1a_freeze_check.py",
]
INVENTORY = "tests/fixtures/w1a_inventory.jsonl"


def git(*a):
    return subprocess.check_output(["git", *a]).decode("utf8")


def keeps(text):
    rows = [json.loads(x) for x in text.split("\n") if x]
    return {(r["file"], r["line_text"], r["disposition"]) for r in rows if r["disposition"].startswith("keep:")}


def main():
    if len(sys.argv) < 2:
        print("usage: python3 scripts/w1a_freeze_check.py <commit1-sha>", file=sys.stderr)
        sys.exit(2)
    c1 = sys.argv[1]
    problems = []
    drift = git("diff", "--name-only", c1, "HEAD", "--", *FROZEN).strip()
    if drift:
        problems.append(f"frozen files changed since {c1}:\n  " + "\n  ".join(drift.split("\n")))
    base = keeps(git("show", f"{c1}:{INVENTORY}"))
    now = keeps(git("show", f"HEAD:{INVENTORY}"))
    for file, text, disp in sorted(now - base):
        problems.append(f"keep entry not present at commit 1 ({disp}): {file}: {text[:100]}")
    if problems:
        print(f"FREEZE CHECK FAILED against {c1}", file=sys.stderr)
        for p in problems:
            print(f"- {p}", file=sys.stderr)
        sys.exit(1)
    print(f"freeze check OK against {c1}: frozen files identical; {len(now)} keep entries at HEAD, all present at commit 1 ({len(base)})")


if __name__ == "__main__":
    main()
