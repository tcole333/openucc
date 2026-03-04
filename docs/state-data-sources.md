# State UCC Data Sources

Comprehensive research on UCC filing data availability across all 50 US states + DC.
Last updated: 2026-03-04

## Methodology

Research combined three approaches:
1. **Live portal probing** (Playwright MCP) — CA, AR, NY, IL, VA portals inspected for hidden APIs, response formats, authentication, anti-bot measures
2. **Desk research** — Individual state SoS websites, IACA resources, Socrata open data portals
3. **Exhaustive Socrata search** — No additional free UCC datasets beyond CT, CO, OR found across data.ny.gov, data.ca.gov, data.texas.gov, data.illinois.gov, data.delaware.gov, data.michigan.gov, data.pa.gov, data.georgia.gov, data.ohio.gov, data.wa.gov, data.mass.gov

## Feasibility Tiers

- **Tier 1 — Active**: Scraper implemented and running (5 states)
- **Tier 2 — High Priority**: Official API, bulk download, or free structured data access
- **Tier 3 — Moderate Effort**: Free web search portals suitable for scraping
- **Tier 4 — Paid/Restricted**: Requires paid subscription, authorized searcher, or high per-search fees
- **Tier 5 — Special Cases**: Non-standard agency, unusual access model

---

## Tier 1 — Active Scrapers (5 states)

| State | Source Type | Portal | Format | Notes |
|-------|-----------|--------|--------|-------|
| **CT** | Socrata | data.ct.gov | Flat denormalized (xfev-8smz) | ~831K records. No collateral. One row = filing + debtor + secured party. |
| **CO** | Socrata | data.colorado.gov | 4 normalized datasets | ~2.5M filings. Joined on fileid. Includes collateral + farm products. |
| **OR** | Socrata | data.oregon.gov | Flat monthly (snfi-f79b) | ~5K records. Party_type split (DB/SP). Has image links. |
| **FL** | SFTP Bulk | sftp.floridados.gov | Fixed-width ASCII (COBOL) | FLR (Federal Lien Registration). ~50K filings. Public creds. Quarterly + weekly. ~99% IRS liens. Commercial UCC at floridaucc.com (separate, not accessible). |
| **NM** | REST API | enterprise.sos.nm.gov | JSON API | Free public API. Azure WAF requires 4s rate limit. Alphabetical crawl strategy. Has image downloads. |

---

## Tier 2 — High-Priority Targets (9 states)

States with official APIs, bulk downloads, or structured data access. Next scrapers to build.

### **CA** — California — Official REST API

| Field | Detail |
|-------|--------|
| **Portal** | calicodev.sos.ca.gov (Azure API Management) |
| **Access** | Free sign-up (email + password). Must subscribe to a "Product" to see API endpoints. |
| **Format** | REST API (JSON expected, behind subscription wall) |
| **Auth** | Subscription key (API key issued after product subscription) |
| **Anti-bot** | None visible on developer portal |
| **Probed** | 2026-03-04. Portal live. Products/APIs pages gated behind sign-up. APIs not visible without subscription. Sign-up is free — no payment required. |
| **Priority** | **#1 target**. Highest-population state with official API. |

### **VA** — Virginia — Free Web Portal + REST Endpoints

| Field | Detail |
|-------|--------|
| **Portal** | cis.scc.virginia.gov/UCCOnlineSearch/UCCSearch |
| **Access** | Free, no login required for search |
| **Format** | Server-rendered HTML tables via POST. REST endpoint for cert date: `GET /UCCOnlineSearch/GetCrtificateDate` |
| **Auth** | None for search. reCAPTCHA v3 (invisible, score-based). Playwright passes with score 0.9. |
| **Data** | Filing#, type, action, debtor name/address/type, lapse date. Detail via `/UCCOnlineSearch/LienInformation?FilingNumber=...`. Document images downloadable. |
| **Anti-bot** | reCAPTCHA v3 + `POST /GoogleCaptchaHelper/VerifyReCaptcha`. Score threshold appears permissive. |
| **Probed** | 2026-03-04. Search works. Rich results with structured table data. Pagination visible (records X to Y of Z). |
| **Priority** | **#2 target**. Free, rich data, Playwright-friendly reCAPTCHA. |

### **NY** — New York — Free Web Portal (PL/SQL)

| Field | Detail |
|-------|--------|
| **Portal** | appext20.dos.ny.gov/pls/ucc_public/web_search.main_frame |
| **Access** | Free, no login required |
| **Format** | Server-rendered HTML via Oracle PL/SQL. Frameset-based. No XHR/REST endpoints. |
| **Search types** | NYS Standard Debtor Search, Filing Number/Date Search, Other Debtor Search Options, Secured Party Search |
| **Data** | Debtor names + addresses, secured party names + addresses, filing number (13-digit), filing date, lapse date, filing type, page count, document images |
| **Images** | Via `/ASPIMGVIEWP8/IMGVIEW.ASPX?pdocid={GUID}&pidmname=DEFAULT&pApp=UCC` |
| **Anti-bot** | None detected. No CAPTCHA. No rate limiting observed. |
| **Probed** | 2026-03-04. Data as of March 02, 2026 11:59 PM. |
| **Priority** | **#3 target**. High value, straightforward HTML scraping, free images. |

### **AL** — Alabama — Free Search + Bulk Downloads

| Field | Detail |
|-------|--------|
| **Portal** | arc-sos.state.al.us/CGI/UCCNAME.MBR/INPUT |
| **Bulk** | sos.alabama.gov/business-services/ucc-downloads |
| **Access** | Free name search. Bulk downloads available. |
| **Format** | Legacy IBM iSeries/AS/400 CGI platform. Bulk format TBD. |
| **Data** | Index search free. Images restricted (SSNs/bank numbers in documents — UCC-11 request required). |
| **Anti-bot** | Legacy platform, minimal protection expected |
| **Priority** | High — bulk downloads could mirror FL SFTP pattern. |

### **SD** — South Dakota — Database Downloads (Subscription)

| Field | Detail |
|-------|--------|
| **Portal** | sdsos.gov/Business-Services/database-downloads.aspx |
| **Access** | Subscription form required. Pricing in form (not published online). |
| **Databases** | UCC Database, UCC Bulk Image Database, EFS (Crop/Livestock) Central Notification Master List |
| **Format** | Not specified publicly. Delivered after subscription approval. |
| **Priority** | Medium — depends on cost. Three separate databases available. |

### **KY** — Kentucky — Free Search + Bulk Data Service

| Field | Detail |
|-------|--------|
| **Portal** | web.sos.ky.gov/ftucc/search.aspx |
| **Access** | Free online search (FTUCC — Fast Track UCC). ASP.NET. |
| **Bulk** | $1,500/month UCC filings + $300/month images. Daily/weekly/monthly downloads. |
| **Search** | Standard (IACA) and non-standard (wildcard %) searches supported. |
| **Priority** | Search is free — scraper feasible. Bulk data expensive but available. |

### **SC** — South Carolina — Free Search + XML API

| Field | Detail |
|-------|--------|
| **Portal** | ucconline.sc.gov/UCCFiling/UCCMainPage.aspx |
| **Access** | Free public search. XML Web Service API available (SSL-encrypted). |
| **Format** | ASP.NET web portal. XML API for programmatic filing. Tyler Technologies / NIC SC. |
| **Priority** | High — XML API unique among states. Verify if API supports search, not just filing. |

### **NC** — North Carolina — Data Subscriptions

| Field | Detail |
|-------|--------|
| **Portal** | sosnc.gov/divisions/uniform_commercial_code |
| **Search** | sosnc.gov/online_services/search/by_title/_uniform_commercial_code |
| **Bulk** | Data Subscription Services (contact SoS office: 919-814-5400) |
| **Format** | CSV likely. Delivery via FTP suspected. Weekly updates. |
| **Anti-bot** | Automated/scripted searches explicitly prohibited on web portal. |
| **Priority** | Medium — subscription terms unclear, must contact office. |

### **MS** — Mississippi — Free Search + Bulk Download

| Field | Detail |
|-------|--------|
| **Portal** | business.sos.ms.gov (STAR portal) |
| **Bulk** | sos.ms.gov/downUCCCorp/login.aspx |
| **Access** | Free basic debtor/creditor search. Paid subscription for document viewing. Bulk Corp/UCC data download portal available. |
| **Anti-bot** | WAF may block automated requests. |
| **Priority** | Medium — bulk download portal is promising. |

---

## Tier 3 — Free Web Search Portals (24 states + DC)

States where scraping is feasible with httpx/Playwright. Sorted by estimated value.

| State | Portal URL | Cost | Anti-bot | Notes |
|-------|-----------|------|----------|-------|
| **IL** | apps.ilsos.gov/uccsearch/ | Free | **reCAPTCHA** | UCC + Federal Tax Lien. No images online (SSN/PII). Images require UCC-11 ($20). JS-rendered forms. **Probed 2026-03-04.** |
| **OH** | ucc.ohiosos.gov | Free | Cloudflare WAF | Free portal. Account may be required. |
| **GA** | search.gsccca.org/UCC_Search/ | Free (account) | Minimal | GSCCCA — county Superior Court Clerks, not SoS. Free limited-use account. Images since Jan 1995. Classic ASP platform. |
| **MO** | sos.mo.gov/ucc | Free | 403 on direct fetch | Free search/view. Paper copies require fee. Account setup may be needed. |
| **IN** | inbiz.in.gov/business-filings/ucc | Free | Unknown | Free online search via INBiz. |
| **TN** | tnbear.tn.gov/UCC/ | Free | Unknown | Free search via TNBEAR. No cost for basic lookup. |
| **IA** | filings.sos.iowa.gov/UCCSearch/UCC | Free | Unknown | Free certified lien search. |
| **WI** | dfi.wi.gov UCC search | Free | Unknown | Dept of Financial Institutions. Free account, same-day searching. |
| **RI** | business.sos.ri.gov/UCC/Default.aspx | Free | Minimal | ASP.NET. Article 9, begins-with, exact match. Separate lapsed filings search. |
| **ND** | cis.sos.nd.gov/UCCPublicSearch | Free | Minimal | Central Indexing System. Public search, no login needed. All filings online-only (state law). Since March 2016. |
| **NE** | business.nebraska.gov/search/ucc | Free | Unknown | New system (Dec 2025). Replaced Tyler Technology platform. Images $0.45/page. |
| **WY** | ucc.wyo.gov | Free | Unknown | UCC E-System. Free official searches. Filing requires $200 prepaid deposit. |
| **ME** | apps1.web.maine.gov/cgi-bin/online/ucc/index.pl | Free (unofficial) | Minimal | Perl CGI. Unofficial debtor search free. Official Article 9 searches cost extra. |
| **MT** | biz.sosmt.gov/search/ucc | Free | Unknown | New biz.sosmt.gov platform. Subscription available for unlimited certified downloads. |
| **VT** | bizfilings.vermont.gov/Online/UccInquire/ | Free (uncertified) | Unknown | Account required. Standard IACA + document number + secured party search. |
| **MI** | ucc.sos.state.mi.us | Free | Cloudflare WAF | Playwright session needed for Cloudflare bypass. |
| **MA** | sec.state.ma.us UCC portal | Free | Incapsula WAF | Browser/Playwright helper needed for WAF bypass. |
| **NJ** | njportal.com/ucc/search/noncertifiedsearch.aspx | Free (non-certified) | Unknown | DORES (Treasury, not SoS). Non-certified free (wildcards supported). Certified $25. |
| **OK** | okcc.online | Free | Unknown | Oklahoma County Clerk (not SoS). Centralized statewide UCC filing office. |
| **MN** | mblsportal.sos.mn.gov/Secured/SearchUCC | Free (basic) | Unknown | MBLS portal. Account required. Bulk UCC data available for purchase (separate). |
| **WV** | apps.wv.gov/SOS/UCC/Search | Paid (fees apply) | Unknown | All-electronic since Sept 2016. Credit card/e-check only. |
| **UT** | ucc.utah.gov | Free (basic) | 2FA | Dept. of Commerce (no SoS in Utah). Free account + 2FA required. Certified $12/name. |
| **MD** | egov.maryland.gov/sdat/uccfiling/ | Paid | Unknown | Tyler platform. $4.50/filing + $2/certified search. SDAT (not SoS). |
| **NH** | quickstart.sos.nh.gov/online | Paid (fees apply) | Unknown | QuickStart platform. Search requests require forms + fees. No dedicated free online search. |
| **DC** | washington.dc.publicsearch.us | Free (search) | Unknown | Recorder of Deeds (Office of Tax & Revenue). PublicSearch/GovOS platform. Free registration. $4/document download + surcharges. |

---

## Tier 4 — Paid/Restricted Access (9 states)

| State | Portal | Cost | Notes |
|-------|--------|------|-------|
| **TX** | direct.sos.state.tx.us (SOSDirect) | $1/search; account required | Paper filings ended Aug 29, 2025 — all electronic now. Cheapest per-search of paid states. UCC filing tracker at webservices.sos.state.tx.us. |
| **AZ** | apps.azsos.gov/apps/ucc/search/ (free search) | $1,800–$4,800/yr (bulk) | Free web search portal available (Cloudflare WAF). Bulk UCC Filing Index: $2,000 single issue, $1,800/yr text, $4,800/yr with TIFF images. Tab-separated ASCII. |
| **AR** | portal.arkansas.gov/tyler-arkansas-subscriber-account/bulk-data/ | $150/yr (Tyler subscription) | FTP at ftp.ark.org. Tyler Technologies platform. Up to 10 users for $300/yr. Includes UCC Database, Business Entity, and other bulk datasets. **Probed 2026-03-04.** |
| **LA** | sos.la.gov UCC (Direct Access Service) | $400/yr (unlimited) or $30/search | Bulk XML API is **filing-only**, not search (confirmed via API guide PDF). Search requires Direct Access subscription or per-search fee. |
| **DE** | corp.delaware.gov/uccsearch/ | $50/search min ($25 fee + $25 expedited) | **Authorized searcher required** — no direct public search. Only certified Delaware agents can query the UCC database. Copies $10 first page + $2/additional. |
| **PA** | file.dos.pa.gov/search/ucc | $12/search; $84/filing | Dept. of State. High filing fees. PA Business One-Stop Hub. No bulk API. |
| **KS** | mykansas.ks.gov/ucc/ | $10–$20/search | KSUCC System. Online UCC entity account required. Official and unofficial debtor searches. |
| **ID** | sosbiz.idaho.gov/search/ucc | $3/search (non-certified) | SOSBiz platform. Account required. Exempt users (gov, nonprofits) can search free. |
| **WA** | fortress.wa.gov/dol/ucc/ | $9–$18/search | Dept. of Licensing (not SoS). Credit card payment. Also offers paper filing by mail. |

---

## Tier 5 — Special Cases (3 jurisdictions)

| State | Agency | Portal | Notes |
|-------|--------|--------|-------|
| **AK** | Dept. of Natural Resources, Recorder's Office | dnr.alaska.gov/ssd/recoff/ucc/search/ | Not SoS. UCC Central File covers statewide. Filings active 5 years, lapse 1 year, then inactive. myAlaska account may be required. |
| **HI** | Bureau of Conveyances (DLNR) | boc.ehawaii.gov/ucc-recording/ (filing) / bocdataext.hi.wcicloud.com (search) | Not SoS. West Central Indexing (WCI) cloud platform. $25/search + $5/creditor found. 9.6M+ documents indexed. eHawaii subscriber account. |
| **NV** | Secretary of State | nvsilverflume.gov → projectorion.nv.gov | Transitioning from SilverFlume to ORION portal (new UCC module Dec 9, 2025). SilverFlume retirement scheduled late summer 2026. Bulk data/image subscriptions via ORION. |

---

## Priority Recommendations

1. **CA** — Official REST API makes this the clear #1 target. Highest-population state. Free sign-up, subscription keys.
2. **VA** — Free search, rich structured data, reCAPTCHA v3 passable by Playwright (score 0.9). Document images available.
3. **NY** — High value despite PL/SQL forms. No anti-bot detected. Free images via GUID-based URLs. Straightforward HTML parsing.
4. **AL** — Bulk downloads available (sos.alabama.gov/business-services/ucc-downloads). Could mirror FL SFTP pattern.
5. **IL** — Free portal but reCAPTCHA is a significant barrier. No images online.
6. **SC** — XML Web Service API is unique. Verify search capability.
7. **OH, GA, MO** — Free portals, moderate scraping difficulty. OH has Cloudflare WAF. GA is county-based (complex). MO has 403 on direct fetch.
8. **SD, NC, AR** — Bulk/subscription data if cost is reasonable ($150–$400/yr range).
9. **TX** — $1/search is affordable if volume is low. All-electronic since Aug 2025.

---

## Agencies That Are NOT Secretary of State

| State | Agency |
|-------|--------|
| AK | Dept. of Natural Resources, Recorder's Office |
| DC | Recorder of Deeds (Office of Tax & Revenue) |
| GA | Superior Court Clerks' Cooperative Authority (GSCCCA) |
| HI | Bureau of Conveyances (DLNR) |
| MD | SDAT (State Dept. of Assessments & Taxation) |
| NJ | Division of Revenue & Enterprise Services (Treasury) |
| OK | Oklahoma County Clerk |
| UT | Dept. of Commerce, Division of Corporations |
| WA | Dept. of Licensing |

---

## Data Source Type Reference

| Type | Description | Example States |
|------|-------------|----------------|
| `socrata` | Socrata Open Data API (SODA). Free, paginated, structured. | CT, CO, OR |
| `sftp_bulk` | SFTP/FTP server with bulk file downloads. Fixed-width, CSV, or proprietary. | FL, AR |
| `rest_api` | REST/JSON API behind a web portal. May need API keys or browser headers. | NM, CA |
| `official_api` | Official developer portal with documented endpoints and subscription keys. | CA |
| `xml_api` | XML-based web service (SOAP or REST). May be filing-only. | LA (filing), SC |
| `bulk_download` | Downloadable database files. May require subscription or registration. | AL, SD, MS, AZ |
| `csv_subscription` | CSV data delivered via FTP/download on subscription basis. | NC |
| `web_scrape` | HTML scraping of web forms. Session management, anti-bot bypass may be needed. | NY, VA, IL, OH, GA, etc. |
| `authorized_only` | Searches restricted to state-certified searcher agents. No direct public access. | DE |
| `subscription` | Paid access via subscription or per-search fees. | TX, LA, KS, WA, PA |

---

## Live Probing Summary (2026-03-04)

Five portals probed with Playwright MCP:

| State | Key Discovery | Scraper Difficulty |
|-------|--------------|-------------------|
| **CA** | Azure API Management portal. Free sign-up. APIs gated behind product subscription. No visible endpoints without subscribing. | Low (once API key obtained) |
| **AR** | Tyler Technologies FTP. $150/yr subscription. Credentials issued in confirmation letter. ftp.ark.org. | Low (once subscribed) |
| **NY** | Oracle PL/SQL frameset app. Pure server-side HTML. No XHR/REST. No CAPTCHA. Free images via GUID URLs. Rich structured data in HTML tables. | Low-Medium |
| **IL** | JavaScript-rendered form with radio toggles. **reCAPTCHA challenge** on search submit. No images online (PII). | High (reCAPTCHA) |
| **VA** | ASP.NET MVC. reCAPTCHA v3 (invisible). Playwright scored 0.9 (pass). Structured HTML table results. `/UCCOnlineSearch/GetCrtificateDate` REST endpoint discovered. | Medium |
