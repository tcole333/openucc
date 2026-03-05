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

## Working (6 states)

| State | Source | Records | Last E2E Test | Notes |
|-------|--------|---------|---------------|-------|
| **CT** | Socrata | 5,343 (Feb 2026 only) | 2026-03-04 | Full dataset is ~831K. Flat denormalized. |
| **CO** | Socrata | Not yet run full | 2026-03-04 (validated parser) | 4-dataset join. ~2.5M records. Will be slow but should work. |
| **OR** | Socrata | 2,283 (full dataset) | 2026-03-04 | Small dataset (~5K rows). Fixed `image_link` dict bug. |
| **NM** | REST API | Validated 1 prefix | 2026-03-04 | Full crawl is 36 prefixes * N detail lookups. WAF 4s rate limit means hours. Address parser fixed for comma-separated format. |
| **RI** | HTML scrape (httpx) | 118 (ZA/ZB only) | 2026-03-05 | Requires 2-char prefixes (single letters return nothing). 776 prefix searches for full crawl (~26 min). Debtor names, filing info, city/state. No secured party names (need detail page, deferred). |
| **KY** | HTML scrape (httpx) | 4 (ZZ% only) | 2026-03-05 | Debtors + secured parties + collateral + history. Full crawl very slow (2s rate limit * detail pages per filing). |

## Code Done — Needs E2E Verification (2 states)

| State | Source | Blocker | Notes |
|-------|--------|---------|-------|
| **NY** | HTML scrape (httpx) | Portal offline at night | Parser validated against live HTML. No anti-bot. Full crawl = alphabetical prefix enumeration. Portal has limited hours (offline ~11 PM ET). |
| **FL** | SFTP bulk download | Needs SFTP test | Parser works on fixture data. Public creds (PubAccess1845!). FLR only (federal liens, ~99% IRS). Commercial UCC is separate system (floridaucc.com). |

## Blocked (2 states)

| State | Source | Blocker | Notes |
|-------|--------|---------|-------|
| **CA** | REST API | **No API key** | Scraper structurally complete. Endpoint paths are placeholders. Free sign-up at calicodev.sos.ca.gov — need to register and subscribe to get key. |
| **IL** | Browser (camoufox) | **reCAPTCHA v3 blocks headless** | Even camoufox headless gets blocked. Returns 1,823 byte challenge page. Parser works on captured fixtures. Need alternative approach (headful mode? session warm-up? different data source?). |

## Next Up — Easy Targets (states to build next)

Priority order based on effort vs value. Focus on states where we can get data without fighting anti-bot.

### Immediate (no anti-bot, structured data)

| # | State | Source | Effort | Notes |
|---|-------|--------|--------|-------|
| 1 | **AL** | HTML scrape | Low-Med | arc-sos.state.al.us/CGI/UCCNAME.MBR/INPUT. "Bulk download" page is actually blank forms, not data. Need to scrape search portal. |
| 2 | **SC** | HTML scrape | Medium | ucconline.sc.gov. No CAPTCHA but complex 3-step wizard: search → name selection (checkboxes) → filing results. Free data = filing numbers, types, dates, lapse dates, debtor name (from search). No secured party, collateral, or addresses without payment. NonStandard search with PartyNameTextBox. Telerik RadGrid for results. |
| 3 | **ND** | HTML scrape | Medium | cis.sos.nd.gov/UCCPublicSearch. Custom image CAPTCHA required for every search. All filings online since March 2016. |

### Medium Effort (WAF bypass or account setup needed)

| # | State | Source | Effort | Notes |
|---|-------|--------|--------|-------|
| 11 | **IN** | HTML scrape | Medium | bsd.sos.in.gov/PublicUCCSearch. reCAPTCHA v2 on every search (IP allowlist exists but won't apply to us). |
| 12 | **TN** | JSON API | Medium | tncab.tnsos.gov (new system, replaced tnbear Feb 2025). Cloudflare Turnstile CAPTCHA + CSRF token. JSON responses. |
| 13a | **IA** | JSON API | Medium | filings.sos.iowa.gov. reCAPTCHA v3 + Akamai WAF blocks non-browser clients. JSON endpoints behind server-signed URL tokens. |
| 14 | **VA** | HTML scrape | Medium | reCAPTCHA v3 but Playwright scored 0.9 (passable). Rich structured data. |
| 15 | **OH** | HTML scrape | Medium | Cloudflare WAF. Free portal. |
| 16 | **GA** | HTML scrape | Medium | County-based (GSCCCA). Free limited-use account. |
| 17 | **MO** | HTML scrape | Medium | 403 on direct fetch — needs session/cookies. |
| 18 | **MI** | HTML scrape | Medium | Cloudflare WAF. Playwright session needed. |
| 19 | **MA** | HTML scrape | Medium | Incapsula WAF. |
| 20 | **NJ** | HTML scrape | Medium | Free non-certified search. Wildcard supported. |
| 21 | **NE** | HTML scrape | Medium | New system (Dec 2025). |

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
| **DE** | Authorized searcher only. $50/search minimum. |
| **PA** | $12/search. No bulk API. |
| **KS** | $10-20/search. |
| **WA** | $9-18/search. Dept of Licensing. |
| **LA** | $400/yr or $30/search. XML API is filing-only, not search. |
| **ID** | $3/search non-certified. |
| **MD** | $4.50/filing. Tyler platform. |
| **WV** | Fees apply. |
| **NH** | Fees apply. No dedicated free search. |
| **UT** | Free basic but 2FA required. |
| **HI** | $25/search + $5/creditor. WCI cloud. |
| **AK** | Dept of Natural Resources. myAlaska account. |
| **ME** | Free unofficial search only returns debtor names — no filing data. Official search costs $12/search. |
| **WY** | UCC search requires paid subscription at ucc.wyo.gov. Public portal (wyobiz.wyo.gov) is entity search only, has F5/Shape WAF. |
| **NV** | Transitioning portals. ORION module new Dec 2025. |
| **DC** | $4/document + surcharges. |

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
