from datetime import datetime

from pa.sources.fts import FindATender


class FakeHttp:
    def __init__(self, pages):
        self.pages, self.calls = pages, []

    def get_json(self, url, params=None, **kw):
        self.calls.append((url, params))
        return self.pages[len(self.calls) - 1], url


def test_follows_next_links_and_human_url():
    pages = [{"releases": [{"id": "000111-2099", "ocid": "o"}], "links": {"next": "https://x/p2"}},
             {"releases": [{"id": "000222-2099", "ocid": "o"}], "links": {}}]
    src = FindATender(http=FakeHttp(pages))
    got = list(src.pages(datetime(2099, 1, 1), datetime(2099, 1, 2)))
    assert len(got) == 2 and got[1].next_url is None
    assert got[0].releases[0].human_url == "https://www.find-tender.service.gov.uk/Notice/000111-2099"
    assert src.http.calls[0][1]["updatedFrom"] == "2099-01-01T00:00:00"
