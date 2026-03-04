from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from openucc.api.schemas.models import DebtorResponse, PaginatedResponse
from openucc.db.engine import get_session
from openucc.db.models import Debtor, Filing

router = APIRouter(prefix="/debtors", tags=["debtors"])


@router.get("", response_model=PaginatedResponse[DebtorResponse])
async def search_debtors(
    q: str | None = Query(None, min_length=1, max_length=500),
    jurisdiction: str | None = None,
    cursor: int | None = Query(None),
    limit: int = Query(50, le=200),
    session: AsyncSession = Depends(get_session),
):
    query = select(Debtor)

    if q:
        query = query.where(Debtor.name_tsv.op("@@")(func.plainto_tsquery("simple", q)))
    if jurisdiction:
        query = query.join(Filing).where(Filing.jurisdiction == jurisdiction.upper())
    if cursor:
        query = query.where(Debtor.id > cursor)

    query = query.order_by(Debtor.id).limit(limit + 1)
    result = await session.execute(query)
    rows = result.scalars().all()

    has_more = len(rows) > limit
    items = rows[:limit]

    return PaginatedResponse(
        items=[DebtorResponse.model_validate(d) for d in items],
        next_cursor=items[-1].id if items and has_more else None,
    )
