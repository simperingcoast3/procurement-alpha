"""Companies House public data API (free; needs an API key - see docs/SETUP.md).

Used to (1) find the registered number of each listed issuer and (2) walk the
persons-with-significant-control register upwards from a supplier to its ultimate
corporate parent. Every link stored is a documented FACT with its source URL.
"""
from . import config
from .http import HttpClient
from .matching.normalize import normalise, normalise_ch_number

BASE = "https://api.company-information.service.gov.uk"


class CompaniesHouse:
    def __init__(self, api_key: str | None = None, http: HttpClient | None = None):
        self.key = api_key or config.COMPANIES_HOUSE_API_KEY
        if not self.key:
            raise RuntimeError("COMPANIES_HOUSE_API_KEY is not set (see docs/SETUP.md)")
        self.http = http or HttpClient(min_interval=0.6)  # limit is 600 requests / 5 minutes

    def get(self, path: str, params=None):
        return self.http.get_json(BASE + path, params=params, auth=(self.key, ""))

    def corporate_parents(self, number: str) -> list[dict]:
        data, url = self.get(f"/company/{number}/persons-with-significant-control", {"items_per_page": 100})
        out = []
        for it in data.get("items", []):
            if "corporate-entity" not in it.get("kind", "") and "legal-person" not in it.get("kind", ""):
                continue
            ident = it.get("identification") or {}
            reg = ident.get("registration_number")
            uk = str(ident.get("country_registered", "")).lower() in ("england", "wales", "england and wales", "scotland",
                                                                     "northern ireland", "united kingdom", "uk", "england & wales")
            out.append({
                "child_companies_house_number": number,
                "parent_companies_house_number": normalise_ch_number(reg) if uk else None,
                "parent_name": it.get("name"),
                "parent_country": ident.get("country_registered"),
                "relationship": "psc_corporate_control",
                "evidence_kind": "fact",
                "source": "companies_house_psc",
                "source_url": f"https://find-and-update.company-information.service.gov.uk/company/{number}/persons-with-significant-control",
                "ceased_on": it.get("ceased_on"),
                "natures_of_control": it.get("natures_of_control") or [],
                "max_share_band": share_band(it.get("natures_of_control") or []),
            })
        return out

    def find_number(self, issuer_name: str) -> tuple[str, str] | None:
        """Exact normalised-name hit among active companies; returns (number, title) or None."""
        data, _ = self.get("/search/companies", {"q": issuer_name, "items_per_page": 20})
        target = normalise(issuer_name)
        hits = [i for i in data.get("items", []) if normalise(i.get("title")) == target and i.get("company_status") == "active"]
        if len(hits) == 1:
            return hits[0]["company_number"], hits[0]["title"]
        return None


def share_band(natures: list[str] | None) -> str | None:
    """Highest shareholding band in a PSC 'natures_of_control' list."""
    if natures is None:
        return None
    joined = " ".join(natures)
    for band in ("75-to-100", "50-to-75", "25-to-50"):
        if f"ownership-of-shares-{band}" in joined:
            return band.replace("-to-", "-")
    for band in ("75-to-100", "50-to-75", "25-to-50"):
        if f"voting-rights-{band}" in joined:
            return band.replace("-to-", "-")
    return "control_other" if natures else None


def store_links(conn, links: list[dict]):
    for l in links:
        conn.execute(
            """insert into corporate_links (child_companies_house_number, parent_companies_house_number, parent_name,
                   parent_country, relationship, evidence_kind, source, source_url, ceased_on,
                   natures_of_control, max_share_band)
               values (%(child_companies_house_number)s, %(parent_companies_house_number)s, %(parent_name)s,
                       %(parent_country)s, %(relationship)s, %(evidence_kind)s, %(source)s, %(source_url)s, %(ceased_on)s,
                       %(natures_of_control)s, %(max_share_band)s)
               on conflict (child_companies_house_number, parent_name, relationship) do update set
                   parent_companies_house_number=excluded.parent_companies_house_number,
                   ceased_on=excluded.ceased_on, retrieved_at=now(),
                   natures_of_control=excluded.natures_of_control, max_share_band=excluded.max_share_band""",
            {"natures_of_control": None, "max_share_band": None, **l})


def resolve_ownership(conn, ch: CompaniesHouse, max_depth: int = 6, limit: int | None = None,
                      max_minutes: float | None = None) -> dict:
    """Walk PSC chains for suppliers with a Companies House number not yet resolved.
    Priority: suppliers that already have a name-based match to a listed company (so the registry
    can confirm or reject it), then by total award value. Stops after max_minutes; resumes next run."""
    import time
    q = """select o.companies_house_number as n,
                  bool_or(em.id is not null) has_match, coalesce(sum(a.value_amount), 0) v
           from organisations o
           left join entity_matches em on em.organisation_id = o.id
           left join award_suppliers s on s.organisation_id = o.id
           left join awards a on a.id = s.award_id
           where o.is_supplier and o.companies_house_number is not null and o.ownership_resolved_at is null
           group by 1 order by 2 desc, 3 desc"""
    numbers = [r["n"] for r in conn.execute(q + (f" limit {int(limit)}" if limit else ""))]
    fetched, done, t0 = 0, 0, time.monotonic()
    for n in numbers:
        if max_minutes and time.monotonic() - t0 > max_minutes * 60:
            break
        done += 1
        frontier, seen = [n], {n}
        for _ in range(max_depth):
            nxt = []
            for c in frontier:
                if conn.execute("select 1 from corporate_links where child_companies_house_number=%s", (c,)).fetchone():
                    continue
                links = ch.corporate_parents(c)
                fetched += 1
                if not links:  # record that we looked: top of chain
                    links = [{"child_companies_house_number": c, "parent_companies_house_number": None,
                              "parent_name": "(no corporate PSC)", "parent_country": None,
                              "relationship": "psc_none", "evidence_kind": "fact", "source": "companies_house_psc",
                              "source_url": None, "ceased_on": None}]
                store_links(conn, links)
                conn.commit()
                nxt += [l["parent_companies_house_number"] for l in links
                        if l["parent_companies_house_number"] and l["parent_companies_house_number"] not in seen and not l["ceased_on"]]
                seen.update(nxt)
            frontier = nxt
            if not frontier:
                break
        conn.execute("update organisations set ownership_resolved_at=now() where companies_house_number=%s", (n,))
        conn.commit()
    return {"suppliers_pending": len(numbers), "suppliers_resolved_now": done, "psc_requests": fetched}


def refresh_share_bands(conn, ch: CompaniesHouse, max_minutes: float | None = None) -> dict:
    """Re-fetch PSC entries, fetched before share bands were recorded, for companies on the ownership path
    of a confirmed listed-company match. Small and targeted: only links that affect a reported result."""
    import time
    t0 = time.monotonic()
    rows = conn.execute("""
        select distinct p->>'child' as child from entity_matches em, jsonb_array_elements(em.path) p
        where em.status = 'confirmed' and em.path is not null
          and exists (select 1 from corporate_links c where c.child_companies_house_number = p->>'child'
                      and c.natures_of_control is null and c.relationship = 'psc_corporate_control')""").fetchall()
    done = 0
    for r in rows:
        if max_minutes and time.monotonic() - t0 > max_minutes * 60:
            break
        links = ch.corporate_parents(r["child"])
        store_links(conn, links)
        conn.commit()
        done += 1
    return {"companies_pending": len(rows), "refreshed": done}
