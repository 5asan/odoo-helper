"""Accounting reports computed by Odoo itself (grouped sums), never by downloading raw lines.

Trial balance follows Odoo's own report:
- balance-sheet accounts: opening = everything posted before date_from
- income/expense accounts: opening = only the current fiscal year before date_from;
  profit/loss of earlier years is shown on the "current year earnings"
  (equity_unaffected) account, as Odoo does.
"""

from __future__ import annotations

import calendar
from datetime import date, timedelta
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Border, Font, PatternFill, Side

from .odoo_client import OdooClient

MOVE_LINE = "account.move.line"


def fiscal_year_start(c: OdooClient, company_id: int, day: date) -> date:
    """First day of the fiscal year that contains `day` (from the company's fiscal year end)."""
    try:
        co = c.read("res.company", [company_id], ["fiscalyear_last_day", "fiscalyear_last_month"])[0]
        month = int(co.get("fiscalyear_last_month") or 12)
        last_day = int(co.get("fiscalyear_last_day") or 31)
    except Exception:  # noqa: BLE001
        month, last_day = 12, 31

    def fy_end(year: int) -> date:
        return date(year, month, min(last_day, calendar.monthrange(year, month)[1]))

    end_this = fy_end(day.year)
    return (fy_end(day.year - 1) if day <= end_this else end_this) + timedelta(days=1)


def _sums(c: OdooClient, domain: list) -> dict[int, dict]:
    rows = c.group_totals(MOVE_LINE, domain, ["account_id"], ["debit", "credit", "balance"])
    out = {}
    for r in rows:
        acc = r.get("account_id")
        if acc:
            out[acc[0] if isinstance(acc, (list, tuple)) else acc] = r
    return out


def _is_pl(account_type: str) -> bool:
    return (account_type or "").startswith(("income", "expense"))


def trial_balance(c: OdooClient, date_from: str, date_to: str, include_zero: bool = False) -> dict:
    cid = c.company_id
    d_from = date.fromisoformat(date_from)
    date.fromisoformat(date_to)  # validates format
    fy_start = fiscal_year_start(c, cid, d_from)

    base = [["company_id", "=", cid], ["parent_state", "=", "posted"]]
    before_fy = _sums(c, base + [["date", "<", fy_start.isoformat()]])
    fy_to_from = _sums(c, base + [["date", ">=", fy_start.isoformat()], ["date", "<", date_from]]) \
        if fy_start < d_from else {}
    period = _sums(c, base + [["date", ">=", date_from], ["date", "<=", date_to]])

    ids = set(before_fy) | set(fy_to_from) | set(period)
    accounts = {a["id"]: a for a in c.read("account.account", sorted(ids), ["code", "name", "account_type"])} \
        if ids else {}

    unaffected = c.search_read("account.account", c.company_domain("account.account") +
                               [["account_type", "=", "equity_unaffected"]], ["code", "name", "account_type"], limit=1)
    unaffected_id = unaffected[0]["id"] if unaffected else None
    if unaffected_id and unaffected_id not in accounts:
        accounts[unaffected_id] = unaffected[0]

    rows: dict[int | str, dict] = {}
    prior_pl = 0.0
    for aid, acc in accounts.items():
        pl = _is_pl(acc.get("account_type"))
        opening = fy_to_from.get(aid, {}).get("balance", 0.0)
        if pl:
            prior_pl += before_fy.get(aid, {}).get("balance", 0.0)
        else:
            opening += before_fy.get(aid, {}).get("balance", 0.0)
        p = period.get(aid, {})
        rows[aid] = {"code": acc.get("code") or "", "name": acc.get("name") or "",
                     "type": acc.get("account_type") or "", "opening": opening,
                     "debit": p.get("debit", 0.0), "credit": p.get("credit", 0.0)}

    if abs(prior_pl) > 0.005:
        key = unaffected_id if unaffected_id else "prior_pl"
        if key == "prior_pl":
            rows[key] = {"code": "", "name": "Undistributed profits/losses of previous years",
                         "type": "equity_unaffected", "opening": 0.0, "debit": 0.0, "credit": 0.0}
        rows[key]["opening"] += prior_pl

    out_rows = []
    for r in rows.values():
        r["closing"] = r["opening"] + r["debit"] - r["credit"]
        if include_zero or any(abs(r[k]) > 0.005 for k in ("opening", "debit", "credit", "closing")):
            out_rows.append(r)
    out_rows.sort(key=lambda r: r["code"])

    totals = {k: round(sum(r[k] for r in out_rows), 2) for k in ("opening", "debit", "credit", "closing")}
    balanced = abs(totals["opening"]) < 0.01 and abs(totals["closing"]) < 0.01 \
        and abs(totals["debit"] - totals["credit"]) < 0.01
    return {"company": c.company_name, "date_from": date_from, "date_to": date_to,
            "fiscal_year_start": fy_start.isoformat(), "rows": out_rows, "totals": totals, "balanced": balanced}


def write_trial_balance_xlsx(tb: dict, path: str) -> str:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    wb = Workbook()
    ws = wb.active
    ws.title = "Trial Balance"
    bold = Font(bold=True)
    ws.append([f"Trial Balance - {tb['company']}"])
    ws["A1"].font = Font(bold=True, size=14)
    ws.append([f"From {tb['date_from']} to {tb['date_to']} (posted entries only)"])
    ws.append([])
    hdr = ["Code", "Account", "Opening Debit", "Opening Credit", "Debit", "Credit", "Closing Debit", "Closing Credit"]
    ws.append(hdr)
    fill = PatternFill("solid", fgColor="DDEBF7")
    for cell in ws[ws.max_row]:
        cell.font, cell.fill = bold, fill

    def split(v: float) -> tuple[float, float]:
        v = round(v, 2)
        return (v, 0.0) if v >= 0 else (0.0, -v)

    sums = [0.0] * 6
    for r in tb["rows"]:
        od, oc = split(r["opening"])
        cd, cc = split(r["closing"])
        vals = [od, oc, round(r["debit"], 2), round(r["credit"], 2), cd, cc]
        sums = [a + b for a, b in zip(sums, vals)]
        ws.append([r["code"], r["name"], *vals])
    ws.append(["", "Total", *[round(s, 2) for s in sums]])
    top = Border(top=Side(style="thin"))
    for cell in ws[ws.max_row]:
        cell.font, cell.border = bold, top

    for row in ws.iter_rows(min_row=5, min_col=3, max_col=8):
        for cell in row:
            cell.number_format = "#,##0.00;(#,##0.00);-"
    ws.column_dimensions["A"].width = 12
    ws.column_dimensions["B"].width = 45
    for col in "CDEFGH":
        ws.column_dimensions[col].width = 16
    ws.freeze_panes = "C5"
    wb.save(p)
    return str(p)
