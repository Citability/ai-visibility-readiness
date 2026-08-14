# AVR Checks

<!-- GENERATED FILE. Do not edit by hand. -->
<!-- Regenerate: python3 scripts/generate_checks_md.py -->

This is the only place the AVR check list is written down. Every other
surface links here. If a check is not on this page, it does not exist in
code, and no site may report a score for it.

Two engines run AVR checks. They are listed separately because they are
separate programs, not two views of one program.

## Engine 1: free scan (18 checks)

Runs on citability.dev/scan. Source: `lib/scan-checks.ts` in the
citability-dev repository. Deterministic HTTP and HTML probes only, no
LLM calls, so every result is reproducible by anyone.

13 verified, 5 emerging. Scored on three axes: V = AI Visibility, R = AI Recommendability, C = AI Citability.

| # | Check | Slug | Tier | Axis | Evidence |
|---|---|---|---|---|---|
| 1 | robots.txt | `robots` | 1 | R | verified |
| 2 | sitemap.xml | `sitemap` | 1 | R | verified |
| 3 | Answer-First Content | `answer_first` | 2 | C | verified |
| 4 | Content Freshness | `freshness` | 2 | C | verified |
| 5 | Structured Data (JSON-LD) | `schema` | 2 | R | verified |
| 6 | llms.txt | `llms_txt` | 2 | R | emerging |
| 7 | Off-Site Entity Authority (sameAs graph) | `entity_authority` | 1 | V | emerging |
| 8 | Meta Description | `meta_desc` | 1 | C | verified |
| 9 | Canonical URL | `canonical` | 1 | R | verified |
| 10 | HTTPS | `https` | 1 | R | verified |
| 11 | Heading Hierarchy | `headings` | 1 | R | verified |
| 12 | Social Sharing Readiness | `social_sharing` | 2 | C | verified |
| 13 | AI Bot Access | `bot_access` | none | R | verified |
| 14 | Markdown Negotiation | `markdown_negotiation` | none | R | emerging |
| 15 | AI Rules in robots.txt | `robots_ai_rules` | none | R | verified |
| 16 | Agent Readiness Tier | `agent_tier` | none | R | emerging |
| 17 | Crawl Responsiveness | `crawl_signal` | none | R | verified |
| 18 | Content Intent Signaling | `content_intent` | none | R | emerging |

Tier comes from `TIER_MAP` in `lib/avr-status.ts`, which is what decides the
NOT-READY / FOUNDATION-READY / INFRASTRUCTURE-READY / AI-READY verdict:
Tier 1 must all pass, then Tier 2 must all pass, then the citation score
must clear its threshold.

6 checks carry no tier: `bot_access`, `markdown_negotiation`, `robots_ai_rules`, `agent_tier`, `crawl_signal`, `content_intent`.
They are measured and reported but do not move the verdict. That is a
deliberate gap, not an oversight, and it is stated here so no report
implies otherwise.

## Engine 2: deep audit (10 numbered checks, 12 section modules)

Runs from this repository's `scripts/`. Used for paid audits and for the
chudi.dev deploy gate.

### Section 1: SEO Foundation (5 checks)

- `1.1` Core Web Vitals
- `1.2` Technical Crawlability
- `1.3` Schema Markup
- `1.5` Page Speed
- `1.6` Content Indexability

### Section 2: AI Infrastructure Readiness (5 checks)

- `2.1` AI Crawler Access
- `2.2` Structured Data Depth
- `2.3` Content Structure
- `2.4` Content Ratio
- `2.5` Semantic HTML

### Standalone section modules (12)

Each runs independently and emits its own verdict. They are not folded
into the numbered sections above.

| Section | Name | Script |
|---|---|---|
| `section_agent_readiness_tier` | Agent Readiness Tier Score | `scripts/section_agent_readiness_tier.py` |
| `section_ai_visibility` | AI Visibility (live LLM polling) | `scripts/visibility_auto.py` |
| `section_bot_response_code` | Bot Response Code Audit | `scripts/section_bot_response_code.py` |
| `section_calibration_receipt` | Calibration Receipt | `scripts/calibration.py` |
| `section_citation_decay` | Citation Decay Rate (the moat metric) | `scripts/section_citation_decay.py` |
| `section_citation_monitoring` | Citation Monitoring (live LLM polling) | `scripts/citation_auto.py` |
| `section_crawl_signal` | Crawl Signal Check | `scripts/section_crawl_signal.py` |
| `section_fact_block_density` | Fact-Block Density + Content Extractability | `scripts/section_fact_block_density.py` |
| `section_markdown_negotiation` | Markdown Content Negotiation | `scripts/section_markdown_negotiation.py` |
| `section_off_site_authority` | Off-Site Authority | `scripts/section5_off_site_authority.py` |
| `section_robots_ai_rules` | AI Rules in robots.txt | `scripts/section_robots_ai_rules.py` |
| `section_webmcp_agent_readiness` | Agent Readiness (WebMCP + A2A AgentCard) | `scripts/section_webmcp_agent_readiness.py` |

## Why this file exists

Before this file, the check list was restated by hand in five places: this
repository's README and FRAMEWORK.md, the GitHub repository description,
the ai-visible-web-architecture repository, and the chudi.dev/framework
page. They disagreed on the number of sections (13 vs 8 vs 3), the number
of checks (14 vs 15 vs 18), and the framework version (v1.1.0 vs v1.2).
One page reported a passing score for three checks that had never been
written.

A restated list drifts. A linked list cannot. Do not restate this list.

