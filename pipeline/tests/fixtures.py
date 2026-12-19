"""SYNTHETIC test fixtures shaped like OCDS 1.1 releases. Fictional organisations only;
never loaded into a real database. Real-data tests are in test_live.py."""


def tender_release(version_note=""):
    return {
        "ocid": "ocds-h6vhtk-0aaaaa", "id": "012345-2099", "date": "2099-01-10T09:00:00Z", "tag": ["tender"],
        "buyer": {"id": "B1", "name": "Ministry of Examples"},
        "parties": [{"id": "B1", "name": "Ministry of Examples", "roles": ["buyer"],
                     "address": {"postalCode": "SW1A 1AA", "countryName": "United Kingdom"}}],
        "tender": {"title": "Secure comms" + version_note, "description": "Test",
                   "value": {"amount": 5000000, "currency": "GBP"},
                   "classification": {"scheme": "CPV", "id": "32500000"},
                   "items": [{"classification": {"scheme": "CPV", "id": "72000000"}}],
                   "tenderPeriod": {"endDate": "2099-02-10T12:00:00Z"},
                   "contractPeriod": {"startDate": "2099-04-01", "endDate": "2102-03-31"}},
    }


def award_release():
    return {
        "ocid": "ocds-h6vhtk-0aaaaa", "id": "023456-2099", "date": "2099-03-15T09:00:00Z", "tag": ["award", "contract"],
        "buyer": {"id": "B1", "name": "Ministry of Examples"},
        "parties": [
            {"id": "B1", "name": "Ministry of Examples", "roles": ["buyer"], "address": {"postalCode": "SW1A 1AA"}},
            {"id": "S1", "name": "Zorblax Defence Systems Limited", "roles": ["supplier"],
             "identifier": {"scheme": "GB-COH", "id": "1234567"}},
            {"id": "S2", "name": "Quillfeather Analytics Ltd", "roles": ["supplier"]},
        ],
        "tender": {"title": "Secure comms"},
        "awards": [{"id": "A1", "status": "active", "date": "2099-03-14",
                    "value": {"amount": 3200000, "currency": "GBP"},
                    "suppliers": [{"id": "S1", "name": "Zorblax Defence Systems Limited"},
                                  {"id": "S2", "name": "Quillfeather Analytics Ltd"}],
                    "contractPeriod": {"startDate": "2099-04-01", "endDate": "2101-03-31"}}],
    }
