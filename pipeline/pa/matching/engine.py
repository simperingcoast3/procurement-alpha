"""Match procurement organisations (suppliers) to listed issuers.

Every match records its method, whether it is a documented FACT or an INFERENCE, and a
plain-English explanation. Methods, strongest first:

  ch_number_exact     Supplier's Companies House number (published on the notice) equals the
                      issuer's registered number.                       -> confirmed, fact
  ch_parent_chain     Companies House PSC register shows the supplier is controlled, directly or
                      through intermediate companies, by the listed issuer. -> confirmed, fact
  name_exact          Normalised legal names are identical but no registry number links them.
                                                                        -> probable, inference
  name_prefix_family  Supplier name begins with the issuer's distinctive name
                      (e.g. "Babcock Marine Ltd" vs "Babcock International Group PLC").
                      Often a subsidiary, but must be verified.        -> candidate, inference
  name_fuzzy          High string similarity (spelling variants).       -> candidate, inference

When the supplier's full Companies House ownership chain is known and does NOT lead to the
issuer, any name-based match is marked 'rejected' with the registry evidence. A one-word
shared prefix that is an ordinary English word ('Future', 'Berkeley') scores lower.

Rows a human has reviewed (reviewed_at set) are never overwritten.
"""
from dataclasses import dataclass

from psycopg.types.json import Jsonb
from rapidfuzz import fuzz, process

from .normalize import distinctive_core, is_common_word, is_distinctive, normalise


@dataclass
class Issuer:
    id: int
    name: str
    norm: str
    core: str
    ch: str | None


@dataclass
class Match:
    issuer_id: int
    method: str
    relationship: str
    score: float
    status: str
    evidence_kind: str
    explanation: str
    path: list | None = None
    ownership_band: str | None = None


FUZZY_THRESHOLD = 93

import re
_FUND_WORDS = re.compile(r"\b(l\.?p\.?|llp|g\.?p\.?|general partner|fund|funds|nominees?|partnership|scsp|sicav|"
                         r"investors?|infrastructure partners|capital partners)\b", re.I)


class Matcher:
    def __init__(self, issuers: list[Issuer], parent_links: dict[str, list[dict]] | None = None,
                 resolved: set[str] | None = None):
        self.resolved = resolved or set()   # CH numbers whose ownership chain has been fully looked up
        self.issuers = issuers
        self.by_ch = {i.ch: i for i in issuers if i.ch}
        self.by_norm: dict[str, list[Issuer]] = {}
        for i in issuers:
            self.by_norm.setdefault(i.norm, []).append(i)
        self.cores = [(i.core, i) for i in issuers if is_distinctive(i.core)]
        self.norm_choices = {idx: i.norm for idx, i in enumerate(issuers)}
        self.parent_links = parent_links or {}

    # -- registry-based ----------------------------------------------------
    def _parent_chain(self, ch: str, max_depth: int = 6) -> tuple[Issuer, list] | None:
        path, seen, frontier = [], {ch}, [(ch, [])]
        for _ in range(max_depth):
            nxt = []
            for child, p in frontier:
                for link in self.parent_links.get(child, []):
                    parent = link.get("parent_companies_house_number")
                    step = p + [{"child": child, "parent": parent, "parent_name": link["parent_name"],
                                 "share_band": link.get("max_share_band"), "max_share_band": link.get("max_share_band"),
                                 "source_url": link.get("source_url")}]
                    if parent and parent in self.by_ch:
                        return self.by_ch[parent], step
                    if parent and parent not in seen:
                        seen.add(parent)
                        nxt.append((parent, step))
            frontier = nxt
        return None

    def _chain_names(self, ch: str, max_depth: int = 6) -> list[dict]:
        out, frontier, seen = [], [ch], {ch}
        for _ in range(max_depth):
            nxt = []
            for c in frontier:
                for l in self.parent_links.get(c, []):
                    if l.get("relationship") == "psc_none":
                        continue
                    out.append(l)
                    p = l.get("parent_companies_house_number")
                    if p and p not in seen:
                        seen.add(p)
                        nxt.append(p)
            frontier = nxt
        return out

    def _paths(self, ch: str, max_depth: int = 6):
        """Yield (link, path) for every PSC link above `ch`, where path is the list of links from ch up to it."""
        frontier, seen = [(ch, [])], {ch}
        for _ in range(max_depth):
            nxt = []
            for child, path in frontier:
                for l in self.parent_links.get(child, []):
                    if l.get("relationship") == "psc_none":
                        continue
                    p2 = path + [l]
                    yield l, p2
                    parent = l.get("parent_companies_house_number")
                    if parent and parent not in seen:
                        seen.add(parent)
                        nxt.append((parent, p2))
            frontier = nxt

    @staticmethod
    def _ownership(path: list[dict]) -> tuple[str, str]:
        """(relationship, weakest band) along an ownership path.

        A path through a fund vehicle (limited partnership, general partner, fund, nominee) means the listed
        company manages the investment for clients: control is recorded, but the economics belong to the fund's
        investors. Those links are 'fund_managed', never counted as the listed company's own revenue."""
        if any(_FUND_WORDS.search(l.get("parent_name") or "") for l in path[:-1]):
            bands = [l.get("max_share_band") for l in path]
            return "fund_managed", next((b for b in bands if b), "unknown")
        rank = {"75-100": 3, "50-75": 2, "25-50": 1, "control_other": 0}
        bands = [l.get("max_share_band") for l in path]
        if any(b is None for b in bands):
            return "parent_share_unknown", "unknown"
        weakest = min(bands, key=lambda b: rank[b])
        return ("majority_owned" if rank[weakest] >= 2 else "minority_stake"), weakest

    def _registry_parent_matches(self, name: str, ch: str) -> list[Match]:
        """Any listed issuer named in the supplier's Companies House ownership chain, whatever the supplier is called."""
        out, seen = [], set()
        for l, path in self._paths(ch):
            for i in self.by_norm.get(normalise(l["parent_name"]), []):
                if i.id in seen:
                    continue
                seen.add(i.id)
                rel, band = self._ownership(path)
                share = {"majority_owned": "a majority-owned subsidiary", "minority_stake": "partly owned (stake below 50%)",
                         "parent_share_unknown": "controlled (share not yet recorded)",
                         "fund_managed": "held through a fund vehicle, so likely managed for investors rather than owned"}[rel]
                m = Match(i.id, "ch_parent_name", rel, 0.9, "confirmed", "fact",
                          f"Companies House PSC register names {l['parent_name']} "
                          f"({l.get('parent_country') or 'country not stated'}) in the ownership chain of {name}: "
                          f"{share}, weakest link {band.replace('-', '–')}%." if band not in ("unknown", "control_other")
                          else f"Companies House PSC register names {l['parent_name']} "
                               f"({l.get('parent_country') or 'country not stated'}) in the ownership chain of {name}: {share}.",
                          [{"child": x["child_companies_house_number"], "parent_name": x["parent_name"],
                            "share_band": x.get("max_share_band"), "source_url": x.get("source_url")} for x in path])
                m.ownership_band = band
                out.append(m)
        return out

    def match(self, name: str, norm: str, ch: str | None) -> list[Match]:
        out = self._match(name, norm, ch)
        if any(m.evidence_kind == "fact" for m in out):
            return out                      # registry number match: strongest evidence
        if ch and ch in self.resolved:
            reg = self._registry_parent_matches(name, ch)
            if reg:
                return reg
        if ch and ch in self.resolved and out and all(m.evidence_kind == "inference" for m in out):
            chain = self._chain_names(ch)
            # a foreign or unnumbered parent named exactly like the issuer: corroborated by the PSC register
            for m in out:
                issuer = next(i for i in self.issuers if i.id == m.issuer_id)
                hit = [l for l in chain if normalise(l["parent_name"]) == issuer.norm]
                if hit:
                    m.method, m.relationship, m.score, m.status = "ch_parent_name", "parent_share_unknown", 0.9, "confirmed"
                    m.evidence_kind = "fact"
                    m.explanation = (f"Companies House PSC register names {hit[0]['parent_name']} "
                                     f"({hit[0].get('parent_country') or 'country not stated'}) as a controlling parent of {name}.")
                    m.path = [{"child": l["child_companies_house_number"], "parent_name": l["parent_name"],
                               "source_url": l.get("source_url")} for l in chain]
                elif not chain:
                    # Top of its own chain. Consistent with the supplier BEING the listed company (same name),
                    # weak for a "group member" guess, but not proof against either.
                    if m.method == "name_exact":
                        m.explanation += (" Companies House shows no corporate parent, consistent with the supplier "
                                          "being the listed company itself.")
                    else:
                        m.score = min(m.score, 0.3)
                        m.explanation += (f" Companies House shows no corporate parent for {ch}, so it is probably "
                                          "an independent company with a similar name.")
                elif m.method == "name_exact":
                    # Same legal name as a listed entity that itself has a parent (e.g. a subsidiary with listed
                    # preference shares or bonds). The parent does not contradict the identity.
                    m.explanation += (f" Companies House shows it is controlled by {chain[0]['parent_name']}; the listed "
                                      "line may be this subsidiary's own securities.")
                elif (is_distinctive(issuer.core) and not is_common_word(issuer.core)
                      and any(normalise(l["parent_name"]).startswith(issuer.core) for l in chain)):
                    fam = next(l["parent_name"] for l in chain if normalise(l["parent_name"]).startswith(issuer.core))
                    # A parent sharing the name is common for unrelated small groups ("X Holdings Ltd" above
                    # "X Ltd"), so this stays a candidate.
                    m.explanation += (f" Its Companies House parent is {fam}, which shares the name but is not "
                                      f"{issuer.name}; unverified.")
                else:
                    top = chain[-1]["parent_name"]
                    m.status, m.score = "rejected", 0.0
                    m.explanation += (f" REJECTED by registry: the Companies House ownership chain of {ch} leads to "
                                      f"{top}, not {issuer.name}.")
        return out

    def _match(self, name: str, norm: str, ch: str | None) -> list[Match]:
        out: list[Match] = []
        if ch and ch in self.by_ch:
            i = self.by_ch[ch]
            out.append(Match(i.id, "ch_number_exact", "same_entity", 1.0, "confirmed", "fact",
                             f"Companies House number {ch} on the procurement notice is the registered number of {i.name}."))
            return out
        if ch:
            found = self._parent_chain(ch)
            if found:
                i, path = found
                chain = " -> ".join([ch] + [s["parent_name"] for s in path])
                rel, band = self._ownership(path)
                share = {"majority_owned": f"{name} is majority-owned by {i.name} (weakest link {band}%).",
                         "minority_stake": f"{i.name} holds only a minority stake (weakest link {band}) - "
                                           f"do not count all of this supplier's work as {i.name}'s revenue.",
                         "parent_share_unknown": f"{name} is controlled by {i.name}; share size not yet recorded.",
                         "fund_managed": f"{name} is held through a fund vehicle in {i.name}'s chain: {i.name} likely "
                                         f"manages it for investors, so its revenue is not {i.name}'s own."}[rel]
                out.append(Match(i.id, "ch_parent_chain", rel, 0.95, "confirmed", "fact",
                                 f"Companies House PSC register: {chain}. {share}", path, band))
                return out
        if not norm:
            return out
        for i in self.by_norm.get(norm, []):
            out.append(Match(i.id, "name_exact", "same_entity", 0.85, "probable", "inference",
                             f"Normalised name '{norm}' is identical to listed issuer {i.name}, but no registry number links them yet."))
        if out:
            return out
        for core, i in self.cores:
            if norm == core or norm.startswith(core + " "):
                weak = is_common_word(core)
                out.append(Match(i.id, "name_prefix_family", "subsidiary", 0.35 if weak else 0.6, "candidate", "inference",
                                 f"'{name}' starts with the name '{core}' of {i.name}. Possibly a group company; "
                                 "not verified against Companies House ownership records."
                                 + (" Weak: '" + core + "' is a common word or name." if weak else "")))
        if out:
            return out
        best = process.extractOne(norm, self.norm_choices, scorer=fuzz.ratio, score_cutoff=FUZZY_THRESHOLD)
        if best:
            i = self.issuers[best[2]]
            out.append(Match(i.id, "name_fuzzy", "same_entity", round(best[1] / 100 * 0.7, 3), "candidate", "inference",
                             f"Name similarity {best[1]:.0f}% between '{name}' and {i.name}. Spelling variant or a different company."))
        return out


def load_matcher(conn) -> Matcher:
    from .normalize import distinctive_core as dc
    issuers = [Issuer(r["id"], r["name"], r["normalised_name"], dc(r["normalised_name"]), r["companies_house_number"])
               for r in conn.execute("select id, name, normalised_name, companies_house_number from listed_issuers where is_active")]
    links: dict[str, list[dict]] = {}
    for r in conn.execute("select * from corporate_links where evidence_kind='fact' and ceased_on is null"):
        links.setdefault(r["child_companies_house_number"], []).append(r)
    resolved = {r["n"] for r in conn.execute(
        "select companies_house_number n from organisations where ownership_resolved_at is not null")}
    return Matcher(issuers, links, resolved)


def run_matching(conn, only_suppliers: bool = True) -> dict:
    m = load_matcher(conn)
    q = "select id, name, normalised_name, companies_house_number from organisations"
    if only_suppliers:
        q += " where is_supplier"
    counts: dict[str, int] = {}
    orgs = conn.execute(q).fetchall()
    with conn.transaction():
        conn.execute("delete from entity_matches where reviewed_at is null")
        for o in orgs:
            for x in m.match(o["name"], o["normalised_name"], o["companies_house_number"]):
                conn.execute(
                    """insert into entity_matches (organisation_id, issuer_id, method, relationship, score, status,
                                                   evidence_kind, explanation, path, ownership_band)
                       values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                       on conflict (organisation_id, issuer_id, method) do update set
                         score=excluded.score, status=excluded.status, explanation=excluded.explanation,
                         path=excluded.path, relationship=excluded.relationship, ownership_band=excluded.ownership_band
                       where entity_matches.reviewed_at is null""",
                    (o["id"], x.issuer_id, x.method, x.relationship, x.score, x.status, x.evidence_kind,
                     x.explanation, Jsonb(x.path) if x.path else None, x.ownership_band))
                counts[x.method] = counts.get(x.method, 0) + 1
    conn.commit()
    counts["organisations_checked"] = len(orgs)
    return counts
