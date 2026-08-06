"""Synthetic-fixture test for the 6 VERIFIABLE levers. No real data, no network. Run: python3 test_linkedin_citability.py"""
import csv, io, zipfile, tempfile, os
from pathlib import Path
import linkedin_citability as lc

BOLD_B = chr(0x1D5EF)  # Mathematical bold 'b' — the L8 leak

def make_zip(path):
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Date","ShareLink","ShareCommentary","SharedUrl","Visibility"])
    w.writerow(["2026-06-01 09:00:00","l1","Building with Claude Code and Convex taught me a lot about agents. "*20,"","PUBLIC"])
    w.writerow(["2026-06-08 09:00:00","l2",f"This is {BOLD_B}old fake formatting see http://example.com now","", "PUBLIC"])
    w.writerow(["2026-06-15 09:00:00","l3","","https://someones-post.com","PUBLIC"])  # reshare (empty commentary)
    w.writerow(["2026-06-22 09:00:00","l4","Original post about ADHD engineering systems","","PUBLIC"])
    with zipfile.ZipFile(path,"w") as zf:
        zf.writestr("Shares.csv", buf.getvalue())

def run():
    with tempfile.TemporaryDirectory() as d:
        zp = os.path.join(d,"export.zip"); make_zip(zp)
        data = lc.load_export(zp)
        assert len(data["shares"])==4, data["shares"]
        v = lc.score_verifiable(data)
        # L3: 1 empty-commentary reshare of 4 = 25%
        assert v["L3"]["reshare_rate_pct"]==25.0, v["L3"]
        # L8: row 2 leaks exactly 1 unicode char, 1 post affected
        assert v["L8"]["unicode_format_chars"]==1 and v["L8"]["posts_affected"]==1, v["L8"]
        assert "FAIL" in v["L8"]["verdict"], v["L8"]
        # L9: row2 (link in text) + row3 (shared_url) = 2
        assert v["L9"]["posts_with_links"]==2, v["L9"]
        # L4: 4 posts over 21 days -> ~5.3/4wk
        assert 5.0 <= v["L4"]["posts_per_4wk"] <= 5.7, v["L4"]
        # L6: entities detected (Claude Code, Convex, ADHD ...)
        assert v["L6"]["distinct_entities"]>=3, v["L6"]
        # L1: no articles in this fixture
        assert v["L1"]["articles"]==0 and "GAP" in v["L1"]["verdict"], v["L1"]
        print("L3 reshare%:", v["L3"]["reshare_rate_pct"])
        print("L8:", v["L8"]["verdict"])
        print("L9 link posts:", v["L9"]["posts_with_links"])
        print("L4 /4wk:", v["L4"]["posts_per_4wk"])
        print("L6 entities:", v["L6"]["distinct_entities"], v["L6"]["top"][:4])
        print("L1:", v["L1"]["verdict"])
        print("\nALL 6 VERIFIABLE LEVERS PASS ✓")

if __name__=="__main__":
    run()
