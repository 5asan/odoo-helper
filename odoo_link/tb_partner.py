"""Trial Balance by Partner (port of the Odoo Helper "Audit > TB by Partner" tool), read straight from Odoo.

Same rules as Odoo's Trial Balance, but every account is split per partner:
- balance-sheet accounts: opening = all posted lines before the period start
- income/expense accounts: opening = only this fiscal year before the period start;
  earlier years' P&L goes to the equity_unaffected account (no partner)
Account groups (account.group) are shown with subtotals. One sheet per fiscal year,
plus a "Check vs Odoo" sheet that compares every account with Odoo's own Trial Balance export.

Several companies can be combined into the first (primary) company's currency, the way Odoo's own
multi-company Trial Balance does it: every amount of a period is converted at the primary company's
rate on the period's last day; accounts with the same code AND name are merged, an account whose code
exists in both companies with a different name stays on its own line (marked with its company).
"""

from __future__ import annotations

import io
from datetime import date, timedelta
from pathlib import Path

from openpyxl import Workbook, load_workbook

from . import xlsx_style as X
from .odoo_client import OdooClient
from .odoo_reports import _to_bytes, find_report
from .reports import _is_pl, fiscal_year_start

ML = "account.move.line"
NO_PARTNER = "(No partner)"
GREY = X.Font(color="808080")


def company_decimals(c: OdooClient, cid: int) -> int:
    try:
        co = c.read("res.company", [cid], ["currency_id"])[0]
        cur = c.read("res.currency", [co["currency_id"][0]], ["decimal_places"])[0]
        return int(cur["decimal_places"])
    except Exception:  # noqa: BLE001
        return 2


def _key(v):
    return v[0] if isinstance(v, (list, tuple)) and v else (v or 0)


def _sums(c: OdooClient, domain: list) -> dict[tuple[int, int], dict]:
    rows = c.group_totals(ML, domain, ["account_id", "partner_id"], ["debit", "credit", "balance"])
    out: dict[tuple[int, int], dict] = {}
    for r in rows:
        k = (_key(r.get("account_id")), _key(r.get("partner_id")))
        out[k] = r
    return out


def periods(c: OdooClient, date_from: str, date_to: str) -> list[tuple[str, str]]:
    """Split [date_from, date_to] into fiscal years."""
    d1, d2 = date.fromisoformat(date_from), date.fromisoformat(date_to)
    out = []
    while d1 <= d2:
        fy = fiscal_year_start(c, c.company_id, d1)
        nxt = fiscal_year_start(c, c.company_id, date(fy.year + 1, fy.month, fy.day))
        end = min(d2, nxt - timedelta(days=1))
        out.append((d1.isoformat(), end.isoformat()))
        d1 = end + timedelta(days=1)
    return out


def compute(c: OdooClient, date_from: str, date_to: str) -> dict:
    cid = c.company_id
    fy = fiscal_year_start(c, cid, date.fromisoformat(date_from))
    base = [["company_id", "=", cid], ["parent_state", "=", "posted"]]
    a = _sums(c, base + [["date", "<", fy.isoformat()]])
    b = _sums(c, base + [["date", ">=", fy.isoformat()], ["date", "<", date_from]]) \
        if fy < date.fromisoformat(date_from) else {}
    p = _sums(c, base + [["date", ">=", date_from], ["date", "<=", date_to]])

    acc_ids = sorted({k[0] for k in (*a, *b, *p) if k[0]})
    fields = ["code", "name", "account_type"] + (["group_id"] if c.has_field("account.account", "group_id") else [])
    accounts = {x["id"]: x for x in c.read("account.account", acc_ids, fields)} if acc_ids else {}
    und = c.search_read("account.account", c.company_domain("account.account") +
                        [["account_type", "=", "equity_unaffected"]], fields, limit=1)
    und_id = und[0]["id"] if und else -1
    if und and und_id not in accounts:
        accounts[und_id] = und[0]
    elif not und:
        accounts[-1] = {"id": -1, "code": "", "name": "Undistributed Profits/Losses", "account_type": "equity_unaffected"}
    partner_ids = sorted({k[1] for k in (*a, *b, *p) if k[1]})
    pnames = {x["id"]: x["name"] for x in c.read("res.partner", partner_ids, ["name"])} if partner_ids else {}

    cells: dict[tuple[int, int], dict] = {}

    def cell(k):
        return cells.setdefault(k, {"opening": 0.0, "debit": 0.0, "credit": 0.0})

    for k, r in a.items():
        if _is_pl(accounts.get(k[0], {}).get("account_type")):
            cell((und_id, 0))["opening"] += r["balance"]
        else:
            cell(k)["opening"] += r["balance"]
    for k, r in b.items():
        cell(k)["opening"] += r["balance"]
    for k, r in p.items():
        cell(k)["debit"] += r["debit"]
        cell(k)["credit"] += r["credit"]

    dec = company_decimals(c, cid)
    eps = 0.5 * 10 ** -dec
    by_acc: dict[int, dict] = {}
    for (aid, pid), v in cells.items():
        v["closing"] = v["opening"] + v["debit"] - v["credit"]
        if all(abs(v[x]) < eps for x in ("opening", "debit", "credit", "closing")):
            continue
        acc = accounts[aid]
        row = by_acc.setdefault(aid, {"id": aid, "code": acc.get("code") or "", "name": acc.get("name") or "",
                                      "type": acc.get("account_type"), "group_id": _key(acc.get("group_id")),
                                      "opening": 0.0, "debit": 0.0, "credit": 0.0, "closing": 0.0, "partners": []})
        for x in ("opening", "debit", "credit", "closing"):
            row[x] += v[x]
        row["partners"].append({"pid": pid, "name": pnames.get(pid, NO_PARTNER) if pid else NO_PARTNER, **v})
    for row in by_acc.values():
        row["partners"].sort(key=lambda r: (r["name"] == NO_PARTNER, r["name"].lower()))
    accs = sorted(by_acc.values(), key=lambda r: (r["code"] == "", r["code"]))
    tot = {x: sum(r[x] for r in accs) for x in ("opening", "debit", "credit", "closing")}
    balanced = abs(tot["opening"]) < eps * 2 and abs(tot["closing"]) < eps * 2 and abs(tot["debit"] - tot["credit"]) < eps * 2
    return {"date_from": date_from, "date_to": date_to, "accounts": accs, "totals": tot, "balanced": balanced,
            "decimals": dec}


def load_groups(c: OdooClient) -> dict[int, dict]:
    try:
        gs = c.search_read("account.group", c.company_domain("account.group"),
                           ["name", "code_prefix_start", "code_prefix_end", "parent_id"], limit=2000)
    except Exception:  # noqa: BLE001
        return {}
    return {g["id"]: {"id": g["id"], "name": g["name"], "start": g.get("code_prefix_start") or "",
                      "end": g.get("code_prefix_end") or "", "parent": _key(g.get("parent_id"))} for g in gs}


def _group_path(gid: int, groups: dict) -> list[int]:
    path, seen = [], set()
    while gid and gid in groups and gid not in seen:
        seen.add(gid)
        path.insert(0, gid)
        gid = groups[gid]["parent"]
    return path


def odoo_tb_by_account(c: OdooClient, date_from: str, date_to: str,
                       companies: list[int] | None = None) -> dict[str, dict]:
    """Odoo's own Trial Balance (exported by Odoo) per account code, for the check sheet.
    Several companies: Odoo's combined report (in the first company's currency); a code used by
    two companies' accounts is added up."""
    companies = companies or [c.company_id]
    rep = find_report(c, "Trial Balance")
    prev = {"date": {"date_from": date_from, "date_to": date_to, "mode": "range", "filter": "custom"},
            "unfold_all": True}  # folded, Odoo shows only group totals
    opts = c.call_json("account.report", "get_options", ids=[rep["id"]], companies=companies,
                       previous_options=prev, context={"lang": "en_US"})
    res = c.call_json("account.report", "export_to_xlsx", ids=[rep["id"]], companies=companies,
                      options=opts, context={"lang": "en_US"})
    ws = load_workbook(io.BytesIO(_to_bytes(res["file_content"])), data_only=True).active
    out = {}
    for r in ws.iter_rows(values_only=True):
        if not r or not r[0] or not str(r[0]).strip()[:1].isdigit():
            continue
        nums = [float(v or 0) for v in r[2:]]
        if len(nums) < 4:
            continue
        mid = nums[2:-2]
        row = {"opening": nums[0] - nums[1], "debit": sum(mid[0::2]), "credit": sum(mid[1::2]),
               "closing": nums[-2] - nums[-1]}
        code = str(r[0]).strip()
        if code in out:
            for x in row:
                out[code][x] += row[x]
        else:
            out[code] = {**row, "name": r[1]}
    return out


def _rate(c: OdooClient, currency_id: int, company_id: int, on_date: str) -> float:
    """Currency rate as Odoo picks it: the company's own latest rate on or before the date, else the
    shared one; with no rate before the date, the oldest rate; with none at all, 1."""
    base = [["currency_id", "=", currency_id]]
    for when, order in (([["name", "<=", on_date]], "name desc"), ([], "name asc")):
        for comp in (company_id, False):
            r = c.search_read("res.currency.rate", base + [["company_id", "=", comp]] + when, ["rate"],
                              limit=1, order=order)
            if r and r[0]["rate"]:
                return float(r[0]["rate"])
    return 1.0


def conversion(c: OdooClient, from_company: int, to_company: int, on_date: str) -> tuple[float, str, str]:
    """Factor that turns amounts in from_company's currency into to_company's currency on a date
    (to_company's rates, like Odoo's multi-company reports). Returns (factor, from_cur, to_cur)."""
    cur = {x["id"]: x["currency_id"] for x in c.read("res.company", [from_company, to_company], ["currency_id"])}
    f, t = cur[from_company], cur[to_company]
    if f[0] == t[0]:
        return 1.0, f[1], t[1]
    return _rate(c, t[0], to_company, on_date) / _rate(c, f[0], to_company, on_date), f[1], t[1]


def _scale(year: dict, f: float) -> dict:
    if f == 1.0:
        return year
    keys = ("opening", "debit", "credit", "closing")
    accs = []
    for a in year["accounts"]:
        b = {**a, **{x: a[x] * f for x in keys},
             "partners": [{**p, **{x: p[x] * f for x in keys}} for p in a["partners"]]}
        accs.append(b)
    return {**year, "accounts": accs}


def _group_key(g: dict) -> tuple:
    return (g["start"], g["end"], g["name"].strip().lower())


def _merge(parts: list[tuple[int, str, list[dict], dict]], primary_groups: dict, dec: int) -> list[dict]:
    """Merge per-company years (already converted) into one list of years. parts: (company id, label,
    years, account groups), primary company first. Same code + same name = one account."""
    keys = ("opening", "debit", "credit", "closing")
    eps = 0.5 * 10 ** -dec
    pg_by_key = {_group_key(g): gid for gid, g in primary_groups.items()}
    merged = []
    for i in range(len(parts[0][2])):
        names_by_code: dict[str, set] = {}
        for _cid, _label, years, _groups in parts:
            for a in years[i]["accounts"]:
                names_by_code.setdefault(a["code"], set()).add(a["name"].strip().lower())
        accs: dict[tuple, dict] = {}
        for k, (_cid, label, years, groups) in enumerate(parts):
            for a in years[i]["accounts"]:
                key = (a["code"], a["name"].strip().lower())
                if key not in accs:
                    gid = a["group_id"]
                    if k:  # map the other company's group to the primary company's same group
                        gid = pg_by_key.get(_group_key(groups[gid])) if gid in groups else 0
                    name = a["name"] if len(names_by_code[a["code"]]) == 1 else f'{a["name"]} [{label}]'
                    accs[key] = {**a, "name": name, "group_id": gid or 0, "partners": [], **{x: 0.0 for x in keys}}
                row = accs[key]
                for x in keys:
                    row[x] += a[x]
                by_pid = {p["pid"]: p for p in row["partners"]}
                for p in a["partners"]:
                    if p["pid"] in by_pid:
                        for x in keys:
                            by_pid[p["pid"]][x] += p[x]
                    else:
                        row["partners"].append(dict(p))
                        by_pid[p["pid"]] = row["partners"][-1]
        for row in accs.values():
            row["partners"] = [p for p in row["partners"] if any(abs(p[x]) >= eps for x in keys)]
            row["partners"].sort(key=lambda r: (r["name"] == NO_PARTNER, r["name"].lower()))
        lst = sorted(accs.values(), key=lambda r: (r["code"] == "", r["code"], r["name"]))
        tot = {x: sum(r[x] for r in lst) for x in keys}
        y0 = parts[0][2][i]
        merged.append({"date_from": y0["date_from"], "date_to": y0["date_to"], "accounts": lst, "totals": tot,
                       "balanced": abs(tot["opening"]) < eps * 2 and abs(tot["closing"]) < eps * 2
                       and abs(tot["debit"] - tot["credit"]) < eps * 2, "decimals": dec})
    return merged


def cash_account_codes(c: OdooClient) -> list[str]:
    """Bank and cash accounts of the active company (default for "total only" accounts)."""
    return [a["code"] for a in c.search_read("account.account", c.company_domain("account.account") +
                                             [["account_type", "=", "asset_cash"]], ["code"], limit=1000)]


def build(c: OdooClient, date_from: str, date_to: str, out_dir: Path, check_vs_odoo: bool = True,
          combine_with: list | None = None, total_only: list | None = None) -> dict:
    """combine_with: other companies to add in, converted to the active (primary) company's currency.
    total_only: account codes shown as one total line without partner rows (None = bank and cash accounts)."""
    primary = c.company_id
    summary = set(str(x).split(" ")[0] for x in total_only) if total_only is not None else set(cash_account_codes(c))
    groups = load_groups(c)
    pers = periods(c, date_from, date_to)
    years = [compute(c, f, t) for f, t in pers]
    dec = years[0]["decimals"] if years else 2
    others: list[int] = []
    for x in combine_with or []:
        cid = c.find_company(x)
        if cid != primary and cid not in others:
            others.append(cid)
    companies = [primary, *others]
    title = c.company_name
    notes: dict[str, str] = {}
    rates_used = []
    if others:
        def label(cid):
            return c.companies.get(cid, str(cid))
        parts = [(primary, label(primary), years, groups)]
        try:
            for cid in others:
                c.set_company(cid)
                if total_only is None:   # the other companies' bank and cash accounts too
                    summary |= set(cash_account_codes(c))
                g = load_groups(c)
                ys = []
                for f, t in pers:
                    fac, fcur, tcur = conversion(c, cid, primary, t)
                    ys.append(_scale(compute(c, f, t), fac))
                    if fcur != tcur:
                        rates_used.append({"company": label(cid), "period_end": t, "from": fcur, "to": tcur,
                                           "rate": round(fac, 8)})
                        notes[t] = notes.get(t, "") + \
                            f"  ·  {fcur} → {tcur} at {fac:.6f} (rate on {t[8:10]}/{t[5:7]}/{t[:4]})"
                parts.append((cid, label(cid), ys, g))
        finally:
            c.set_company(primary)
        years = _merge(parts, groups, dec)
        cur = c.read("res.company", [primary], ["currency_id"])[0]["currency_id"][1]
        title = "Combined: " + " + ".join(p[1] for p in parts) + f"  (in {cur})"
    eps = 10 ** -dec
    # Combined: Odoo converts and rounds every journal line, we convert the totals, so an account can
    # differ by a few fils; up to half a unit of currency is reported as "OK (rounding)".
    round_tol = 0.5 if rates_used else eps
    checks = []
    if check_vs_odoo:
        for y in years:
            try:
                odoo_tb = odoo_tb_by_account(c, y["date_from"], y["date_to"], companies)
            except Exception as e:  # noqa: BLE001
                checks.append({"period": f'{y["date_from"]} - {y["date_to"]}', "error": str(e)})
                continue
            ours: dict[str, dict] = {}  # per code (two companies' accounts can share a code)
            for a in y["accounts"]:
                if not a["code"]:
                    continue
                if a["code"] in ours:
                    for x in ("opening", "debit", "credit", "closing"):
                        ours[a["code"]][x] += a[x]
                else:
                    ours[a["code"]] = {k: a[k] for k in ("name", "opening", "debit", "credit", "closing")}
            for code in sorted(set(ours) | set(odoo_tb)):
                o, m = odoo_tb.get(code, {}), ours.get(code, {})
                diffs = {x: round(m.get(x, 0.0) - o.get(x, 0.0), dec) for x in ("opening", "debit", "credit", "closing")}
                checks.append({"period": f'{y["date_from"]} - {y["date_to"]}', "code": code,
                               "name": m.get("name") or o.get("name") or "", "ours": m, "odoo": o, "diffs": diffs,
                               "ok": all(abs(v) <= round_tol for v in diffs.values()),
                               "rounding": any(abs(v) > eps for v in diffs.values())})

    wb = Workbook()
    wb.remove(wb.active)
    nf = X.num_format(dec)
    for y in years:
        _write_year(wb, title, y, groups, nf, notes.get(y["date_to"], ""), summary)
    if check_vs_odoo:
        _write_check(wb, checks, nf)
    stem = X.safe_name(c.company_name) if not others else \
        "Combined-" + "+".join(X.safe_name(c.companies.get(x, str(x)), 45) for x in companies)
    name = f"TB-by-Partner-{stem}-{date_from[:4]}-{date_to[:4]}.xlsx"
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / name
    wb.save(path)
    bad = [ch for ch in checks if "error" in ch or not ch.get("ok")]
    max_round = max([abs(v) for ch in checks if ch.get("ok") for v in ch["diffs"].values()] or [0])
    return {
        "company": title, "file": str(path),
        "total_only_accounts": sorted(summary),
        **({"conversion": rates_used} if rates_used else {}),
        "periods": [{"from": y["date_from"], "to": y["date_to"], "accounts": len(y["accounts"]),
                     "partner_rows": sum(len(a["partners"]) for a in y["accounts"]),
                     "balanced": y["balanced"], "totals": {k: round(v, dec) for k, v in y["totals"].items()}}
                    for y in years],
        "check_vs_odoo": ("skipped" if not check_vs_odoo else
                          ("all accounts agree with Odoo's Trial Balance" +
                           (f" (largest difference {max_round:.{dec}f}: Odoo rounds every converted line)"
                            if max_round > eps else "")) if not bad else
                          [{k: v for k, v in ch.items() if k in ("period", "code", "name", "diffs", "error")}
                           for ch in bad[:30]]),
    }


def _write_year(wb: Workbook, company: str, y: dict, groups: dict, nf: str, note: str = "",
                total_only: set | None = None) -> None:
    ws = wb.create_sheet(y["date_to"][:4] if y["date_from"][:4] == y["date_to"][:4] else
                         f'{y["date_from"]}_{y["date_to"]}'[:31])
    d = lambda s: f"{s[8:10]}/{s[5:7]}/{s[:4]}"  # noqa: E731
    ws.append(["Trial Balance by Partner"])
    ws["A1"].font = X.TITLE
    ws.append([company])
    ws.append([f'Period: {d(y["date_from"])} – {d(y["date_to"])}  (posted entries){note}'])
    ws.append(["", "", "", "Opening balance", "", f'Movement {y["date_to"][:4]}', "", "Closing balance", ""])
    for col in (4, 6, 8):
        ws.merge_cells(start_row=4, start_column=col, end_row=4, end_column=col + 1)
    X.style_row(ws, 4, 9, fill=X.FILL_G0, font=X.BOLD)
    X.header_row(ws, 5, ["Code", "Account", "Partner", "Debit", "Credit", "Debit", "Credit", "Debit", "Credit"])
    ws.freeze_panes = "D6"

    def vals(v):
        o, cl = round(v["opening"], 6), round(v["closing"], 6)
        return [max(o, 0), max(-o, 0), v["debit"], v["credit"], max(cl, 0), max(-cl, 0)]

    def put(cells, font=None, fill=None, level=0):
        ws.append(cells)
        r = ws.max_row
        for col in range(4, 10):
            ws.cell(row=r, column=col).number_format = nf
        if font or fill:
            X.style_row(ws, r, 9, fill=fill, font=font)
        if level:
            ws.row_dimensions[r].outline_level = level
        return r

    # group subtotals
    gsum: dict[int, dict] = {}
    for a in y["accounts"]:
        for gid in _group_path(a["group_id"], groups):
            s = gsum.setdefault(gid, {"opening": 0.0, "debit": 0.0, "credit": 0.0, "closing": 0.0})
            for x in s:
                s[x] += a[x]
    shown: list[int] = []
    for a in y["accounts"]:
        path = _group_path(a["group_id"], groups) if groups else []
        if groups and not path:
            path = [-1]
            gsum.setdefault(-1, {"opening": 0.0, "debit": 0.0, "credit": 0.0, "closing": 0.0})
        for depth, gid in enumerate(path):
            if depth < len(shown) and shown[depth] == gid:
                continue
            shown[depth:] = [gid]
            if gid == -1:
                label = "(No Group)"
                s = {x: sum(z[x] for z in y["accounts"] if not _group_path(z["group_id"], groups))
                     for x in ("opening", "debit", "credit", "closing")}
            else:
                g = groups[gid]
                rng = g["start"] if g["start"] == g["end"] else f'{g["start"]}-{g["end"]}'
                label, s = f'{rng} {g["name"]}', gsum[gid]
            put(["  " * depth + label, "", "", *vals(s)], font=X.BOLD, fill=X.FILL_G0 if depth == 0 else X.FILL_G1)
        put([a["code"], a["name"], "", *vals(a)], font=X.BOLD, fill=X.FILL_ACC)
        for p in ([] if a["code"] in (total_only or set()) else a["partners"]):   # total-only accounts: no partner rows
            # Code and account repeated on every partner row (grey), so a filter or a pivot keeps them together.
            r = put([a["code"], a["name"], p["name"], *vals(p)], level=1)
            for col in (1, 2):
                ws.cell(row=r, column=col).font = GREY
            if p["name"] == NO_PARTNER:
                ws.cell(row=r, column=3).font = X.GREY_ITALIC
    r = put(["", "Total", "", *vals(y["totals"])], font=X.BOLD, fill=X.FILL_TOTAL)
    X.style_row(ws, r, 9, border=X.DOUBLE_BOTTOM)
    ws.auto_filter.ref = f"A5:I{r - 1}"
    ws.sheet_properties.outlinePr.summaryBelow = False
    X.widths(ws, [12, 46, 40, 15, 15, 15, 15, 15, 15])


def _write_check(wb: Workbook, checks: list[dict], nf: str) -> None:
    ws = wb.create_sheet("Check vs Odoo")
    ws.append(["Check: this file vs Odoo's own Trial Balance report (per account)"])
    ws["A1"].font = X.TITLE
    X.header_row(ws, 2, ["Period", "Code", "Account", "Opening (ours)", "Opening (Odoo)", "Debit (ours)",
                         "Debit (Odoo)", "Credit (ours)", "Credit (Odoo)", "Closing (ours)", "Closing (Odoo)", "Result"])
    for ch in checks:
        if "error" in ch:
            ws.append([ch["period"], "", f'Could not read Odoo\'s report: {ch["error"]}'])
            continue
        m, o = ch["ours"], ch["odoo"]
        ws.append([ch["period"], ch["code"], ch["name"], m.get("opening", 0), o.get("opening", 0), m.get("debit", 0),
                   o.get("debit", 0), m.get("credit", 0), o.get("credit", 0), m.get("closing", 0),
                   o.get("closing", 0), ("OK (rounding)" if ch.get("rounding") else "OK") if ch["ok"] else "DIFFERENT"])
        r = ws.max_row
        for col in range(4, 12):
            ws.cell(row=r, column=col).number_format = nf
        ws.cell(row=r, column=12).fill = X.FILL_OK if ch["ok"] else X.FILL_BAD
    X.widths(ws, [24, 12, 40, 15, 15, 15, 15, 15, 15, 15, 15, 12])
    ws.freeze_panes = "D3"
