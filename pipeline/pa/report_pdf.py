"""Render the JSON summary (pa.report) as a plain-English PDF.

Usage: python -m pa.report_pdf reports/latest.json out.pdf
"""
import json
import sys
from datetime import datetime

from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

INK = colors.HexColor("#1f2933")
MUTED = colors.HexColor("#616e7c")
RULE = colors.HexColor("#cbd2d9")
HEAD = colors.HexColor("#e4e7eb")
STATUS_COLOUR = {"confirmed": colors.HexColor("#1f7a4d"), "probable": colors.HexColor("#8a6d00"),
                 "candidate": colors.HexColor("#9b3a2a")}

ss = getSampleStyleSheet()
H1 = ParagraphStyle("h1", parent=ss["Title"], fontName="Helvetica-Bold", fontSize=20, textColor=INK, alignment=TA_LEFT,
                    spaceAfter=4)
H2 = ParagraphStyle("h2", parent=ss["Heading2"], fontName="Helvetica-Bold", fontSize=13, textColor=INK,
                    spaceBefore=10, spaceAfter=4)
BODY = ParagraphStyle("b", parent=ss["BodyText"], fontName="Helvetica", fontSize=9.5, leading=13, textColor=INK)
SMALL = ParagraphStyle("s", parent=BODY, fontSize=7.5, leading=9.5)
NOTE = ParagraphStyle("n", parent=BODY, textColor=MUTED, fontSize=8.5, leading=11)


def gbp(v) -> str:
    if v in (None, "", "None"):
        return "n/a"
    v = float(v)
    if v >= 1e9:
        return f"£{v / 1e9:,.2f}bn"
    if v >= 1e6:
        return f"£{v / 1e6:,.1f}m"
    if v >= 1e3:
        return f"£{v / 1e3:,.0f}k"
    return f"£{v:,.0f}"


def esc(s) -> str:
    return (str(s) if s is not None else "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def table(rows, widths, small=True):
    style = SMALL if small else BODY
    data = [[Paragraph(f"<b>{esc(c)}</b>", style) for c in rows[0]]]
    for r in rows[1:]:
        data.append([c if isinstance(c, Paragraph) else Paragraph(esc(c), style) for c in r])
    t = Table(data, colWidths=widths, repeatRows=1)
    t.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), HEAD),
        ("LINEBELOW", (0, 0), (-1, -1), 0.3, RULE),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 3), ("RIGHTPADDING", (0, 0), (-1, -1), 3),
        ("TOPPADDING", (0, 0), (-1, -1), 2), ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
    ]))
    return t


def status_cell(s):
    c = STATUS_COLOUR.get(s, INK)
    return Paragraph(f'<font color="{c.hexval()}"><b>{esc(s)}</b></font>', SMALL)


def build_pdf(d: dict, path: str):
    doc = SimpleDocTemplate(path, pagesize=landscape(A4), leftMargin=14 * mm, rightMargin=14 * mm,
                            topMargin=12 * mm, bottomMargin=12 * mm, title="Procurement Alpha: data summary")
    W = landscape(A4)[0] - 28 * mm
    el = []
    gen = d.get("generated_at", "")[:16].replace("T", " ")
    cov = d.get("coverage", [])
    first = min((c["first"] for c in cov if c.get("first")), default="?")
    last = max((c["last"] for c in cov if c.get("last")), default="?")
    c = d["counts"]
    own = d.get("ownership", {})
    fw = d.get("framework_share", {})
    fl = d.get("flags", {})
    m = {}
    for r in d.get("matches", []):
        m[r["status"]] = m.get(r["status"], 0) + r["n"]

    el.append(Paragraph("Procurement Alpha: data summary", H1))
    el.append(Paragraph(f"Generated {esc(gen)} UTC from the live Supabase database. Notices published {first} to {last}. "
                        "Sources: Find a Tender and Contracts Finder (Open Government Licence v3.0), "
                        "London Stock Exchange instrument list, Companies House.", NOTE))
    el.append(Spacer(1, 6))

    el.append(Paragraph("What is in the database", H2))
    fw_pct = (100 * float(fw.get("fw_value") or 0) / float(fw.get("total_value") or 1))
    bullets = [
        f"<b>{c['notices']:,}</b> procurement notices ({c['source_documents']:,} original documents kept unchanged with source "
        f"links and retrieval dates), <b>{c['awards']:,}</b> contract awards and <b>{c['organisations']:,}</b> buyers and suppliers.",
        f"<b>{c['listed_issuers']:,}</b> London-listed equity lines (Main Market and AIM) to match suppliers against.",
        f"<b>{fw_pct:.0f}%</b> of the published award value is framework set-up (frameworks, dynamic purchasing systems, "
        "standing and approved lists). Those figures are spending ceilings shared by many suppliers, not money any supplier "
        "will receive, so they are excluded from the values below. Call-offs (actual orders placed under a framework) "
        "<b>are</b> included and shown separately.",
        "Data checks on every award: " + ", ".join(f"<b>{fl.get(k, 0):,}</b> {lbl}" for k, lbl in [
            ("old_awards_republished", "awarded more than 6 months before the notice (old awards republished)"),
            ("future_dated", "with an award date after the notice date"),
            ("vat_inclusive", "valued only including VAT"),
            ("with_extension_date", "with a published latest end date including extensions")]) + ".",
        f"Companies House ownership has been traced for <b>{own.get('suppliers_resolved', 0):,}</b> of "
        f"<b>{own.get('suppliers_with_ch_number', 0):,}</b> suppliers that publish a company number."
        + ("" if own.get('suppliers_resolved', 0) >= own.get('suppliers_with_ch_number', 0)
           else " The rest are traced automatically in the next scheduled runs."),
        f"Supplier-to-listed-company links: <b>{m.get('confirmed', 0)}</b> confirmed, <b>{m.get('probable', 0)}</b> probable, "
        f"<b>{m.get('candidate', 0)}</b> candidates, <b>{m.get('rejected', 0)}</b> rejected by registry evidence.",
    ]
    for b in bullets:
        el.append(Paragraph("• " + b, BODY))

    el.append(Paragraph("How to read the links", H2))
    for b in [
        '<font color="#1f7a4d"><b>Confirmed</b></font> is a documented fact: the company number on the notice is the listed '
        "company's, or the Companies House ownership register shows the listed company controls the supplier.",
        '<font color="#8a6d00"><b>Probable</b></font> means the legal names are identical but no registry link has been checked yet.',
        '<font color="#9b3a2a"><b>Candidate</b></font> is name similarity only (for example "Kier Construction Ltd" and '
        "Kier Group plc). Often right, sometimes wrong. Treat as a lead to verify, not a fact.",
        "<b>Rejected</b> means a name looked similar but the ownership register shows a different parent.",
        "Companies House lists any company holding <b>over 25%</b> of shares or votes, so a confirmed link can be a joint "
        "venture or minority stake (for example an infrastructure fund's share of a rolling-stock company), not a wholly "
        "owned subsidiary. The listed company's share of the contract may therefore be partial.",
        "Ownership share comes from the Companies House register bands: <b>majority</b> (over 50% at every step of the "
        "chain), <b>minority</b> (25-50% at some step, so only part of the contract belongs to the listed company) or "
        "<b>share unknown</b> (control recorded but band not yet fetched).",
        "<b>Fund managed:</b> where the ownership chain runs through a fund vehicle (a limited partnership, general "
        "partner, fund or nominee), the listed company most likely manages the business for investors (for example "
        "Aberdeen and Rock Rail). These are labelled <b>fund managed</b> and left out of the value totals.",
        "Companies with several listed securities (for example ordinary and preference shares) appear once, with all tickers.",
        "<b>Annual value</b> spreads the published value over the longest possible term including extensions. Buyers usually "
        "publish the value for that whole term, so this is the cautious figure; the first term alone may be smaller.",
        "<b>First seen</b> is the earliest notice for that procurement in this database (which starts 1 November 2026). "
        "Awards flagged <b>old</b> were made months earlier and are probably already known to the market. Company "
        "announcements (RNS) have <b>not</b> been checked yet, so a contract may already have been announced.",
        "All values are as published by the buyer. A contract value is the buyer's estimate of total spend over the whole "
        "contract term. It is not annual revenue and is not guaranteed.",
    ]:
        el.append(Paragraph("• " + b, BODY))
    el.append(Paragraph("This is a factual summary of public data. It is not investment advice and makes no prediction "
                        "about share prices; whether these signals predict returns is what the backtesting phase will test.", NOTE))

    el.append(PageBreak())
    el.append(Paragraph("Listed companies linked to UK contract awards", H2))
    el.append(Paragraph("Confirmed and probable links only. Sorted by link strength, then contract plus call-off value. "
                        "Values are totals over the whole term as published by the buyer; annual value is the cautious "
                        "spread over the longest term. Repeated notices for the same award are counted once. Contract and "
                        "call-off values exclude minority stakes and fund-managed holdings.", NOTE))
    rows = [["Listed company", "Tickers", "Link", "Ownership", "Supplier entities seen on notices", "Procure-ments",
             "Framework places", "Contracts", "Call-offs", "Annual value", "Checks", "Latest award"]]
    for r in d.get("top_issuers", []):
        own_txt = ", ".join(x for x in [(r.get("relationships") or "").replace("_", " "),
                                        r.get("ownership_bands") or ""] if x)
        checks = "; ".join(t for t in [
            f"{r['old_awards_republished']} old" if r.get("old_awards_republished") else "",
            f"{r['future_dated']} future-dated" if r.get("future_dated") else "",
            f"{r['vat_inclusive']} incl. VAT" if r.get("vat_inclusive") else "",
            f"{r['awards_without_dates']} no term dates" if r.get("awards_without_dates") else ""] if t)
        rows.append([r["issuer"], r.get("tickers") or "", status_cell(r["best_status"]), own_txt,
                     (r.get("suppliers") or "")[:140], r["procurements"], r["framework_places"], gbp(r.get("contract_gbp")),
                     gbp(r.get("call_off_gbp")), gbp(r.get("annual_gbp_max_term")), checks, r.get("latest_award") or ""])
    el.append(table(rows, [x * W for x in (.14, .05, .06, .08, .2, .05, .05, .07, .06, .07, .09, .07)]))

    leads = d.get("candidate_leads", [])
    if leads:
        el.append(PageBreak())
        el.append(Paragraph("Name-only leads still to verify (candidates)", H2))
        el.append(Paragraph("Suppliers whose name resembles a listed company but with no registry link yet. Not counted "
                            "anywhere else in this report. Many will turn out to be unrelated.", NOTE))
        rows = [["Listed company it resembles", "Ticker", "Market", "Supplier names", "Awards", "Score"]]
        for r in leads:
            rows.append([r["issuer"], r.get("ticker") or "", r.get("market_segment") or "", (r.get("suppliers") or "")[:150],
                         r["awards"], f"{float(r['score']):.2f}"])
        el.append(table(rows, [x * W for x in (.22, .06, .1, .48, .07, .07)]))

    big = d.get("largest_non_framework_awards", [])
    if big:
        el.append(PageBreak())
        el.append(Paragraph("Largest non-framework awards to confirmed or probable listed-company links", H2))
        el.append(Paragraph("Kind: contract or call-off under a framework. Term: first term / longest with extensions, in "
                            "years. Old = awarded over 6 months before the notice.", NOTE))
        rows = [["Listed company", "Link", "Supplier", "Buyer", "Contract", "Kind", "Value", "Annual", "Term (yrs)",
                 "Awarded", "First seen", "Checks", "Notice"]]
        for r in big:
            term = "/".join(str(x) if x is not None else "?" for x in (r.get("initial_term_years"), r.get("max_term_years")))
            checks = "; ".join(t for t in [
                "old" if r.get("flag_old_award_republished") else "",
                "future-dated" if r.get("flag_future_award_date") else "",
                "incl. VAT" if r.get("value_includes_vat") else "",
                "extension options" if (r.get("max_extent_date") or r.get("has_renewal") or r.get("has_options")) else "",
                (r.get("relationship") or "").replace("_", " ") if r.get("relationship") not in (None, "same_entity") else ""]
                if t)
            rows.append([f"{r['issuer']} ({r.get('ticker') or ''})", status_cell(r["status"]), r["supplier"], r.get("buyer") or "",
                         (r.get("title") or "")[:90], (r.get("procurement_kind") or "").replace("_", "-"), gbp(r.get("gbp")),
                         gbp(r.get("annual_gbp")), term, r.get("award_date") or "", r.get("first_public_date") or "", checks,
                         Paragraph(f'<link href="{esc(r.get("human_url"))}" color="blue">view</link>', SMALL)
                         if r.get("human_url") else ""])
        el.append(table(rows, [x * W for x in (.11, .06, .1, .11, .17, .05, .06, .06, .05, .07, .07, .06, .03)]))

    rej = d.get("rejected_examples", [])
    if rej:
        el.append(Paragraph("Examples of name matches rejected by the ownership register", H2))
        rows = [["Supplier", "Listed company it resembled", "Evidence"]]
        for r in rej:
            rows.append([r["supplier"], r["issuer"], r["explanation"].split("REJECTED by registry:")[-1].strip()])
        el.append(table(rows, [.22 * W, .22 * W, .56 * W]))

    el.append(Paragraph("Known limitations of this version", H2))
    for b in [
        "Only UK sources so far (Find a Tender, Contracts Finder). TED, SAM.gov and USAspending come later.",
        "History starts 1 November 2026. Earlier years need a paid Supabase plan for storage (about £20/month).",
        "No company financials yet, so there is no comparison of contract value with revenue or market value. That is the next phase.",
        "Listed parents incorporated outside the UK are only linked when the ownership register names them exactly.",
        "Some buyers publish awards late or without values; missing values are shown as n/a, never estimated.",
        "Company announcements (RNS) are not yet checked, so the report cannot yet say whether the market already knew.",
        "Incumbent supplier, minimum committed spend and each supplier's share of a multi-supplier award are rarely published "
        "in notices, so they are not shown.",
    ]:
        el.append(Paragraph("• " + b, BODY))

    def footer(canvas, doc_):
        canvas.saveState()
        canvas.setFont("Helvetica", 7)
        canvas.setFillColor(MUTED)
        canvas.drawString(14 * mm, 7 * mm, "Procurement Alpha · public data summary · not investment advice")
        canvas.drawRightString(landscape(A4)[0] - 14 * mm, 7 * mm, f"Page {doc_.page}")
        canvas.restoreState()

    doc.build(el, onFirstPage=footer, onLaterPages=footer)


if __name__ == "__main__":
    build_pdf(json.load(open(sys.argv[1])), sys.argv[2])
