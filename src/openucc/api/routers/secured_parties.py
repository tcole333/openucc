from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from openucc.api.schemas.models import PaginatedResponse, SecuredPartyResponse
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
