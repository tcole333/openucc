"""API endpoint tests using FastAPI test client against real PostgreSQL."""
from datetime import date

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from openucc.api.app import create_app
from openucc.api_keys import create_api_key
from openucc.db.engine import get_session
from openucc.db.models import (
    ApiKey,
    ApiUsageDaily,
    Collateral,
    Debtor,
    Filing,
    FilingHistory,
    Jurisdiction,
    SecuredParty,
)


@pytest_asyncio.fixture
async def test_sessionmaker(async_engine):
    return async_sessionmaker(async_engine, class_=AsyncSession, expire_on_commit=False)


@pytest_asyncio.fixture
async def db_session(test_sessionmaker) -> AsyncSession:
    async with test_sessionmaker() as session:
        yield session


@pytest_asyncio.fixture
async def seed_data(test_sessionmaker):
    """Seed test data for API tests."""
    async with test_sessionmaker() as session:
        await session.execute(delete(ApiUsageDaily))
        await session.execute(delete(ApiKey))
        await session.execute(delete(Filing))

        jurisdiction = await session.get(Jurisdiction, "CT")
        jurisdiction.total_filings = 3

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
        session.add(Debtor(
            filing_id=f1.id,
            name="SEARCHABLE HOLDINGS",
            name_type="organization",
            organization_name="SEARCHABLE HOLDINGS",
        ))
        session.add(SecuredParty(
            filing_id=f1.id, name="LENDER ONE", name_type="organization", organization_name="LENDER ONE"
        ))
        session.add(SecuredParty(
            filing_id=f1.id, name="LENDER ONE TRUST", name_type="organization", organization_name="LENDER ONE TRUST"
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
        session.add(Collateral(filing_id=f2.id, description="Searchable inventory and equipment"))

        f3 = Filing(
            jurisdiction="CT",
            filing_number="API003",
            filing_type="initial",
            filing_category="ucc",
            filing_date=date(2024, 5, 1),
            status="active",
        )
        session.add(f3)
        await session.flush()

        session.add(Debtor(
            filing_id=f3.id,
            name="SEARCHABLE LOGISTICS",
            name_type="organization",
            organization_name="SEARCHABLE LOGISTICS",
        ))
        session.add(SecuredParty(
            filing_id=f3.id, name="LENDER ONE CAPITAL", name_type="organization", organization_name="LENDER ONE CAPITAL"
        ))
        await session.commit()

        return {"f1_id": f1.id, "f2_id": f2.id, "f3_id": f3.id}


@pytest_asyncio.fixture
async def api_key(test_sessionmaker):
    async with test_sessionmaker() as session:
        _, raw_key = await create_api_key(session, label="test-suite")
        return raw_key


@pytest_asyncio.fixture
async def unauth_client(test_sessionmaker, seed_data):
    app = create_app()
    app.state.async_session_factory = test_sessionmaker

    async def override_session():
        async with test_sessionmaker() as session:
            yield session

    app.dependency_overrides[get_session] = override_session
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac, seed_data


@pytest_asyncio.fixture
async def client(unauth_client, api_key):
    ac, seed_data = unauth_client
    ac.headers["X-API-Key"] = api_key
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
async def test_non_health_routes_require_api_key(unauth_client):
    ac, _ = unauth_client
    resp = await ac.get("/api/v1/filings")
    assert resp.status_code == 401
    assert resp.json()["detail"] == "Missing X-API-Key header"


@pytest.mark.integration
@pytest.mark.asyncio
async def test_invalid_api_key_is_rejected(unauth_client):
    ac, _ = unauth_client
    resp = await ac.get("/api/v1/filings", headers={"X-API-Key": "opk_live_invalid"})
    assert resp.status_code == 401
    assert resp.json()["detail"] == "Invalid API key"


@pytest.mark.integration
@pytest.mark.asyncio
async def test_list_jurisdictions(client):
    ac, _ = client
    resp = await ac.get("/api/v1/jurisdictions")
    assert resp.status_code == 200
    data = resp.json()
    assert len(data) >= 1
    ct = next(item for item in data if item["code"] == "CT")
    co = next(item for item in data if item["code"] == "CO")
    fl = next(item for item in data if item["code"] == "FL")
    ne = next(item for item in data if item["code"] == "NE")
    nm = next(item for item in data if item["code"] == "NM")
    or_ = next(item for item in data if item["code"] == "OR")
    wi = next(item for item in data if item["code"] == "WI")
    assert ct["implementation_status"] == "validated"
    assert ct["coverage_level"] == "full"
    assert ct["supports_incremental"] is True
    assert co["implementation_status"] == "validated"
    assert co["coverage_level"] == "full"
    assert co["supports_individual_debtors"] is True
    assert ne["implementation_status"] == "validated"
    assert ne["coverage_level"] == "partial"
    assert ne["supports_individual_debtors"] is False
    assert fl["coverage_level"] == "partial"
    assert fl["supports_incremental"] is False
    assert nm["implementation_status"] == "validated"
    assert nm["coverage_level"] == "partial"
    assert nm["supports_individual_debtors"] is True
    assert or_["implementation_status"] == "validated"
    assert or_["coverage_level"] == "full"
    assert wi["implementation_status"] == "validated"
    assert wi["coverage_level"] == "full"
    assert wi["supports_individual_debtors"] is True


@pytest.mark.integration
@pytest.mark.asyncio
async def test_list_filings(client):
    ac, _ = client
    resp = await ac.get("/api/v1/filings")
    assert resp.status_code == 200
    data = resp.json()
    assert len(data["items"]) == 3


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
    assert len(data["debtors"]) == 2
    assert data["debtors"][0]["name"] == "SEARCHABLE CORP"
    assert len(data["secured_parties"]) == 2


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
    data = resp.json()
    assert len(data["items"]) >= 2
    assert data["items"][0]["match_type"] == "debtor"
    assert data["items"][0]["matched_name"] in {"SEARCHABLE CORP", "SEARCHABLE LOGISTICS"}
    assert data["items"][0]["score"] >= data["items"][-1]["score"]


@pytest.mark.integration
@pytest.mark.asyncio
async def test_list_filings_debtor_filter_deduplicates_join_matches(client):
    ac, _ = client
    resp = await ac.get("/api/v1/filings?debtor_name=SEARCHABLE")
    assert resp.status_code == 200
    items = resp.json()["items"]
    assert len(items) == 2
    assert {item["filing_number"] for item in items} == {"API001", "API003"}


@pytest.mark.integration
@pytest.mark.asyncio
async def test_filings_by_secured_party_deduplicates_matches(client):
    ac, _ = client
    resp = await ac.get("/api/v1/secured-parties/LENDER/filings")
    assert resp.status_code == 200
    items = resp.json()["items"]
    assert len(items) == 2
    assert {item["filing_number"] for item in items} == {"API001", "API003"}


@pytest.mark.integration
@pytest.mark.asyncio
async def test_unified_search_cursor_pagination(client):
    ac, _ = client
    first = await ac.get("/api/v1/search?q=SEARCHABLE&limit=1")
    assert first.status_code == 200
    first_data = first.json()
    assert len(first_data["items"]) == 1
    assert first_data["next_cursor"] is not None

    second = await ac.get(f"/api/v1/search?q=SEARCHABLE&limit=1&cursor={first_data['next_cursor']}")
    assert second.status_code == 200
    second_data = second.json()
    assert len(second_data["items"]) == 1
    assert second_data["items"][0]["filing_id"] != first_data["items"][0]["filing_id"]


@pytest.mark.integration
@pytest.mark.asyncio
async def test_api_exposes_individual_colorado_party_fields(client, db_session: AsyncSession):
    ac, _ = client
    filing = Filing(
        jurisdiction="CO",
        filing_number="COAPI001",
        filing_type="initial",
        filing_category="ucc",
        filing_date=date(2024, 1, 2),
        status="active",
    )
    db_session.add(filing)
    await db_session.flush()
    db_session.add(Debtor(
        filing_id=filing.id,
        name="Ellen E Jimenez",
        name_type="individual",
        first_name="Ellen",
        middle_name="E",
        last_name="Jimenez",
    ))
    await db_session.commit()

    resp = await ac.get(f"/api/v1/filings/{filing.id}")
    assert resp.status_code == 200
    data = resp.json()
    assert data["jurisdiction"] == "CO"
    assert data["debtors"][0]["name_type"] == "individual"
    assert data["debtors"][0]["first_name"] == "Ellen"
    assert data["debtors"][0]["last_name"] == "Jimenez"


@pytest.mark.integration
@pytest.mark.asyncio
async def test_api_exposes_florida_history_without_collateral(client, db_session: AsyncSession):
    ac, _ = client
    filing = Filing(
        jurisdiction="FL",
        filing_number="FLAPI001",
        filing_type="initial",
        filing_type_detail="UCC1",
        filing_category="ucc",
        filing_date=date(2024, 1, 2),
        lapse_date=date(2029, 1, 2),
        status="active",
    )
    db_session.add(filing)
    await db_session.flush()

    db_session.add(Debtor(
        filing_id=filing.id,
        name="Jackson Martine",
        name_type="individual",
    ))
    db_session.add(SecuredParty(
        filing_id=filing.id,
        name="Amplus 223 Trust",
        name_type="organization",
        organization_name="Amplus 223 Trust",
    ))
    db_session.add(FilingHistory(
        filing_id=filing.id,
        action_type="change_entity",
        action_date=date(2024, 1, 2),
        action_filing_number="202400000938",
        description="CHANGE ENTITY",
    ))
    await db_session.commit()

    resp = await ac.get(f"/api/v1/filings/{filing.id}")
    assert resp.status_code == 200
    data = resp.json()
    assert data["jurisdiction"] == "FL"
    assert data["collateral"] == []
    assert len(data["history"]) == 1
    assert data["history"][0]["action_type"] == "change_entity"
    assert data["secured_parties"][0]["name"] == "Amplus 223 Trust"


@pytest.mark.integration
@pytest.mark.asyncio
async def test_revoked_api_key_is_rejected(unauth_client, db_session: AsyncSession):
    ac, _ = unauth_client
    api_key, raw_key = await create_api_key(db_session, label="revoked-key")
    api_key.is_active = False
    await db_session.commit()

    resp = await ac.get("/api/v1/filings", headers={"X-API-Key": raw_key})
    assert resp.status_code == 401
    assert resp.json()["detail"] == "Invalid API key"


@pytest.mark.integration
@pytest.mark.asyncio
async def test_daily_quota_is_enforced(unauth_client, db_session: AsyncSession):
    ac, _ = unauth_client
    _, raw_key = await create_api_key(db_session, label="quota-key", daily_quota=1)

    first = await ac.get("/api/v1/filings", headers={"X-API-Key": raw_key})
    assert first.status_code == 200

    second = await ac.get("/api/v1/filings", headers={"X-API-Key": raw_key})
    assert second.status_code == 429
    assert second.json()["detail"] == "Daily API quota exceeded"


@pytest.mark.integration
@pytest.mark.asyncio
async def test_api_usage_rolls_up_by_route_and_status(client, db_session: AsyncSession):
    ac, seed = client

    first = await ac.get("/api/v1/filings")
    second = await ac.get("/api/v1/filings")
    detail = await ac.get(f"/api/v1/filings/{seed['f1_id']}")

    assert first.status_code == 200
    assert second.status_code == 200
    assert detail.status_code == 200

    usage_result = await db_session.execute(select(ApiUsageDaily).order_by(ApiUsageDaily.route_pattern))
    usage_rows = usage_result.scalars().all()

    list_row = next(row for row in usage_rows if row.route_pattern == "/api/v1/filings")
    detail_row = next(row for row in usage_rows if row.route_pattern == "/api/v1/filings/{filing_id}")

    assert list_row.request_count == 2
    assert list_row.status_class == "2xx"
    assert detail_row.request_count == 1
    assert detail_row.status_class == "2xx"
