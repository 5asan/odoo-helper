"""End-of-service indemnity provision, Kuwait Labour Law 6/2010 Art. 51 & 53
(port of the Odoo Helper EOSI tool). Employees come from Odoo HR (running contracts) or an Excel file.

monthly   = basic + allowances
service   = max(0, as_of - joining + plus_one - unpaid_leave_days)   (calendar days)
years     = service / 365
first     = min(years, 5) * 15 * monthly / day_divisor (26 or 30)
after     = max(years - 5, 0) * monthly
gross     = round(min(first + after, 18 * monthly) * factor)   factor: 1 (termination);
            resignation: <3y 0, <5y 1/2, <10y 2/3, else 1
indemnity = max(gross - advance_paid, 0);  movement = indemnity - last provision
"""

from __future__ import annotations

import math
import re
from datetime import date
from pathlib import Path

from openpyxl import Workbook, load_workbook
from openpyxl.utils import get_column_letter as gl

from . import xlsx_style as X
from .excel import write_journal_entries_xlsx
from .odoo_client import OdooClient
from .tb_partner import company_decimals

YES = re.compile(r"^(1|y|yes|true|x|✓|نعم|\+1)$", re.I)
EOS_RX = r"indemnit|end of service|\beos[ib]?\b|gratuity|مكافأة نهاية الخدمة"


def rnd(v: float, dec: int) -> float:
    f = 10 ** dec
    return math.copysign(math.floor(abs(v) * f + 0.5 + 1e-9), v) / f


# ------------------------------------------------------------------ employees
def employees_from_odoo(c: OdooClient, as_of: str) -> list[dict]:
    F = ["employee_id", "date_start", "wage"] + (["total_monthly_salary"] if c.has_field("hr.contract", "total_monthly_salary") else [])
    # Allowance fields: generic names + Odoo's UAE payroll (l10n_ae_hr_payroll) contract fields.
    allow_f = [f for f in ("housing_allowance", "transportation_allowance", "other_allowances", "special_allowances",
                           "l10n_ae_housing_allowance", "l10n_ae_transportation_allowance", "l10n_ae_other_allowances")
               if c.has_field("hr.contract", f)]
    cts = c.search_read("hr.contract", [["company_id", "=", c.company_id], ["state", "=", "open"],
                                        ["date_start", "<=", as_of]], F + allow_f, limit=2000)
    emp_ids = sorted({x["employee_id"][0] for x in cts if x.get("employee_id")})
    ef = ["name", "first_contract_date", "work_contact_id"] + [f for f in ("registration_number", "barcode")
                                                                  if c.has_field("hr.employee", f)]
    emps = {e["id"]: e for e in c.read("hr.employee", emp_ids, ef)} if emp_ids else {}
    unpaid = unpaid_days(c, emp_ids, as_of)
    out = []
    for ct in cts:
        e = emps.get(ct["employee_id"][0])
        if not e:
            continue
        monthly = ct.get("total_monthly_salary") or (ct["wage"] + sum(ct.get(f) or 0 for f in allow_f))
        out.append({"code": e.get("registration_number") or e.get("barcode") or "", "name": e["name"],
                    "join": e.get("first_contract_date") or ct["date_start"], "basic": ct["wage"] or 0.0,
                    "allow": round(monthly - (ct["wage"] or 0), 6), "unpaid": unpaid.get(e["id"], 0.0),
                    "paid": 0.0, "plus1": False, "prev": None, "employee_id": e["id"],
                    "partner_id": e["work_contact_id"][0] if e.get("work_contact_id") else None})
    return out


def unpaid_days(c: OdooClient, emp_ids: list[int], as_of: str) -> dict[int, float]:
    if not emp_ids:
        return {}
    types = c.search_read("hr.leave.type", ["|", ["name", "ilike", "unpaid"],
                                            ["work_entry_type_id.code", "=", "LEAVE90"]], ["id"], limit=50)
    if not types:
        return {}
    lv = c.search_read("hr.leave", [["employee_id", "in", emp_ids], ["state", "=", "validate"],
                                    ["holiday_status_id", "in", [t["id"] for t in types]],
                                    ["request_date_from", "<=", as_of]],
                       ["employee_id", "number_of_days", "request_date_from", "request_date_to"], limit=10000)
    out: dict[int, float] = {}
    end = date.fromisoformat(as_of)
    for l in lv:
        d1, d2 = date.fromisoformat(l["request_date_from"]), date.fromisoformat(l["request_date_to"])
        days = l["number_of_days"] or 0
        if d2 > end:  # leave runs past the as-of date: count the part before it
            days = days * ((end - d1).days + 1) / ((d2 - d1).days + 1)
        out[l["employee_id"][0]] = out.get(l["employee_id"][0], 0) + days
    return out


COLS = {
    "code": r"code|employee (no|number|id)|الرقم|كود",
    "name": r"name|الاسم",
    "join": r"join|hire|start date|تاريخ (التعيين|الالتحاق)",
    "basic": r"basic|الأساسي|الاساسي",
    "allow": r"allowance|بدل",
    "unpaid": r"unpaid|بدون راتب",
    "paid": r"advance|already paid|سلف",
    "prev": r"last provision|previous provision|المخصص السابق",
    "plus1": r"\+1|add 1 day",
}


def employees_from_file(path: str) -> list[dict]:
    ws = load_workbook(Path(path.strip().strip('"')).expanduser(), data_only=True).active
    rows = [r for r in ws.iter_rows(values_only=True)]
    hi, cmap = None, {}
    for i, r in enumerate(rows[:30]):
        m = {}
        for j, v in enumerate(r):
            for k, rx in COLS.items():
                if k not in m and v and re.search(rx, str(v), re.I):
                    m[k] = j
                    break
        if {"name", "join", "basic"} <= set(m):
            hi, cmap = i, m
            break
    if hi is None:
        raise ValueError("Could not find the columns Employee Name, Joining Date and Basic Salary in the file.")

    def val(r, k):
        return r[cmap[k]] if k in cmap and cmap[k] < len(r) else None

    def num(v):
        try:
            return float(str(v).replace(",", "")) if v not in (None, "") else 0.0
        except ValueError:
            return 0.0

    def dt(v):
        if hasattr(v, "date"):
            return v.date().isoformat() if hasattr(v, "hour") else v.isoformat()
        s = str(v or "").strip()
        m = re.match(r"(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})", s)
        return f"{m[3]}-{int(m[2]):02d}-{int(m[1]):02d}" if m else s[:10]

    out = []
    for r in rows[hi + 1:]:
        if not val(r, "name"):
            continue
        out.append({"code": str(val(r, "code") or ""), "name": str(val(r, "name")).strip(), "join": dt(val(r, "join")),
                    "basic": num(val(r, "basic")), "allow": num(val(r, "allow")), "unpaid": num(val(r, "unpaid")),
                    "paid": num(val(r, "paid")), "prev": num(val(r, "prev")) if "prev" in cmap else None,
                    "plus1": bool(YES.match(str(val(r, "plus1") or "").strip())), "partner_id": None})
    return out


# ------------------------------------------------------------------ calculation
def calc(emps: list[dict], as_of: str, days: int = 26, count: str = "net", basis: str = "term", dec: int = 3) -> list[dict]:
    end = date.fromisoformat(as_of)
    out = []
    for e in emps:
        r = dict(e)
        err = []
        if not e.get("name"):
            err.append("name missing")
        try:
            j = date.fromisoformat(e["join"])
            if j > end:
                err.append("joining date after the as-of date")
        except (TypeError, ValueError):
            err.append("joining date missing or not a date")
            j = end
        monthly = (e.get("basic") or 0) + (e.get("allow") or 0)
        if monthly <= 0:
            err.append("monthly pay is 0")
        plus = 1 if count == "incl" or e.get("plus1") else 0
        service = max(0.0, (end - j).days + plus - (e.get("unpaid") or 0))
        years = service / 365
        first = min(years, 5) * 15 * monthly / days
        after = max(years - 5, 0) * monthly
        cap = 18 * monthly
        factor = 1.0
        if basis == "resign":
            factor = 0 if years < 3 else 0.5 if years < 5 else 2 / 3 if years < 10 else 1
        gross = rnd(min(first + after, cap) * factor, dec)
        ind = max(gross - rnd(e.get("paid") or 0, dec), 0)
        prev = e.get("prev") or 0.0
        r.update(monthly=monthly, service=service, years=years, first=first, after=after, cap=cap,
                 capped=first + after > cap, factor=factor, gross=gross, ind=ind, prev=prev,
                 move=rnd(ind - prev, dec), errors=err)
        out.append(r)
    return out


def previous_provision(c: OdooClient, acc_id: int, emps: list[dict], before: str) -> tuple[float, bool]:
    """Fill each employee's last provision from the provision account balance per partner (up to `before`).
    Returns (total balance, split_by_employee)."""
    rows = c.group_totals("account.move.line", [["company_id", "=", c.company_id], ["parent_state", "=", "posted"],
                                                ["account_id", "=", acc_id], ["date", "<=", before]],
                          ["partner_id"], ["balance"])
    by_p = {(r["partner_id"][0] if r.get("partner_id") else 0): -r["balance"] for r in rows}
    total = sum(by_p.values())
    split = any(k for k, v in by_p.items() if k and abs(v) > 0.0005)
    for e in emps:
        if e.get("prev") is None:
            e["prev"] = by_p.get(e.get("partner_id") or -1, 0.0) if split else 0.0
    return total, split


# ------------------------------------------------------------------ outputs
def entries(res: list[dict], as_of: str, rev_date: str, prov: str, exp: str, journal: str, per_emp: bool,
            prev_total: float, prev_split: bool, prev_date: str, dec: int) -> list[dict]:
    out = []
    if abs(prev_total) > 0:
        lines = []
        if per_emp and prev_split:
            for r in res:
                if r["prev"]:
                    lines.append({"account": prov, "partner": r["name"], "label": f"EOSI provision - {r['name']}",
                                  "debit": rnd(r["prev"], dec), "credit": 0})
            other = rnd(prev_total - sum(r["prev"] for r in res), dec)
            if other:
                lines.append({"account": prov, "label": "EOSI provision - other / leavers", "debit": other, "credit": 0})
        else:
            lines.append({"account": prov, "label": "EOSI provision", "debit": rnd(prev_total, dec), "credit": 0})
        lines.append({"account": exp, "label": "Reversal of EOSI provision", "debit": 0, "credit": rnd(prev_total, dec)})
        out.append({"journal": journal, "date": rev_date,
                    "ref": f"Reversal of EOSI provision as at {prev_date}" if prev_date else "Reversal of last EOSI provision",
                    "lines": lines})
    total = rnd(sum(r["ind"] for r in res), dec)
    if total:
        lines = [{"account": exp, "label": f"EOSI provision as at {as_of}", "debit": total, "credit": 0}]
        if per_emp:
            lines += [{"account": prov, "partner": r["name"], "label": f"EOSI provision - {r['name']}", "debit": 0,
                       "credit": r["ind"]} for r in res if r["ind"]]
        else:
            lines.append({"account": prov, "label": "EOSI provision", "debit": 0, "credit": total})
        out.append({"journal": journal, "date": as_of, "ref": f"EOSI provision as at {as_of}", "lines": lines})
    return out


def write_calc(res: list[dict], company: str, as_of: str, days: int, count: str, basis: str, dec: int, path: Path,
               other_prev: float = 0.0) -> str:
    wb = Workbook()
    ws = wb.active
    ws.title = "Indemnity"
    z = "." + "0" * dec if dec else ""
    nf = f'#,##0{z};(#,##0{z});"-"'
    ws["A1"] = "End of Service Indemnity (Kuwait Labour Law 6/2010, Art. 51 & 53)"
    ws["A1"].font = X.TITLE
    ws["A2"] = company
    ws["A2"].font = X.BOLD
    params = [("As of date", date.fromisoformat(as_of)), ("Days in month (day rate divisor)", days),
              ("Cap (months of pay)", 18), ("Basis", "Resignation" if basis == "resign" else "Termination (full)"),
              ("+1 day for all employees (1 = yes)", 1 if count == "incl" else 0)]
    for i, (k, v) in enumerate(params):
        ws.cell(row=5 + i, column=3, value=k).font = X.BOLD
        c = ws.cell(row=5 + i, column=4, value=v)
        if i == 0:
            c.number_format = "dd/mm/yyyy"
    head = ["#", "Code", "Name", "Joining Date", "Basic", "Allowances", "Monthly Pay", "Unpaid Leave Days",
            "Service Days", "Years", "Years 1-5 part", "After 5 years part", "Cap (18 months)", "Entitlement %",
            "Gross", "Advance Paid", "Indemnity", "Last Provision", "Movement", "+1 Day"]
    X.header_row(ws, 11, head)
    r0 = 12
    for i, e in enumerate(res):
        r = r0 + i
        try:
            jd = date.fromisoformat(e["join"])
        except (TypeError, ValueError):
            jd = e["join"]
        vals = [i + 1, e["code"], e["name"], jd, e["basic"], e["allow"], f"=E{r}+F{r}", e.get("unpaid") or 0,
                f"=MAX(0,$D$5-D{r}+MAX($D$9,T{r})-H{r})", f"=I{r}/365", f"=MIN(J{r},5)*15*G{r}/$D$6",
                f"=MAX(J{r}-5,0)*G{r}", f"=$D$7*G{r}",
                f'=IF($D$8="Resignation",IF(J{r}<3,0,IF(J{r}<5,1/2,IF(J{r}<10,2/3,1))),1)',
                f"=ROUND(MIN(K{r}+L{r},M{r})*N{r},{dec})", e.get("paid") or 0, f"=MAX(0,O{r}-P{r})",
                e.get("prev") or 0, f"=Q{r}-R{r}", 1 if e.get("plus1") else 0]
        for j, v in enumerate(vals):
            cell = ws.cell(row=r, column=j + 1, value=v)
            if j == 3:
                cell.number_format = "dd/mm/yyyy"
            elif j in (4, 5, 6, 10, 11, 12, 14, 15, 16, 17, 18):
                cell.number_format = nf
            elif j == 9:
                cell.number_format = "0.000"
            elif j == 13:
                cell.number_format = "0%"
        if e["errors"]:
            ws.cell(row=r, column=21, value="; ".join(e["errors"])).fill = X.FILL_BAD
    rt = r0 + len(res)
    ws.cell(row=rt, column=3, value="Total")
    for col in (5, 6, 7, 15, 16, 17, 18, 19):
        ws.cell(row=rt, column=col, value=f"=SUM({gl(col)}{r0}:{gl(col)}{rt - 1})").number_format = nf
    X.style_row(ws, rt, 20, fill=X.FILL_TOTAL, font=X.BOLD, border=X.DOUBLE_BOTTOM)
    n = rt + 2
    if abs(other_prev) > 0:
        ws.cell(row=rt + 1, column=3, value="Last provision not linked to a current employee (leavers / no employee)")
        ws.cell(row=rt + 1, column=18, value=other_prev).number_format = nf
        ws.cell(row=rt + 1, column=19, value=f"=-R{rt + 1}").number_format = nf
        ws.cell(row=rt + 2, column=3, value="Total = provision account")
        for col in (17, 18, 19):
            ws.cell(row=rt + 2, column=col, value=f"={gl(col)}{rt}+{gl(col)}{rt + 1}").number_format = nf
        X.style_row(ws, rt + 2, 20, fill=X.FILL_BRAND, font=X.WHITE_BOLD)
        n = rt + 4
    for note in ["Service days = as-of date - joining date (+1 day if chosen) - unpaid leave days; years = days / 365.",
                 "First 5 years: 15 days' pay per year (monthly pay / day divisor); after 5 years: one month per year; "
                 "total capped at 18 months' pay.",
                 "Movement = this indemnity - last provision (charge if positive, release if negative)."]:
        ws.cell(row=n, column=1, value=note).font = X.GREY_ITALIC
        n += 1
    X.widths(ws, [5, 10, 34, 12, 12, 12, 13, 10, 10, 8, 13, 13, 13, 10, 13, 12, 13, 13, 13, 7, 30])
    ws.freeze_panes = "D12"
    wb.save(path)
    return str(path)


def run(c: OdooClient, as_of: str, out_dir: Path, provision_account: str = "", expense_account: str = "",
        journal: str = "MISC", reversal_date: str = "", day_divisor: int = 26, plus_one_day_all: bool = False,
        basis: str = "termination", per_employee: bool = True, employees_file: str = "",
        last_provision_date: str = "", decimals: int | None = None) -> dict:
    dec = decimals if decimals is not None else company_decimals(c, c.company_id)
    emps = employees_from_file(employees_file) if employees_file else employees_from_odoo(c, as_of)
    if not emps:
        raise ValueError(f"No employees with a running contract found in {c.company_name} on {as_of}.")
    accs = c.search_read("account.account", c.company_domain("account.account"), ["code", "name", "account_type"], limit=5000)

    def pick(code, rx, types):
        if code:
            a = next((a for a in accs if a["code"] == code.split(" ")[0]), None)
            if not a:
                raise ValueError(f"Account {code!r} not found in {c.company_name}.")
            return a
        return next((a for a in accs if re.search(rx, a["name"], re.I) and a["account_type"].startswith(types)), None)

    prov = pick(provision_account, EOS_RX, ("liability",))
    exp = pick(expense_account, EOS_RX, ("expense",))
    prev_total, prev_split = 0.0, False
    if prov:
        prev_total, prev_split = previous_provision(c, prov["id"], emps, as_of)
    for e in emps:
        if e.get("prev") is None:
            e["prev"] = 0.0
    res = calc(emps, as_of, days=day_divisor, count="incl" if plus_one_day_all else "net",
               basis="resign" if basis.lower().startswith("resign") else "term", dec=dec)
    if not prev_split and res and any(r["prev"] for r in res):
        prev_total = sum(r["prev"] for r in res)
    out_dir.mkdir(parents=True, exist_ok=True)
    safe = X.safe_name(c.company_name)
    calc_path = write_calc(res, c.company_name, as_of, day_divisor, "incl" if plus_one_day_all else "net",
                           "resign" if basis.lower().startswith("resign") else "term", dec,
                           out_dir / f"EOSI-{safe}-{as_of}.xlsx",
                           other_prev=rnd(prev_total - sum(r["prev"] for r in res), dec))
    jr = c.search_read("account.journal", c.company_domain("account.journal") +
                       ["|", ["code", "=", journal], ["name", "ilike", journal]], ["name"], limit=1) or \
        c.search_read("account.journal", c.company_domain("account.journal") + [["type", "=", "general"]], ["name"], limit=1)
    journal = jr[0]["name"] if jr else journal
    prov_s = prov["code"] if prov else "(provision account)"
    exp_s = exp["code"] if exp else "(expense account)"
    ents = entries(res, as_of, reversal_date or as_of, prov_s, exp_s, journal, per_employee, prev_total,
                   prev_split, last_provision_date, dec)
    imp = write_journal_entries_xlsx(ents, str(out_dir / f"EOSI-entries-{safe}-{as_of}.xlsx")) if ents and prov and exp else None
    tot = lambda k: rnd(sum(r[k] for r in res), dec)  # noqa: E731
    return {
        "company": c.company_name, "as_of": as_of, "employees": len(res),
        "source": "Excel file" if employees_file else "Odoo HR (running contracts; joining date = first contract date)",
        "per_employee": [{"name": r["name"], "joining": r["join"], "monthly": r["monthly"], "unpaid_days": round(r.get("unpaid") or 0, 2),
                          "years": round(r["years"], 3), "indemnity": r["ind"], "last_provision": rnd(r["prev"], dec),
                          "movement": r["move"], **({"errors": r["errors"]} if r["errors"] else {})} for r in res],
        "totals": {"gross": tot("gross"), "indemnity": tot("ind"), "last_provision": rnd(prev_total, dec),
                   "movement": rnd(tot("ind") - prev_total, dec)},
        "provision_account": f"{prov['code']} {prov['name']}" if prov else "NOT FOUND - ask the user which account",
        "expense_account": f"{exp['code']} {exp['name']}" if exp else "NOT FOUND - ask the user which account",
        "last_provision_from": ("provision account balance per employee" if prev_split else
                                "provision account total (not split per employee)" if prov else "none"),
        "calculation_file": calc_path, "odoo_import_file": imp, "entries": ents,
        "next": "Show the totals and the two entries (reversal of last provision, new provision). Only if the user "
                "agrees, create them as DRAFTS with create_journal_entry (one call per entry), or give them the import file.",
    }
