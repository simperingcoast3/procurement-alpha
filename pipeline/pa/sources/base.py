from dataclasses import dataclass
from datetime import datetime
from typing import Iterator, Protocol


@dataclass
class FetchedRelease:
    source: str
    release: dict            # one OCDS release, unchanged
    source_url: str          # the API URL of the page it came from
    human_url: str | None    # public web page for the notice, when derivable


@dataclass
class Page:
    releases: list[FetchedRelease]
    next_url: str | None
    url: str


class Source(Protocol):
    name: str

    def pages(self, date_from: datetime, date_to: datetime, start_url: str | None = None) -> Iterator[Page]: ...
