"""Persist raw OCDS releases (versioned) and their normalised form."""
import hashlib
import json
import math

from psycopg.types.json import Jsonb

from .ocds import NormalisedRelease, Party, normalise_release
from .sources.base import FetchedRelease


def _sanitise(v):
    """Replace non-finite floats (invalid in JSON/jsonb) with strings. Returns (value, changed)."""
    if isinstance(v, float) and (math.isinf(v) or math.isnan(v)):
        return ("NaN" if math.isnan(v) else ("Infinity" if v > 0 else "-Infinity")), True
    if isinstance(v, dict):
        changed, out = False, {}
        for k, x in v.items():
            out[k], c = _sanitise(x)
            changed |= c
        return out, changed
    if isinstance(v, list):
        changed, out = False, []
        for x in v:
            y, c = _sanitise(x)
            out.append(y)
            changed |= c
        return out, changed
    return v, False


def content_hash(release: dict) -> str:
    return hashlib.sha256(json.dumps(release, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def store_raw(conn, fr: FetchedRelease, run_id: int | None) -> tuple[int, bool]:
    """Returns (source_document_id, is_new). Identical content is never stored twice."""
    r, sanitised = _sanitise(fr.release)
    rid = str(r.get("id"))
    h = content_hash(r)
    row = conn.execute("select id from source_documents where source=%s and external_id=%s and content_sha256=%s",
                       (fr.source, rid, h)).fetchone()
    if row:
        return row["id"], False
    ver = conn.execute("select coalesce(max(version),0)+1 as v from source_documents where source=%s and external_id=%s",
                       (fr.source, rid)).fetchone()["v"]
    row = conn.execute(
        """insert into source_documents (source, external_id, ocid, content_sha256, version, source_url, human_url,
                                          published_at, ingestion_run_id, raw, raw_sanitised)
           values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) returning id""",
        (fr.source, rid, r.get("ocid"), h, ver, fr.source_url, fr.human_url,
         r.get("date"), run_id, Jsonb(r), sanitised)).fetchone()
    return row["id"], True


def upsert_org(conn, p: Party, doc_id: int, role_buyer: bool, role_supplier: bool) -> int:
    org_id = None
    if p.companies_house_number:
        row = conn.execute("select id from organisations where companies_house_number=%s",
                           (p.companies_house_number,)).fetchone()
        org_id = row["id"] if row else None
    if org_id is None:
        # Same normalised name AND same postcode (or both missing) -> treat as the same organisation.
        row = conn.execute(
            """select id from organisations where normalised_name=%s
                 and coalesce(upper(replace(postcode,' ','')),'') = coalesce(upper(replace(%s,' ','')),'')
                 and (companies_house_number is null or companies_house_number = %s)
               order by id limit 1""",
            (p.normalised_name, p.postcode, p.companies_house_number)).fetchone()
        org_id = row["id"] if row else None
    if org_id is None:
        org_id = conn.execute(
            """insert into organisations (name, normalised_name, country, postcode, companies_house_number,
                                           is_buyer, is_supplier) values (%s,%s,%s,%s,%s,%s,%s) returning id""",
            (p.name, p.normalised_name, p.country, p.postcode, p.companies_house_number,
             role_buyer, role_supplier)).fetchone()["id"]
    else:
        conn.execute(
            """update organisations set is_buyer = is_buyer or %s, is_supplier = is_supplier or %s,
                      companies_house_number = coalesce(companies_house_number, %s) where id=%s""",
            (role_buyer, role_supplier, p.companies_house_number, org_id))
    conn.execute("insert into organisation_names values (%s,%s) on conflict do nothing", (org_id, p.name))
    for scheme, ident in p.identifiers:
        conn.execute("insert into organisation_identifiers values (%s,%s,%s,%s) on conflict do nothing",
                     (org_id, scheme, ident, doc_id))
    return org_id


def store_normalised(conn, source: str, n: NormalisedRelease, doc_id: int, human_url: str | None) -> int:
    supplier_ids = {sid for a in n.awards for sid in a.supplier_party_ids}
    org_ids = {}
    for p in n.parties:
        is_buyer = "buyer" in [r.lower() for r in p.roles] or p.party_id == n.buyer_party_id
        is_supplier = "supplier" in [r.lower() for r in p.roles] or p.party_id in supplier_ids
        if not (is_buyer or is_supplier):
            continue  # e.g. review bodies; kept in raw document
        org_ids[p.party_id] = upsert_org(conn, p, doc_id, is_buyer, is_supplier)
    buyer_id = org_ids.get(n.buyer_party_id)

    # Only move the normalised view forward if this release is not older than what we hold.
    existing = conn.execute("select id, published_at from notices where source=%s and release_id=%s",
                            (source, n.release_id)).fetchone()
    vals = (source, n.release_id, n.ocid, doc_id, n.stage, n.tags, n.notice_type, n.title, n.description, buyer_id,
            n.value_amount, n.value_currency, n.value_kind, n.cpv_codes, n.procurement_method, n.tender_deadline,
            n.contract_start, n.contract_end, n.published_at, human_url, n.is_framework)
    if existing:
        notice_id = existing["id"]
        conn.execute(
            """update notices set source=%s, release_id=%s, ocid=%s, source_document_id=%s, stage=%s, tags=%s,
                 notice_type=%s, title=%s, description=%s, buyer_id=%s, value_amount=%s, value_currency=%s,
                 value_kind=%s, cpv_codes=%s, procurement_method=%s, tender_deadline=%s, contract_start=%s,
                 contract_end=%s, published_at=%s, human_url=%s, is_framework=%s where id=%s""", vals + (notice_id,))
        conn.execute("delete from awards where notice_id=%s", (notice_id,))
    else:
        notice_id = conn.execute(
            """insert into notices (source, release_id, ocid, source_document_id, stage, tags, notice_type, title,
                 description, buyer_id, value_amount, value_currency, value_kind, cpv_codes, procurement_method,
                 tender_deadline, contract_start, contract_end, published_at, human_url, is_framework)
               values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) returning id""", vals).fetchone()["id"]

    # Framework status belongs to the whole procurement: propagate across its notices.
    if n.is_framework:
        conn.execute("update notices set is_framework=true where ocid=%s and not is_framework", (n.ocid,))
    elif conn.execute("select 1 from notices where ocid=%s and is_framework limit 1", (n.ocid,)).fetchone():
        conn.execute("update notices set is_framework=true where id=%s", (notice_id,))

    for a in n.awards:
        aid = conn.execute(
            """insert into awards (notice_id, ocid, award_id, status, award_date, value_amount, value_currency,
                                   contract_start, contract_end, date_signed, value_source)
               values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
               on conflict (notice_id, award_id) do update set status=excluded.status returning id""",
            (notice_id, n.ocid, a.award_id, a.status, a.award_date, a.value_amount, a.value_currency,
             a.contract_start, a.contract_end, a.date_signed, a.value_source)).fetchone()["id"]
        for sid in a.supplier_party_ids:
            if sid in org_ids:
                conn.execute("insert into award_suppliers values (%s,%s) on conflict do nothing", (aid, org_ids[sid]))

    conn.execute(
        """insert into procurement_processes (ocid, source, title, buyer_id, latest_stage, first_published_at, last_published_at)
           values (%s,%s,%s,%s,%s,%s,%s)
           on conflict (ocid) do update set
             title = coalesce(excluded.title, procurement_processes.title),
             buyer_id = coalesce(excluded.buyer_id, procurement_processes.buyer_id),
             latest_stage = case when excluded.last_published_at >= coalesce(procurement_processes.last_published_at, excluded.last_published_at)
                                 then excluded.latest_stage else procurement_processes.latest_stage end,
             first_published_at = least(procurement_processes.first_published_at, excluded.first_published_at),
             last_published_at = greatest(procurement_processes.last_published_at, excluded.last_published_at)""",
        (n.ocid, source, n.title, buyer_id, n.stage, n.published_at, n.published_at))
    return notice_id


def ingest_release(conn, fr: FetchedRelease, run_id: int | None) -> bool:
    return ingest_page(conn, [fr], run_id) == 1


def renormalise_all(conn, source: str | None = None) -> int:
    """Rebuild the normalised tables from stored raw documents (latest version of each release).
    Lets parser improvements apply to history without re-downloading anything."""
    q = """select distinct on (source, external_id) id, source, raw, human_url from source_documents
           {where} order by source, external_id, version desc"""
    rows = conn.execute(q.format(where="where source=%s" if source else ""), (source,) if source else ()).fetchall()
    for i in range(0, len(rows), 200):
        batch = [page_payload(FetchedRelease(r["source"], r["raw"], "", r["human_url"]), None, force_doc_id=r["id"])
                 for r in rows[i:i + 200]]
        conn.execute("select pa_ingest_page(%s)", (Jsonb(batch),))
        conn.commit()
    return len(rows)


def refresh_org_names_and_merge(conn) -> dict:
    """Re-apply name normalisation and merge organisations that become identical
    (same normalised name, same postcode, no conflicting Companies House number)."""
    from .matching.normalize import normalise
    rows = conn.execute("select id, name, normalised_name from organisations").fetchall()
    updates = [(r["id"], normalise(r["name"])) for r in rows if normalise(r["name"]) != r["normalised_name"]]
    changed = len(updates)
    with conn.transaction():
        if updates:  # one statement, not one per organisation
            conn.execute("""update organisations o set normalised_name = u.n
                            from unnest(%s::bigint[], %s::text[]) as u(id, n) where o.id = u.id""",
                         ([u[0] for u in updates], [u[1] for u in updates]))
        groups = conn.execute(
            """select normalised_name, coalesce(upper(replace(postcode,' ','')),'') pc,
                      array_agg(id order by (companies_house_number is null), id) ids,
                      count(distinct companies_house_number) chs
               from organisations group by 1,2 having count(*) > 1""").fetchall()
        merged = 0
        for g in groups:
            if g["chs"] > 1:
                continue  # different registered companies: never merge
            keep, drop = g["ids"][0], g["ids"][1:]
            for d in drop:
                conn.execute("""insert into award_suppliers select award_id, %s from award_suppliers where organisation_id=%s
                                on conflict do nothing""", (keep, d))
                conn.execute("delete from award_suppliers where organisation_id=%s", (d,))
                conn.execute("update notices set buyer_id=%s where buyer_id=%s", (keep, d))
                conn.execute("update procurement_processes set buyer_id=%s where buyer_id=%s", (keep, d))
                conn.execute("""insert into organisation_identifiers select %s, scheme, identifier, source_document_id
                                from organisation_identifiers where organisation_id=%s on conflict do nothing""", (keep, d))
                conn.execute("""insert into organisation_names select %s, name from organisation_names where organisation_id=%s
                                on conflict do nothing""", (keep, d))
                conn.execute("""update organisations k set is_buyer = k.is_buyer or o.is_buyer, is_supplier = k.is_supplier or o.is_supplier,
                                companies_house_number = coalesce(k.companies_house_number, o.companies_house_number)
                                from organisations o where k.id=%s and o.id=%s""", (keep, d))
                conn.execute("delete from entity_matches where organisation_id=%s and reviewed_at is null", (d,))
                conn.execute("update entity_matches set organisation_id=%s where organisation_id=%s", (keep, d))
                ch = conn.execute("select companies_house_number from organisations where id=%s", (d,)).fetchone()
                conn.execute("delete from organisations where id=%s", (d,))
                if ch and ch["companies_house_number"]:
                    conn.execute("update organisations set companies_house_number=%s where id=%s and companies_house_number is null",
                                 (ch["companies_house_number"], keep))
                merged += 1
    conn.commit()
    return {"renamed": changed, "merged": merged}


# ---------------------------------------------------------------- batched, server-side path
def _d(v):
    return v.isoformat() if v is not None and hasattr(v, "isoformat") else v


def page_payload(fr: FetchedRelease, run_id: int | None, force_doc_id: int | None = None) -> dict:
    r, sanitised = _sanitise(fr.release)
    n = normalise_release(r)
    supplier_ids = {sid for a in n.awards for sid in a.supplier_party_ids}
    parties = []
    for p in n.parties:
        roles = [x.lower() for x in p.roles]
        parties.append({
            "key": p.party_id, "name": p.name, "norm": p.normalised_name, "country": p.country,
            "postcode": p.postcode, "ch": p.companies_house_number,
            "is_buyer": "buyer" in roles or p.party_id == n.buyer_party_id,
            "is_supplier": "supplier" in roles or p.party_id in supplier_ids,
            "identifiers": [list(i) for i in p.identifiers],
        })
    out = {
        "source": fr.source, "release_id": n.release_id, "ocid": n.ocid, "hash": content_hash(r),
        "source_url": fr.source_url, "human_url": fr.human_url, "published_at": r.get("date"),
        "raw": r, "raw_sanitised": sanitised, "run_id": run_id, "buyer_key": n.buyer_party_id,
        "notice": {
            "stage": n.stage, "tags": n.tags, "notice_type": n.notice_type, "title": n.title,
            "description": n.description, "value_amount": n.value_amount, "value_currency": n.value_currency,
            "value_kind": n.value_kind, "cpv_codes": n.cpv_codes, "procurement_method": n.procurement_method,
            "tender_deadline": _d(n.tender_deadline), "contract_start": _d(n.contract_start),
            "contract_end": _d(n.contract_end), "is_framework": n.is_framework,
            "procurement_kind": n.procurement_kind, "parent_framework_ocid": n.parent_framework_ocid,
        },
        "parties": parties,
        "awards": [{
            "award_id": a.award_id, "status": a.status, "award_date": _d(a.award_date),
            "value_amount": a.value_amount, "value_currency": a.value_currency,
            "contract_start": _d(a.contract_start), "contract_end": _d(a.contract_end),
            "date_signed": _d(a.date_signed), "value_source": a.value_source,
            "max_extent_date": _d(a.max_extent_date), "has_renewal": a.has_renewal, "has_options": a.has_options,
            "value_includes_vat": a.value_includes_vat,
            "date_published": a.date_published.isoformat() if a.date_published else None,
            "supplier_keys": a.supplier_party_ids,
        } for a in n.awards],
    }
    if force_doc_id:
        out["force_doc_id"] = force_doc_id
    return out


def ingest_page(conn, releases: list[FetchedRelease], run_id: int | None) -> int:
    """Store a page of releases in ONE database round trip. Returns how many were new."""
    if not releases:
        return 0
    payload = [page_payload(fr, run_id) for fr in releases]
    return conn.execute("select pa_ingest_page(%s) as n", (Jsonb(payload),)).fetchone()["n"]
