from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, literal, select, union_all
from sqlalchemy.ext.asyncio import AsyncSession

from openucc.api.schemas.models import SearchResult
from openucc.db.engine import get_session
from openucc.db.models import Collateral, Debtor, Filing, SecuredParty
from openucc.utils.name_normalize import normalize_name

router = APIRouter(prefix="/search", tags=["search"])


@router.get("", response_model=list[SearchResult])
async def unified_search(
    q: str = Query(min_length=1, max_length=500),
    jurisdiction: str | None = None,
    fuzzy: bool = Query(False, description="Use trigram similarity instead of exact FTS"),
    limit: int = Query(50, le=200),
    session: AsyncSession = Depends(get_session),
):
    """Unified FTS across debtors, secured parties, and collateral."""

    if fuzzy:
        # Trigram similarity search on normalized names
        q_normalized = normalize_name(q)
        debtor_q = (
            select(
                Debtor.filing_id,
                Filing.filing_number,
                Filing.jurisdiction,
                Filing.filing_date,
                Filing.status,
                literal("debtor").label("match_type"),
                Debtor.name.label("matched_name"),
                literal(None).label("matched_text"),
            )
            .join(Filing, Debtor.filing_id == Filing.id)
            .where(Debtor.name_normalized.op("%")(q_normalized))
        )
        if jurisdiction:
            debtor_q = debtor_q.where(Filing.jurisdiction == jurisdiction.upper())
        debtor_q = debtor_q.order_by(func.similarity(Debtor.name_normalized, q_normalized).desc()).limit(limit)

        sp_q = (
            select(
                SecuredParty.filing_id,
                Filing.filing_number,
                Filing.jurisdiction,
                Filing.filing_date,
                Filing.status,
                literal("secured_party").label("match_type"),
                SecuredParty.name.label("matched_name"),
                literal(None).label("matched_text"),
            )
            .join(Filing, SecuredParty.filing_id == Filing.id)
            .where(SecuredParty.name_normalized.op("%")(q_normalized))
        )
        if jurisdiction:
            sp_q = sp_q.where(Filing.jurisdiction == jurisdiction.upper())
        sp_q = sp_q.order_by(func.similarity(SecuredParty.name_normalized, q_normalized).desc()).limit(limit)

        combined = union_all(debtor_q, sp_q).limit(limit)
    else:
        # Standard FTS search
        debtor_q = (
            select(
                Debtor.filing_id,
                Filing.filing_number,
                Filing.jurisdiction,
                Filing.filing_date,
                Filing.status,
                literal("debtor").label("match_type"),
                Debtor.name.label("matched_name"),
                literal(None).label("matched_text"),
            )
            .join(Filing, Debtor.filing_id == Filing.id)
            .where(Debtor.name_tsv.op("@@")(func.plainto_tsquery("simple", q)))
        )
        if jurisdiction:
            debtor_q = debtor_q.where(Filing.jurisdiction == jurisdiction.upper())
        debtor_q = debtor_q.limit(limit)

        sp_q = (
            select(
                SecuredParty.filing_id,
                Filing.filing_number,
                Filing.jurisdiction,
                Filing.filing_date,
                Filing.status,
                literal("secured_party").label("match_type"),
                SecuredParty.name.label("matched_name"),
                literal(None).label("matched_text"),
            )
            .join(Filing, SecuredParty.filing_id == Filing.id)
            .where(SecuredParty.name_tsv.op("@@")(func.plainto_tsquery("simple", q)))
        )
        if jurisdiction:
            sp_q = sp_q.where(Filing.jurisdiction == jurisdiction.upper())
        sp_q = sp_q.limit(limit)

        col_q = (
            select(
                Collateral.filing_id,
                Filing.filing_number,
                Filing.jurisdiction,
                Filing.filing_date,
                Filing.status,
                literal("collateral").label("match_type"),
                literal(None).label("matched_name"),
                Collateral.description.label("matched_text"),
            )
            .join(Filing, Collateral.filing_id == Filing.id)
            .where(Collateral.description_tsv.op("@@")(func.plainto_tsquery("english", q)))
        )
        if jurisdiction:
            col_q = col_q.where(Filing.jurisdiction == jurisdiction.upper())
        col_q = col_q.limit(limit)

        combined = union_all(debtor_q, sp_q, col_q).limit(limit)

    rows = await session.execute(combined)

    # Deduplicate by (filing_id, match_type)
    seen: set[tuple[int, str]] = set()
    results = []
    for row in rows:
        key = (row.filing_id, row.match_type)
        if key in seen:
            continue
        seen.add(key)
        results.append(SearchResult(
            filing_id=row.filing_id,
            filing_number=row.filing_number,
            jurisdiction=row.jurisdiction,
            filing_date=row.filing_date,
            status=row.status,
            match_type=row.match_type,
            matched_name=row.matched_name,
            matched_text=row.matched_text,
        ))

    return results[:limit]
