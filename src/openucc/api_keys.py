import hashlib
import secrets
from dataclasses import dataclass
from datetime import UTC, date, datetime

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from openucc.db.models import ApiKey, ApiUsageDaily

API_KEY_PREFIX = "opk_live_"
DISPLAY_PREFIX_LENGTH = 24


@dataclass(slots=True)
class AuthenticatedApiKey:
    id: int
    label: str
    display_prefix: str
    daily_quota: int | None


class ApiKeyAuthError(Exception):
    def __init__(self, message: str, status_code: int) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code


def generate_api_key() -> tuple[str, str]:
    token = secrets.token_urlsafe(32).rstrip("=")
    raw_key = f"{API_KEY_PREFIX}{token}"
    return raw_key, raw_key[:DISPLAY_PREFIX_LENGTH]


def hash_api_key(raw_key: str) -> str:
    return hashlib.sha256(raw_key.encode()).hexdigest()


async def create_api_key(
    session: AsyncSession,
    *,
    label: str,
    daily_quota: int | None = None,
) -> tuple[ApiKey, str]:
    raw_key, display_prefix = generate_api_key()
    api_key = ApiKey(
        label=label,
        key_hash=hash_api_key(raw_key),
        display_prefix=display_prefix,
        daily_quota=daily_quota,
        is_active=True,
    )
    session.add(api_key)
    await session.commit()
    await session.refresh(api_key)
    return api_key, raw_key


async def revoke_api_key(session: AsyncSession, display_prefix: str) -> ApiKey | None:
    result = await session.execute(
        select(ApiKey).where(ApiKey.display_prefix == display_prefix)
    )
    api_key = result.scalar_one_or_none()
    if api_key is None:
        return None

    api_key.is_active = False
    api_key.revoked_at = datetime.now(UTC)
    await session.commit()
    await session.refresh(api_key)
    return api_key


async def list_api_keys(session: AsyncSession) -> list[ApiKey]:
    result = await session.execute(select(ApiKey).order_by(ApiKey.created_at.desc(), ApiKey.id.desc()))
    return list(result.scalars())


async def authenticate_api_key(session: AsyncSession, raw_key: str) -> AuthenticatedApiKey:
    if not raw_key:
        raise ApiKeyAuthError("Missing X-API-Key header", 401)

    result = await session.execute(
        select(ApiKey).where(ApiKey.key_hash == hash_api_key(raw_key))
    )
    api_key = result.scalar_one_or_none()
    if api_key is None or not api_key.is_active or api_key.revoked_at is not None:
        raise ApiKeyAuthError("Invalid API key", 401)

    if api_key.daily_quota is not None:
        today = date.today()
        usage_result = await session.execute(
            select(func.coalesce(func.sum(ApiUsageDaily.request_count), 0)).where(
                ApiUsageDaily.api_key_id == api_key.id,
                ApiUsageDaily.day == today,
            )
        )
        if usage_result.scalar_one() >= api_key.daily_quota:
            raise ApiKeyAuthError("Daily API quota exceeded", 429)

    return AuthenticatedApiKey(
        id=api_key.id,
        label=api_key.label,
        display_prefix=api_key.display_prefix,
        daily_quota=api_key.daily_quota,
    )


async def record_api_usage(
    session: AsyncSession,
    *,
    api_key_id: int,
    route_pattern: str,
    method: str,
    status_code: int,
) -> None:
    today = date.today()
    status_class = f"{status_code // 100}xx"

    usage_stmt = pg_insert(ApiUsageDaily).values(
        api_key_id=api_key_id,
        day=today,
        route_pattern=route_pattern,
        method=method,
        status_class=status_class,
        request_count=1,
    )
    usage_stmt = usage_stmt.on_conflict_do_update(
        constraint="uq_api_usage_daily_rollup",
        set_={
            "request_count": ApiUsageDaily.request_count + 1,
            "updated_at": func.now(),
        },
    )
    await session.execute(usage_stmt)
    await session.execute(
        update(ApiKey).where(ApiKey.id == api_key_id).values(last_used_at=func.now())
    )
