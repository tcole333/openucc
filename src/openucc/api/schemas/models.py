from datetime import date, datetime

from pydantic import BaseModel


class AddressResponse(BaseModel):
    line1: str | None = None
    line2: str | None = None
    city: str | None = None
    state: str | None = None
    zip: str | None = None
    country: str = "US"


class DebtorResponse(BaseModel):
    id: int
    name: str
    name_type: str | None = None
    first_name: str | None = None
    middle_name: str | None = None
    last_name: str | None = None
    suffix: str | None = None
    organization_name: str | None = None
    address_line1: str | None = None
    address_line2: str | None = None
    city: str | None = None
    state: str | None = None
    zip: str | None = None
    country: str = "US"
    record_status: str = "active"

    model_config = {"from_attributes": True}


class SecuredPartyResponse(BaseModel):
    id: int
    name: str
    name_type: str | None = None
    first_name: str | None = None
    middle_name: str | None = None
    last_name: str | None = None
    suffix: str | None = None
    organization_name: str | None = None
    address_line1: str | None = None
    address_line2: str | None = None
    city: str | None = None
    state: str | None = None
    zip: str | None = None
    country: str = "US"
    record_status: str = "active"
    is_assignor: bool = False

    model_config = {"from_attributes": True}


class CollateralResponse(BaseModel):
    id: int
    description: str
    additional_description: str | None = None
    is_farm_product: bool = False
    farm_product_all_years: bool = False

    model_config = {"from_attributes": True}


class FilingHistoryResponse(BaseModel):
    id: int
    action_type: str | None = None
    action_date: date | None = None
    action_filing_number: str | None = None
    description: str | None = None

    model_config = {"from_attributes": True}


class FilingListItem(BaseModel):
    id: int
    jurisdiction: str
    filing_number: str
    filing_type: str | None = None
    filing_category: str | None = None
    filing_date: date | None = None
    lapse_date: date | None = None
    status: str = "active"
    debtor_count: int = 0
    secured_party_count: int = 0

    model_config = {"from_attributes": True}


class FilingDetail(BaseModel):
    id: int
    jurisdiction: str
    filing_number: str
    filing_type: str | None = None
    filing_type_detail: str | None = None
    filing_category: str | None = None
    filing_date: date | None = None
    lapse_date: date | None = None
    status: str = "active"
    original_filing_number: str | None = None
    master_document_id: str | None = None
    image_url: str | None = None
    source_url: str | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None
    debtors: list[DebtorResponse] = []
    secured_parties: list[SecuredPartyResponse] = []
    collateral: list[CollateralResponse] = []
    history: list[FilingHistoryResponse] = []

    model_config = {"from_attributes": True}


class JurisdictionResponse(BaseModel):
    code: str
    name: str
    tier: int
    scraper_status: str
    data_source_type: str | None = None
    portal_url: str | None = None
    has_collateral: bool = False
    has_images: bool = False
    implementation_status: str = "experimental"
    coverage_level: str = "partial"
    coverage_notes: str | None = None
    supports_incremental: bool = False
    supports_individual_debtors: bool = False
    enumeration_strategy: str | None = None
    validation_level: str = "fixtures"
    total_filings: int = 0
    last_successful_scrape: datetime | None = None

    model_config = {"from_attributes": True}


class PaginatedResponse[T](BaseModel):
    items: list[T]
    next_cursor: int | str | None = None
    total: int | None = None


class SearchResult(BaseModel):
    filing_id: int
    filing_number: str
    jurisdiction: str
    filing_date: date | None = None
    status: str = "active"
    match_type: str  # debtor, secured_party, collateral
    matched_name: str | None = None
    matched_text: str | None = None
    score: float
