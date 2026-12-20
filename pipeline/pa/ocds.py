"""Turn one OCDS release into normalised rows. Pure functions: no database access."""
from dataclasses import dataclass, field
from datetime import date, datetime

from .matching.normalize import normalise, normalise_ch_number

import re

CH_SCHEMES = {"GB-COH"}
# Award values on frameworks and dynamic purchasing systems are ceilings, not committed spend.
_FRAMEWORK_WORDS = re.compile(
    r"\bframework\b|dynamic purchasing|\bDPS\b|\bDMS\b|dynamic market|standing list|approved (?:contractors? )?list"
    r"|list of approved|approved contractors|select list|preferred supplier list|\bPSL\b", re.I)
# A contract awarded UNDER a framework is real, supplier-specific spend and must not be excluded.
_CALL_OFF_WORDS = re.compile(r"call[- ]?off|mini[- ]competition|further competition|direct award (?:under|from|via)", re.I)


@dataclass
class Party:
    party_id: str
    name: str
    roles: list[str]
    identifiers: list[tuple[str, str]]
    companies_house_number: str | None
    postcode: str | None
    country: str | None

    @property
    def normalised_name(self) -> str:
        return normalise(self.name)


@dataclass
class Award:
    award_id: str
    status: str | None
    award_date: date | None
    value_amount: float | None
    value_currency: str | None
    contract_start: date | None
    contract_end: date | None
    supplier_party_ids: list[str] = field(default_factory=list)
    date_signed: date | None = None
    value_source: str | None = None
    max_extent_date: date | None = None     # latest end date if every extension is taken
    has_renewal: bool | None = None
    has_options: bool | None = None
    value_includes_vat: bool = False        # only a gross (VAT-inclusive) amount was published
    date_published: datetime | None = None  # when the buyer says the award notice was published (award.datePublished)


@dataclass
class NormalisedRelease:
    release_id: str
    ocid: str
    stage: str
    tags: list[str]
    notice_type: str | None
    title: str | None
    description: str | None
    buyer_party_id: str | None
    value_amount: float | None
    value_currency: str | None
    value_kind: str | None
    cpv_codes: list[str]
    procurement_method: str | None
    tender_deadline: datetime | None
    contract_start: date | None
    contract_end: date | None
    published_at: datetime | None
    parties: list[Party]
    awards: list[Award]
    is_framework: bool = False
    procurement_kind: str = "contract"       # 'framework' | 'call_off' | 'contract'
    parent_framework_ocid: str | None = None


def parse_dt(v) -> datetime | None:
    if not v or not isinstance(v, str):
        return None
    s = v.strip().replace("Z", "+00:00")
    for candidate in (s, s[:19]):
        try:
            return datetime.fromisoformat(candidate)
        except ValueError:
            continue
    return None


def parse_date(v) -> date | None:
    dt = parse_dt(v)
    return dt.date() if dt else None


# Procurement Act dynamic market notices (advertise, establish, modify, cease): admission to a list, not a contract.
DYNAMIC_MARKET_NOTICES = {"UK13", "UK14", "UK15", "UK16"}


def stage_from_tags(tags: list[str]) -> str:
    t = [x.lower() for x in tags or []]
    if any(x.startswith("contract") for x in t):
        return "contract"
    if any(x.startswith("award") for x in t):
        return "award"
    if any(x.startswith("tender") for x in t):
        return "tender"
    if any(x.startswith("planning") for x in t):
        return "planning"
    if "implementation" in t:
        return "implementation"
    return "other"


def _value_full(obj) -> tuple[float | None, str | None, bool]:
    """(amount, currency, is_gross). Net amount preferred; gross (incl. VAT) used only when nothing else."""
    if not isinstance(obj, dict):
        return None, None, False
    v = obj.get("value") or {}
    if not isinstance(v, dict):
        return None, None, False
    amt, gross = v.get("amount"), False
    if amt is None and v.get("amountGross") is not None:
        amt, gross = v.get("amountGross"), True
    try:
        amt = float(amt) if amt is not None else None
    except (TypeError, ValueError):
        amt = None
    return amt, v.get("currency"), gross and amt is not None


def _value(obj) -> tuple[float | None, str | None]:
    amt, cur, _ = _value_full(obj)
    return amt, cur


def _cpvs(tender: dict) -> list[str]:
    out = []

    def add(c):
        if isinstance(c, dict) and str(c.get("scheme", "")).upper() == "CPV" and c.get("id"):
            out.append(str(c["id"]))

    add(tender.get("classification"))
    for c in tender.get("additionalClassifications", []) or []:
        add(c)
    for item in tender.get("items", []) or []:
        add(item.get("classification"))
        for c in item.get("additionalClassifications", []) or []:
            add(c)
    for lot in tender.get("lots", []) or []:
        add(lot.get("classification"))
    return sorted(set(out))


def _party(p: dict) -> Party:
    ids = []
    for ident in [p.get("identifier")] + list(p.get("additionalIdentifiers") or []):
        if isinstance(ident, dict) and ident.get("scheme") and ident.get("id"):
            ids.append((str(ident["scheme"]).strip(), str(ident["id"]).strip()))
    ch = next((normalise_ch_number(i) for s, i in ids if s.upper() in CH_SCHEMES), None)
    addr = p.get("address") or {}
    return Party(
        party_id=str(p.get("id") or p.get("name")),
        name=(p.get("name") or "").strip(),
        roles=[r for r in (p.get("roles") or [])],
        identifiers=ids,
        companies_house_number=ch,
        postcode=(addr.get("postalCode") or None),
        country=(addr.get("countryName") or addr.get("country") or None),
    )


def normalise_release(r: dict) -> NormalisedRelease:
    tags = list(r.get("tag") or [])
    tender = r.get("tender") or {}
    parties = [_party(p) for p in (r.get("parties") or []) if p.get("name")]
    by_id = {p.party_id: p for p in parties}

    # suppliers referenced only inside awards, without a parties entry
    awards = []
    raw_awards = {}
    for a in r.get("awards") or []:
        amt, cur, gross = _value_full(a)
        cp = a.get("contractPeriod") or {}
        raw_awards[str(a.get("id"))] = (a, cp, gross)
        sup_ids = []
        for s in a.get("suppliers") or []:
            sid = str(s.get("id") or s.get("name"))
            if sid not in by_id and s.get("name"):
                p = _party({**s, "roles": ["supplier"]})
                parties.append(p)
                by_id[sid] = p
            if sid in by_id:
                sup_ids.append(sid)
        awards.append(Award(str(a.get("id")), a.get("status"), parse_date(a.get("date")), amt, cur,
                            parse_date(cp.get("startDate")), parse_date(cp.get("endDate")), sup_ids))

    for a in awards:
        ra, cp, gross = raw_awards.get(a.award_id, ({}, {}, False))
        a.max_extent_date = parse_date(cp.get("maxExtentDate"))
        a.has_renewal = ra.get("hasRenewal")
        a.has_options = ra.get("hasOptions")
        a.value_includes_vat = gross
        pubs = [parse_dt(ra.get("datePublished"))] + [parse_dt(d.get("datePublished")) for d in ra.get("documents") or []
                                                     if d.get("documentType") in ("awardNotice", "contractNotice", None)]
        pubs = [x for x in pubs if x]
        a.date_published = min(pubs) if pubs else None

    # Under the Procurement Act notices, value/period/signature live on contracts[] linked by awardID.
    by_award = {a.award_id: a for a in awards}
    for c in r.get("contracts") or []:
        a = by_award.get(str(c.get("awardID")))
        if not a:
            continue
        c_amt, c_cur, c_gross = _value_full(c)
        per = c.get("period") or {}
        if a.value_amount is None and c_amt is not None:
            a.value_amount, a.value_currency, a.value_source = c_amt, c_cur, "contract"
            a.value_includes_vat = c_gross
        a.max_extent_date = a.max_extent_date or parse_date(per.get("maxExtentDate"))
        a.has_renewal = a.has_renewal if a.has_renewal is not None else c.get("hasRenewal")
        a.has_options = a.has_options if a.has_options is not None else c.get("hasOptions")
        a.contract_start = a.contract_start or parse_date(per.get("startDate"))
        a.contract_end = a.contract_end or parse_date(per.get("endDate"))
        a.date_signed = parse_date(c.get("dateSigned"))
        a.award_date = a.award_date or a.date_signed
    for a in awards:
        if a.value_amount is not None and a.value_source is None:
            a.value_source = "award"

    buyer = r.get("buyer") or {}
    buyer_id = str(buyer.get("id") or buyer.get("name")) if buyer else None
    if buyer_id and buyer_id not in by_id and buyer.get("name"):
        p = _party({**buyer, "roles": ["buyer"]})
        parties.append(p)
        by_id[buyer_id] = p
    if not buyer_id:
        buyer_id = next((p.party_id for p in parties if "buyer" in p.roles), None)

    stage = stage_from_tags(tags)
    t_amt, t_cur = _value(tender)
    a_amt = sum(a.value_amount for a in awards if a.value_amount) or None
    if stage in ("award", "contract") and a_amt:
        amt, cur, kind = a_amt, next((a.value_currency for a in awards if a.value_currency), t_cur), "award"
    elif t_amt is not None:
        amt, cur, kind = t_amt, t_cur, "tender_estimate"
    else:
        amt, cur, kind = None, None, None

    cp = tender.get("contractPeriod") or {}
    c_start = parse_date(cp.get("startDate")) or min((a.contract_start for a in awards if a.contract_start), default=None)
    c_end = parse_date(cp.get("endDate")) or max((a.contract_end for a in awards if a.contract_end), default=None)

    notice_type = None
    doc_lists = [tender.get("documents"), (r.get("planning") or {}).get("documents")]
    doc_lists += [x.get("documents") for x in (r.get("awards") or []) + (r.get("contracts") or [])]
    for docs in doc_lists:
        for d in docs or []:
            if d.get("noticeType") and str(d.get("id")) == str(r.get("id")):
                notice_type = d["noticeType"]          # the document describing THIS release
    if not notice_type:
        for docs in doc_lists:
            for d in docs or []:
                notice_type = notice_type or d.get("noticeType")
    notice_type = notice_type or tender.get("noticeType") or r.get("noticeType")
    tech = tender.get("techniques") or {}
    title_text = " ".join(str(x) for x in (tender.get("title"), r.get("title")) if x)
    # Lot-level max extent dates when the award does not carry its own
    lot_extent = max((parse_date((l.get("contractPeriod") or {}).get("maxExtentDate")) for l in tender.get("lots") or []
                      if (l.get("contractPeriod") or {}).get("maxExtentDate")), default=None)
    for a in awards:
        a.max_extent_date = a.max_extent_date or lot_extent

    parent_fw = next((str(rp.get("identifier")) for rp in r.get("relatedProcesses") or []
                      if {"framework", "parent"} & set(rp.get("relationship") or [])), None)
    if parent_fw or _CALL_OFF_WORDS.search(title_text):
        proc_kind = "call_off"
    elif (tech.get("hasFrameworkAgreement") or tech.get("hasDynamicPurchasingSystem")
          or notice_type in DYNAMIC_MARKET_NOTICES or _FRAMEWORK_WORDS.search(title_text)):
        proc_kind = "framework"
    else:
        proc_kind = "contract"
    is_framework = proc_kind == "framework"

    return NormalisedRelease(
        release_id=str(r.get("id")),
        ocid=str(r.get("ocid")),
        stage=stage,
        tags=tags,
        notice_type=notice_type,
        title=tender.get("title") or r.get("title"),
        description=tender.get("description") or r.get("description"),
        buyer_party_id=buyer_id,
        value_amount=amt,
        value_currency=cur,
        value_kind=kind,
        cpv_codes=_cpvs(tender),
        procurement_method=tender.get("procurementMethod"),
        tender_deadline=parse_dt((tender.get("tenderPeriod") or {}).get("endDate")),
        contract_start=c_start,
        contract_end=c_end,
        published_at=parse_dt(r.get("date")),
        parties=parties,
        awards=awards,
        is_framework=is_framework,
        procurement_kind=proc_kind,
        parent_framework_ocid=parent_fw,
    )
