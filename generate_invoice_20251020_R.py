
# -*- coding: utf-8 -*-
"""
generate_invoice.py
- Fill loan/guarantee templates from JSON inputs and export HTML + PDF.
- CLI: python generate_invoice.py input.json output_prefix
- Importable: from generate_invoice import render_invoice
"""
import json, sys, os, re, math
from datetime import datetime, date
from collections import defaultdict
from pathlib import Path

def _dual_replace(html, mapping):
    # Replace both double-brace and single-brace placeholders
    for k, v in mapping.items():
        html = html.replace("{{" + k + "}}", v)
        html = html.replace("{" + k + "}", v)
    return html


def d(s): return datetime.strptime(s,"%Y-%m-%d").date()
def fmt_date(s):
    dd=d(s); return f"{dd.day} {dd.strftime('%b')} {dd.year}"
def days_inclusive_exclusive(start,end):
    return (d(end)-d(start)).days  # start in, end out
def money(x): return f"{float(x):,.2f}"

def interest_amt(p, r, n): return float(p)*(float(r)/100.0)*(n/360.0)
def fee_amt(g, r, n): return float(g)*(float(r)/100.0)*(n/365.0)

BLOCKED_NOTES = {
    "Interest basis: Actual/360 (Start date included, End date excluded).",
    "This invoice includes principal repayment."
}

def _row_loan(item):
    is_interest = item.get("type","Interest")=="Interest"
    period = f"{fmt_date(item['period']['start'])} – {fmt_date(item['period']['end'])}" if is_interest else "-"
    rate = f"{float(item['rate_annual']):.5f}" if is_interest else ""
    nod = item.get("no_of_days","-")
    amt = item["amount"]
    return (
        "<tr>"
        f"<td>{item['contract_no']}</td>"
        f"<td>{period}</td>"
        f"<td class='num'>{money(item['principal_amount'])}</td>"
        f"<td class='num'>{rate}</td>"
        f"<td class='num'>{nod}</td>"
        f"<td class='num'>{money(amt)}</td>"
        f"<td class='ccy'>{item['currency']}</td>"
        "</tr>"
    )

def _row_guarantee(item):
    period = f"{fmt_date(item['period']['start'])} – {fmt_date(item['period']['end'])}"
    return (
        "<tr>"
        f"<td>{item['contract_no']}</td>"
        f"<td>{period}</td>"
        f"<td class='num'>{money(item['guaranteed_amount'])}</td>"
        f"<td class='num'>{float(item['fee_rate_annual']):.5f}</td>"
        f"<td class='num'>{item['no_of_days']}</td>"
        f"<td class='num'>{money(item['amount'])}</td>"
        f"<td class='ccy'>{item['currency']}</td>"
        "</tr>"
    )

def _kv_account_lines(used_ccys, payment):
    accounts = {}
    if isinstance(payment.get("accounts"), dict):
        accounts = {k.upper(): v for k,v in payment["accounts"].items()}
    elif "account_no" in payment:
        for c in used_ccys: accounts[c.upper()] = payment["account_no"]
    lines = []
    for c in used_ccys:
        acc = accounts.get(c.upper(), "—")
        lines.append(f"<div class='label'>Beneficiary Account No. ({c})</div><div class='value'>{acc}</div>")
    return "".join(lines)

def _subtotals_html(totals):
    return "".join(
        f"<tr><td colspan='5' class='ta-right'>Subtotal</td><td class='num'>{money(total)}</td><td class='ccy'>{ccy}</td></tr>"
        for ccy,total in totals.items()
    )

def _totals_block_html(totals):
    return "".join(
        f"<tr><th style='width:200px'>Total Amount</th><td style='text-align:right;font-weight:700'>{money(total)} {ccy}</td></tr>"
        for ccy,total in totals.items()
    )

def _templates_dir(default=None):
    here = Path(__file__).parent
    cand = here / "templates"
    return str(cand if cand.exists() else (default or cand))

def render_invoice(payload: dict, templates_dir: str = None, out_prefix: str = "Invoice") -> dict:
    doc_type = payload["doc_type"]
    assert doc_type in {"loan_interest","guarantee_fee"}, "doc_type must be 'loan_interest' or 'guarantee_fee'"
    tdir = _templates_dir(templates_dir)

    rows = []
    totals = defaultdict(float)
    used_ccys = []
    ends = []

    if doc_type == "loan_interest":
        for it in payload["line_items"]:
            if it.get("type","Interest") == "Interest":
                n = days_inclusive_exclusive(it["period"]["start"], it["period"]["end"])
                amt = round(interest_amt(it["principal_amount"], it["rate_annual"], n), 2)
                it = {**it, "no_of_days": n, "amount": amt}
            else:
                it = {**it, "no_of_days": "-"}
            rows.append(_row_loan(it))
            totals[it["currency"]] += float(it["amount"])
            if it["currency"] not in used_ccys: used_ccys.append(it["currency"])
            ends.append(d(it["period"]["end"]))

        html = Path(tdir, "loan_invoice_template.html").read_text(encoding="utf-8")
        html = html.replace("{{INVOICE_NO}}", payload["invoice_no"])                    .replace("{{ISSUE_DATE}}", fmt_date(payload["issue_date"]))                    .replace("{{BORROWER_NAME}}", payload["recipient"]["name"])                    .replace("{{BORROWER_COUNTRY}}", payload["recipient"]["country"])                    .replace("{{BORROWER_ADDRESS}}", payload["recipient"]["address"])                    .replace("{{SUMMARY_ROWS}}", "".join(rows))                    .replace("{{SUBTOTAL_ROWS}}", _subtotals_html(totals))                    .replace("{{TOTALS_BLOCK}}", _totals_block_html(totals))                    .replace("{{PAYMENT_DUE_DATE}}", fmt_date(max(ends).strftime("%Y-%m-%d")))                    .replace("{{PAYMENT_BANK_NAME}}", payload["payment"]["bank"]["name"])                    .replace("{{PAYMENT_BANK_BRANCH}}", payload["payment"]["bank"]["branch"])                    .replace("{{PAYMENT_BANK_ADDRESS}}", payload["payment"]["bank"]["address"])                    .replace("{{PAYMENT_SWIFT_BIC}}", payload["payment"]["bank"]["swift_bic"])                    .replace("{{PAYMENT_BENEFICIARY}}", payload["payment"]["beneficiary"])                    .replace("{{ACCOUNT_LINES}}", _kv_account_lines(used_ccys, payload["payment"]))

        notes = []
        for n in payload.get("notes", []):
            if n.strip() in BLOCKED_NOTES:
                continue
            notes.append(f"<div>• {n.strip()}</div>")
        if not notes:
            notes = ["<div>• Please refer to the remittance details below.</div>"]
        html = html.replace("{{NOTES_HTML}}", "".join(notes))

        out_html = f"{out_prefix}_{payload['invoice_no']}_LI.html"
        Path(out_html).write_text(html, encoding="utf-8")

        out_pdf = f"{out_prefix}_{payload['invoice_no']}_LI.pdf"
        _pdf_fallback_basic(out_pdf, payload, totals, used_ccys)
        return {"html": out_html, "pdf": out_pdf}

    else:
        for it in payload["line_items"]:
            n = days_inclusive_exclusive(it["period"]["start"], it["period"]["end"])
            amt = round(fee_amt(it["guaranteed_amount"], it["fee_rate_annual"], n), 2)
            it = {**it, "no_of_days": n, "amount": amt}
            rows.append(_row_guarantee(it))
            totals[it["currency"]] += float(it["amount"])
            if it["currency"] not in used_ccys: used_ccys.append(it["currency"])
            ends.append(d(it["period"]["end"]))

        html = Path(tdir, "guarantee_fee_template.html").read_text(encoding="utf-8")
        html = html.replace("{{INVOICE_NO}}", payload["invoice_no"])                    .replace("{{ISSUE_DATE}}", fmt_date(payload["issue_date"]))                    .replace("{{OBLIGOR_NAME}}", payload["obligor"]["name"])                    .replace("{{OBLIGOR_COUNTRY}}", payload["obligor"]["country"])                    .replace("{{OBLIGOR_ADDRESS}}", payload["obligor"]["address"])                    .replace("{{SUMMARY_ROWS}}", "".join(rows))                    .replace("{{SUBTOTAL_ROWS}}", _subtotals_html(totals))                    .replace("{{TOTALS_BLOCK}}", _totals_block_html(totals))                    .replace("{{PAYMENT_DUE_DATE}}", fmt_date(max(ends).strftime("%Y-%m-%d")))                    .replace("{{PAYMENT_BANK_NAME}}", payload["payment"]["bank"]["name"])                    .replace("{{PAYMENT_BANK_BRANCH}}", payload["payment"]["bank"]["branch"])                    .replace("{{PAYMENT_BANK_ADDRESS}}", payload["payment"]["bank"]["address"])                    .replace("{{PAYMENT_SWIFT_BIC}}", payload["payment"]["bank"]["swift_bic"])                    .replace("{{PAYMENT_BENEFICIARY}}", payload["payment"]["beneficiary"])                    .replace("{{ACCOUNT_LINES}}", _kv_account_lines(used_ccys, payload["payment"]))

        notes = [f"<div>• {n.strip()}</div>" for n in payload.get("notes", [])]
        if not notes:
            notes = ["<div>• Please refer to the remittance details below.</div>"]
        html = html.replace("{{NOTES_HTML}}", "".join(notes))

        out_html = f"{out_prefix}_{payload['invoice_no']}_GF.html"
        Path(out_html).write_text(html, encoding="utf-8")

        out_pdf = f"{out_prefix}_{payload['invoice_no']}_GF.pdf"
        _pdf_fallback_basic(out_pdf, payload, totals, used_ccys)
        return {"html": out_html, "pdf": out_pdf}

def _pdf_fallback_basic(out_pdf, payload, totals, used_ccys):
    """
    Lightweight PDF using reportlab if available.
    If reportlab is unavailable, writes a minimal placeholder PDF.
    """
    try:
        from reportlab.lib.pagesizes import A4
        from reportlab.pdfgen import canvas
        from reportlab.lib.units import mm
        from reportlab.lib.styles import getSampleStyleSheet
        from reportlab.lib import colors
        from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle

        doc = SimpleDocTemplate(out_pdf, pagesize=A4, leftMargin=16*mm, rightMargin=16*mm, topMargin=20*mm, bottomMargin=18*mm)
        styles = getSampleStyleSheet()
        elems = []

        title = f"Payment Invoice — {payload['invoice_no']}"
        elems.append(Paragraph(title, styles['Title']))
        elems.append(Spacer(1, 6))

        # Parties
        if payload['doc_type']=='loan_interest':
            parties = [
                ['Lender','GS Engineering & Construction Corp.'],
                ['Address','Gran Seoul, 33 Jong-ro, Jongno-gu, Seoul, South Korea'],
                ['Borrower', f"{payload['recipient']['name']} ({payload['recipient']['country']})"],
                ['Address', payload['recipient']['address']],
            ]
            summary_title = 'Loan Interest Summary'
        else:
            parties = [
                ['Guarantor','GS Engineering & Construction Corp.'],
                ['Address','Gran Seoul, 33 Jong-ro, Jongno-gu, Seoul, South Korea'],
                ['Obligor', f"{payload['obligor']['name']} ({payload['obligor']['country']})"],
                ['Address', payload['obligor']['address']],
            ]
            summary_title = 'Guarantee Fee Summary'

        t = Table(parties, colWidths=[50*mm, 120*mm])
        t.setStyle(TableStyle([('BOX',(0,0),(-1,-1),0.25,colors.gray),
                               ('INNERGRID',(0,0),(-1,-1),0.25,colors.gray),
                               ('BACKGROUND',(0,0),(-1,-1),colors.whitesmoke)]))
        elems.append(t); elems.append(Spacer(1, 8))

        # Totals table (compact)
        total_rows = [['Total Amount', ", ".join([f"{ccy}: {money(v)}" for ccy,v in totals.items()])]]
        t2 = Table(total_rows, colWidths=[50*mm, 120*mm])
        t2.setStyle(TableStyle([('BOX',(0,0),(-1,-1),0.25,colors.gray),
                                ('BACKGROUND',(0,0),(-1,-1),colors.whitesmoke),
                                ('ALIGN',(1,0),(1,0),'RIGHT')]))
        elems.append(Paragraph(summary_title, styles['Heading2']))
        elems.append(Spacer(1, 4))
        elems.append(t2)

        doc.build(elems)
    except Exception as e:
        with open(out_pdf, 'wb') as f:
            f.write(b'%PDF-1.4\n% minimal placeholder\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n2 0 obj<</Type/Pages/Count 0>>endobj\ntrailer<</Root 1 0 R>>\n%%EOF')

if __name__ == "__main__":
    if len(sys.argv) < 3:
        print("Usage: python generate_invoice.py input.json output_prefix")
        sys.exit(1)
    payload = json.load(open(sys.argv[1], "r", encoding="utf-8"))
    out = render_invoice(payload, templates_dir=None, out_prefix=sys.argv[2])
    print("Generated:", out)
