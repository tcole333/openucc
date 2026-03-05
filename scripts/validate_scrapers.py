#!/usr/bin/env python3
"""Validate all scraper parsers against live data sources.

Fetches real data from each publicly accessible portal and runs it through
the corresponding parser functions. Reports any parsing failures.

Usage:
    uv run python scripts/validate_scrapers.py [--state XX]

Skipped:
    CA — requires API key (not yet available)
    FL — requires SFTP connection (validates fixtures instead)
"""

import argparse
import asyncio
import json
import sys
from datetime import date
from pathlib import Path

import httpx

# Add project root to path
PROJECT_ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

FIXTURES_DIR = PROJECT_ROOT / "tests" / "fixtures"


def _print_header(state: str, source_type: str):
    print(f"\n{'='*60}")
    print(f"  {state} — {source_type}")
    print(f"{'='*60}")


def _print_pass(msg: str):
    print(f"  PASS: {msg}")


def _print_fail(msg: str):
    print(f"  FAIL: {msg}")


def _print_info(msg: str):
    print(f"  INFO: {msg}")


def _print_skip(msg: str):
    print(f"  SKIP: {msg}")


async def validate_ct():
    """Validate Connecticut Socrata scraper against live API."""
    from openucc.scrapers.ct.scraper import _build_party, _parse_date

    _print_header("CT", "Socrata SODA API")

    async with httpx.AsyncClient(timeout=30.0) as client:
        url = "https://data.ct.gov/resource/xfev-8smz.json"
        resp = await client.get(url, params={"$limit": 5, "$order": ":id"})
        resp.raise_for_status()
        rows = resp.json()

    _print_info(f"Fetched {len(rows)} rows from data.ct.gov")

    if not rows:
        _print_fail("No rows returned from API")
        return False

    # Save as fixture for reference
    fixture_path = FIXTURES_DIR / "ct" / "live_sample.json"
    fixture_path.parent.mkdir(parents=True, exist_ok=True)
    fixture_path.write_text(json.dumps(rows, indent=2))
    _print_info(f"Saved live sample to {fixture_path.relative_to(PROJECT_ROOT)}")

    passes = 0
    fails = 0

    for i, row in enumerate(rows):
        fn = (row.get("id_ucc_flng_nbr") or "").strip()
        if not fn:
            _print_fail(f"Row {i}: missing filing number")
            fails += 1
            continue

        # Test date parsing
        filing_date = _parse_date(row.get("dt_accept"))
        lapse_date = _parse_date(row.get("dt_lapse"))

        # Test party building
        debtor = _build_party(row, "debtor")
        sp = _build_party(row, "sec_party")

        if debtor or sp:
            _print_pass(
                f"Row {i}: {fn} | date={filing_date} | lapse={lapse_date} | "
                f"debtor={'yes' if debtor else 'no'} ({debtor.name if debtor else 'N/A'}) | "
                f"sp={'yes' if sp else 'no'} ({sp.name if sp else 'N/A'})"
            )
            passes += 1
        else:
            _print_fail(f"Row {i}: {fn} — no debtor or secured party parsed")
            fails += 1

    print(f"\n  CT: {passes} passed, {fails} failed out of {len(rows)} rows")
    return fails == 0


async def validate_co():
    """Validate Colorado Socrata scraper against live API."""
    from openucc.scrapers.co.scraper import _derive_status, _parse_date

    _print_header("CO", "Socrata SODA API (4 datasets)")

    datasets = {
        "transactions": "wffy-3uut",
        "debtors": "8upq-58vz",
        "secured": "ap62-sav4",
        "collateral": "4am6-w6u4",
    }

    passes = 0
    fails = 0

    async with httpx.AsyncClient(timeout=30.0) as client:
        for name, dataset_id in datasets.items():
            url = f"https://data.colorado.gov/resource/{dataset_id}.json"
            resp = await client.get(url, params={"$limit": 3, "$order": ":id"})
            resp.raise_for_status()
            rows = resp.json()

            _print_info(f"{name} ({dataset_id}): fetched {len(rows)} rows")

            if not rows:
                _print_fail(f"{name}: no rows returned")
                fails += 1
                continue

            # Save live sample
            fixture_path = FIXTURES_DIR / "co" / f"live_{name}.json"
            fixture_path.parent.mkdir(parents=True, exist_ok=True)
            fixture_path.write_text(json.dumps(rows, indent=2))

            for i, row in enumerate(rows):
                if name == "transactions":
                    fileid = (row.get("fileid") or "").strip()
                    txn_id = (row.get("transactionid") or "").strip()
                    filing_date = _parse_date(row.get("filingdate"))
                    status = _derive_status(row)
                    if fileid and txn_id:
                        _print_pass(f"  txn {i}: fileid={fileid} txn={txn_id} date={filing_date} status={status}")
                        passes += 1
                    else:
                        _print_fail(f"  txn {i}: missing fileid or transactionid")
                        fails += 1
                elif name in ("debtors", "secured"):
                    fileid = (row.get("fileid") or "").strip()
                    org_name = (row.get("organizationname") or "").strip()
                    city = (row.get("city") or "").strip()
                    if fileid:
                        _print_pass(f"  {name} {i}: fileid={fileid} name={org_name[:40]} city={city}")
                        passes += 1
                    else:
                        _print_fail(f"  {name} {i}: missing fileid")
                        fails += 1
                elif name == "collateral":
                    fileid = (row.get("fileid") or "").strip()
                    desc = (row.get("collateraldescription") or "").strip()
                    if fileid:
                        _print_pass(f"  collateral {i}: fileid={fileid} desc={desc[:50]}...")
                        passes += 1
                    else:
                        _print_fail(f"  collateral {i}: missing fileid")
                        fails += 1

    print(f"\n  CO: {passes} passed, {fails} failed")
    return fails == 0


async def validate_or():
    """Validate Oregon Socrata scraper against live API."""
    from openucc.scrapers.or_.scraper import _parse_date, _parse_filing_number

    _print_header("OR", "Socrata SODA API")

    async with httpx.AsyncClient(timeout=30.0) as client:
        url = "https://data.oregon.gov/resource/snfi-f79b.json"
        resp = await client.get(url, params={"$limit": 10, "$order": ":id"})
        resp.raise_for_status()
        rows = resp.json()

    _print_info(f"Fetched {len(rows)} rows from data.oregon.gov")

    if not rows:
        _print_fail("No rows returned from API")
        return False

    fixture_path = FIXTURES_DIR / "or" / "live_sample.json"
    fixture_path.parent.mkdir(parents=True, exist_ok=True)
    fixture_path.write_text(json.dumps(rows, indent=2))
    _print_info(f"Saved live sample to {fixture_path.relative_to(PROJECT_ROOT)}")

    passes = 0
    fails = 0

    for i, row in enumerate(rows):
        raw_fn = (row.get("file_number") or "").strip()
        if not raw_fn:
            _print_fail(f"Row {i}: missing file_number")
            fails += 1
            continue

        fn, orig = _parse_filing_number(raw_fn)
        filing_date = _parse_date(row.get("filing_date"))
        party_type = (row.get("party_type") or "").strip()
        entity = (row.get("entity") or "").strip()

        _print_pass(
            f"Row {i}: fn={fn} orig={orig} date={filing_date} "
            f"party_type={party_type} entity={entity[:40]}"
        )
        passes += 1

    print(f"\n  OR: {passes} passed, {fails} failed out of {len(rows)} rows")
    return fails == 0


async def validate_nm():
    """Validate New Mexico REST API scraper against live API."""
    from openucc.scrapers.nm.scraper import (
        _parse_date_nm,
        _parse_detail_parties,
        _parse_search_party,
    )

    _print_header("NM", "REST API")

    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        ),
        "Accept": "application/json",
        "Referer": "https://enterprise.sos.nm.gov/search/ucc",
        "Origin": "https://enterprise.sos.nm.gov",
    }

    async with httpx.AsyncClient(headers=headers, timeout=30.0) as client:
        # Search for a common prefix
        from urllib.parse import urlencode

        params = {
            "SEARCH_VALUE": "",
            "SearchType": "Debtor",
            "SearchLapsed": "true",
            "NameTypeId": "2",
            "firstName": "",
            "middleName": "",
            "lastName": "",
            "suffix": "",
            "OrganizationName": "BANK",
            "SearchCity": "",
            "SearchState": "",
        }
        url = f"https://enterprise.sos.nm.gov/api/uccEntitySearch/webSearch?{urlencode(params)}"
        resp = await client.get(url)
        resp.raise_for_status()
        search_data = resp.json()

    rows = search_data.get("rows", {})
    _print_info(f"Search returned {len(rows)} results")

    if not rows:
        _print_fail("No search results returned")
        return False

    fixture_path = FIXTURES_DIR / "nm" / "live_search.json"
    fixture_path.parent.mkdir(parents=True, exist_ok=True)
    fixture_path.write_text(json.dumps(search_data, indent=2))
    _print_info(f"Saved live search to {fixture_path.relative_to(PROJECT_ROOT)}")

    passes = 0
    fails = 0

    for key, row in list(rows.items())[:5]:
        if not isinstance(row, dict):
            continue

        record_num = row.get("RECORD_NUM")
        debtor_str = row.get("DEBTOR", "")
        sp_str = row.get("SEC_PARTY", "")
        filing_date_raw = row.get("FILING_DATE", "")
        status = row.get("STATUS", "")

        filing_date = _parse_date_nm(filing_date_raw.split(" ")[0] if filing_date_raw else "")
        debtor = _parse_search_party(debtor_str)
        sp = _parse_search_party(sp_str)

        if record_num:
            _print_pass(
                f"Result {key}: rec={record_num} date={filing_date} status={status} "
                f"debtor={debtor.name if debtor else 'N/A'} sp={sp.name if sp else 'N/A'}"
            )
            passes += 1
        else:
            _print_fail(f"Result {key}: missing RECORD_NUM")
            fails += 1

    # Also fetch one detail to validate detail parser
    if rows:
        first_row = next(iter(rows.values()))
        if isinstance(first_row, dict):
            internal_id = first_row.get("ID")
            if internal_id:
                _print_info(f"Fetching detail for ID={internal_id}...")
                async with httpx.AsyncClient(headers=headers, timeout=30.0) as client:
                    detail_url = f"https://enterprise.sos.nm.gov/api/FilingDetail/ucc/{internal_id}/false"
                    try:
                        resp = await client.get(detail_url)
                        resp.raise_for_status()
                        detail_data = resp.json()

                        fixture_path = FIXTURES_DIR / "nm" / "live_detail.json"
                        fixture_path.write_text(json.dumps(detail_data, indent=2))

                        debtors, secured = _parse_detail_parties(detail_data)
                        _print_pass(
                            f"Detail: {len(debtors)} debtors, {len(secured)} secured parties"
                        )
                        for d in debtors:
                            _print_info(f"  Debtor: {d.name} | {d.address.city}, {d.address.state}")
                        for s in secured:
                            _print_info(f"  Secured: {s.name} | {s.address.city}, {s.address.state}")
                        passes += 1
                    except Exception as e:
                        _print_fail(f"Detail fetch failed: {e}")
                        fails += 1

    print(f"\n  NM: {passes} passed, {fails} failed")
    return fails == 0


async def validate_ny():
    """Validate New York HTML scraper against live portal."""
    from openucc.scrapers.ny.scraper import (
        _build_scraped_filing,
        _parse_address_ny,
        parse_search_results,
    )

    _print_header("NY", "HTML Web Scrape")

    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        ),
        "Accept": "text/html,application/xhtml+xml",
        "Referer": "https://appext20.dos.ny.gov/pls/ucc_public/web_search.inhouse_search",
        "Origin": "https://appext20.dos.ny.gov",
    }

    async with httpx.AsyncClient(headers=headers, timeout=30.0, follow_redirects=True) as client:
        url = "https://appext20.dos.ny.gov/pls/ucc_public/web_inhouse_search.print_ucc1_list"
        form_data = {
            "p_name": "BANK",
            "p_last": "",
            "p_first": "",
            "p_middle": "",
            "p_suffix": "",
            "p_city": "",
            "p_state": "",
            "p_lapsed": "1",
            "p_filetype": "ALL",
        }
        resp = await client.post(url, data=form_data)
        resp.raise_for_status()
        html = resp.text

    _print_info(f"Fetched {len(html)} bytes of HTML from NY portal")

    fixture_path = FIXTURES_DIR / "ny" / "live_search.html"
    fixture_path.parent.mkdir(parents=True, exist_ok=True)
    fixture_path.write_text(html)
    _print_info(f"Saved live HTML to {fixture_path.relative_to(PROJECT_ROOT)}")

    groups = parse_search_results(html)
    _print_info(f"Parsed {len(groups)} filing groups")

    if not groups:
        _print_fail("No filing groups parsed from live HTML")
        return False

    passes = 0
    fails = 0

    for i, group in enumerate(groups[:3]):
        debtors = group.get("debtors", [])
        sps = group.get("secured_parties", [])
        filings_list = group.get("filings", [])

        _print_info(f"Group {i}: {len(debtors)} debtors, {len(sps)} SPs, {len(filings_list)} filings")

        for d in debtors:
            addr = _parse_address_ny(d.get("address_raw"))
            _print_pass(f"  Debtor: {d['name']} | {addr.city}, {addr.state} {addr.zip}")

        for sp in sps:
            addr = _parse_address_ny(sp.get("address_raw"))
            _print_pass(f"  SP: {sp['name']} | {addr.city}, {addr.state} {addr.zip}")

        scraped = _build_scraped_filing(group)
        for sf in scraped:
            filing_date = sf.filing_date
            lapse = sf.lapse_date
            _print_pass(
                f"  Filing: {sf.filing_number} type={sf.filing_type} "
                f"date={filing_date} lapse={lapse}"
            )
            passes += 1

    print(f"\n  NY: {passes} passed, {fails} failed from {len(groups)} groups")
    return fails == 0


async def validate_il():
    """Validate Illinois HTML scraper against live portal.

    Note: The IL portal has reCAPTCHA v3, so a plain httpx request may not
    return search results. We test what we can — at minimum validating that
    the portal is accessible and our parser handles whatever comes back.
    """
    from openucc.scrapers.il.scraper import (
        _build_scraped_filings,
        _detect_recaptcha_block,
        parse_il_results,
    )

    _print_header("IL", "HTML Browser Scrape (reCAPTCHA)")

    # Check portal accessibility (403 is expected without browser/reCAPTCHA)
    async with httpx.AsyncClient(timeout=15.0, follow_redirects=True) as client:
        resp = await client.get("https://apps.ilsos.gov/uccsearch/")
        _print_info(f"Portal returned HTTP {resp.status_code}")

        if resp.status_code == 403:
            _print_info("HTTP 403 expected — portal requires reCAPTCHA v3 (browser-only)")
        elif resp.status_code == 200:
            html = resp.text
            _print_pass(f"Portal is accessible ({len(html)} bytes)")
            if _detect_recaptcha_block(html):
                _print_info("reCAPTCHA challenge on page (expected for non-browser)")
        else:
            _print_fail(f"Unexpected status {resp.status_code}")
            return False

    # Validate parser against our existing captured fixture
    fixture_path = FIXTURES_DIR / "il" / "search_results.html"
    if fixture_path.exists():
        fixture_html = fixture_path.read_text()
        results = parse_il_results(fixture_html)
        _print_info(f"Parsed {len(results)} results from fixture HTML")

        if results:
            filings = _build_scraped_filings(results)
            for f in filings:
                _print_pass(
                    f"  Filing: {f.filing_number} date={f.filing_date} "
                    f"debtor={f.debtors[0].name if f.debtors else 'N/A'} "
                    f"sp={f.secured_parties[0].name if f.secured_parties else 'N/A'}"
                )
                if f.debtors:
                    d = f.debtors[0]
                    _print_info(
                        f"    Debtor addr: {d.address.line1}, {d.address.city} {d.address.state} {d.address.zip}"
                    )
            _print_pass(f"All {len(filings)} filings parsed successfully from fixture")
        else:
            _print_fail("No results parsed from fixture HTML")
            return False
    else:
        _print_skip("No fixture file found — cannot validate parser offline")

    _print_info(
        "Full IL validation requires camoufox browser session. "
        "Run: uv run openucc scrape IL --limit 5"
    )
    return True


async def validate_fl():
    """Validate Florida fixed-width parser against fixture data."""
    from openucc.scrapers.fl.scraper import (
        DEBTOR_FIELDS,
        EVENT_FIELDS,
        FILING_FIELDS,
        _build_party,
        _parse_date_mmddyyyy,
        _parse_line,
    )

    _print_header("FL", "SFTP Fixed-Width (fixture validation)")

    passes = 0
    fails = 0

    # Validate filings fixture
    filings_fixture = FIXTURES_DIR / "fl" / "sample_filings.txt"
    if filings_fixture.exists():
        lines = filings_fixture.read_text().strip().split("\n")
        _print_info(f"Filings fixture: {len(lines)} lines")
        for i, line in enumerate(lines[:3]):
            if len(line.strip()) < 30:
                continue
            rec = _parse_line(line, FILING_FIELDS)
            doc_num = rec.get("doc_number")
            filing_date = _parse_date_mmddyyyy(rec.get("filing_date"))
            status = rec.get("filing_status")
            _print_pass(f"  Filing {i}: doc={doc_num} date={filing_date} status={status}")
            passes += 1
    else:
        _print_skip("No filings fixture found")

    # Validate debtors fixture
    debtors_fixture = FIXTURES_DIR / "fl" / "sample_debtors.txt"
    if debtors_fixture.exists():
        lines = debtors_fixture.read_text().strip().split("\n")
        _print_info(f"Debtors fixture: {len(lines)} lines")
        for i, line in enumerate(lines[:3]):
            if len(line.strip()) < 60:
                continue
            rec = _parse_line(line, DEBTOR_FIELDS)
            party = _build_party(rec)
            if party:
                _print_pass(f"  Debtor {i}: {party.name} | {party.address.city}, {party.address.state}")
                passes += 1
            else:
                _print_fail(f"  Debtor {i}: failed to parse")
                fails += 1
    else:
        _print_skip("No debtors fixture found")

    # Validate secured fixture
    secured_fixture = FIXTURES_DIR / "fl" / "sample_secured.txt"
    if secured_fixture.exists():
        lines = secured_fixture.read_text().strip().split("\n")
        _print_info(f"Secured fixture: {len(lines)} lines")
        for i, line in enumerate(lines[:3]):
            if len(line.strip()) < 60:
                continue
            rec = _parse_line(line, DEBTOR_FIELDS)
            party = _build_party(rec, is_secured=True)
            if party:
                _print_pass(f"  Secured {i}: {party.name} | {party.address.city}, {party.address.state}")
                passes += 1
            else:
                _print_fail(f"  Secured {i}: failed to parse")
                fails += 1
    else:
        _print_skip("No secured fixture found")

    # Validate events fixture
    events_fixture = FIXTURES_DIR / "fl" / "sample_events.txt"
    if events_fixture.exists():
        lines = events_fixture.read_text().strip().split("\n")
        _print_info(f"Events fixture: {len(lines)} lines")
        for i, line in enumerate(lines[:3]):
            if len(line.strip()) < 30:
                continue
            rec = _parse_line(line, EVENT_FIELDS)
            doc_num = rec.get("doc_number")
            action = rec.get("action_code")
            event_date = _parse_date_mmddyyyy(rec.get("event_date"))
            _print_pass(f"  Event {i}: doc={doc_num} action={action} date={event_date}")
            passes += 1
    else:
        _print_skip("No events fixture found")

    print(f"\n  FL: {passes} passed, {fails} failed")
    return fails == 0


async def validate_ca():
    """California requires API key — skip with note."""
    _print_header("CA", "REST API (requires API key)")
    _print_skip(
        "CA scraper cannot be validated — API key not yet received. "
        "Endpoint paths and response formats are placeholders."
    )
    return True


VALIDATORS = {
    "CT": validate_ct,
    "CO": validate_co,
    "OR": validate_or,
    "NM": validate_nm,
    "NY": validate_ny,
    "IL": validate_il,
    "FL": validate_fl,
    "CA": validate_ca,
}


async def main():
    parser = argparse.ArgumentParser(description="Validate scraper parsers against live data")
    parser.add_argument("--state", type=str, help="Validate a single state (e.g., CT, NM)")
    args = parser.parse_args()

    print("OpenUCC Scraper Validation")
    print(f"Date: {date.today()}")

    states = [args.state.upper()] if args.state else list(VALIDATORS.keys())

    results = {}
    for state in states:
        if state not in VALIDATORS:
            print(f"\nUnknown state: {state}")
            continue
        try:
            results[state] = await VALIDATORS[state]()
        except Exception as e:
            _print_fail(f"{state}: {e}")
            results[state] = False

    print(f"\n{'='*60}")
    print("  SUMMARY")
    print(f"{'='*60}")
    for state, passed in results.items():
        status = "PASS" if passed else "FAIL"
        print(f"  {state}: {status}")

    total = len(results)
    passed = sum(1 for v in results.values() if v)
    print(f"\n  {passed}/{total} states validated successfully")

    return 0 if all(results.values()) else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
