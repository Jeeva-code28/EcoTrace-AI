"""Universal Excel extraction via OpenPyXL preserving formulas, hidden sheets, and cell coordinates."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import openpyxl

from core.exceptions import ExtractionError

_UNIT_PATTERN = re.compile(
    r"(\b(?:tco2e|kgco2e|mtco2e|mwh|kwh|gwh|gj|tj|mj|kl|ml|m3|litres|liters|tonnes|mt|kg|inr|usd|hours|fte)\b|%)",
    re.IGNORECASE,
)


@dataclass
class ExcelCellRecord:
    """Structured representation of a non-empty Excel cell with full sheet/coordinate context."""

    sheet_name: str
    is_hidden: bool
    sheet_state: str
    cell_reference: str
    row_index: int
    col_index: int
    row_label: str | None
    column_header: str | None
    raw_value: Any
    cached_value: Any
    formula: str | None
    formula_status: str
    detected_unit: str | None
    is_numeric: bool
    is_merged: bool
    merged_range: str | None


@dataclass
class ExcelSheetSummary:
    """Metadata and extracted cells for a single worksheet."""

    sheet_name: str
    sheet_state: str
    is_hidden: bool
    merged_ranges: list[str]
    headers: list[str]
    cells: list[ExcelCellRecord]


@dataclass
class ExcelExtractionResult:
    """Complete output of dual-pass formula-preserving workbook extraction."""

    file_path: Path
    sheet_count: int
    hidden_sheets: list[str]
    uncached_formula_cells: list[str]
    sheets: list[ExcelSheetSummary]
    warnings: list[str] = field(default_factory=list)


def _detect_unit(*texts: str | None) -> str | None:
    for txt in texts:
        if not txt:
            continue
        match = _UNIT_PATTERN.search(str(txt))
        if match:
            return match.group(1)
    return None


def _build_merged_lookup(ws: Any) -> dict[tuple[int, int], tuple[str, Any]]:
    """Map every cell coordinate inside a merged range to its range string and top-left value."""
    lookup: dict[tuple[int, int], tuple[str, Any]] = {}
    for merged in ws.merged_cells.ranges:
        top_left_val = ws.cell(row=merged.min_row, column=merged.min_col).value
        range_str = str(merged)
        for r in range(merged.min_row, merged.max_row + 1):
            for c in range(merged.min_col, merged.max_col + 1):
                lookup[(r, c)] = (range_str, top_left_val)
    return lookup


def extract_excel(file_path: Path) -> ExcelExtractionResult:
    """Extract all worksheets (including hidden sheets), formulas, cached values, and merged cells."""
    path = Path(file_path)
    if not path.exists() or not path.is_file():
        raise ExtractionError(f"Excel file not found: {path}")

    try:
        wb_formulas = openpyxl.load_workbook(str(path), data_only=False, read_only=False)
        wb_cached = openpyxl.load_workbook(str(path), data_only=True, read_only=False)
    except Exception as exc:
        raise ExtractionError(f"Failed to parse Excel workbook '{path.name}': {exc}") from exc

    sheets: list[ExcelSheetSummary] = []
    hidden_sheets: list[str] = []
    uncached_formula_cells: list[str] = []
    warnings: list[str] = []

    try:
        for sheet_name in wb_formulas.sheetnames:
            ws_f = wb_formulas[sheet_name]
            ws_c = wb_cached[sheet_name]
            sheet_state = str(getattr(ws_f, "sheet_state", "visible"))
            is_hidden = sheet_state != "visible"
            if is_hidden:
                hidden_sheets.append(sheet_name)

            merged_lookup = _build_merged_lookup(ws_f)
            merged_ranges = [str(m) for m in ws_f.merged_cells.ranges]

            # Identify top header row (first non-empty row within first 5 rows)
            col_headers: dict[int, str] = {}
            header_row_idx: int | None = None
            for r_idx in range(1, min(6, ws_f.max_row + 1)):
                row_vals = [ws_f.cell(row=r_idx, column=c).value for c in range(1, ws_f.max_column + 1)]
                non_empty_count = sum(1 for v in row_vals if v is not None and str(v).strip() != "")
                if non_empty_count >= 2 or (ws_f.max_column == 1 and non_empty_count == 1):
                    header_row_idx = r_idx
                    for c_idx, val in enumerate(row_vals, start=1):
                        if val is not None and str(val).strip():
                            col_headers[c_idx] = str(val).strip()
                    break

            cells: list[ExcelCellRecord] = []
            for r_idx in range(1, ws_f.max_row + 1):
                first_col_raw = ws_f.cell(row=r_idx, column=1).value
                row_label = str(first_col_raw).strip() if first_col_raw is not None else None
                for c_idx in range(1, ws_f.max_column + 1):
                    cell_f = ws_f.cell(row=r_idx, column=c_idx)
                    cell_c = ws_c.cell(row=r_idx, column=c_idx)
                    raw_val = cell_f.value
                    cached_val = cell_c.value
                    merged_info = merged_lookup.get((r_idx, c_idx))
                    is_merged = merged_info is not None
                    merged_range = merged_info[0] if merged_info else None
                    if raw_val is None and is_merged and merged_info:
                        raw_val = merged_info[1]

                    if raw_val is None or (isinstance(raw_val, str) and raw_val.strip() == ""):
                        continue

                    formula: str | None = None
                    formula_status = "LITERAL_VALUE"
                    if isinstance(raw_val, str) and raw_val.startswith("="):
                        formula = raw_val
                        if cached_val is not None:
                            formula_status = "CACHED_VALUE_AVAILABLE"
                        else:
                            formula_status = "UNCACHED_FORMULA_VALUE"
                            ref_tag = f"{sheet_name}!{cell_f.coordinate}"
                            uncached_formula_cells.append(ref_tag)

                    effective_val = cached_val if formula is not None else raw_val
                    is_numeric = isinstance(effective_val, (int, float)) and not isinstance(effective_val, bool)
                    col_header = col_headers.get(c_idx) if header_row_idx != r_idx else None

                    # Look for unit in cell text, column header, row label, or adjacent cell
                    adj_val = ws_f.cell(row=r_idx, column=c_idx + 1).value if c_idx < ws_f.max_column else None
                    detected_unit = _detect_unit(
                        str(effective_val) if effective_val is not None else None,
                        col_header,
                        row_label,
                        str(adj_val) if adj_val is not None else None,
                    )

                    cells.append(
                        ExcelCellRecord(
                            sheet_name=sheet_name,
                            is_hidden=is_hidden,
                            sheet_state=sheet_state,
                            cell_reference=cell_f.coordinate,
                            row_index=r_idx,
                            col_index=c_idx,
                            row_label=row_label,
                            column_header=col_header,
                            raw_value=raw_val,
                            cached_value=cached_val,
                            formula=formula,
                            formula_status=formula_status,
                            detected_unit=detected_unit,
                            is_numeric=is_numeric,
                            is_merged=is_merged,
                            merged_range=merged_range,
                        )
                    )

            sheets.append(
                ExcelSheetSummary(
                    sheet_name=sheet_name,
                    sheet_state=sheet_state,
                    is_hidden=is_hidden,
                    merged_ranges=merged_ranges,
                    headers=list(col_headers.values()),
                    cells=cells,
                )
            )
    finally:
        wb_formulas.close()
        wb_cached.close()

    if uncached_formula_cells:
        warnings.append(
            f"{len(uncached_formula_cells)} formula cell(s) lack cached values; "
            "OpenPyXL preserves formulas without recalculating them."
        )

    return ExcelExtractionResult(
        file_path=path,
        sheet_count=len(sheets),
        hidden_sheets=hidden_sheets,
        uncached_formula_cells=uncached_formula_cells,
        sheets=sheets,
        warnings=warnings,
    )
