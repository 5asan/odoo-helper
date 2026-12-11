"""Builds Excel files that Odoo can import (Accounting > Journal Entries > Import).

Columns use Odoo *technical field names*, which work in any UI language
(English, Arabic, ...) and on Odoo 17, 18 and 19.

Layout: the first row of each entry carries the header fields
(journal, date, reference); the following rows only carry journal-item fields.
"""

from __future__ import annotations

from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill

COLUMNS = [
    ("journal_id", "journal"),
    ("date", "date"),
    ("ref", "ref"),
    ("line_ids/account_id", "account"),
    ("line_ids/partner_id", "partner"),
    ("line_ids/name", "label"),
    ("line_ids/debit", "debit"),
    ("line_ids/credit", "credit"),
]


def validate_entries(entries: list[dict]) -> list[str]:
    problems = []
    for i, e in enumerate(entries, 1):
        lines = e.get("lines") or []
        if len(lines) < 2:
            problems.append(f"Entry {i}: needs at least 2 lines.")
        debit = round(sum(float(l.get("debit") or 0) for l in lines), 2)
        credit = round(sum(float(l.get("credit") or 0) for l in lines), 2)
        if debit != credit:
            problems.append(f"Entry {i} ({e.get('ref', '')}): not balanced - debit {debit} vs credit {credit}.")
        for j, l in enumerate(lines, 1):
            if not l.get("account"):
                problems.append(f"Entry {i} line {j}: account is missing.")
            if float(l.get("debit") or 0) and float(l.get("credit") or 0):
                problems.append(f"Entry {i} line {j}: a line cannot have both debit and credit.")
    return problems


def write_journal_entries_xlsx(entries: list[dict], output_path: str) -> str:
    """entries = [{journal, date (YYYY-MM-DD), ref, lines: [{account, partner, label, debit, credit}]}]"""
    problems = validate_entries(entries)
    if problems:
        raise ValueError("\n".join(problems))

    wb = Workbook()
    ws = wb.active
    ws.title = "Journal Entries"
    ws.append([c[0] for c in COLUMNS])
    for cell in ws[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="714B67")

    for e in entries:
        for idx, line in enumerate(e["lines"]):
            head = [e.get("journal", ""), e.get("date", ""), e.get("ref", "")] if idx == 0 else ["", "", ""]
            ws.append(head + [
                str(line.get("account", "")),
                line.get("partner", "") or "",
                line.get("label", "") or e.get("ref", ""),
                float(line.get("debit") or 0),
                float(line.get("credit") or 0),
            ])

    for col, width in zip("ABCDEFGH", (22, 12, 24, 28, 28, 36, 12, 12)):
        ws.column_dimensions[col].width = width

    out = Path(output_path).expanduser()
    if out.suffix.lower() != ".xlsx":
        out = out.with_suffix(".xlsx")
    out.parent.mkdir(parents=True, exist_ok=True)
    wb.save(out)
    return str(out.resolve())
