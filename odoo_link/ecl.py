"""Aged Receivable + Expected Credit Loss (IFRS 9 provision matrix, "Kuwait method"),
port of the Odoo Helper ECL tool, read straight from Odoo.

Aging: per (receivable account, partner) lines are settled FIFO (each line offsets the oldest open items
of the opposite sign); what stays open is aged by its date into 6 bands. Customers with a credit balance
(advances) are left out of the aging and listed only in the reconciliation.
Matrix: share of each band in the average history of year-end agings; max default rate = share(>365)
+ inflation + industry + unemployment rates; bands 1-5 get weights 1..5 / 15 of that max rate,
> 365 days = 100%.
"""

from __future__ import annotations

import re
from collections import defaultdict
from datetime import date
from pathlib import Path

from openpyxl import Workbook
from openpyxl.utils import get_column_letter as L

from . import xlsx_style as X
from .odoo_client import OdooClient
from .tb_partner import company_decimals

LIMITS = [30, 60, 90, 180, 365]
BANDS = ["0 - 30 Days", "31 - 60 Days", "61 - 90 Days", "91 - 180 Days", "181 - 365 Days", "> 365 Days"]
NB = len(BANDS)
WEIGHTS = [1, 2, 3, 4, 5, 0]
OPENING_RE = re.compile(r"opening balance|رصيد افتتاحي|الأرصدة الافتتاحية", re.I)
ALLOW_RE = re.compile(r"allowance|expected credit|doubtful|impairment|\becl\b|مخصص|خسائر ائتمانية", re.I)
EXPENSE_RE = re.compile(r"expected credit|bad debt|doubtful|impairment|\becl\b|ديون مشكوك|خسائر ائتمانية", re.I)
NOP = "(No partner)"


def band_of(days: int) -> int:
    for i, lim in enumerate(LIMITS):
        if days <= lim:
            return i
    return NB - 1


def load(c: OdooClient, as_of: str, exclude_codes: list[str]) -> tuple[list[dict], dict]:
    accs = c.search_read("account.account", c.company_domain("account.account") +
                         [["account_type", "=", "asset_receivable"]], ["code", "name"], limit=500)
    accs = [a for a in accs if a["code"] not in exclude_codes]
    if not accs:
        return [], {}
    dom = [["company_id", "=", c.company_id], ["parent_state", "=", "posted"], ["date", "<=", as_of],
           ["account_id", "in", [a["id"] for a in accs]]]
    raw, off = [], 0
    while True:
        b = c.search_read("account.move.line", dom, ["date", "move_id", "account_id", "partner_id", "name", "balance"],
                          limit=5000, offset=off, order="date, id")
        raw += b
        if len(b) < 5000:
            break
        off += 5000
    names = {a["id"]: a for a in accs}
    lines = [{"n": i, "date": r["date"], "acc": names[r["account_id"][0]]["code"],
              "p": r["partner_id"][1] if r.get("partner_id") else NOP,
              "move": r["move_id"][1].split(" ")[0] if r.get("move_id") else "", "label": r.get("name") or "",
              "v": r["balance"] or 0.0} for i, r in enumerate(raw)]
    return lines, {a["code"]: a["name"] for a in accs}


def aging(lines: list[dict], as_of: str, unit: int, open_old: bool = True) -> list[dict]:
    end = date.fromisoformat(as_of)
    groups: dict[tuple, list] = defaultdict(list)
    for l in lines:
        if l["date"] <= as_of and l["v"]:
            groups[(l["acc"], l["p"])].append(l)
    rows = []
    for (acc, p), ls in groups.items():
        ls.sort(key=lambda l: (l["date"], l["n"]))
        open_items: list[dict] = []
        for l in ls:
            v = round(l["v"] * unit)
            while v and open_items and (open_items[0]["amt"] > 0) != (v > 0):
                take = min(abs(v), abs(open_items[0]["amt"]))
                v -= take if v > 0 else -take
                open_items[0]["amt"] -= take if open_items[0]["amt"] > 0 else -take
                if not open_items[0]["amt"]:
                    open_items.pop(0)
            if v:
                open_items.append({"date": l["date"], "move": l["move"], "label": l["label"], "amt": v,
                                   "old": open_old and bool(OPENING_RE.search(l["label"]))})
        if not open_items:
            continue
        bands = [0] * NB
        for it in open_items:
            it["band"] = NB - 1 if it["old"] else band_of((end - date.fromisoformat(it["date"])).days)
            bands[it["band"]] += it["amt"]
        rows.append({"acc": acc, "p": p, "bands": bands, "total": sum(bands), "items": open_items})
    rows.sort(key=lambda r: (r["acc"], r["p"] == NOP, r["p"].lower()))
    return rows


def sum_bands(rows) -> list[int]:
    return [sum(r["bands"][i] for r in rows) for i in range(NB)]


def account_balance(c: OdooClient, acc_ids: list[int], as_of: str) -> float:
    if not acc_ids:
        return 0.0
    rows = c.group_totals("account.move.line", [["company_id", "=", c.company_id], ["parent_state", "=", "posted"],
                                                ["date", "<=", as_of], ["account_id", "in", acc_ids]],
                          ["company_id"], ["balance"])
    return sum(r["balance"] for r in rows)


def compute(c: OdooClient, as_of: str, rates: dict, start_year: int = 2022, exclude_codes: list[str] | None = None,
            history_overrides: dict | None = None, recorded_provision: float | None = None,
            allowance_account: str = "", open_old: bool = True) -> dict:
    dec = company_decimals(c, c.company_id)
    unit = 10 ** dec
    lines, acc_names = load(c, as_of, exclude_codes or [])
    if not lines:
        raise ValueError(f"No posted receivable lines found for {c.company_name} up to {as_of}.")
    first = min(l["date"] for l in lines)
    all_rows = aging(lines, as_of, unit, open_old)
    aged = [r for r in all_rows if r["total"] > 0]
    credits = [r for r in all_rows if r["total"] < 0]
    base = sum_bands(aged)

    year = int(as_of[:4])
    hist, notes = [], []
    overrides = {str(k): v for k, v in (history_overrides or {}).items()}
    for y in range(min(start_year, year), year + 1):
        ys = str(y)
        if y == year:
            hist.append({"year": ys, "src": f"this aging ({as_of})", "v": base})
        elif ys in overrides:
            vals = (list(overrides[ys]) + [0] * NB)[:NB]
            hist.append({"year": ys, "src": "typed by user", "v": [round(float(x) * unit) for x in vals]})
        elif first <= f"{ys}-01-01" or first <= f"{ys}-12-31":
            if first > f"{ys}-01-01":
                notes.append(f"{ys}: Odoo data starts on {first}, so this year-end aging may be incomplete.")
            hist.append({"year": ys, "src": "Odoo (aging at 31/12)",
                         "v": sum_bands([r for r in aging(lines, f"{ys}-12-31", unit, open_old) if r["total"] > 0])})
        else:
            notes.append(f"{ys}: no data in Odoo, year left out of the average (give history_overrides to add it).")
    avg = [sum(h["v"][i] for h in hist) / len(hist) for i in range(NB)]
    avg_tot = sum(avg)
    share = [x / avg_tot if avg_tot else 0 for x in avg]
    r = {k: float(rates.get(k) or 0) for k in ("inflation", "industry", "unemployment")}
    max_rate = share[-1] + (r["inflation"] + r["industry"] + r["unemployment"]) / 100
    wsum = sum(WEIGHTS)
    pct = [1.0 if i == NB - 1 else WEIGHTS[i] / wsum * max_rate for i in range(NB)]
    ecl = [base[i] * pct[i] for i in range(NB)]
    ecl_total = sum(ecl)

    # provision already recorded
    co_accs = c.search_read("account.account", c.company_domain("account.account"),
                            ["code", "name", "account_type"], limit=5000)
    allow = None
    if allowance_account:
        allow = next((a for a in co_accs if a["code"] == allowance_account.split(" ")[0]), None)
    if not allow:
        cands = [a for a in co_accs if ALLOW_RE.search(a["name"]) and not a["account_type"].startswith(("income", "expense"))]
        allow = cands[0] if cands else None
    tb_allow = round(-account_balance(c, [allow["id"]], as_of) * unit) if allow else None
    if recorded_provision is not None:
        recorded, rec_src = round(float(recorded_provision) * unit), "typed by user (last year's ECL)"
        if tb_allow is not None and abs(tb_allow - recorded) > 1:
            notes.append(f"The allowance account {allow['code']} {allow['name']} shows {tb_allow / unit:,.{dec}f}, "
                         f"not the {recorded / unit:,.{dec}f} you gave.")
    elif allow:
        recorded, rec_src = tb_allow, f"balance of {allow['code']} {allow['name']} at {as_of}"
    else:
        recorded, rec_src = 0, "no allowance account found (assumed 0)"
    required = ecl_total - recorded

    # aging total vs ledger balance per account
    checks = []
    for code in sorted({l["acc"] for l in lines}):
        aged_bal = sum(x["total"] for x in all_rows if x["acc"] == code)
        acc = next(a for a in co_accs if a["code"] == code)
        led = round(account_balance(c, [acc["id"]], as_of) * unit)
        checks.append({"account": f"{code} {acc_names.get(code, '')}", "aging": aged_bal / unit, "ledger": led / unit,
                       "ok": abs(aged_bal - led) <= 1})
    exp = next((a for a in co_accs if EXPENSE_RE.search(a["name"]) and a["account_type"].startswith("expense")), None)
    return {"company": c.company_name, "as_of": as_of, "dec": dec, "unit": unit, "acc_names": acc_names,
            "aged": aged, "credits": credits, "base": base, "hist": hist, "avg": avg, "share": share, "rates": r,
            "max_rate": max_rate, "pct": pct, "ecl": ecl, "ecl_total": ecl_total, "recorded": recorded,
            "recorded_source": rec_src, "required": required, "allow": allow, "expense": exp, "checks": checks,
            "notes": notes, "first_date": first}


# ------------------------------------------------------------------ Excel
def export(m: dict, out_dir: Path) -> str:
    wb = Workbook()
    z = "." + "0" * m["dec"] if m["dec"] else ""
    nf = f'#,##0{z};(#,##0{z});"-"'
    u = m["unit"]
    _aged_sheet(wb.active, m, nf, u)
    _ecl_sheet(wb.create_sheet("ECL working"), m, nf, u)
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"Aged-AR-ECL-{X.safe_name(m['company'])}-{m['as_of']}.xlsx"
    wb.save(path)
    return str(path)


def _title(ws, m, title, ncol):
    ws["A1"] = title
    ws["A1"].font = X.TITLE
    ws["A2"] = m["company"]
    ws["A3"] = f"As at {m['as_of'][8:10]}/{m['as_of'][5:7]}/{m['as_of'][:4]}"
    ws["A2"].font = X.BOLD


def _aged_sheet(ws, m, nf, u):
    ws.title = "Aged Receivable"
    _title(ws, m, "Aged Receivable", 10)
    X.header_row(ws, 5, ["Partner / entry", "Date", "Label", *BANDS, "Total"])
    r = 6
    acc_totals = []
    for code in dict.fromkeys(x["acc"] for x in m["aged"]):
        ws.cell(row=r, column=1, value=f"{code} {m['acc_names'].get(code, '')}")
        X.style_row(ws, r, 10, fill=X.FILL_G0, font=X.BOLD)
        r += 1
        prow = []
        for row in [x for x in m["aged"] if x["acc"] == code]:
            pr = r
            ws.cell(row=r, column=1, value=row["p"])
            X.style_row(ws, r, 10, fill=X.FILL_ACC, font=X.BOLD)
            prow.append(pr)
            r += 1
            for it in row["items"]:
                ws.cell(row=r, column=1, value=it["move"])
                ws.cell(row=r, column=2, value=f"{it['date'][8:10]}/{it['date'][5:7]}/{it['date'][:4]}")
                ws.cell(row=r, column=3, value=it["label"])
                ws.cell(row=r, column=4 + it["band"], value=it["amt"] / u).number_format = nf
                ws.cell(row=r, column=10, value=f"=SUM(D{r}:I{r})").number_format = nf
                ws.row_dimensions[r].outline_level = 1
                r += 1
            for col in range(4, 11):
                ws.cell(row=pr, column=col, value=f"=SUM({L(col)}{pr + 1}:{L(col)}{r - 1})").number_format = nf
        ws.cell(row=r, column=1, value=f"Total {code}")
        for col in range(4, 11):
            ws.cell(row=r, column=col, value="=" + "+".join(f"{L(col)}{p}" for p in prow)).number_format = nf
        X.style_row(ws, r, 10, fill=X.FILL_TOTAL, font=X.BOLD, border=X.DOUBLE_BOTTOM)
        acc_totals.append(r)
        r += 2
    grand = acc_totals[0] if acc_totals else None
    if len(acc_totals) > 1:
        ws.cell(row=r, column=1, value="Total")
        for col in range(4, 11):
            ws.cell(row=r, column=col, value="=" + "+".join(f"{L(col)}{t}" for t in acc_totals)).number_format = nf
        X.style_row(ws, r, 10, fill=X.FILL_BRAND, font=X.WHITE_BOLD)
        grand = r
        r += 2
    ws.cell(row=r, column=1, value="Reconciliation to the ledger").font = X.TITLE
    r += 1
    ra = r
    ws.cell(row=r, column=1, value="Aged receivable (customers with a debit balance)")
    ws.cell(row=r, column=10, value=f"=J{grand}" if grand else 0).number_format = nf
    r += 1
    for x in m["credits"]:
        ws.cell(row=r, column=1, value=f"{x['acc']} {x['p']} — credit balance (advance), not aged")
        ws.cell(row=r, column=10, value=x["total"] / u).number_format = nf
        r += 1
    ws.cell(row=r, column=1, value="Ledger balance of the receivable account(s)")
    ws.cell(row=r, column=10, value=f"=SUM(J{ra}:J{r - 1})").number_format = nf
    X.style_row(ws, r, 10, fill=X.FILL_TOTAL, font=X.BOLD, border=X.DOUBLE_BOTTOM)
    ws.sheet_properties.outlinePr.summaryBelow = False
    ws.freeze_panes = "D6"
    X.widths(ws, [50, 12, 46, 15, 15, 15, 15, 15, 15, 16])


def _ecl_sheet(ws, m, nf, u):
    _title(ws, m, "Expected Credit Loss (IFRS 9 provision matrix)", 9)
    P = "0.00%"

    def head(r, first):
        X.header_row(ws, r, [first, *BANDS, "Total"])

    def section(r, text):
        ws.cell(row=r, column=1, value=text).font = X.TITLE

    r = 5
    section(r, "1. Gross carrying amount per customer (debit balances only)")
    r += 1
    head(r, "Customer")
    r += 1
    first, xr = r, {}
    for row in m["aged"]:
        ws.cell(row=r, column=1, value=f"{row['acc']} · {row['p']}")
        for i, v in enumerate(row["bands"]):
            ws.cell(row=r, column=2 + i, value=v / u).number_format = nf
        ws.cell(row=r, column=8, value=f"=SUM(B{r}:G{r})").number_format = nf
        xr[id(row)] = r
        r += 1
    T = r
    ws.cell(row=T, column=1, value="Total")
    for col in range(2, 9):
        ws.cell(row=T, column=col, value=f"=SUM({L(col)}{first}:{L(col)}{T - 1})" if m["aged"] else 0).number_format = nf
    X.style_row(ws, T, 8, fill=X.FILL_TOTAL, font=X.BOLD, border=X.DOUBLE_BOTTOM)

    r = T + 2
    section(r, "2. Historical aging at each year-end")
    r += 1
    head(r, "Year")
    ws.cell(row=r, column=9, value="Source")
    r += 1
    h0 = r
    for h in m["hist"]:
        ws.cell(row=r, column=1, value=h["year"])
        for i, v in enumerate(h["v"]):
            ws.cell(row=r, column=2 + i, value=f"={L(2 + i)}{T}" if h["src"].startswith("this") else v / u).number_format = nf
        ws.cell(row=r, column=8, value=f"=SUM(B{r}:G{r})").number_format = nf
        ws.cell(row=r, column=9, value=h["src"]).font = X.GREY_ITALIC
        r += 1
    AVG, SH = r, r + 1
    ws.cell(row=AVG, column=1, value="Average")
    ws.cell(row=SH, column=1, value="Share of total")
    for col in range(2, 8):
        ws.cell(row=AVG, column=col, value=f"=AVERAGE({L(col)}{h0}:{L(col)}{AVG - 1})").number_format = nf
        ws.cell(row=SH, column=col, value=f"=IF($H${AVG}=0,0,{L(col)}{AVG}/$H${AVG})").number_format = P
    ws.cell(row=AVG, column=8, value=f"=SUM(B{AVG}:G{AVG})").number_format = nf
    ws.cell(row=SH, column=8, value=f"=SUM(B{SH}:G{SH})").number_format = P
    X.style_row(ws, AVG, 8, font=X.BOLD, fill=X.FILL_G1)
    X.style_row(ws, SH, 8, font=X.BOLD, fill=X.FILL_G1)

    r = SH + 2
    section(r, "3. Forward-looking rates")
    RI = r + 1
    for j, (k, lab) in enumerate((("inflation", "Inflation rate"), ("industry", "Industry rate"),
                                  ("unemployment", "Unemployment rate"))):
        ws.cell(row=RI + j, column=1, value=lab)
        ws.cell(row=RI + j, column=2, value=m["rates"][k] / 100).number_format = P

    r = RI + 4
    section(r, "4. Provision matrix")
    MX, HD, MO, PC, GR, EC, RC, RQ = r + 1, r + 2, r + 3, r + 4, r + 5, r + 6, r + 8, r + 9
    ws.cell(row=MX, column=1, value="Maximum default rate (share > 365 + rates)").font = X.BOLD
    ws.cell(row=MX, column=2, value=f"=G{SH}+B{RI}+B{RI + 1}+B{RI + 2}").number_format = P
    head(HD, "")
    ws.cell(row=MO, column=1, value="Weight (months)")
    for i, w in enumerate(WEIGHTS):
        ws.cell(row=MO, column=2 + i, value=w)
    ws.cell(row=MO, column=8, value=f"=SUM(B{MO}:G{MO})")
    ws.cell(row=PC, column=1, value="Provision %").font = X.BOLD
    for i in range(NB - 1):
        ws.cell(row=PC, column=2 + i, value=f"={L(2 + i)}{MO}/$H${MO}*$B${MX}").number_format = P
    ws.cell(row=PC, column=7, value=1).number_format = P
    ws.cell(row=GR, column=1, value="Gross carrying amount")
    ws.cell(row=EC, column=1, value="ECL required")
    for col in range(2, 8):
        ws.cell(row=GR, column=col, value=f"={L(col)}{T}").number_format = nf
        ws.cell(row=EC, column=col, value=f"={L(col)}{GR}*{L(col)}{PC}").number_format = nf
    ws.cell(row=GR, column=8, value=f"=SUM(B{GR}:G{GR})").number_format = nf
    ws.cell(row=EC, column=8, value=f"=SUM(B{EC}:G{EC})").number_format = nf
    X.style_row(ws, EC, 8, fill=X.FILL_TOTAL, font=X.BOLD)
    ws.cell(row=RC, column=1, value=f"Provision already recorded ({m['recorded_source']})")
    ws.cell(row=RC, column=8, value=m["recorded"] / u).number_format = nf
    ws.cell(row=RQ, column=1, value="Charge: provision to add" if m["required"] >= 0 else "Release: provision to reverse")
    ws.cell(row=RQ, column=8, value=f"=H{EC}-H{RC}").number_format = nf
    X.style_row(ws, RQ, 8, fill=X.FILL_BRAND, font=X.WHITE_BOLD)

    r = RQ + 2
    section(r, "5. ECL per customer")
    r += 1
    head(r, "Customer")
    r += 1
    p0 = r
    for row in m["aged"]:
        ws.cell(row=r, column=1, value=f"{row['acc']} · {row['p']}")
        for col in range(2, 8):
            ws.cell(row=r, column=col, value=f"={L(col)}{xr[id(row)]}*{L(col)}${PC}").number_format = nf
        ws.cell(row=r, column=8, value=f"=SUM(B{r}:G{r})").number_format = nf
        r += 1
    PT = r
    ws.cell(row=PT, column=1, value="Total")
    for col in range(2, 9):
        ws.cell(row=PT, column=col, value=f"=SUM({L(col)}{p0}:{L(col)}{PT - 1})" if m["aged"] else 0).number_format = nf
        ws.cell(row=PT + 1, column=col, value=f"=ROUND({L(col)}{PT}-{L(col)}{EC},{m['dec']})=0")
    X.style_row(ws, PT, 8, fill=X.FILL_TOTAL, font=X.BOLD, border=X.DOUBLE_BOTTOM)
    ws.cell(row=PT + 1, column=1, value="Check (agrees with section 4)")
    X.style_row(ws, PT + 1, 8, fill=X.FILL_OK)
    X.widths(ws, [54, 15, 15, 15, 15, 15, 15, 16, 30])


def run(c: OdooClient, as_of: str, rates: dict, out_dir: Path, **kw) -> dict:
    m = compute(c, as_of, rates, **kw)
    path = export(m, out_dir)
    u, d = m["unit"], m["dec"]
    f = lambda v: round(v / u, d)  # noqa: E731
    out = {
        "company": m["company"], "as_of": as_of, "excel_file": path,
        "gross_by_band": dict(zip(BANDS, [f(x) for x in m["base"]])), "gross_total": f(sum(m["base"])),
        "provision_pct": dict(zip(BANDS, [f"{p:.2%}" for p in m["pct"]])),
        "max_default_rate": f"{m['max_rate']:.2%}",
        "history_years": [f"{h['year']} ({h['src']})" for h in m["hist"]],
        "ecl_required": f(m["ecl_total"]), "already_recorded": f(m["recorded"]),
        "recorded_from": m["recorded_source"],
        "movement": f(m["required"]), "movement_type": "Charge (increase provision)" if m["required"] >= 0 else "Release",
        "customers_aged": len(m["aged"]), "advances_not_aged": len(m["credits"]),
        "aging_vs_ledger": m["checks"],
        "notes": m["notes"],
    }
    if abs(m["required"]) >= 1:
        amt = f(abs(m["required"]))
        exp = f"{m['expense']['code']} {m['expense']['name']}" if m["expense"] else "(choose the ECL / bad debt expense account)"
        allow = f"{m['allow']['code']} {m['allow']['name']}" if m["allow"] else "(choose the allowance for ECL account)"
        dr, cr = (exp, allow) if m["required"] > 0 else (allow, exp)
        out["suggested_entry"] = {"date": as_of, "ref": f"ECL provision as at {as_of}",
                                  "lines": [{"account": dr, "debit": amt, "credit": 0},
                                            {"account": cr, "debit": 0, "credit": amt}],
                                  "next": "Show this to the user. Only if they agree, create it with create_journal_entry (draft)."}
    return out
