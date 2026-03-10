from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from openucc.api.schemas.models import FilingDetail, FilingListItem, PaginatedResponse
from openucc.db.engine import get_session
from openucc.db.models import Debtor, Filing, SecuredParty

router = APIRouter(prefix="/filings", tags=["filings"])


@router.get("", response_model=PaginatedResponse[FilingListItem])
async def list_filings(
    jurisdiction: str | None = None,
    status: str | None = None,
    filing_type: str | None = None,
    filing_category: str | None = None,
    filed_after: date | None = None,
    filed_before: date | None = None,
    debtor_name: str | None = Query(None, min_length=1, max_length=500),
    secured_party_name: str | None = Query(None, min_length=1, max_length=500),
    cursor: int | None = Query(None, description="Last seen filing ID for pagination"),
    limit: int = Query(50, le=200),
    session: AsyncSession = Depends(get_session),
):
    query = select(Filing).options(
        selectinload(Filing.debtors),
        selectinload(Filing.secured_parties),
    )

    if jurisdiction:
        query = query.where(Filing.jurisdiction == jurisdiction.upper())
    if status:
        query = query.where(Filing.status == status)
    if filing_type:
        query = query.where(Filing.filing_type == filing_type)
    if filing_category:
        query = query.where(Filing.filing_category == filing_category)
    if filed_after:
        query = query.where(Filing.filing_date >= filed_after)
    if filed_before:
        query = query.where(Filing.filing_date <= filed_before)
    if debtor_name:
        debtor_match = (
            select(Debtor.id)
            .where(
                Debtor.filing_id == Filing.id,
                Debtor.name_tsv.op("@@")(func.plainto_tsquery("simple", debtor_name)),
            )
            .exists()
        )
        query = query.where(debtor_match)
    if secured_party_name:
        sp_match = (
            select(SecuredParty.id)
            .where(
                SecuredParty.filing_id == Filing.id,
                SecuredParty.name_tsv.op("@@")(func.plainto_tsquery("simple", secured_party_name)),
            )
            .exists()
        )
        query = query.where(sp_match)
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


@router.get("/{filing_id}", response_model=FilingDetail)
async def get_filing(filing_id: int, session: AsyncSession = Depends(get_session)):
    result = await session.execute(
        select(Filing)
        .where(Filing.id == filing_id)
        .options(
            selectinload(Filing.debtors),
            selectinload(Filing.secured_parties),
            selectinload(Filing.collateral),
            selectinload(Filing.history),
        )
    )
    filing = result.scalar_one_or_none()
    if not filing:
        raise HTTPException(status_code=404, detail="Filing not found")
    return filing
