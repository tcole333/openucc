# State UCC Data Sources

Research findings on UCC filing data availability across US states.
Last updated: 2026-03-04

## Feasibility Tiers

- **Tier 1 — Active**: Scraper implemented and running
- **Tier 2 — Ready**: Free/public data, scraper ready to build
- **Tier 3 — Feasible**: Requires web scraping or moderate effort
- **Tier 4 — Blocked**: Requires paid subscription or restricted access

## Active Scrapers (Tier 1)

| State | Source Type | Portal | Format | Notes |
|-------|-----------|--------|--------|-------|
| **CT** | Socrata | data.ct.gov | Flat denormalized (xfev-8smz) | ~831K records. No collateral. One row = filing + debtor + secured party. |
| **CO** | Socrata | data.colorado.gov | 4 normalized datasets | ~2.5M filings. Joined on fileid. Includes collateral + farm products. |
| **OR** | Socrata | data.oregon.gov | Flat monthly (snfi-f79b) | ~5K records. Party_type split (DB/SP). Has image links. |
| **FL** | SFTP Bulk | sftp.floridados.gov | Fixed-width ASCII (COBOL) | FLR (Federal Lien Registration). ~50K filings. Public creds. Quarterly + weekly. ~99% IRS liens. Commercial UCC at floridaucc.com (separate, not accessible). |
| **NM** | REST API | enterprise.sos.nm.gov | JSON API | Free public API. Azure WAF requires 4s rate limit. Alphabetical crawl strategy. Has image downloads. |

## Socrata Research (No Additional Free Datasets)

Exhaustive search of Socrata open data portals found no additional free UCC datasets beyond CT, CO, and OR. States checked:

- **data.ny.gov** — No UCC datasets published
- **data.ca.gov** — No UCC datasets published
- **data.texas.gov** — No UCC datasets (TX uses SOSDirect, paid)
- **data.illinois.gov** — No UCC datasets published
- **data.delaware.gov** — No UCC datasets published
- **data.michigan.gov** — No UCC datasets published
- **data.pa.gov** — No UCC datasets published
- **data.georgia.gov** — No UCC datasets published
- **data.ohio.gov** — No UCC datasets published
- **data.wa.gov** — No UCC datasets published
- **data.mass.gov** — No UCC datasets published

## Tier 3 — Web Scraping Required

| State | Access | Portal | Cost | Notes |
|-------|--------|--------|------|-------|
| **NY** | Web portal | iapps.courts.state.ny.us/uccfilings | Free | ASP.NET web forms. Session-based. Anti-scraping measures likely. |
| **CA** | Web portal | bizfileonline.sos.ca.gov | Free | Modern SPA (React). API endpoints discoverable via browser inspection. Rate limits unknown. |
| **IL** | Web portal | cyberdriveillinois.com | Free | Legacy web forms. Moderate scraping difficulty. |
| **DE** | Web portal | icis.corp.delaware.gov | Free | Delaware Division of Corporations. Important for franchise state filings. |
| **MI** | Web portal | cofs.lara.state.mi.us | Free | Michigan LARA. Standard web forms. |
| **GA** | Web portal | gsccca.org | Free | Georgia Superior Court Clerks. County-based, complex. |

## Tier 4 — Paid/Restricted Access

| State | Access | Cost | Notes |
|-------|--------|------|-------|
| **TX** | SOSDirect subscription | ~$1,350/yr | Texas Secretary of State. Per-search fees on top of subscription. Bulk data not available. |
| **MN** | Purchase | Per-filing fees | Minnesota SoS. No bulk download. Individual filing lookups only. |
| **SC** | Annual subscription | ~$12,000/yr | South Carolina SoS. Enterprise pricing for bulk access. |
| **PA** | Limited API | Free (limited) | Pennsylvania has a web portal but no bulk API. Per-search only. |
| **OH** | Subscription | ~$500/yr | Ohio SoS. Account required for search access. |

## Data Source Type Reference

| Type | Description | Example |
|------|-------------|---------|
| `socrata` | Socrata Open Data API (SODA). Free, paginated, structured. | CT, CO, OR |
| `sftp_bulk` | SFTP server with bulk file downloads. Fixed-width or CSV. | FL |
| `rest_api` | REST/JSON API behind a web portal. May need browser headers. | NM |
| `web_scrape` | HTML scraping of web forms. Session management required. | NY, CA, IL, DE |
| `subscription` | Paid access. Not feasible for open-source project. | TX, MN, SC |

## Priority Recommendations

1. **Done**: CT, CO, OR (Socrata) — implemented Phase 1
2. **Done**: FL (SFTP), NM (REST API) — implemented Phase 2
3. **Next**: CA, NY (web scraping) — highest value Tier 3 states
4. **Later**: IL, DE, MI (web scraping) — moderate value
5. **Skip**: TX, MN, SC (paid) — incompatible with open-source model
