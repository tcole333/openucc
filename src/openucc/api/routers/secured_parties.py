from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from openucc.api.schemas.models import FilingListItem, PaginatedResponse, SecuredPartyResponse
from openucc.db.engine import get_session
from openucc.db.models import Filing, SecuredParty

router = APIRouter(prefix="/secured-parties", tags=["secured-parties"])


@router.get("", response_model=PaginatedResponse[SecuredPartyResponse])
async def search_secured_parties(
    q: str | None = Query(None, min_length=1, max_length=500),
    jurisdiction: str | None = None,
    cursor: int | None = Query(None),
    limit: int = Query(50, le=200),
    session: AsyncSession = Depends(get_session),
):
    query = select(SecuredParty)

    if q:
        query = query.where(SecuredParty.name_tsv.op("@@")(func.plainto_tsquery("simple", q)))
    if jurisdiction:
        query = query.join(Filing).where(Filing.jurisdiction == jurisdiction.upper())
    if cursor:
        query = query.where(SecuredParty.id > cursor)

    query = query.order_by(SecuredParty.id).limit(limit + 1)
    result = await session.execute(query)
    rows = result.scalars().all()

    has_more = len(rows) > limit
    items = rows[:limit]

    return PaginatedResponse(
        items=[SecuredPartyResponse.model_validate(sp) for sp in items],
        next_cursor=items[-1].id if items and has_more else None,
    )


@router.get("/{name}/filings", response_model=PaginatedResponse[FilingListItem])
async def filings_by_secured_party(
    name: str,
    jurisdiction: str | None = None,
    cursor: int | None = Query(None),
    limit: int = Query(50, le=200),
    session: AsyncSession = Depends(get_session),
):
    """List filings where the given name appears as a secured party."""
    query = (
        select(Filing)
        .where(
            select(SecuredParty.id)
            .where(
                SecuredParty.filing_id == Filing.id,
                SecuredParty.name_tsv.op("@@")(func.plainto_tsquery("simple", name)),
            )
            .exists()
        )
        .options(selectinload(Filing.debtors), selectinload(Filing.secured_parties))
    )
    if jurisdiction:
        query = query.where(Filing.jurisdiction == jurisdiction.upper())
    if cursor:
        query = query.where(Filing.id > cursor)

    query = query.order_by(Filing.id).limit(limit + 1)
    result = await session.execute(query)
    rows = result.scalars().unique().all()

    has_more = len(rows) > limit
    items = rows[:limit]

    response_items = [
        FilingListItem(
            id=f.id,
            jurisdiction=f.jurisdiction,
            filing_number=f.filing_number,
            filing_type=f.filing_type,
            filing_category=f.filing_category,
            filing_date=f.filing_date,
            lapse_date=f.lapse_date,
            status=f.status,
            debtor_count=len(f.debtors),
            secured_party_count=len(f.secured_parties),
        )
        for f in items
    ]

    return PaginatedResponse(
        items=response_items,
        next_cursor=items[-1].id if items and has_more else None,
    )
