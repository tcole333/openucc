from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from openucc.api.schemas.models import SearchResult
from openucc.db.engine import get_session
from openucc.db.models import Collateral, Debtor, Filing, SecuredParty

router = APIRouter(prefix="/search", tags=["search"])


@router.get("", response_model=list[SearchResult])
async def unified_search(
    q: str = Query(min_length=1, max_length=500),
    jurisdiction: str | None = None,
    limit: int = Query(50, le=200),
    session: AsyncSession = Depends(get_session),
):
    """Unified FTS across debtors, secured parties, and collateral."""
    results = []

    # Search debtors
    debtor_q = (
        select(
            Debtor.filing_id,
            Filing.filing_number,
            Filing.jurisdiction,
            Filing.filing_date,
            Filing.status,
            Debtor.name.label("matched_name"),
        )
        .join(Filing, Debtor.filing_id == Filing.id)
        .where(Debtor.name_tsv.op("@@")(func.plainto_tsquery("simple", q)))
    )
    if jurisdiction:
        debtor_q = debtor_q.where(Filing.jurisdiction == jurisdiction.upper())
    debtor_q = debtor_q.limit(limit)

    debtor_rows = await session.execute(debtor_q)
    for row in debtor_rows:
        results.append(SearchResult(
            filing_id=row.filing_id,
            filing_number=row.filing_number,
            jurisdiction=row.jurisdiction,
            filing_date=row.filing_date,
            status=row.status,
            match_type="debtor",
            matched_name=row.matched_name,
        ))

    # Search secured parties
    sp_q = (
        select(
            SecuredParty.filing_id,
            Filing.filing_number,
            Filing.jurisdiction,
            Filing.filing_date,
            Filing.status,
            SecuredParty.name.label("matched_name"),
        )
        .join(Filing, SecuredParty.filing_id == Filing.id)
        .where(SecuredParty.name_tsv.op("@@")(func.plainto_tsquery("simple", q)))
    )
    if jurisdiction:
        sp_q = sp_q.where(Filing.jurisdiction == jurisdiction.upper())
    sp_q = sp_q.limit(limit)

    sp_rows = await session.execute(sp_q)
    for row in sp_rows:
        results.append(SearchResult(
            filing_id=row.filing_id,
            filing_number=row.filing_number,
            jurisdiction=row.jurisdiction,
            filing_date=row.filing_date,
            status=row.status,
            match_type="secured_party",
            matched_name=row.matched_name,
        ))

    # Search collateral
    col_q = (
        select(
            Collateral.filing_id,
            Filing.filing_number,
            Filing.jurisdiction,
            Filing.filing_date,
            Filing.status,
            Collateral.description.label("matched_text"),
        )
        .join(Filing, Collateral.filing_id == Filing.id)
        .where(Collateral.description_tsv.op("@@")(func.plainto_tsquery("english", q)))
    )
    if jurisdiction:
        col_q = col_q.where(Filing.jurisdiction == jurisdiction.upper())
    col_q = col_q.limit(limit)

    col_rows = await session.execute(col_q)
    for row in col_rows:
        results.append(SearchResult(
            filing_id=row.filing_id,
            filing_number=row.filing_number,
            jurisdiction=row.jurisdiction,
            filing_date=row.filing_date,
            status=row.status,
            match_type="collateral",
            matched_text=row.matched_text,
        ))

    return results[:limit]
