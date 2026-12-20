from datetime import date

from pa.ocds import normalise_release, stage_from_tags
from tests.fixtures import award_release, tender_release


def test_stage():
    assert stage_from_tags(["planning"]) == "planning"
    assert stage_from_tags(["tender", "tenderUpdate"]) == "tender"
    assert stage_from_tags(["award", "contract"]) == "contract"
    assert stage_from_tags([]) == "other"


def test_tender():
    n = normalise_release(tender_release())
    assert n.stage == "tender" and n.value_kind == "tender_estimate" and n.value_amount == 5_000_000
    assert n.cpv_codes == ["32500000", "72000000"]
    assert n.contract_end == date(2102, 3, 31)
    assert n.buyer_party_id == "B1"


def test_award_suppliers_and_ch():
    n = normalise_release(award_release())
    assert n.value_kind == "award" and n.value_amount == 3_200_000
    a = n.awards[0]
    assert a.supplier_party_ids == ["S1", "S2"]
    s1 = next(p for p in n.parties if p.party_id == "S1")
    assert s1.companies_house_number == "01234567"


def test_contracts_block_supplies_value_and_type():
    # shape observed in real Find a Tender UK7 contract-details notices
    rel = {"id": "000999-2099", "ocid": "o", "date": "2099-01-01T00:00:00Z", "tag": ["award", "contract"],
           "parties": [{"id": "S", "name": "Example Ltd", "roles": ["supplier"]}],
           "tender": {"techniques": {"hasFrameworkAgreement": True}},
           "awards": [{"id": "1", "status": "active", "suppliers": [{"id": "S", "name": "Example Ltd"}]}],
           "contracts": [{"id": "c1", "awardID": "1", "value": {"amount": 92250.0, "currency": "GBP"},
                          "period": {"startDate": "2099-02-01T00:00:00Z", "endDate": "2100-07-31T23:59:59Z"},
                          "dateSigned": "2099-01-01T00:00:00Z",
                          "documents": [{"id": "000999-2099", "noticeType": "UK7"}]}]}
    n = normalise_release(rel)
    a = n.awards[0]
    assert a.value_amount == 92250.0 and a.value_source == "contract" and a.date_signed == date(2099, 1, 1)
    assert n.notice_type == "UK7" and n.is_framework and n.value_amount == 92250.0


def test_framework_detected_from_title():
    # real case: an award notice titled "... Framework" without techniques flags
    rel = {"id": "1", "ocid": "o", "tag": ["award"], "tender": {"title": "Digital Documents Solutions (DDS) Framework"}}
    assert normalise_release(rel).is_framework
    rel["tender"]["title"] = "Frameworkless widgets"
    assert not normalise_release(rel).is_framework


def test_call_off_under_framework_is_not_excluded():
    # shape seen in real FTS award notices: relatedProcesses points at the framework's ocid
    rel = {"id": "1", "ocid": "o2", "tag": ["award"], "tender": {"title": "Digital delivery partner (call-off from DDaT framework)"},
           "relatedProcesses": [{"id": "framework", "scheme": "ocid", "identifier": "ocds-h6vhtk-04e7db",
                                 "relationship": ["framework"]}]}
    n = normalise_release(rel)
    assert n.procurement_kind == "call_off" and not n.is_framework and n.parent_framework_ocid == "ocds-h6vhtk-04e7db"


def test_standing_list_is_framework_like():
    rel = {"id": "1", "ocid": "o", "tag": ["award"], "tender": {"title": "Standing List of Approved Contractors (SLAC) 2026"}}
    n = normalise_release(rel)
    assert n.procurement_kind == "framework" and n.is_framework


def test_extension_dates_and_vat_flag():
    rel = {"id": "1", "ocid": "o", "tag": ["award"], "tender": {"title": "Repairs"},
           "parties": [{"id": "S", "name": "Example Ltd", "roles": ["supplier"]}],
           "awards": [{"id": "1", "status": "active", "suppliers": [{"id": "S", "name": "Example Ltd"}],
                       "value": {"currency": "GBP", "amountGross": 3030000}, "hasRenewal": True,
                       "contractPeriod": {"startDate": "2027-04-01T00:00:00+01:00", "endDate": "2030-03-31T23:59:59+01:00",
                                          "maxExtentDate": "2032-03-31T23:59:59+01:00"}}]}
    a = normalise_release(rel).awards[0]
    assert a.value_includes_vat and a.has_renewal and a.max_extent_date == date(2032, 3, 31)
