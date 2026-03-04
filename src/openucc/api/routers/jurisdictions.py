from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from openucc.api.schemas.models import JurisdictionResponse
from openucc.db.engine import get_session
from openucc.db.models import Jurisdiction

router = APIRouter(prefix="/jurisdictions", tags=["jurisdictions"])


@router.get("", response_model=list[JurisdictionResponse])
async def list_jurisdictions(session: AsyncSession = Depends(get_session)):
    result = await session.execute(select(Jurisdiction).order_by(Jurisdiction.code))
    return result.scalars().all()
