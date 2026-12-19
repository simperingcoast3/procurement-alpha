"""Find a Tender Service (UK, above-threshold + Procurement Act 2023 notices).

Official OCDS API, no key required:
https://www.find-tender.service.gov.uk/Developer/Documentation
"""
import re

from .ocds_api import OcdsPagedSource


class FindATender(OcdsPagedSource):
    name = "fts"
    base_url = "https://www.find-tender.service.gov.uk/api/1.0/ocdsReleasePackages"
    from_param = "updatedFrom"
    to_param = "updatedTo"

    _notice_id = re.compile(r"^(\d{6}-\d{4})")

    def human_url(self, release: dict) -> str | None:
        m = self._notice_id.match(str(release.get("id", "")))
        return f"https://www.find-tender.service.gov.uk/Notice/{m.group(1)}" if m else None
