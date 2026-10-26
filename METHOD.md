# AVR method (v1, the method in use)

This file states what the AVR method does today. It binds v1 only. It does not define a new method. The machine-readable pins are in [method.json](method.json); the citability.dev app vendors a byte-identical copy and pins its sha256 in a test.

Other documents in this repository link here instead of restating the method.

## What v1 does today

- The readiness scan runs 12 tiered checks. Tier 1 holds https, robots, sitemap, canonical, meta_desc, headings and entity_authority. Tier 2 holds answer_first, schema, social_sharing, freshness and llms_txt. v1 still counts llms_txt and schema inside Tier 2.
- Four statuses, from the readiness checks: NOT-READY (any Tier 1 check fails), FOUNDATION-READY (Tier 1 all pass, at least one Tier 2 check fails), INFRASTRUCTURE-READY (Tier 1 and Tier 2 all pass, V-score missing or below the threshold), AI-READY (Tier 1 and Tier 2 all pass, V-score at or above the threshold). The threshold is 50 and is pinned in method.json.
- Engines: perplexity, claude, openai and gemini are live. `you` is a stub and is not reported.
- AVR reports Visibility, Recommendability and Citability (V, R, C) as three separate rates. It never merges them into a single figure.

## Citation matching rule (as it is today)

A page counts as cited only when an engine answer names a URL on the audited domain: `http` or `https`, with or without `www.`, followed by an optional path. Trailing sentence punctuation is stripped from the path, a trailing slash is removed (except for the root), and duplicates collapse to one path. A cited path is derived index metadata. It is not part of any receipt signature.

## Receipt bytes

A citation receipt's SHA-256 is computed over JSON.stringify of these ten fields in this order: tenant, receiptId, runId, query, model, answer, verdict, prevSha256, capturedAt, publicUrl. citedPaths is not hashed. A first receipt for a tenant has an empty prevSha256. Receipts already signed are never rewritten.

## Planned, not in use

The following is a plan only. No audit uses it today.

- Seven readiness gates: crawler access, indexability, HTTPS, canonical, server-rendered text, bot response codes, and AI rules in robots.txt.
- Every other check would be reported and not scored.
- Verdicts would carry a method version.
