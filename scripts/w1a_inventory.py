"""W1a inventory generator, repo B (plan-v10 s1, plan-v11 s1-s2). Frozen in commit 1.

    python3 scripts/w1a_inventory.py            rewrite tests/fixtures/w1a_inventory.jsonl
                                                (keeps existing dispositions, marks new lines UNCLASSIFIED)
    python3 scripts/w1a_inventory.py --check    print the match count and exit

scan() is shared with tests/test_w1a_inventory.py so the generator and the
test can never disagree about what a match is.
"""
import json
import re
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = REPO_ROOT / "tests/fixtures/w1a_inventory_config.json"
INVENTORY_PATH = REPO_ROOT / "tests/fixtures/w1a_inventory.jsonl"


def load_config():
    return json.loads(CONFIG_PATH.read_text(encoding="utf8"))


def compile_patterns(config):
    return [{**p, "re": re.compile(p["regex"], re.IGNORECASE)} for p in config["patterns"]]


def match_line(text, compiled):
    return [p["id"] for p in compiled if p["re"].search(text)]


def scan(repo_root=REPO_ROOT, config=None):
    """Every (file, line, line_text, pattern_id) match in git-tracked text files."""
    config = config or load_config()
    compiled = compile_patterns(config)
    exts = set(config["textExtensions"])
    out = subprocess.check_output(["git", "ls-files", "-z", "--", *config["scanRoots"]], cwd=repo_root)
    entries = []
    for file in sorted(f for f in out.decode("utf8").split("\0") if f):
        if any(file.startswith(x) for x in config["excludePrefixes"]):
            continue
        if Path(file).suffix.lower() not in exts:
            continue
        path = Path(repo_root) / file
        if not path.exists():
            continue
        raw = path.read_bytes()
        if b"\0" in raw:
            continue
        for i, line in enumerate(re.split(r"\r?\n", raw.decode("utf8", errors="replace"))):
            for pattern_id in match_line(line, compiled):
                entries.append({"file": file, "line": i + 1, "line_text": line.strip(), "pattern_id": pattern_id})
    return entries


def key_of(e):
    return (e["file"], e["line_text"], e["pattern_id"])


def read_inventory(path=INVENTORY_PATH):
    p = Path(path)
    if not p.exists():
        return []
    return [json.loads(x) for x in p.read_text(encoding="utf8").split("\n") if x]


def main():
    found = scan()
    if "--check" in sys.argv:
        print(f"matches: {len(found)}")
        return
    prior = {}
    for e in read_inventory():
        prior.setdefault(key_of(e), []).append(e)
    out = []
    for e in found:
        old = (prior.get(key_of(e)) or [None]).pop(0) if prior.get(key_of(e)) else None
        row = {**e, "disposition": (old or {}).get("disposition", "UNCLASSIFIED"), "reason": (old or {}).get("reason", "")}
        if old and old.get("change"):
            row["change"] = old["change"]
        out.append(row)
    INVENTORY_PATH.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in out) + "\n", encoding="utf8")
    n = sum(1 for r in out if r["disposition"] == "UNCLASSIFIED")
    print(f"wrote {len(out)} entries ({n} UNCLASSIFIED) to tests/fixtures/w1a_inventory.jsonl")


if __name__ == "__main__":
    main()
