# Study protocol: per-schema-type AI citation rates

Status: DESIGNED, not run (gated on API budget + credit replenishment). Authored 2026-06-02.

## Why this exists

The citability.dev `schema-markup-ai-actually-uses` post publishes a per-schema-type
citation-rate table (FAQPage 71%, HowTo 66%, ... BreadcrumbList 12%). Those numbers are
the operator's directional estimates with no measured backing. Only the *direction* is
externally verified (AirOps "Fan-Out Effect": JSON-LD pages cited 38.5% vs 32% without,
a modest +6.5pp lift; schema correlates with citation, does not directly cause it). This
protocol is how to replace the estimates with measured numbers.

## The confound (read first)

Schema type is entangled with content type: FAQPage pages ARE question-answer content;
BreadcrumbList is navigation. So "FAQPage cited more" may be because Q&A content is more
citable, not because of the markup. The AirOps result (correlation, not causation) is the
honest ceiling for an observational design. A causal claim requires a within-page A/B
(same page, schema toggled), which only the operator's own pages allow.

## Method (measurement already exists)

`scripts/citation_auto.py` measures whether a TARGET appears as a cited source across ~20
real queries on OpenAI (gpt-4.1 + web_search) and Perplexity (sonar). Adapt it from
domain-level to PAGE-level: target a specific URL, generate ~15 topic queries the page
should answer, count cited appearances. Output already includes a 95% Wilson CI.

Cost: 20 queries x 2 engines. n=20 gives a CI roughly +/- 18pp at a
5% rate (see the real Ahrefs audit: 5%, CI [0.9, 23.6]). Tight CIs need large n.

## Three options

| Option | Design | n | Confound | Verdict |
|---|---|---|---|---|
| 1. Observational | 30 web pages per schema type, dominant-schema-detected, measured per page | ~180 pages (6 types) | NOT controlled | Real per-type *correlation*, wide CIs |
| 2. Within-page A/B | 20 operator pages, measure, toggle schema, re-measure in ~3 weeks | 20 pages x2 | Controlled (causal) | True causal lift, but only 1-2 schema types, small n |
| 3. Pilot | 5 pages x 3 types | 15 | NOT controlled | Validates the harness + directional only |

## Sampling (Option 1, the crux)

1. For each schema type, collect 30 URLs whose dominant structured-data type is that type
   (validate via Google Rich Results Test / a JSON-LD parser; reject pages carrying many types).
2. Stratify by rough authority band so types are not confounded by DA (e.g., equal counts
   of high/mid/low DA per type).
3. Generate 15 on-topic queries per page (the page should be a legitimate answer).
4. Run `citation_auto.py` (page mode) per URL; record cited/not + platform.
5. Aggregate citation rate per schema type with Wilson 95% CIs; report n and CI for every row.

## Honest reporting rules

- Every per-type number ships with its n and 95% CI. No bare percentages.
- State it is observational correlation, not causal (per the confound + AirOps).
- If a type's CI overlaps another's, say the difference is not distinguishable at this n.

## To run

Needs: API credit replenishment (OpenAI + Perplexity; exhausted 2026-06-01), the page
sample (the sampling step is manual/scripted, ~half a day), and operator sign-off on the
spend. Pilot (Option 3) validates the harness before the full run.
