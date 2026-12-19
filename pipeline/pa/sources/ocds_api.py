"""Shared logic for the two UK OCDS APIs, which both page with links.next."""
from datetime import datetime
from typing import Iterator

from ..http import HttpClient
from .base import FetchedRelease, Page


def _iso(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%S")


def extract_releases(payload: dict) -> list[dict]:
    """Accept a release package ({releases:[...]}) or a record/package list."""
    if isinstance(payload.get("releases"), list):
        return payload["releases"]
    out = []
    for pkg in payload.get("packages", []) or []:
        out.extend(pkg.get("releases", []))
    return out


def next_link(payload: dict) -> str | None:
    links = payload.get("links") or {}
    return links.get("next") or None


class OcdsPagedSource:
    name = "abstract"
    base_url = ""
    from_param = ""
    to_param = ""
    page_size = 100

    def __init__(self, http: HttpClient | None = None):
        self.http = http or HttpClient(min_interval=1.0)

    def human_url(self, release: dict) -> str | None:
        return None

    def initial_params(self, date_from: datetime, date_to: datetime) -> dict:
        return {self.from_param: _iso(date_from), self.to_param: _iso(date_to), "limit": self.page_size}

    def pages(self, date_from: datetime, date_to: datetime, start_url: str | None = None) -> Iterator[Page]:
        url, params = (start_url, None) if start_url else (self.base_url, self.initial_params(date_from, date_to))
        while url:
            payload, final_url = self.http.get_json(url, params=params)
            rels = [FetchedRelease(self.name, r, final_url, self.human_url(r)) for r in extract_releases(payload)]
            nxt = next_link(payload)
            if nxt == final_url:  # defensive: avoid infinite loop
                nxt = None
            yield Page(rels, nxt, final_url)
            url, params = nxt, None
