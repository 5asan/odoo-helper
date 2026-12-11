"""Download Odoo's own financial reports (Enterprise `account.report`): Trial Balance, P&L,
Balance Sheet, General Ledger, Partner Ledger, Aged Receivable/Payable, Tax report...

Odoo builds the file itself, so figures are exactly what the user sees in Odoo.
"""

from __future__ import annotations

import base64
import io
import zipfile
from pathlib import Path
from typing import Any

from .odoo_client import OdooClient, OdooError

EN = {"lang": "en_US"}


def list_reports(c: OdooClient) -> list[dict]:
    try:
        reps = c.search_read("account.report", [["root_report_id", "=", False]], ["name"], limit=200)
    except OdooError as e:
        raise OdooError("Odoo's financial reports are not available in this database "
                        f"(they need the Accounting/Enterprise app). Details: {e}") from None
    return [{"id": r["id"], "name": r["name"]} for r in reps]


def find_report(c: OdooClient, report: str | int) -> dict:
    reps = list_reports(c)
    if isinstance(report, int) or str(report).strip().isdigit():
        hit = [r for r in reps if r["id"] == int(report)]
    else:
        s = str(report).strip().lower()
        aliases = {"tb": "trial balance", "p&l": "profit and loss", "pl": "profit and loss",
                   "income statement": "profit and loss", "bs": "balance sheet", "gl": "general ledger",
                   "ar aging": "aged receivable", "ap aging": "aged payable", "vat": "tax report",
                   "tax": "tax report"}
        s = aliases.get(s, s)
        hit = [r for r in reps if r["name"].lower() == s] or [r for r in reps if s in r["name"].lower()]
    if len(hit) != 1:
        names = ", ".join(r["name"] for r in reps)
        raise OdooError(f"Report {report!r} not found or ambiguous. Available reports: {names}")
    return hit[0]


def _to_bytes(content: Any) -> bytes:
    if isinstance(content, bytes):
        return content
    if hasattr(content, "data"):  # xmlrpc Binary
        return content.data
    s = str(content)
    if s.startswith(("PK", "%PDF")):  # raw bytes that Odoo sent as text
        return s.encode("latin-1")
    return base64.b64decode(s)


def export_report(c: OdooClient, report: str | int, date_from: str, date_to: str, file_format: str,
                  out_dir: Path, unfold_all: bool = True, extra_options: dict | None = None) -> dict:
    rep = find_report(c, report)
    cid = c.company_id
    prev: dict[str, Any] = {
        "date": {"date_from": date_from or date_to, "date_to": date_to, "mode": "range", "filter": "custom"},
        "unfold_all": unfold_all,
    }
    prev.update(extra_options or {})
    opts = c.call_json("account.report", "get_options", ids=[rep["id"]], companies=[cid],
                       previous_options=prev, context=EN)
    fmt = "pdf" if file_format.lower() == "pdf" else "xlsx"
    res = c.call_json("account.report", f"export_to_{fmt}", ids=[rep["id"]], companies=[cid],
                      options=opts, context=EN)
    data = _to_bytes(res.get("file_content"))
    if fmt == "xlsx":
        zipfile.ZipFile(io.BytesIO(data)).testzip()  # raises if the file is damaged
    d = opts.get("date") or {}
    safe = "".join(ch if ch.isalnum() else "_" for ch in c.company_name)[:40]
    period = f"{d.get('date_from')}_{d.get('date_to')}" if d.get("mode") == "range" else f"{d.get('date_to')}"
    name = f"{rep['name'].replace(' ', '_')}_{safe}_{period}.{fmt}"
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / name
    path.write_bytes(data)
    return {"report": rep["name"], "company": c.company_name, "period": d.get("string"),
            "date_from": d.get("date_from") if d.get("mode") == "range" else None, "date_to": d.get("date_to"),
            "file": str(path), "size_kb": round(len(data) / 1024, 1)}
