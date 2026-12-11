"""Shared Excel look (same colours as the Odoo Helper website)."""

from __future__ import annotations

from openpyxl.styles import Alignment, Border, Font, PatternFill, Side

BRAND = "714B67"
FILL_BRAND = PatternFill("solid", fgColor=BRAND)
FILL_G0 = PatternFill("solid", fgColor="E4D5E0")
FILL_G1 = PatternFill("solid", fgColor="F3ECF1")
FILL_ACC = PatternFill("solid", fgColor="F2F2F2")
FILL_TOTAL = PatternFill("solid", fgColor="D9D9D9")
FILL_BAD = PatternFill("solid", fgColor="FFC7CE")
FILL_OK = PatternFill("solid", fgColor="E5F4EC")
FILL_WARN = PatternFill("solid", fgColor="FFF2CC")
WHITE_BOLD = Font(bold=True, color="FFFFFF")
BOLD = Font(bold=True)
TITLE = Font(bold=True, size=14, color=BRAND)
GREY_ITALIC = Font(italic=True, color="808080")
DOUBLE_BOTTOM = Border(top=Side(style="thin"), bottom=Side(style="double"))
CENTER = Alignment(horizontal="center", vertical="center")
WRAP = Alignment(wrap_text=True, vertical="top")


def num_format(dec: int = 2) -> str:
    z = "0" * dec
    d = f".{z}" if dec else ""
    return f'#,##0{d};-#,##0{d};"-"'


def header_row(ws, row: int, values: list, start_col: int = 1) -> None:
    for i, v in enumerate(values):
        cell = ws.cell(row=row, column=start_col + i, value=v)
        cell.font, cell.fill, cell.alignment = WHITE_BOLD, FILL_BRAND, CENTER


def style_row(ws, row: int, ncols: int, fill=None, font=None, border=None) -> None:
    for col in range(1, ncols + 1):
        cell = ws.cell(row=row, column=col)
        if fill:
            cell.fill = fill
        if font:
            cell.font = font
        if border:
            cell.border = border


def widths(ws, values: list[float]) -> None:
    from openpyxl.utils import get_column_letter
    for i, w in enumerate(values, 1):
        ws.column_dimensions[get_column_letter(i)].width = w


def safe_name(text: str, n: int = 60) -> str:
    return "".join(ch if ch.isalnum() else "_" for ch in text)[:n].strip("_")
