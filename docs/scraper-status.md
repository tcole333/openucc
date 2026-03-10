# Scraper Implementation Status

Tracks the real, verified status of every scraper. A scraper is not "done" until it loads data into PostgreSQL via `uv run openucc scrape XX`.

Last validated: 2026-03-05

## Status Key

- **Working** — End-to-end verified: scrapes live data, loads into DB
- **Code Done** — Scraper written and tests pass, but not yet run end-to-end
- **Blocked** — Cannot proceed without external dependency (API key, subscription, anti-bot)
- **Planned** — Research done, no code yet
- **Not Started** — State identified but not researched or prioritized

---

## Working (12 states)

| State | Source | Records | Last E2E Test | Notes |
|-------|--------|---------|---------------|-------|
| **AL** | HTML scrape (httpx) | 23 (ZZ only) | 2026-03-05 | Simple POST search + GET detail. Tier 2: debtors + secured parties with full addresses. Alphabetical prefix crawl with subdivision at 25 results. |
| **CT** | Socrata | Recent-window live E2E passed | 2026-03-05 | `validated/full`. Flat statewide dataset with sectioned debtor and secured-party provenance. |
| **CO** | Socrata | Recent-window live E2E passed | 2026-03-05 | `validated/full`. Public four-dataset export now preserves both organization and individual parties. |
| **KY** | HTML scrape (httpx) | 4 (ZZ% only) | 2026-03-05 | Debtors + secured parties + collateral + history. Full crawl very slow (2s rate limit * detail pages per filing). |
| **NE** | JSON API (curl_cffi) | One-day incremental live E2E passed | 2026-03-05 | `validated/partial`. Date-range enumeration works with recursive org-name subdivision. Public person-name surface is not reliable enough to prove exhaustive individual coverage. |
| **NM** | REST API | Live sample ingest passed | 2026-03-05 | `validated/partial`. Generic prefix surface returns mixed debtor types, but dedicated person-name queries are not prefix-enumerable enough to prove exhaustive individual coverage. |
| **NY** | HTML scrape (httpx) | 87 (ABC/XYZ/ZAK) | 2026-03-05 | No anti-bot. Portal has limited hours (offline ~11 PM ET). Debtors + secured parties with addresses. |
| **OR** | Socrata | Recent-window live E2E passed | 2026-03-05 | `validated/full`. Monthly export with debtor and secured-party rows plus image links. |
| **RI** | HTML scrape (httpx) | 118 (ZA/ZB only) | 2026-03-05 | Requires 2-char prefixes (single letters return nothing). 776 prefix searches for full crawl (~26 min). Debtor names, filing info, city/state. No secured party names (need detail page, deferred). |
| **OK** | JSON API (httpx) | 24 (ZZ only) | 2026-03-05 | okcc.online (County Clerk portal). Search + detail endpoints. Debtors, secured parties, collateral, cross-references. Alphabetical prefix crawl with subdivision. |
| **SC** | HTML scrape (httpx) | 44 (ZAK only) | 2026-03-05 | 3-step wizard, no CAPTCHA. Tier 3: filing index only (no party details without payment). Debtor names in raw_data. |
| **WI** | JSON API (httpx) | Live sample ingest passed | 2026-03-05 | `validated/full`. Dual-mode organization and individual prefix enumeration across `0-9` + `A-Z`, with detail hydration and cross-mode dedupe by lien number. |

## Code Done — Needs E2E Verification (3 states)

| State | Source | Tests | Notes |
|-------|--------|-------|-------|
| **FL** | Public bulk/API | Sample E2E passed | Production `floridaucc.com` Article 9 source replaced the old federal lien feed. Full live bulk ingest still pending before promotion from `experimental/partial`. |
| **MS** | HTML scrape (curl_cffi) | 21 passing | business.sos.ms.gov STAR portal. ASP.NET WebForms + Kendo UI. Non-standard StartsWith prefix search + filing chain detail. Full party info with addresses, filing history. Dedup by filing number. |
| **NJ** | HTML scrape (curl_cffi) | 22 passing | njportal.com ASP.NET 3-step wizard. Free non-certified search. Tier 3: filing index only (debtor name/city, filing number, status, date — no secured party/collateral). Org + individual search with __doPostBack pagination. |

## Blocked (2 states)

| State | Source | Blocker | Notes |
|-------|--------|---------|-------|
| **CA** | REST API | **No API key** | Scraper structurally complete. Endpoint paths are placeholders. Free sign-up at calicodev.sos.ca.gov — need to register and subscribe to get key. |
| **IL** | Browser (camoufox) | **reCAPTCHA v3 blocks headless** | Even camoufox headless gets blocked. Returns 1,823 byte challenge page. Parser works on captured fixtures. Need alternative approach (headful mode? session warm-up? different data source?). |

## Next Up — Easy Targets (states to build next)

Priority order based on effort vs value. Focus on states where we can get data without fighting anti-bot.

### Medium Effort (WAF, CAPTCHA, or session auth needed)

| # | State | Source | Effort | Notes |
|---|-------|--------|--------|-------|
| 1 | **ND** | HTML scrape | Medium | cis.sos.nd.gov/UCCPublicSearch. Custom image CAPTCHA required for every search. All filings online since March 2016. |
| 2 | **IN** | HTML scrape | Medium | bsd.sos.in.gov/PublicUCCSearch. reCAPTCHA v2 on every search (IP allowlist exists but won't apply to us). |
| 3 | **TN** | JSON API | Medium | tncab.tnsos.gov (new system, replaced tnbear Feb 2025). Cloudflare Turnstile CAPTCHA + CSRF token. JSON responses. |
| 4 | **IA** | JSON API | Medium | filings.sos.iowa.gov. reCAPTCHA v3 + Akamai WAF blocks non-browser clients. JSON endpoints behind server-signed URL tokens. |
| 5 | **VA** | HTML scrape | Medium | reCAPTCHA v3 but Playwright scored 0.9 (passable). Rich structured data. |
| 6 | **OH** | HTML scrape | Medium | Cloudflare WAF. Free portal. |
| 7 | **GA** | HTML scrape | Medium | County-based (GSCCCA). Free limited-use account. |
| 8 | **MI** | HTML scrape | Medium | Cloudflare WAF. Playwright session needed. |
| 9 | **MT** | HTML scrape | Medium-High | biz.sosmt.gov. 403 on direct fetch. $7/name search or $25/mo subscription. Bulk: $1,000/mo. |

### High Effort (aggressive WAF)

| # | State | Source | Effort | Notes |
|---|-------|--------|--------|-------|
| 10 | **MA** | HTML scrape | High | Incapsula WAF. |
| 11 | **MN** | HTML scrape | High | Radware Bot Manager WAF on all sos.mn.gov pages. $20/name search. Bulk CSV via license agreement. |
| 12 | **MO** | HTML scrape | High | sos.mo.gov UCC search requires paid auth ($27/search). Account creation blocked by Cloudflare. |
| 13 | **VT** | HTML scrape | High | Imperva Incapsula WAF confirmed (incident ID blocks on fetch). Uncertified search possibly free, certified $20/debtor. Bulk download exists (account required). |

### Subscription/Paid (worth it if cheap)

| # | State | Source | Cost | Notes |
|---|-------|--------|------|-------|
| 19 | **AR** | FTP bulk | $150/yr | Tyler Technologies. ftp.ark.org. |
| 20 | **TX** | REST/HTML | $1/search | SOSDirect. All-electronic since Aug 2025. |
| 21 | **AZ** | Bulk download | $1,800+/yr | Free web search available (Cloudflare WAF). Bulk is expensive. |
| 22 | **SD** | Bulk download | Unknown | Subscription form required. |
| 23 | **NC** | CSV subscription | Unknown | Contact SoS office. |

### Not Prioritized (expensive or restricted)

| State | Reason |
|-------|--------|
| **AK** | Dept of Natural Resources. myAlaska account. |
| **DC** | $4/document + surcharges. |
| **DE** | Authorized searcher only. $50/search minimum. |
| **HI** | $25/search + $5/creditor. WCI cloud. |
| **ID** | $3/search non-certified. |
| **KS** | $10-20/search. |
| **LA** | $400/yr or $30/search. XML API is filing-only, not search. |
| **MD** | $4.50/filing. Tyler platform. |
| **ME** | Free unofficial search only returns debtor names — no filing data. Official search costs $12/search. |
| **NH** | Fees apply. No dedicated free search. |
| **NV** | Transitioning portals. ORION module new Dec 2025. |
| **PA** | $12/search. No bulk API. |
| **UT** | Free basic but 2FA required. |
| **WA** | $9-18/search. Dept of Licensing. |
| **WV** | Fees apply. |
| **WY** | UCC search requires paid subscription at ucc.wyo.gov. Public portal (wyobiz.wyo.gov) is entity search only, has F5/Shape WAF. |

---

## Bugs Found During Live Validation

These were only discovered by running scrapers against real data, not by unit tests:

### 2026-03-04
1. **OR `image_link` is a dict** — Socrata URL type returns `{"url": "..."}`, not a string. `AttributeError` on `.strip()`.
2. **NM address parser** — Only split on newlines but live API returns comma-separated single-line addresses like `"PO Box 608, Albuquerque, NM 87103"`.
3. **Migration 005 `CREATE INDEX CONCURRENTLY`** — Cannot run inside a transaction block. Alembic wraps migrations in transactions by default.
4. **`psycopg2` not in dependencies** — Alembic needs sync driver, project only had asyncpg.
5. **`browser.py:human_type` signature** — IL scraper passes Playwright Locator elements but function expected string selectors.
6. **NM test fixtures were fabricated** — Multi-line address format didn't match real API. All 3 fixtures replaced with live data.

### 2026-03-05
7. **RI single-letter prefixes return nothing** — Portal requires 2+ character search prefixes. `A` returns no grid, `AB` returns 289 results. Changed initial queue from A-Z to AA-ZZ + 00-99 (776 prefixes).
8. **NY portal has limited hours** — Returns "UCC Search Web Site Hours" page when offline (~11 PM ET). Need to run E2E during business hours.
9. **SC portal is a 3-step wizard** — Not simple search → results. Flow: NonSubscriber button → Search form → Name Selection (checkboxes) → Filing Results. Free data is limited to filing numbers, types, dates — no party details without payment. Bumped from "easy" to "medium" effort.
10. **MO requires paid auth** — UCC search at sos.mo.gov is $27/search. Account creation page blocked by Cloudflare. Not a TLS-only problem — moved to deferred.
11. **NE SSL cert chain issues** — business.nebraska.gov has broken certificate chain. Requires `verify=False` to connect. curl_cffi handles it fine.
