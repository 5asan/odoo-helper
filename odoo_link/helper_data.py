"""Odoo data for the Odoo Helper pages, in the same shapes the pages build from uploaded Excel exports.

- ECL: the receivable ledger (every posted line, for FIFO aging) and a trial balance at the as-of date.
- TB by partner: ledger totals per account + partner (one bucket before the period, then one per year; the page
  only cuts by year, so this is exact and far smaller than every line) and Odoo's own Trial Balance per year.
- Indemnity: employees from HR contracts and each one's last provision from the provision account; for the UAE also
  annual leave taken / allocated (Time Off) and the last leave salary provision.
All functions only READ Odoo. The caller sets c.company_id to the company first.
"""

from __future__ import annotations

import json
import re
from datetime import date, timedelta

from . import ecl, eosi, tb_partner
from .odoo_client import OdooClient

ML = "account.move.line"


def _key(v):
    return v[0] if isinstance(v, (list, tuple)) and v else (v or 0)


def _accounts(c: OdooClient) -> dict[int, dict]:
    accs = c.search_read("account.account", c.company_domain("account.account"),
                         ["code", "name", "account_type"], limit=10000)
    return {a["id"]: a for a in accs}


def _partners(c: OdooClient, ids: set[int]) -> dict[int, str]:
    ids = [i for i in ids if i]
    out = {}
    for k in range(0, len(ids), 2000):
        out.update({p["id"]: p["name"] for p in c.read("res.partner", ids[k:k + 2000], ["name"])})
    return out


def _posted(c: OdooClient) -> list:
    return [["company_id", "=", c.company_id], ["parent_state", "=", "posted"]]


def trial_balance(c: OdooClient, date_from: str, date_to: str, accs: dict | None = None) -> dict:
    """Balances per account like an Odoo Trial Balance export: opening, period debit/credit, closing.
    (Balance-sheet view: P&L accounts are not restarted; the ECL page only uses receivable/allowance accounts.)"""
    accs = accs or _accounts(c)
    before = {_key(r["account_id"]): r for r in c.group_totals(ML, _posted(c) + [["date", "<", date_from]],
                                                                ["account_id"], ["balance"])}
    during = {_key(r["account_id"]): r for r in c.group_totals(ML, _posted(c) + [["date", ">=", date_from],
                                                                                 ["date", "<=", date_to]],
                                                                ["account_id"], ["debit", "credit"])}
    rows = []
    for aid in sorted(set(before) | set(during), key=lambda i: accs.get(i, {}).get("code", "")):
        if aid not in accs:
            continue
        ob = before.get(aid, {}).get("balance", 0.0)
        pd, pc = during.get(aid, {}).get("debit", 0.0), during.get(aid, {}).get("credit", 0.0)
        rows.append({"code": accs[aid]["code"], "name": accs[aid]["name"], "ob": ob, "pd": pd, "pc": pc,
                     "cb": ob + pd - pc})
    return {"kind": "tb", "from": date_from, "to": date_to, "accounts": rows, "groups": [],
            "names": {r["code"]: r["name"] for r in rows}, "dec": tb_partner.company_decimals(c, c.company_id),
            "und": None}


RECV_NAME = re.compile(r"receivable|debtor|customer|tenant|ذمم|مدين|عملاء|مستأجر", re.I)
# Receivable accounts usually NOT in the ECL: staff / related parties / other / deposits / the ECL allowance itself.
ECL_SKIP = re.compile(r"\bother|staff|employee|related|advance|deposit|allowance|expected credit|loan|retention|"
                      r"insurance|refundable|petty|accrued|under reconciliation|suspense|interest|\bvat\b|"
                      r"subsidiar|intercompany|inter-company|affiliate|sister|shareholder|"
                      r"موظف|أخرى|اخرى|سلف|مخصص|أطراف ذات|تأمين|مستحق", re.I)


def ecl_accounts(c: OdooClient, as_of: str) -> list[dict]:
    """Accounts that can go into the ECL: every Receivable-type account, and other asset accounts whose name says
    receivable / debtor. 'suggest' = usually in the ECL (trade receivables), not staff / other / related parties."""
    accs = c.search_read("account.account", c.company_domain("account.account"), ["code", "name", "account_type"],
                         limit=10000, order="code")
    cand = [a for a in accs if a["account_type"] == "asset_receivable"
            or (str(a["account_type"]).startswith("asset") and RECV_NAME.search(a["name"]))]
    if not cand:
        return []
    bal = {_key(r["account_id"]): r["balance"] for r in c.group_totals(
        ML, _posted(c) + [["account_id", "in", [a["id"] for a in cand]], ["date", "<=", as_of]], ["account_id"], ["balance"])}
    return [{"code": a["code"], "name": a["name"], "type": a["account_type"], "balance": bal.get(a["id"], 0.0),
             "suggest": a["account_type"] == "asset_receivable" and not ECL_SKIP.search(a["name"])} for a in cand]


def _ecl_lines(c: OdooClient, as_of: str, codes: list[str]) -> tuple[list[dict], dict]:
    """Every posted line of the chosen accounts up to the as-of date (FIFO aging needs them all)."""
    accs = c.search_read("account.account", c.company_domain("account.account") + [["code", "in", codes]],
                         ["code", "name"], limit=500)
    if not accs:
        return [], {}
    dom = _posted(c) + [["date", "<=", as_of], ["account_id", "in", [a["id"] for a in accs]]]
    raw, off = [], 0
    while True:
        b = c.search_read(ML, dom, ["date", "move_id", "account_id", "partner_id", "name", "balance"],
                          limit=5000, offset=off, order="date, id")
        raw += b
        if len(b) < 5000:
            break
        off += 5000
    by_id = {a["id"]: a for a in accs}
    lines = [{"date": r["date"], "acc": by_id[_key(r["account_id"])]["code"],
              "p": r["partner_id"][1] if r.get("partner_id") else ecl.NOP,
              "move": r["move_id"][1].split(" ")[0] if r.get("move_id") else "", "label": r.get("name") or "",
              "v": r["balance"] or 0.0} for r in raw]
    return lines, {a["code"]: a["name"] for a in accs}


def ecl_data(c: OdooClient, as_of: str, codes: list[str] | None = None) -> dict:
    lines, names = _ecl_lines(c, as_of, codes) if codes else ecl.load(c, as_of, [])
    dec = tb_partner.company_decimals(c, c.company_id)
    gl = {"kind": "gl", "init": [], "names": names, "dec": dec,
          "lines": [{"date": l["date"], "code": l["acc"], "p": None if l["p"] == ecl.NOP else l["p"],
                     "d": max(l["v"], 0.0), "c": max(-l["v"], 0.0), "move": l["move"], "label": l["label"]}
                    for l in lines]}
    if lines:
        gl["from"], gl["to"] = lines[0]["date"], as_of
    year_start = as_of[:4] + "-01-01"
    return {"gl": gl if lines else None, "tb": trial_balance(c, year_start, as_of)}


def audit_data(c: OdooClient, date_from: str, date_to: str) -> dict:
    """Ledger totals for TB by partner + Odoo's own Trial Balance per year (to check against) + account groups."""
    accs = _accounts(c)
    dec = tb_partner.company_decimals(c, c.company_id)
    buckets: list[tuple[str, list]] = []
    first = date.fromisoformat(date_from)
    buckets.append(((first - timedelta(days=1)).isoformat(), [["date", "<", date_from]]))
    y0, y1 = int(date_from[:4]), int(date_to[:4])
    for y in range(y0, y1 + 1):
        a, b = max(f"{y}-01-01", date_from), min(f"{y}-12-31", date_to)
        buckets.append((b, [["date", ">=", a], ["date", "<=", b]]))
    raw = []
    for when, dom in buckets:
        for r in c.group_totals(ML, _posted(c) + dom, ["account_id", "partner_id"], ["debit", "credit"]):
            if r.get("debit") or r.get("credit"):
                raw.append((when, _key(r.get("account_id")), _key(r.get("partner_id")), r["debit"], r["credit"]))
    pnames = _partners(c, {x[2] for x in raw})
    lines = [{"date": when, "code": accs[a]["code"], "p": pnames.get(p) if p else None, "d": d, "c": cr,
              "move": "", "label": ""} for when, a, p, d, cr in raw if a in accs]
    names = {a["code"]: a["name"] for a in accs.values()}
    gl = {"kind": "gl", "init": [], "names": names, "dec": dec, "lines": lines, "from": date_from, "to": date_to}

    groups = [{"from": g["start"], "to": g["end"] or g["start"], "name": g["name"]}
              for g in tb_partner.load_groups(c).values() if g["start"]]
    und_acc = next((a for a in accs.values() if a.get("account_type") == "equity_unaffected"), None)
    und = {"code": und_acc["code"], "name": und_acc["name"]} if und_acc else None
    tbs, warn = [], ""
    for y in range(y0, y1 + 1):
        a, b = max(f"{y}-01-01", date_from), min(f"{y}-12-31", date_to)
        try:
            odoo_tb = tb_partner.odoo_tb_by_account(c, a, b)
        except Exception as e:  # noqa: BLE001  (report not available: the page still works, without the check)
            warn = f"Odoo's Trial Balance could not be read for the check: {e}"
            break
        rows = [{"code": code, "name": v["name"], "ob": v["opening"], "pd": v["debit"], "pc": v["credit"],
                 "cb": v["closing"]} for code, v in odoo_tb.items()]
        tbs.append({"kind": "tb", "from": a, "to": b, "accounts": rows, "groups": groups,
                    "names": {r["code"]: r["name"] for r in rows}, "dec": dec, "und": und})
    return {"gl": gl, "tbs": tbs, "groups": groups, "und": und, "warning": warn}


MAX_GL_LINES = 150_000


def gl_data(c: OdooClient, date_from: str, date_to: str) -> dict:
    """Posted journal items of the period, one per line, in the GL Analysis page's own line format,
    plus the Odoo ids so the page can link to each entry and build correcting entries."""
    fields = ["date", "move_id", "journal_id", "account_id", "partner_id", "name", "debit", "credit"]
    opt = [f for f in ("product_id", "ref", "analytic_distribution") if c.has_field(ML, f)]
    dom = _posted(c) + [["date", ">=", date_from], ["date", "<=", date_to], ["display_type", "not in", ["line_section", "line_note"]]]
    total = c.search_count(ML, dom)
    if total > MAX_GL_LINES:
        raise ValueError(f"{total:,} journal lines in this period: too many at once (max {MAX_GL_LINES:,}). "
                         "Choose a shorter period.")
    raw, off = [], 0
    while off < total:
        b = c.search_read(ML, dom, fields + opt, limit=5000, offset=off, order="date, move_id, id")
        raw += b
        if len(b) < 5000:
            break
        off += 5000
    accs = _accounts(c)
    jr = {j["id"]: j for j in c.search_read("account.journal", c.company_domain("account.journal"),
                                            ["name", "code", "type"], limit=500)}
    m2o = lambda v: v[1] if isinstance(v, (list, tuple)) and len(v) > 1 else ""  # noqa: E731
    lines = []
    for r in raw:
        a = accs.get(_key(r["account_id"]))
        j = jr.get(_key(r["journal_id"]), {})
        ad = r.get("analytic_distribution") or None
        lines.append({
            "date": r["date"], "move": m2o(r["move_id"]).split(" ")[0], "journal": j.get("name", m2o(r["journal_id"])),
            "account": f'{a["code"]} {a["name"]}' if a else m2o(r["account_id"]),
            "partner": m2o(r.get("partner_id")), "product": m2o(r.get("product_id")), "label": r.get("name") or "",
            "ref": r.get("ref") or "", "analytic": json.dumps(ad, ensure_ascii=False) if ad else "",
            "debit": r["debit"], "credit": r["credit"],
            # Odoo ids: link to the entry, and the same partner / analytics on a correcting entry.
            "lid": r["id"], "mid": _key(r["move_id"]), "pid": _key(r.get("partner_id")) or None, "ad": ad,
        })
    return {"lines": lines, "dec": tb_partner.company_decimals(c, c.company_id), "from": date_from, "to": date_to}


FD_NAME = re.compile(r"fixed deposit|time deposit|\bfd\b|وديع", re.I)
PDC_NAME = re.compile(r"\bpdc\b|post.?dated|cheques? under collection|شيكات", re.I)


def _has_model(c: OdooClient, model: str) -> bool:
    try:
        return bool(c.search_count("ir.model", [["model", "=", model]]))
    except Exception:  # noqa: BLE001
        return False


def dashboard(c: OdooClient, today: str = "") -> dict:
    """Treasury & rental dashboard of the active company, read live: bank / deposit / cheque / receivable
    balances, fixed deposits, customer invoices by month, rental contracts and open rent payments (the
    real-estate app). Parts whose app is not installed come back as None."""
    t = date.fromisoformat(today) if today else date.today()
    cid = c.company_id
    m2o = lambda v: v[1] if isinstance(v, (list, tuple)) and len(v) > 1 else ""  # noqa: E731
    co = c.read("res.company", [cid], ["currency_id"])[0]
    out: dict = {"company": c.companies.get(cid, ""), "today": t.isoformat(), "currency": m2o(co["currency_id"]),
                 "dec": tb_partner.company_decimals(c, cid)}

    # 1. Balances: bank & cash, fixed deposits, cheques under collection, trade receivables.
    accs = c.search_read("account.account", c.company_domain("account.account"), ["code", "name", "account_type"],
                         limit=10000, order="code")
    pick = []
    for a in accs:
        typ, name = a["account_type"], a["name"]
        if PDC_NAME.search(name) and str(typ).startswith("asset"):
            kind = "cheques"
        elif typ == "asset_cash":
            kind = "deposits" if FD_NAME.search(name) else "bank"
        elif typ == "asset_receivable" and not ECL_SKIP.search(name):
            kind = "receivables"
        else:
            continue
        pick.append((a, kind))
    bal = {}
    if pick:
        bal = {_key(r["account_id"]): r["balance"] for r in c.group_totals(
            ML, _posted(c) + [["account_id", "in", [a["id"] for a, _ in pick]], ["date", "<=", t.isoformat()]],
            ["account_id"], ["balance"])}
    out["accounts"] = [{"code": a["code"], "name": a["name"], "kind": kind, "balance": bal.get(a["id"], 0.0),
                        "bank": (a["name"].split(" - ")[0].split()[0] if kind in ("bank", "deposits") else "")}
                       for a, kind in pick]

    # 2. Customer invoices of the last 12 months, by invoice month (credit notes not included).
    first = date(t.year - (1 if t.month < 12 else 0), (t.month % 12) + 1, 1)
    inv = c.search_read("account.move", [["company_id", "=", cid], ["move_type", "=", "out_invoice"],
                                         ["state", "=", "posted"], ["invoice_date", ">=", first.isoformat()],
                                         ["invoice_date", "<=", t.isoformat()]],
                        ["invoice_date", "amount_total_signed", "amount_residual_signed"], limit=50000)
    months: dict[str, dict] = {}
    y, mth = first.year, first.month
    for _ in range(12):
        months[f"{y}-{mth:02d}"] = {"month": f"{y}-{mth:02d}", "invoiced": 0.0, "open": 0.0, "count": 0}
        y, mth = (y + 1, 1) if mth == 12 else (y, mth + 1)
    for r in inv:
        k = r["invoice_date"][:7]
        if k in months:
            months[k]["invoiced"] += r["amount_total_signed"] or 0.0
            months[k]["open"] += r["amount_residual_signed"] or 0.0
            months[k]["count"] += 1
    out["invoices"] = [dict(v, collected=v["invoiced"] - v["open"]) for v in months.values()]

    # 3. Fixed deposits (Fixed Deposit app).
    out["fixed_deposits"] = None
    if _has_model(c, "forge.fixed.deposit"):
        fds = c.search_read("forge.fixed.deposit", [["company_id", "=", cid]],
                            ["name", "status", "deposit_amount", "interest_rate", "value_date", "maturity_date",
                             "fixed_deposit_journal_id"], limit=2000, order="maturity_date desc")
        rows = []
        for f in fds:
            days = (date.fromisoformat(f["maturity_date"]) - date.fromisoformat(f["value_date"])).days \
                if f.get("value_date") and f.get("maturity_date") else 0
            amt, rate = f.get("deposit_amount") or 0.0, f.get("interest_rate") or 0.0
            if 0 < rate < 1:   # the app stores 4.8% as 0.048 (percentage widget)
                rate *= 100
            rows.append({"ref": f["name"], "status": f.get("status") or "", "amount": amt, "rate": rate,
                         "value_date": f.get("value_date") or "", "maturity_date": f.get("maturity_date") or "",
                         "days": days, "interest": amt * rate / 100 * days / 360,
                         "bank": m2o(f.get("fixed_deposit_journal_id")).split(" - ")[0].split(" ")[0]})
        out["fixed_deposits"] = rows

    # 4. Rental contracts and open rent payments (real-estate app). A contract belongs to every company in
    # its "Companies" list (e.g. Company B owns a building while Company A manages it).
    out["contracts"] = out["payments"] = None
    if _has_model(c, "forge.contract"):
        # A contract counts for its managing company (Company) and for every owner in its "Companies" list
        # (e.g. Company A manages a building, Company B owns it).
        cts = c.search_read("forge.contract", ["|", ["company_id", "=", cid], ["company_ids", "in", [cid]],
                                               ["contract_status", "!=", "cancelled"]],
                            ["name", "company_id", "contract_status", "tenant_id", "unit_id", "property_id", "contract_start_date",
                             "contract_end_date", "annual_rental_price", "total_contract_amount",
                             "rent_collected_amount", "rent_remaining_balance", "has_overdue_payments"],
                            limit=5000, order="contract_end_date")
        out["contracts"] = [{"id": x["id"], "contract": x["name"], "status": x.get("contract_status") or "",
                             "role": "manager" if _key(x.get("company_id")) == cid else "owner",
                             "tenant": m2o(x.get("tenant_id")), "unit": m2o(x.get("unit_id")),
                             "property": m2o(x.get("property_id")), "start": x.get("contract_start_date") or "",
                             "end": x.get("contract_end_date") or "", "annual_rent": x.get("annual_rental_price") or 0.0,
                             "total": x.get("total_contract_amount") or 0.0,
                             "collected": x.get("rent_collected_amount") or 0.0,
                             "remaining": x.get("rent_remaining_balance") or 0.0,
                             "overdue": bool(x.get("has_overdue_payments"))} for x in cts]
        horizon = (t + timedelta(days=90)).isoformat()
        pays = c.search_read("forge.contract.payment", [
            "|", ["contract_id.company_id", "=", cid], ["contract_id.company_ids", "in", [cid]],
            ["display_type", "=", False], ["payment_type", "=", "incoming"],
            ["transaction_status", "=", "valid"], ["payment_status", "in", ["not_paid", "partial"]],
            ["payment_date", "<=", horizon]],
            ["name", "contract_id", "contract_status", "payer_id", "unit_id", "payment_category_id", "payment_date",
             "payment_amount", "total_amount", "paid_amount", "payment_status", "invoice_status", "payment_method",
             "valid_cheque"], limit=10000, order="payment_date")
        out["payments"] = [{"ref": p["name"], "contract": m2o(p.get("contract_id")), "contract_status": p.get("contract_status") or "",
                            "tenant": m2o(p.get("payer_id")), "unit": m2o(p.get("unit_id")),
                            "category": m2o(p.get("payment_category_id")), "due_date": p.get("payment_date") or "",
                            "amount": p.get("total_amount") or p.get("payment_amount") or 0.0,
                            "paid": p.get("paid_amount") or 0.0, "status": p.get("payment_status") or "",
                            "invoice_status": p.get("invoice_status") or "", "method": p.get("payment_method") or "",
                            "cheque_held": bool(p.get("valid_cheque"))} for p in pays]
        for p in out["payments"]:
            p["remaining"] = p["amount"] - p["paid"]
    return out


BSL = "account.bank.statement.line"


def bank_data(c: OdooClient, journal_id: int = 0, date_from: str = "", date_to: str = "",
              history: bool = True) -> dict:
    """For the Bank page: the company's bank journals, the team's past statement lines that have a partner
    (to learn "label -> partner"; statements themselves usually carry no names), and the lines already in
    Odoo for one journal and period (to warn about importing the same lines twice)."""
    journals = c.search_read("account.journal", c.company_domain("account.journal") + [["type", "=", "bank"]],
                             ["name", "code", "currency_id"], limit=200)
    out: dict = {"journals": [{"id": j["id"], "name": j["name"], "code": j.get("code") or ""} for j in journals]}
    if history:
        since = (date.today() - timedelta(days=3 * 366)).isoformat()
        rows = c.search_read(BSL, [["company_id", "=", c.company_id], ["partner_id", "!=", False], ["date", ">=", since]],
                             ["date", "payment_ref", "partner_id", "amount", "journal_id"], limit=30000, order="date desc")
        out["history"] = [{"d": r["date"], "l": " ".join((r.get("payment_ref") or "").split()), "p": r["partner_id"][1],
                           "pid": r["partner_id"][0], "a": r["amount"], "j": _key(r["journal_id"])} for r in rows]
    if journal_id and date_from and date_to:
        rows = c.search_read(BSL, [["journal_id", "=", journal_id], ["date", ">=", date_from], ["date", "<=", date_to]],
                             ["date", "payment_ref", "amount", "partner_id"], limit=20000, order="date")
        out["existing"] = [{"d": r["date"], "a": r["amount"], "l": " ".join((r.get("payment_ref") or "").split()),
                            "p": r["partner_id"][1] if r.get("partner_id") else ""} for r in rows]
    return out


def _name_words(n: str) -> list[str]:
    return [w for w in re.findall(r"[a-z؀-ۿ]+", (n or "").lower()) if len(w) > 1]


def _same_person(emp: str, partner: str) -> bool:
    """'John Peter Smith' = 'John P Q Smith'; 'Adam Brown' = 'Adam Browne' is NOT
    assumed (only first and last name must be equal, initials ignored)."""
    a, b = _name_words(emp), _name_words(partner)
    if not a or not b:
        return False
    return a == b or (a[0] == b[0] and a[-1] == b[-1] and (len(a) > 1 and len(b) > 1))


def _match_provision_by_name(c: OdooClient, acc_id: int, emps: list[dict], as_of: str) -> list[dict]:
    """Provision lines booked on another contact than the employee's own (e.g. an older contact with a shorter
    name): give them to the employee with the same first and last name. Returns what still belongs to nobody
    (leavers, or names that differ too much), so the page can show it and nothing is lost."""
    rows = c.group_totals(ML, _posted(c) + [["account_id", "=", acc_id], ["date", "<=", as_of]],
                          ["partner_id"], ["balance"])
    own = {e.get("partner_id") for e in emps if e.get("partner_id")}
    left = []
    for r in rows:
        pid, bal = _key(r.get("partner_id")), -(r.get("balance") or 0.0)
        if abs(bal) < 0.0005 or (pid and pid in own):
            continue
        pname = r["partner_id"][1] if isinstance(r.get("partner_id"), (list, tuple)) else ""
        who = [e for e in emps if not e.get("prev") and _same_person(e["name"], pname)] if pname else []
        if len(who) == 1:
            who[0]["prev"] = bal
            who[0]["prev_from"] = pname
            who[0]["prev_pid"] = pid   # the reversal line must go back to the contact the balance is on
        else:
            left.append({"partner": pname or "(no partner)", "balance": bal})
    return left


LEAVE_RX = r"leave salar|leave pay|annual leave|vacation|leave provision|إجاز"
_ANNUAL_RX = r"annual|paid time off|vacation|سنوي|اعتيادي"
_NOT_ANNUAL_RX = r"unpaid|sick|maternity|paternity|parental|compassion|bereave|hajj|study|بدون|مرض|أمومة|وضع|حج"


def _company_country(c: OdooClient) -> str:
    try:
        co = c.read("res.company", [c.company_id], ["country_id"])[0]
        if not co.get("country_id"):
            return ""
        return c.read("res.country", [co["country_id"][0]], ["code"])[0].get("code") or ""
    except Exception:  # noqa: BLE001
        return ""


def annual_leave(c: OdooClient, emp_ids: list[int], as_of: str) -> dict:
    """Annual leave per employee from Odoo Time Off, up to the as-of date: days taken (approved leaves of the annual
    leave type(s); a leave running past the date counts in part) and days allocated (approved allocations), if the
    company uses allocations. Types: names like Annual / Paid Time Off / Vacation, never unpaid or sick leave."""
    out = {"types": [], "taken": {}, "alloc": None}
    if not emp_ids:
        return out
    try:
        types = [t for t in c.search_read("hr.leave.type", [], ["name"], limit=500)
                 if re.search(_ANNUAL_RX, t["name"] or "", re.I) and not re.search(_NOT_ANNUAL_RX, t["name"] or "", re.I)]
    except Exception:  # noqa: BLE001  (Time Off app not installed)
        return out
    if not types:
        return out
    tids = [t["id"] for t in types]
    out["types"] = [t["name"] for t in types]
    end = date.fromisoformat(as_of)
    lv = c.search_read("hr.leave", [["employee_id", "in", emp_ids], ["state", "=", "validate"],
                                    ["holiday_status_id", "in", tids], ["request_date_from", "<=", as_of]],
                       ["employee_id", "number_of_days", "request_date_from", "request_date_to"], limit=50000)
    for l in lv:
        d1, d2 = date.fromisoformat(l["request_date_from"]), date.fromisoformat(l["request_date_to"])
        days = l["number_of_days"] or 0
        if d2 > end:  # leave runs past the as-of date: count the part before it
            days = days * ((end - d1).days + 1) / ((d2 - d1).days + 1)
        eid = l["employee_id"][0]
        out["taken"][eid] = out["taken"].get(eid, 0.0) + days
    try:
        al = c.search_read("hr.leave.allocation", [["employee_id", "in", emp_ids], ["state", "=", "validate"],
                                                   ["holiday_status_id", "in", tids], ["date_from", "<=", as_of]],
                           ["employee_id", "number_of_days"], limit=50000)
    except Exception:  # noqa: BLE001
        al = []
    if al:
        out["alloc"] = {}
        for a in al:
            eid = a["employee_id"][0] if a.get("employee_id") else 0
            out["alloc"][eid] = out["alloc"].get(eid, 0.0) + (a["number_of_days"] or 0)
    return out


def _leave_provision(c: OdooClient, accs: list[dict], emps: list[dict], as_of: str, leave_account: str) -> dict:
    """Last leave salary provision per employee: their balance on the leave provision account up to the as-of date.
    The account is found by itself (a liability named leave salary / leave pay / annual leave / vacation) unless
    chosen."""
    label = lambda a: f'{a["code"]} {a["name"]}'  # noqa: E731
    code = (leave_account or "").split(" ")[0].strip()
    detected = False
    if code:
        prov = next((a for a in accs if a["code"] == code), None)
    else:
        cands = [a for a in accs if re.search(LEAVE_RX, a["name"], re.I) and a["account_type"].startswith("liability")
                 and not re.search(eosi.EOS_RX, a["name"], re.I)]
        if len(cands) > 1:
            bal = {_key(r["account_id"]): r["balance"] for r in c.group_totals(
                ML, _posted(c) + [["account_id", "in", [a["id"] for a in cands]], ["date", "<=", as_of]],
                ["account_id"], ["balance"])}
            cands.sort(key=lambda a: -abs(bal.get(a["id"], 0.0)))
        prov, detected = (cands[0] if cands else None), bool(cands)
    exp = next((a for a in accs if re.search(LEAVE_RX, a["name"], re.I) and a["account_type"].startswith("expense")
                and not re.search(eosi.EOS_RX, a["name"], re.I)), None)
    if not prov:
        return {"missing": True, "asked": leave_account or ""}
    rows = c.group_totals(ML, _posted(c) + [["account_id", "=", prov["id"]], ["date", "<=", as_of]],
                          ["partner_id"], ["balance"])
    by_p = {_key(r.get("partner_id")): -(r.get("balance") or 0.0) for r in rows}
    split = any(k for k, v in by_p.items() if k and abs(v) > 0.0005)
    own = {e.get("partner_id") for e in emps if e.get("partner_id")}
    for e in emps:
        e["lprev"] = by_p.get(e.get("partner_id") or -1, 0.0) if split else 0.0
    names = {_key(r.get("partner_id")): (r["partner_id"][1] if isinstance(r.get("partner_id"), (list, tuple)) else "")
             for r in rows}
    left = [{"partner": names.get(k) or "(no partner)", "balance": v} for k, v in by_p.items()
            if split and abs(v) >= 0.0005 and k not in own]
    return {"total": sum(by_p.values()), "split": split, "account": prov["code"], "account_label": label(prov),
            "detected": detected, "expense_label": label(exp) if exp else "", "date": as_of, "unmatched": left}


def eosi_employees(c: OdooClient, as_of: str, provision_account: str = "", leave_account: str = "") -> dict:
    emps = eosi.employees_from_odoo(c, as_of)
    accs = c.search_read("account.account", c.company_domain("account.account"), ["code", "name", "account_type"],
                         limit=10000)
    label = lambda a: f'{a["code"]} {a["name"]}'  # noqa: E731
    code = (provision_account or "").split(" ")[0].strip()
    prov, detected = None, False
    if code:
        prov = next((a for a in accs if a["code"] == code), None)
    else:
        # Not chosen yet: find the end-of-service provision account like the eosi_provision tool (a liability
        # whose name says indemnity / end of service / EOS / gratuity); with several, the one with a balance.
        cands = [a for a in accs if re.search(eosi.EOS_RX, a["name"], re.I) and a["account_type"].startswith("liability")]
        if len(cands) > 1:
            bal = {_key(r["account_id"]): r["balance"] for r in c.group_totals(
                ML, _posted(c) + [["account_id", "in", [a["id"] for a in cands]], ["date", "<=", as_of]],
                ["account_id"], ["balance"])}
            cands.sort(key=lambda a: -abs(bal.get(a["id"], 0.0)))
        prov, detected = (cands[0] if cands else None), bool(cands)
    exp = next((a for a in accs if re.search(eosi.EOS_RX, a["name"], re.I) and a["account_type"].startswith("expense")), None)
    info = {"missing": True, "asked": provision_account or ""}
    if prov:  # same rule as the eosi_provision tool: each employee's balance on the account up to the as-of date
        total, split = eosi.previous_provision(c, prov["id"], emps, as_of)
        info = {"total": total, "split": split, "account": prov["code"], "account_label": label(prov),
                "detected": detected, "expense_label": label(exp) if exp else "", "date": as_of, "unmatched": []}
        if split:
            info["unmatched"] = _match_provision_by_name(c, prov["id"], emps, as_of)
    for e in emps:
        if e.get("prev") is None:
            e["prev"] = 0.0
    # UAE: annual leave taken / allocated in Time Off and the last leave salary provision (the page ignores them
    # under Kuwait law).
    leave = annual_leave(c, [e["employee_id"] for e in emps if e.get("employee_id")], as_of)
    lprev = _leave_provision(c, accs, emps, as_of, leave_account)
    # pid = the employee's own contact in Odoo, so entry lines never depend on a (possibly duplicated) name.
    return {"employees": [{**{k: e[k] for k in ("code", "name", "join", "basic", "allow", "unpaid", "paid", "prev", "plus1")},
                           "pid": e.get("partner_id"), "prev_from": e.get("prev_from", ""), "prev_pid": e.get("prev_pid"),
                           "ltaken": round(leave["taken"].get(e.get("employee_id"), 0.0), 4),
                           "lalloc": (round(leave["alloc"].get(e.get("employee_id"), 0.0), 4) if leave["alloc"] is not None else ""),
                           "lprev": e.get("lprev", 0.0)} for e in emps],
            "previous": info, "leave_previous": lprev, "leave_types": leave["types"],
            "leave_allocations": leave["alloc"] is not None, "country": _company_country(c)}
