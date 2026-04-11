"""
Create the VistaDetail.xlsm workbook scaffold via openpyxl.

This creates the five tabs with headers, formatting, and placeholder buttons
(as shapes with labels — actual button macros require xlwings or VBA which
must be wired separately).

Run once:
    python -m vistadetail.workbook.create_workbook
"""

from __future__ import annotations

import os
from openpyxl import Workbook
from openpyxl.styles import (
    Alignment, Border, Font, PatternFill, Side
)
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation

# ---------------------------------------------------------------------------
# Colours
# ---------------------------------------------------------------------------

BLUE_DARK   = "1F3864"   # header background
BLUE_MID    = "2E75B6"   # section fills
BLUE_LIGHT  = "D6E4F0"   # alternating row fill
ORANGE      = "F4B942"   # button / accent
WHITE       = "FFFFFF"
GREY_LIGHT  = "F2F2F2"
YELLOW_PALE = "FFFFC0"   # AI notes
ORANGE_PALE = "FFE0C0"   # warnings

WORKBOOK_PATH = os.path.join(
    os.path.dirname(__file__), "..", "..", "VistaDetail.xlsx"
)


def _header_font(size: int = 11, white: bool = True) -> Font:
    return Font(name="Calibri", size=size, bold=True,
                color=WHITE if white else "000000")


def _cell_font(size: int = 10, bold: bool = False) -> Font:
    return Font(name="Calibri", size=size, bold=bold)


def _fill(hex_colour: str) -> PatternFill:
    return PatternFill("solid", fgColor=hex_colour)


def _thin_border() -> Border:
    s = Side(style="thin", color="CCCCCC")
    return Border(left=s, right=s, top=s, bottom=s)


def _centre() -> Alignment:
    return Alignment(horizontal="center", vertical="center", wrap_text=True)


def _left() -> Alignment:
    return Alignment(horizontal="left", vertical="center", wrap_text=False)


# ---------------------------------------------------------------------------
# Tab builders
# ---------------------------------------------------------------------------

def _build_dashboard(ws) -> None:
    ws.title = "Dashboard"
    ws.sheet_view.showGridLines = False
    ws.column_dimensions["A"].width = 22
    ws.column_dimensions["B"].width = 32
    ws.column_dimensions["C"].width = 20
    ws.column_dimensions["D"].width = 20
    ws.row_dimensions[1].height = 36

    # Title banner
    ws.merge_cells("A1:D1")
    c = ws["A1"]
    c.value = "VISTA REBAR DETAIL TOOL"
    c.font = Font(name="Calibri", size=16, bold=True, color=WHITE)
    c.fill = _fill(BLUE_DARK)
    c.alignment = _centre()

    # Import template names here so dropdown is always in sync
    from vistadetail.engine.templates import TEMPLATE_NAMES

    # Fields
    fields = [
        (3, "Structure Type:", TEMPLATE_NAMES[0]),
        (4, "Project No:",     ""),
        (5, "Drawn By:",       ""),
    ]
    for row, label, default in fields:
        ws.row_dimensions[row].height = 22
        label_cell = ws.cell(row=row, column=1, value=label)
        label_cell.font = _cell_font(bold=True)
        label_cell.fill = _fill(GREY_LIGHT)
        label_cell.border = _thin_border()
        label_cell.alignment = _left()

        val_cell = ws.cell(row=row, column=2, value=default)
        val_cell.font = _cell_font()
        val_cell.border = _thin_border()
        val_cell.alignment = _left()

    # ── Template dropdown on B3 ──────────────────────────────────────────
    # Excel data validation list — shows native dropdown arrow in B3
    template_list = ",".join(TEMPLATE_NAMES)
    dv = DataValidation(
        type="list",
        formula1=f'"{template_list}"',
        allow_blank=False,
        showDropDown=False,   # False = show the arrow (openpyxl naming is inverted)
        showErrorMessage=True,
        errorTitle="Invalid Template",
        error="Please select a template from the dropdown list.",
    )
    dv.sqref = "B3"
    ws.add_data_validation(dv)

    # Visual cue: dropdown arrow hint in C3
    hint = ws.cell(row=3, column=3, value="← pick template, then click Refresh Inputs")
    hint.font = Font(name="Calibri", size=9, italic=True, color="888888")

    # Button row: Generate | Refresh Inputs | Clear | Export
    btn_data = [
        (7, 1, "GENERATE DRAFT",  ORANGE),
        (7, 2, "REFRESH INPUTS",  BLUE_MID),
        (7, 3, "CLEAR",           BLUE_MID),
        (7, 4, "EXPORT TO CSV",   BLUE_MID),
    ]
    for row, col, label, colour in btn_data:
        c = ws.cell(row=row, column=col, value=label)
        c.font = Font(name="Calibri", size=10, bold=True, color=WHITE)
        c.fill = _fill(colour)
        c.alignment = _centre()
        c.border = _thin_border()
        ws.row_dimensions[row].height = 26
    ws.column_dimensions["D"].width = 18

    # Status row
    ws.cell(row=9, column=1, value="Status:").font = _cell_font(bold=True)
    ws.cell(row=9, column=2, value="✓ Ready").font = Font(name="Calibri", size=10, color="2E7D32")

    # Confidence row (row 11 — populated at runtime by on_generate)
    ws.cell(row=11, column=1, value="").font = Font(name="Calibri", size=9, italic=True)


def _build_inputs(ws) -> None:
    ws.title = "Inputs"
    ws.sheet_view.showGridLines = False
    ws.column_dimensions["A"].width = 30
    ws.column_dimensions["B"].width = 18
    ws.column_dimensions["C"].width = 20

    # Header
    ws.merge_cells("A1:C1")
    c = ws["A1"]
    c.value = "Required Inputs"
    c.font = _header_font(12)
    c.fill = _fill(BLUE_DARK)
    c.alignment = _centre()
    ws.row_dimensions[1].height = 28

    subheader = ws["A2"]
    subheader.value = "(populated automatically from selected template)"
    subheader.font = Font(name="Calibri", size=9, italic=True, color="888888")
    ws.merge_cells("A2:C2")

    # Placeholder rows for 11 inputs
    from vistadetail.engine.templates import TEMPLATE_REGISTRY, TEMPLATE_NAMES
    tmpl = TEMPLATE_REGISTRY[TEMPLATE_NAMES[0]]
    for i, field in enumerate(tmpl.inputs):
        row = i + 3
        ws.row_dimensions[row].height = 20
        label_cell = ws.cell(row=row, column=1, value=field.label or field.name)
        label_cell.font = _cell_font()
        label_cell.fill = _fill(GREY_LIGHT if i % 2 == 0 else WHITE)
        label_cell.border = _thin_border()
        label_cell.alignment = _left()

        val_cell = ws.cell(row=row, column=2, value=field.default)
        val_cell.font = _cell_font()
        val_cell.border = _thin_border()
        val_cell.alignment = _centre()

        if field.hint:
            hint_cell = ws.cell(row=row, column=3, value=f"  {field.hint}")
            hint_cell.font = Font(name="Calibri", size=9, italic=True, color="888888")


def _build_barlist(ws) -> None:
    ws.title = "BarList"
    ws.sheet_view.showGridLines = False

    headers = ["Mark", "Size", "Qty", "Length", "Shape", "Leg A", "Leg B", "Leg C", "Notes", "Ref", "Review Flag"]
    col_widths = [8, 7, 6, 10, 7, 10, 10, 10, 30, 22, 18]

    for i, (h, w) in enumerate(zip(headers, col_widths), start=1):
        ws.column_dimensions[get_column_letter(i)].width = w
        c = ws.cell(row=1, column=i, value=h)
        c.font = _header_font(10)
        c.fill = _fill(BLUE_DARK)
        c.alignment = _centre()
        c.border = _thin_border()

    ws.row_dimensions[1].height = 20
    ws.freeze_panes = "A2"


def _build_reasoning_log(ws) -> None:
    ws.title = "ReasoningLog"
    ws.sheet_view.showGridLines = False
    ws.column_dimensions["A"].width = 12
    ws.column_dimensions["B"].width = 10
    ws.column_dimensions["C"].width = 90

    headers = ["Timestamp", "Tag", "Message"]
    for i, h in enumerate(headers, start=1):
        c = ws.cell(row=1, column=i, value=h)
        c.font = _header_font(10)
        c.fill = _fill(BLUE_DARK)
        c.alignment = _centre()
        c.border = _thin_border()

    ws.row_dimensions[1].height = 20
    ws.freeze_panes = "A2"


def _build_validation(ws) -> None:
    ws.title = "Validation"
    ws.sheet_view.showGridLines = False
    ws.column_dimensions["A"].width = 16
    ws.column_dimensions["B"].width = 70

    ws.merge_cells("A1:B1")
    c = ws["A1"]
    c.value = "Warnings & Flags"
    c.font = _header_font(12)
    c.fill = _fill(BLUE_DARK)
    c.alignment = _centre()
    ws.row_dimensions[1].height = 28

    headers_row2 = ["Severity", "Message"]
    for i, h in enumerate(headers_row2, start=1):
        c = ws.cell(row=2, column=i, value=h)
        c.font = _cell_font(bold=True)
        c.fill = _fill(GREY_LIGHT)
        c.border = _thin_border()
        c.alignment = _centre()

    ws.freeze_panes = "A3"


def _build_templates_hidden(ws) -> None:
    ws.title = "_Templates"
    ws.sheet_state = "hidden"
    ws["A1"].value = "Template definitions are managed in Python. Do not edit."
    ws["A1"].font = Font(name="Calibri", size=9, italic=True, color="888888")


# ---------------------------------------------------------------------------
# Main build function
# ---------------------------------------------------------------------------

def create_workbook(path: str = WORKBOOK_PATH) -> str:
    """
    Create VistaDetail.xlsx scaffold and return the path.

    NOTE: openpyxl cannot create a valid .xlsm (macro-enabled) file from scratch
    because it cannot embed the required VBA binary project.
    Workflow:
      1. This function creates VistaDetail.xlsx (fully formatted, no macros yet)
      2. Open it in Excel → File → Save As → Excel Macro-Enabled Workbook (.xlsm)
      3. Run: python -m vistadetail.setup_xlwings  (injects VBA RunPython buttons)
    """
    wb = Workbook()

    # Remove default sheet
    default = wb.active
    wb.remove(default)

    # Build tabs in order
    _build_dashboard(wb.create_sheet("Dashboard"))
    _build_inputs(wb.create_sheet("Inputs"))
    _build_barlist(wb.create_sheet("BarList"))
    _build_reasoning_log(wb.create_sheet("ReasoningLog"))
    _build_validation(wb.create_sheet("Validation"))
    _build_templates_hidden(wb.create_sheet("_Templates"))

    # Ensure .xlsx extension (openpyxl only produces valid xlsx)
    if path.endswith(".xlsm"):
        path = path[:-5] + ".xlsx"

    wb.save(path)
    print(f"Workbook created: {path}")
    print("Next steps:")
    print("  1. Open VistaDetail.xlsx in Excel")
    print("  2. File → Save As → Excel Macro-Enabled Workbook (.xlsm)")
    print("  3. python -m vistadetail.setup_xlwings")
    return path


if __name__ == "__main__":
    create_workbook()
