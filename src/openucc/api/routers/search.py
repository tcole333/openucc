import base64
import json
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import Numeric, and_, cast, func, literal, or_, select, union_all
from sqlalchemy.ext.asyncio import AsyncSession

from openucc.api.schemas.models import PaginatedResponse, SearchResult
from openucc.db.engine import get_session
from openucc.db.models import Collateral, Debtor, Filing, SecuredParty
from openucc.utils.name_normalize import normalize_name

router = APIRouter(prefix="/search", tags=["search"])


def _encode_cursor(score: Decimal, filing_id: int, match_type: str) -> str:
    payload = {"score": str(score), "filing_id": filing_id, "match_type": match_type}
    return base64.urlsafe_b64encode(json.dumps(payload, separators=(",", ":")).encode()).decode()


def _decode_cursor(cursor: str) -> tuple[Decimal, int, str]:
    try:
        decoded = base64.urlsafe_b64decode(cursor.encode()).decode()
        payload = json.loads(decoded)
        return Decimal(payload["score"]), int(payload["filing_id"]), str(payload["match_type"])
    except Exception as exc:  # pragma: no cover - defensive parsing
        raise HTTPException(status_code=400, detail="Invalid search cursor") from exc


def _apply_search_cursor(query, score_column, filing_id_column, match_type_column, cursor: str | None):
    if not cursor:
        return query

    score, filing_id, match_type = _decode_cursor(cursor)
    return query.where(
        or_(
            score_column < score,
            and_(score_column == score, filing_id_column > filing_id),
            and_(score_column == score, filing_id_column == filing_id, match_type_column > match_type),
        )
    )


def _deduped_match_select(base_query, match_type: str):
    ranked = base_query.subquery()
    return select(
        ranked.c.filing_id,
        ranked.c.filing_number,
        ranked.c.jurisdiction,
        ranked.c.filing_date,
        ranked.c.status,
        literal(match_type).label("match_type"),
        ranked.c.matched_name,
        ranked.c.matched_text,
        ranked.c.score,
    ).where(ranked.c.rownum == 1)


@router.get("", response_model=PaginatedResponse[SearchResult])
async def unified_search(
    q: str = Query(min_length=1, max_length=500),
    jurisdiction: str | None = None,
    fuzzy: bool = Query(False, description="Use trigram similarity instead of exact FTS"),
    cursor: str | None = Query(None, description="Opaque search cursor"),
    limit: int = Query(50, le=200),
    session: AsyncSession = Depends(get_session),
):
    """Unified FTS across debtors, secured parties, and collateral."""

    if fuzzy:
        # Trigram similarity search on normalized names
        q_normalized = normalize_name(q)
        debtor_score = cast(func.similarity(Debtor.name_normalized, q_normalized), Numeric(12, 6))
        debtor_base = (
            select(
                Debtor.filing_id,
                Filing.filing_number,
                Filing.jurisdiction,
                Filing.filing_date,
                Filing.status,
                Debtor.name.label("matched_name"),
                literal(None).label("matched_text"),
                debtor_score.label("score"),
                Debtor.id.label("source_id"),
                func.row_number().over(
                    partition_by=Debtor.filing_id,
                    order_by=(debtor_score.desc(), Debtor.id.asc()),
                ).label("rownum"),
            )
            .join(Filing, Debtor.filing_id == Filing.id)
            .where(Debtor.name_normalized.op("%")(q_normalized))
        )
        if jurisdiction:
            debtor_base = debtor_base.where(Filing.jurisdiction == jurisdiction.upper())
        debtor_q = _deduped_match_select(debtor_base, "debtor")

        sp_score = cast(func.similarity(SecuredParty.name_normalized, q_normalized), Numeric(12, 6))
        sp_base = (
            select(
                SecuredParty.filing_id,
                Filing.filing_number,
                Filing.jurisdiction,
                Filing.filing_date,
                Filing.status,
                SecuredParty.name.label("matched_name"),
                literal(None).label("matched_text"),
                sp_score.label("score"),
                SecuredParty.id.label("source_id"),
                func.row_number().over(
                    partition_by=SecuredParty.filing_id,
                    order_by=(sp_score.desc(), SecuredParty.id.asc()),
                ).label("rownum"),
            )
            .join(Filing, SecuredParty.filing_id == Filing.id)
            .where(SecuredParty.name_normalized.op("%")(q_normalized))
        )
        if jurisdiction:
            sp_base = sp_base.where(Filing.jurisdiction == jurisdiction.upper())
        sp_q = _deduped_match_select(sp_base, "secured_party")

        combined = union_all(debtor_q, sp_q).subquery()
    else:
        # Standard FTS search
        simple_query = func.plainto_tsquery("simple", q)
        english_query = func.plainto_tsquery("english", q)
        debtor_score = cast(func.ts_rank_cd(Debtor.name_tsv, simple_query), Numeric(12, 6))
        debtor_base = (
            select(
                Debtor.filing_id,
                Filing.filing_number,
                Filing.jurisdiction,
                Filing.filing_date,
                Filing.status,
                Debtor.name.label("matched_name"),
                literal(None).label("matched_text"),
                debtor_score.label("score"),
                Debtor.id.label("source_id"),
                func.row_number().over(
                    partition_by=Debtor.filing_id,
                    order_by=(debtor_score.desc(), Debtor.id.asc()),
                ).label("rownum"),
            )
            .join(Filing, Debtor.filing_id == Filing.id)
            .where(Debtor.name_tsv.op("@@")(simple_query))
        )
        if jurisdiction:
            debtor_base = debtor_base.where(Filing.jurisdiction == jurisdiction.upper())
        debtor_q = _deduped_match_select(debtor_base, "debtor")

        sp_score = cast(func.ts_rank_cd(SecuredParty.name_tsv, simple_query), Numeric(12, 6))
        sp_base = (
            select(
                SecuredParty.filing_id,
                Filing.filing_number,
                Filing.jurisdiction,
                Filing.filing_date,
                Filing.status,
                SecuredParty.name.label("matched_name"),
                literal(None).label("matched_text"),
                sp_score.label("score"),
                SecuredParty.id.label("source_id"),
                func.row_number().over(
                    partition_by=SecuredParty.filing_id,
                    order_by=(sp_score.desc(), SecuredParty.id.asc()),
                ).label("rownum"),
            )
            .join(Filing, SecuredParty.filing_id == Filing.id)
            .where(SecuredParty.name_tsv.op("@@")(simple_query))
        )
        if jurisdiction:
            sp_base = sp_base.where(Filing.jurisdiction == jurisdiction.upper())
        sp_q = _deduped_match_select(sp_base, "secured_party")

        col_score = cast(func.ts_rank_cd(Collateral.description_tsv, english_query), Numeric(12, 6))
        col_base = (
            select(
                Collateral.filing_id,
                Filing.filing_number,
                Filing.jurisdiction,
                Filing.filing_date,
                Filing.status,
                literal(None).label("matched_name"),
                Collateral.description.label("matched_text"),
                col_score.label("score"),
                Collateral.id.label("source_id"),
                func.row_number().over(
                    partition_by=Collateral.filing_id,
                    order_by=(col_score.desc(), Collateral.id.asc()),
                ).label("rownum"),
            )
            .join(Filing, Collateral.filing_id == Filing.id)
            .where(Collateral.description_tsv.op("@@")(english_query))
        )
        if jurisdiction:
            col_base = col_base.where(Filing.jurisdiction == jurisdiction.upper())
        col_q = _deduped_match_select(col_base, "collateral")

        combined = union_all(debtor_q, sp_q, col_q).subquery()

    ordered = (
        select(
            combined.c.filing_id,
            combined.c.filing_number,
            combined.c.jurisdiction,
            combined.c.filing_date,
            combined.c.status,
            combined.c.match_type,
            combined.c.matched_name,
            combined.c.matched_text,
            combined.c.score,
        )
        .order_by(combined.c.score.desc(), combined.c.filing_id.asc(), combined.c.match_type.asc())
    )
    ordered = _apply_search_cursor(
        ordered, combined.c.score, combined.c.filing_id, combined.c.match_type, cursor
    ).limit(limit + 1)

    rows = (await session.execute(ordered)).all()
    has_more = len(rows) > limit
    items = rows[:limit]

    results = [
        SearchResult(
            filing_id=row.filing_id,
            filing_number=row.filing_number,
            jurisdiction=row.jurisdiction,
            filing_date=row.filing_date,
            status=row.status,
            match_type=row.match_type,
            matched_name=row.matched_name,
            matched_text=row.matched_text,
            score=float(row.score or 0),
        )
        for row in items
    ]

    next_cursor = None
    if items and has_more:
        last = items[-1]
        next_cursor = _encode_cursor(last.score, last.filing_id, last.match_type)

    return PaginatedResponse(items=results, next_cursor=next_cursor)
