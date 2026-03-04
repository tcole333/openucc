from dataclasses import dataclass, field
from datetime import date


@dataclass
class ScrapedAddress:
    line1: str | None = None
    line2: str | None = None
    city: str | None = None
    state: str | None = None
    zip: str | None = None
    country: str = "US"


@dataclass
class ScrapedParty:
    name: str = ""
    name_type: str | None = None  # individual, organization
    first_name: str | None = None
    middle_name: str | None = None
    last_name: str | None = None
    suffix: str | None = None
    organization_name: str | None = None
    address: ScrapedAddress = field(default_factory=ScrapedAddress)
    record_status: str = "active"
    source_id: str | None = None
    is_assignor: bool = False


@dataclass
class ScrapedCollateral:
    description: str = ""
    additional_description: str | None = None
    is_farm_product: bool = False
    farm_product_all_years: bool = False


@dataclass
class ScrapedHistoryEntry:
    action_type: str | None = None
    action_date: date | None = None
    action_filing_number: str | None = None
    description: str | None = None
    raw_data: dict | None = None


@dataclass
class ScrapedFiling:
    jurisdiction: str = ""
    filing_number: str = ""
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
    raw_data: dict | None = None
    debtors: list[ScrapedParty] = field(default_factory=list)
    secured_parties: list[ScrapedParty] = field(default_factory=list)
    collateral: list[ScrapedCollateral] = field(default_factory=list)
    history: list[ScrapedHistoryEntry] = field(default_factory=list)
