"""Contracts Finder (UK, lower-value and pre-2021 notices, plus award publication).

Official OCDS search API, no key required for reading:
https://www.contractsfinder.service.gov.uk/apidocumentation
"""
import re

from .ocds_api import OcdsPagedSource

_GUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.I)


class ContractsFinder(OcdsPagedSource):
    name = "cf"
    base_url = "https://www.contractsfinder.service.gov.uk/Published/Notices/OCDS/Search"
    from_param = "publishedFrom"
    to_param = "publishedTo"

    def human_url(self, release: dict) -> str | None:
        m = _GUID.search(str(release.get("id", ""))) or _GUID.search(str(release.get("ocid", "")))
        return f"https://www.contractsfinder.service.gov.uk/Notice/{m.group(0)}" if m else None
