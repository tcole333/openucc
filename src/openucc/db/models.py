from datetime import date, datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    Computed,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR
from sqlalchemy.orm import DeclarativeBase, relationship


class Base(DeclarativeBase):
    pass


class Filing(Base):
    __tablename__ = "ucc_filings"

    id: int = Column(BigInteger, primary_key=True, autoincrement=True)
    jurisdiction: str = Column(String(5), nullable=False)
    filing_number: str = Column(String(50), nullable=False)
    filing_type: str | None = Column(String(30))
    filing_type_detail: str | None = Column(Text)
    filing_category: str | None = Column(String(30))
    filing_date: date | None = Column(Date)
    lapse_date: date | None = Column(Date)
    status: str = Column(String(20), default="active")
    original_filing_number: str | None = Column(String(50))
    master_document_id: str | None = Column(String(50))
    image_url: str | None = Column(Text)
    source_url: str | None = Column(Text)
    raw_data: dict | None = Column(JSONB)
    created_at: datetime = Column(DateTime(timezone=True), server_default=func.now())
    updated_at: datetime = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    debtors = relationship("Debtor", back_populates="filing", cascade="all, delete-orphan")
    secured_parties = relationship("SecuredParty", back_populates="filing", cascade="all, delete-orphan")
    collateral = relationship("Collateral", back_populates="filing", cascade="all, delete-orphan")
    history = relationship("FilingHistory", back_populates="filing", cascade="all, delete-orphan")

    __table_args__ = (
        UniqueConstraint("jurisdiction", "filing_number", name="uq_filing_jurisdiction_number"),
        Index("ix_filing_jurisdiction", "jurisdiction"),
        Index("ix_filing_date", "filing_date"),
        Index("ix_filing_status", "status"),
        Index("ix_filing_original", "original_filing_number"),
        Index("ix_filing_category", "filing_category"),
    )


class Debtor(Base):
    __tablename__ = "ucc_debtors"

    id: int = Column(BigInteger, primary_key=True, autoincrement=True)
    filing_id: int = Column(BigInteger, ForeignKey("ucc_filings.id", ondelete="CASCADE"), nullable=False)
    name: str = Column(Text, nullable=False)
    name_type: str | None = Column(String(20))
    first_name: str | None = Column(String(100))
    middle_name: str | None = Column(String(100))
    last_name: str | None = Column(String(100))
    suffix: str | None = Column(String(20))
    organization_name: str | None = Column(String(500))
    address_line1: str | None = Column(Text)
    address_line2: str | None = Column(Text)
    city: str | None = Column(String(100))
    state: str | None = Column(String(50))
    zip: str | None = Column(String(20))
    country: str = Column(String(5), default="US")
    record_status: str = Column(String(20), default="active")
    source_id: str | None = Column(String(50))
    name_normalized: str | None = Column(Text)
    name_tsv = Column(TSVECTOR, Computed("to_tsvector('simple', name)", persisted=True))

    filing = relationship("Filing", back_populates="debtors")

    __table_args__ = (
        Index("ix_debtor_filing", "filing_id"),
        Index("ix_debtor_name_tsv", "name_tsv", postgresql_using="gin"),
    )


class SecuredParty(Base):
    __tablename__ = "ucc_secured_parties"

    id: int = Column(BigInteger, primary_key=True, autoincrement=True)
    filing_id: int = Column(BigInteger, ForeignKey("ucc_filings.id", ondelete="CASCADE"), nullable=False)
    name: str = Column(Text, nullable=False)
    name_type: str | None = Column(String(20))
    first_name: str | None = Column(String(100))
    middle_name: str | None = Column(String(100))
    last_name: str | None = Column(String(100))
    suffix: str | None = Column(String(20))
    organization_name: str | None = Column(String(500))
    address_line1: str | None = Column(Text)
    address_line2: str | None = Column(Text)
    city: str | None = Column(String(100))
    state: str | None = Column(String(50))
    zip: str | None = Column(String(20))
    country: str = Column(String(5), default="US")
    record_status: str = Column(String(20), default="active")
    source_id: str | None = Column(String(50))
    is_assignor: bool = Column(Boolean, default=False)
    name_normalized: str | None = Column(Text)
    name_tsv = Column(TSVECTOR, Computed("to_tsvector('simple', name)", persisted=True))

    filing = relationship("Filing", back_populates="secured_parties")

    __table_args__ = (
        Index("ix_sp_filing", "filing_id"),
        Index("ix_sp_name_tsv", "name_tsv", postgresql_using="gin"),
    )


class Collateral(Base):
    __tablename__ = "ucc_collateral"

    id: int = Column(BigInteger, primary_key=True, autoincrement=True)
    filing_id: int = Column(BigInteger, ForeignKey("ucc_filings.id", ondelete="CASCADE"), nullable=False)
    description: str = Column(Text, nullable=False)
    additional_description: str | None = Column(Text)
    is_farm_product: bool = Column(Boolean, default=False)
    farm_product_all_years: bool = Column(Boolean, default=False)
    description_tsv = Column(TSVECTOR, Computed("to_tsvector('english', description)", persisted=True))

    filing = relationship("Filing", back_populates="collateral")

    __table_args__ = (
        Index("ix_collateral_filing", "filing_id"),
        Index("ix_collateral_desc_tsv", "description_tsv", postgresql_using="gin"),
    )


class FilingHistory(Base):
    __tablename__ = "ucc_filing_history"

    id: int = Column(BigInteger, primary_key=True, autoincrement=True)
    filing_id: int = Column(BigInteger, ForeignKey("ucc_filings.id", ondelete="CASCADE"), nullable=False)
    action_type: str | None = Column(String(50))
    action_date: date | None = Column(Date)
    action_filing_number: str | None = Column(String(50))
    description: str | None = Column(Text)
    raw_data: dict | None = Column(JSONB)

    filing = relationship("Filing", back_populates="history")

    __table_args__ = (Index("ix_history_filing", "filing_id"),)


class ScrapeRun(Base):
    __tablename__ = "scrape_runs"

    id: int = Column(BigInteger, primary_key=True, autoincrement=True)
    jurisdiction: str = Column(String(5), nullable=False)
    dataset: str | None = Column(String(50))
    started_at: datetime = Column(DateTime(timezone=True), server_default=func.now())
    completed_at: datetime | None = Column(DateTime(timezone=True))
    status: str = Column(String(40), default="running")
    records_fetched: int = Column(Integer, default=0)
    records_created: int = Column(Integer, default=0)
    records_updated: int = Column(Integer, default=0)
    records_failed: int = Column(Integer, default=0)
    error_message: str | None = Column(Text)
    config: dict | None = Column(JSONB)


class Jurisdiction(Base):
    __tablename__ = "jurisdictions"

    code: str = Column(String(5), primary_key=True)
    name: str = Column(String(100), nullable=False)
    tier: int = Column(Integer, nullable=False, default=3)
    scraper_status: str = Column(String(20), default="planned")
    data_source_type: str | None = Column(String(30))
    portal_url: str | None = Column(Text)
    has_collateral: bool = Column(Boolean, default=False)
    has_images: bool = Column(Boolean, default=False)
    notes: str | None = Column(Text)
    implementation_status: str = Column(String(20), default="experimental")
    coverage_level: str = Column(String(20), default="partial")
    coverage_notes: str | None = Column(Text)
    supports_incremental: bool = Column(Boolean, default=False)
    supports_individual_debtors: bool = Column(Boolean, default=False)
    enumeration_strategy: str | None = Column(String(30))
    validation_level: str = Column(String(20), default="fixtures")
    last_successful_scrape: datetime | None = Column(DateTime(timezone=True))
    total_filings: int = Column(BigInteger, default=0)


class ApiKey(Base):
    __tablename__ = "api_keys"

    id: int = Column(BigInteger, primary_key=True, autoincrement=True)
    label: str = Column(String(100), nullable=False)
    key_hash: str = Column(String(64), nullable=False, unique=True)
    display_prefix: str = Column(String(32), nullable=False, unique=True)
    is_active: bool = Column(Boolean, default=True, nullable=False)
    daily_quota: int | None = Column(Integer)
    created_at: datetime = Column(DateTime(timezone=True), server_default=func.now())
    revoked_at: datetime | None = Column(DateTime(timezone=True))
    last_used_at: datetime | None = Column(DateTime(timezone=True))

    usage = relationship("ApiUsageDaily", back_populates="api_key", cascade="all, delete-orphan")

    __table_args__ = (
        Index("ix_api_key_active", "is_active"),
    )


class ApiUsageDaily(Base):
    __tablename__ = "api_usage_daily"

    id: int = Column(BigInteger, primary_key=True, autoincrement=True)
    api_key_id: int = Column(BigInteger, ForeignKey("api_keys.id", ondelete="CASCADE"), nullable=False)
    day: date = Column(Date, nullable=False)
    route_pattern: str = Column(String(255), nullable=False)
    method: str = Column(String(10), nullable=False)
    status_class: str = Column(String(4), nullable=False)
    request_count: int = Column(Integer, default=0, nullable=False)
    created_at: datetime = Column(DateTime(timezone=True), server_default=func.now())
    updated_at: datetime = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    api_key = relationship("ApiKey", back_populates="usage")

    __table_args__ = (
        UniqueConstraint(
            "api_key_id",
            "day",
            "route_pattern",
            "method",
            "status_class",
            name="uq_api_usage_daily_rollup",
        ),
        Index("ix_api_usage_daily_api_key_day", "api_key_id", "day"),
    )
