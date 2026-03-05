"""Name normalization for fuzzy search.

Ported from osint-research/tools/entity_resolution.py.
Strips entity/person suffixes, punctuation, and extra whitespace
to produce clean names for trigram matching.
"""

import re

ENTITY_SUFFIXES = [
    "limited liability company",
    "limited liability",
    "limited partnership",
    "incorporated",
    "corporation",
    "limited",
    "company",
    "l.l.c.",
    "l.l.p.",
    "l.p.",
    "llc",
    "inc",
    "ltd",
    "lp",
    "corp",
    "co",
    "plc",
    "sa",
    "ag",
    "gmbh",
    "nv",
    "bv",
]

PERSON_SUFFIXES = ["jr", "sr", "ii", "iii", "iv", "esq", "phd", "md"]
PERSON_PREFIXES = ["mr", "mrs", "ms", "dr", "prof"]


def normalize_entity_name(name: str) -> str:
    """Normalize an entity name for comparison.

    Strips suffixes (LLC, Inc, Corp, etc.), punctuation, extra whitespace,
    and folds to lowercase.
    """
    if not name:
        return ""
    s = name.strip().lower()
    # Remove punctuation except hyphens and apostrophes
    s = re.sub(r"[.,;:!?\"()\[\]{}]", " ", s)
    # Strip entity suffixes (longest first to avoid partial matches)
    for suffix in ENTITY_SUFFIXES:
        pattern = r"\b" + re.escape(suffix) + r"\.?\s*$"
        s = re.sub(pattern, "", s).strip()
    # Collapse whitespace
    s = re.sub(r"\s+", " ", s).strip()
    return s


def normalize_person_name(name: str) -> str:
    """Normalize a person name for comparison.

    Strips titles, suffixes, punctuation, and folds to lowercase.
    """
    if not name:
        return ""
    s = name.strip().lower()
    # Remove punctuation
    s = re.sub(r"[.,;:!?\"()\[\]{}]", " ", s)
    # Strip person prefixes
    for prefix in PERSON_PREFIXES:
        s = re.sub(r"^" + re.escape(prefix) + r"\.?\s+", "", s).strip()
    # Strip person suffixes
    for suffix in PERSON_SUFFIXES:
        s = re.sub(r"\s+" + re.escape(suffix) + r"\.?\s*$", "", s).strip()
    # Collapse whitespace
    s = re.sub(r"\s+", " ", s).strip()
    return s


def normalize_name(name: str | None, name_type: str | None = None) -> str:
    """Dispatch to entity or person normalization based on name_type.

    name_type values from UCC data: "organization", "individual", or None.
    When None, defaults to entity normalization (most common in UCC data).
    """
    if not name:
        return ""
    if name_type == "individual":
        return normalize_person_name(name)
    return normalize_entity_name(name)
