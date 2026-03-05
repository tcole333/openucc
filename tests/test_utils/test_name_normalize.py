import pytest

from openucc.utils.name_normalize import (
    normalize_entity_name,
    normalize_name,
    normalize_person_name,
)


class TestNormalizeEntityName:
    def test_strips_suffixes(self):
        assert normalize_entity_name("ACME COMPANY, INC.") == "acme company"

    def test_strips_llc(self):
        assert normalize_entity_name("BIG DEAL LLC") == "big deal"

    def test_strips_incorporated(self):
        assert normalize_entity_name("WIDGETS INCORPORATED") == "widgets"

    def test_strips_limited_liability_company(self):
        assert normalize_entity_name("ACME LIMITED LIABILITY COMPANY") == "acme"

    def test_lowercase_and_collapse_whitespace(self):
        assert normalize_entity_name("  FOO   BAR  ") == "foo bar"

    def test_strips_punctuation(self):
        assert normalize_entity_name('ACME (US), "CORP"') == "acme us"

    def test_preserves_hyphens(self):
        assert normalize_entity_name("SMITH-JONES LLC") == "smith-jones"

    def test_preserves_apostrophes(self):
        assert normalize_entity_name("O'BRIEN INC.") == "o'brien"

    def test_empty_string(self):
        assert normalize_entity_name("") == ""

    def test_none(self):
        assert normalize_entity_name(None) == ""

    def test_suffix_only(self):
        assert normalize_entity_name("LLC") == ""

    def test_multiple_suffixes(self):
        assert normalize_entity_name("ACME CORP LLC") == "acme"


class TestNormalizePersonName:
    def test_strips_prefix_and_suffix(self):
        assert normalize_person_name("Dr. John Smith, Jr.") == "john smith"

    def test_strips_prefix(self):
        assert normalize_person_name("Mr. James Brown") == "james brown"

    def test_strips_suffix(self):
        assert normalize_person_name("Jane Doe Esq.") == "jane doe"

    def test_strips_numeral_suffix(self):
        assert normalize_person_name("Robert Johnson III") == "robert johnson"

    def test_preserves_hyphens(self):
        assert normalize_person_name("Mary Smith-Jones") == "mary smith-jones"

    def test_empty_string(self):
        assert normalize_person_name("") == ""

    def test_none(self):
        assert normalize_person_name(None) == ""


class TestNormalizeName:
    def test_dispatch_organization(self):
        assert normalize_name("ACME INC.", "organization") == "acme"

    def test_dispatch_individual(self):
        assert normalize_name("Dr. John Smith", "individual") == "john smith"

    def test_dispatch_none_defaults_to_entity(self):
        assert normalize_name("ACME LLC", None) == "acme"

    def test_dispatch_no_type_defaults_to_entity(self):
        assert normalize_name("ACME LLC") == "acme"

    def test_none_name(self):
        assert normalize_name(None) == ""

    def test_empty_name(self):
        assert normalize_name("") == ""
