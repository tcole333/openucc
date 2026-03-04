"""API endpoint tests using FastAPI test client against real PostgreSQL."""
from datetime import date

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from openucc.api.app import create_app
from openucc.db.engine import get_session
from openucc.db.models import Debtor, Filing, Jurisdiction, SecuredParty


@pytest_asyncio.fixture
async def seed_data(session: AsyncSession):
    """Seed test data for API tests."""
    session.add(Jurisdiction(code="CT", name="Connecticut", tier=1, scraper_status="active", total_filings=2))

    f1 = Filing(
        jurisdiction="CT",
        filing_number="API001",
        filing_type="initial",
        filing_category="ucc",
        filing_date=date(2024, 3, 1),
        status="active",
    )
    session.add(f1)
    await session.flush()

    session.add(Debtor(
        filing_id=f1.id, name="SEARCHABLE CORP", name_type="organization", organization_name="SEARCHABLE CORP"
    ))
    session.add(SecuredParty(
        filing_id=f1.id, name="LENDER ONE", name_type="organization", organization_name="LENDER ONE"
    ))

    f2 = Filing(
        jurisdiction="CT",
        filing_number="API002",
        filing_type="amendment",
        filing_category="irs_lien",
        filing_date=date(2024, 4, 1),
        status="terminated",
    )
    session.add(f2)
    await session.flush()

    session.add(Debtor(filing_id=f2.id, name="OTHER ENTITY LLC", name_type="organization"))
    await session.commit()

    return {"f1_id": f1.id, "f2_id": f2.id}


@pytest_asyncio.fixture
async def client(session, seed_data):
    app = create_app()

    async def override_session():
        yield session

    app.dependency_overrides[get_session] = override_session
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac, seed_data


@pytest.mark.integration
@pytest.mark.asyncio
async def test_health(client):
    ac, _ = client
    resp = await ac.get("/api/v1/health")
    assert resp.status_code == 200
    assert resp.json()["status"] == "healthy"


@pytest.mark.integration
@pytest.mark.asyncio
async def test_list_jurisdictions(client):
    ac, _ = client
    resp = await ac.get("/api/v1/jurisdictions")
    assert resp.status_code == 200
    data = resp.json()
    assert len(data) >= 1
    assert data[0]["code"] == "CT"


@pytest.mark.integration
@pytest.mark.asyncio
async def test_list_filings(client):
    ac, _ = client
    resp = await ac.get("/api/v1/filings")
    assert resp.status_code == 200
    data = resp.json()
    assert len(data["items"]) == 2


@pytest.mark.integration
@pytest.mark.asyncio
async def test_list_filings_filter_status(client):
    ac, _ = client
    resp = await ac.get("/api/v1/filings?status=terminated")
    assert resp.status_code == 200
    items = resp.json()["items"]
    assert len(items) == 1
    assert items[0]["filing_number"] == "API002"


@pytest.mark.integration
@pytest.mark.asyncio
async def test_get_filing_detail(client):
    ac, seed = client
    resp = await ac.get(f"/api/v1/filings/{seed['f1_id']}")
    assert resp.status_code == 200
    data = resp.json()
    assert data["filing_number"] == "API001"
    assert len(data["debtors"]) == 1
    assert data["debtors"][0]["name"] == "SEARCHABLE CORP"
    assert len(data["secured_parties"]) == 1


@pytest.mark.integration
@pytest.mark.asyncio
async def test_get_filing_not_found(client):
    ac, _ = client
    resp = await ac.get("/api/v1/filings/999999")
    assert resp.status_code == 404


@pytest.mark.integration
@pytest.mark.asyncio
async def test_search_debtors(client):
    ac, _ = client
    resp = await ac.get("/api/v1/debtors?q=SEARCHABLE")
    assert resp.status_code == 200
    items = resp.json()["items"]
    assert len(items) >= 1
    assert items[0]["name"] == "SEARCHABLE CORP"


@pytest.mark.integration
@pytest.mark.asyncio
async def test_search_secured_parties(client):
    ac, _ = client
    resp = await ac.get("/api/v1/secured-parties?q=LENDER")
    assert resp.status_code == 200
    items = resp.json()["items"]
    assert len(items) >= 1


@pytest.mark.integration
@pytest.mark.asyncio
async def test_list_filings_empty_result(client):
    ac, _ = client
    resp = await ac.get("/api/v1/filings?jurisdiction=ZZ")
    assert resp.status_code == 200
    data = resp.json()
    assert data["items"] == []
    assert data["next_cursor"] is None


@pytest.mark.integration
@pytest.mark.asyncio
async def test_unified_search(client):
    ac, _ = client
    resp = await ac.get("/api/v1/search?q=SEARCHABLE")
    assert resp.status_code == 200
    results = resp.json()
    assert len(results) >= 1
    assert results[0]["match_type"] == "debtor"
    assert results[0]["matched_name"] == "SEARCHABLE CORP"
