"""Tests for Colorado scraper multi-dataset join logic."""
from unittest.mock import patch

import pytest

from openucc.scrapers.co.scraper import ColoradoScraper


def _make_txn(fileid, txnid, **kwargs):
    return {
        "fileid": fileid,
        "transactionid": txnid,
        "transactiontype": kwargs.get("txn_type", "Initial Filing"),
        "filingtype": kwargs.get("filing_type", "ucc"),
        "documenttype": kwargs.get("doc_type", "UCC financing statement"),
        "filingdate": kwargs.get("filing_date", "2023-06-15"),
        "lapsedate": kwargs.get("lapse_date", "2028-06-15"),
        "terminationflag": kwargs.get("terminated", ""),
        "masterdocumentid": kwargs.get("master_id", ""),
    }


def _make_debtor(fileid, name, **kwargs):
    return {
        "fileid": fileid,
        "organizationname": name,
        "address1": kwargs.get("addr", "100 Main St"),
        "city": kwargs.get("city", "Denver"),
        "state": kwargs.get("state", "CO"),
        "zipcode": kwargs.get("zip", "80202"),
        "country": kwargs.get("country", "US"),
        "recordstatus": kwargs.get("status", "Active"),
        "efsuniqueid": kwargs.get("efs_id", ""),
    }


def _make_secured(fileid, name, **kwargs):
    return {
        "fileid": fileid,
        "organizationname": name,
        "address1": kwargs.get("addr", "200 Bank Blvd"),
        "address2": "",
        "city": kwargs.get("city", "Denver"),
        "state": kwargs.get("state", "CO"),
        "zipcode": kwargs.get("zip", "80203"),
        "country": kwargs.get("country", "US"),
        "assignor": kwargs.get("assignor", ""),
    }


def _make_collateral(fileid, desc, **kwargs):
    return {
        "fileid": fileid,
        "collateraldescription": desc,
        "additionalcollateraldescription": kwargs.get("addl", ""),
        "farmproductflag": kwargs.get("farm", ""),
        "farmproductallyears": kwargs.get("farm_all", ""),
    }


@pytest.mark.asyncio
async def test_co_joins_four_datasets():
    """CO scraper should join transactions, debtors, secured, collateral on fileid."""
    scraper = ColoradoScraper()

    txn_rows = [_make_txn("F001", "2023T001")]
    debtor_rows = [_make_debtor("F001", "COLORADO WIDGETS INC")]
    secured_rows = [_make_secured("F001", "ROCKY MOUNTAIN BANK")]
    collateral_rows = [_make_collateral("F001", "All inventory and equipment")]

    dataset_data = {
        "wffy-3uut": txn_rows,
        "8upq-58vz": debtor_rows,
        "ap62-sav4": secured_rows,
        "4am6-w6u4": collateral_rows,
    }

    async def mock_paginate(dataset_id, where=None):
        for row in dataset_data.get(dataset_id, []):
            yield row

    with patch.object(scraper, "_paginate", mock_paginate):
        filings = [f async for f in scraper.fetch_all()]

    assert len(filings) == 1
    f = filings[0]
    assert f.filing_number == "2023T001"
    assert f.jurisdiction == "CO"
    assert len(f.debtors) == 1
    assert f.debtors[0].name == "COLORADO WIDGETS INC"
    assert len(f.secured_parties) == 1
    assert f.secured_parties[0].name == "ROCKY MOUNTAIN BANK"
    assert len(f.collateral) == 1
    assert f.collateral[0].description == "All inventory and equipment"


@pytest.mark.asyncio
async def test_co_orphaned_parties_ignored():
    """Debtors/secured/collateral without matching transaction should be skipped."""
    scraper = ColoradoScraper()

    txn_rows = [_make_txn("F001", "2023T001")]
    debtor_rows = [
        _make_debtor("F001", "VALID DEBTOR"),
        _make_debtor("F999", "ORPHAN DEBTOR"),  # no matching transaction
    ]
    secured_rows = [_make_secured("F999", "ORPHAN BANK")]
    collateral_rows = []

    dataset_data = {
        "wffy-3uut": txn_rows,
        "8upq-58vz": debtor_rows,
        "ap62-sav4": secured_rows,
        "4am6-w6u4": collateral_rows,
    }

    async def mock_paginate(dataset_id, where=None):
        for row in dataset_data.get(dataset_id, []):
            yield row

    with patch.object(scraper, "_paginate", mock_paginate):
        filings = [f async for f in scraper.fetch_all()]

    assert len(filings) == 1
    assert len(filings[0].debtors) == 1
    assert filings[0].debtors[0].name == "VALID DEBTOR"
    assert len(filings[0].secured_parties) == 0


@pytest.mark.asyncio
async def test_co_terminated_status():
    scraper = ColoradoScraper()

    txn_rows = [_make_txn("F001", "2023T001", terminated="true")]
    dataset_data = {"wffy-3uut": txn_rows, "8upq-58vz": [], "ap62-sav4": [], "4am6-w6u4": []}

    async def mock_paginate(dataset_id, where=None):
        for row in dataset_data.get(dataset_id, []):
            yield row

    with patch.object(scraper, "_paginate", mock_paginate):
        filings = [f async for f in scraper.fetch_all()]

    assert filings[0].status == "terminated"


@pytest.mark.asyncio
async def test_co_farm_product_flags():
    scraper = ColoradoScraper()

    txn_rows = [_make_txn("F001", "2023T001")]
    collateral_rows = [_make_collateral("F001", "Crops and livestock", farm="true", farm_all="true")]
    dataset_data = {"wffy-3uut": txn_rows, "8upq-58vz": [], "ap62-sav4": [], "4am6-w6u4": collateral_rows}

    async def mock_paginate(dataset_id, where=None):
        for row in dataset_data.get(dataset_id, []):
            yield row

    with patch.object(scraper, "_paginate", mock_paginate):
        filings = [f async for f in scraper.fetch_all()]

    assert filings[0].collateral[0].is_farm_product is True
    assert filings[0].collateral[0].farm_product_all_years is True
