"""Zero-dependency pure-Python multi-tab .xlsx writer (OOXML over stdlib zipfile).

Produces valid Excel 2007+ workbooks readable by Excel, Google Sheets, and Apple Numbers
without requiring openpyxl or xlsxwriter:
- Multiple named worksheets (auto-sanitized to Excel's 31-char sheet-name rules)
- Bold dark-slate frozen header row with autofilter
- Auto-sized column widths (capped sensibly) and wrapped text
- Native clickable URL hyperlinks when a cell value is a single http(s):// URL
"""
from __future__ import annotations

import re
import zipfile
from pathlib import Path
from typing import Any, Sequence
from xml.sax.saxutils import escape, quoteattr

_INVALID_XML_CTRL_RE = re.compile(r"[\x00-\x08\x0B\x0C\x0E-\x1F\x7F]")
_INVALID_SHEET_CHARS_RE = re.compile(r"[:\\/?*\[\]]")


def _xml_text(value: Any, max_len: int = 32767) -> str:
    if value is None:
        return ""
    s = _INVALID_XML_CTRL_RE.sub("", str(value))
    if len(s) > max_len:
        s = s[: max_len - 1] + "…"
    return escape(s)


def _col_letter(col_idx_1based: int) -> str:
    out = []
    n = col_idx_1based
    while n > 0:
        n, rem = divmod(n - 1, 26)
        out.append(chr(65 + rem))
    return "".join(reversed(out))


def _sanitize_sheet_name(name: str, used: set[str]) -> str:
    clean = _INVALID_SHEET_CHARS_RE.sub(" ", (name or "Sheet").strip())
    clean = re.sub(r"\s+", " ", clean).strip("'")[:31] or "Sheet"
    cand = clean
    idx = 2
    while cand.lower() in used:
        suffix = f" {idx}"
        cand = clean[: 31 - len(suffix)] + suffix
        idx += 1
    used.add(cand.lower())
    return cand


def _build_styles_xml() -> str:
    # Style 0: default wrapped top-aligned; Style 1: bold header on soft slate fill; Style 2: blue underlined link
    return """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">
  <fonts count="3">
    <font><sz val="10"/><name val="Calibri"/></font>
    <font><b/><sz val="10"/><color rgb="FFFFFFFF"/><name val="Calibri"/></font>
    <font><u/><sz val="10"/><color rgb="FF1155CC"/><name val="Calibri"/></font>
  </fonts>
  <fills count="3">
    <fill><patternFill patternType="none"/></fill>
    <fill><patternFill patternType="gray125"/></fill>
    <fill><patternFill patternType="solid"><fgColor rgb="FF1F2937"/><bgColor indexed="64"/></patternFill></fill>
  </fills>
  <borders count="2">
    <border><left/><right/><top/><bottom/><diagonal/></border>
    <border>
      <left style="thin"><color rgb="FFE5E7EB"/></left>
      <right style="thin"><color rgb="FFE5E7EB"/></right>
      <top style="thin"><color rgb="FFE5E7EB"/></top>
      <bottom style="thin"><color rgb="FFE5E7EB"/></bottom>
      <diagonal/>
    </border>
  </borders>
  <cellStyleXfs count="1">
    <xf numFmtId="0" fontId="0" fillId="0" borderId="0"/>
  </cellStyleXfs>
  <cellXfs count="3">
    <xf numFmtId="0" fontId="0" fillId="0" borderId="1" xfId="0" applyAlignment="1" applyBorder="1">
      <alignment vertical="top" wrapText="1"/>
    </xf>
    <xf numFmtId="0" fontId="1" fillId="2" borderId="1" xfId="0" applyFont="1" applyFill="1" applyAlignment="1" applyBorder="1">
      <alignment vertical="center" wrapText="1"/>
    </xf>
    <xf numFmtId="0" fontId="2" fillId="0" borderId="1" xfId="0" applyFont="1" applyAlignment="1" applyBorder="1">
      <alignment vertical="top" wrapText="1"/>
    </xf>
  </cellXfs>
</styleSheet>
"""


def _build_sheet_xml(
    headers: Sequence[str],
    rows: Sequence[Sequence[Any]],
) -> tuple[str, list[tuple[str, str]]]:
    """Return (sheet_xml, [(rId, url), ...]) for one worksheet."""
    num_cols = max(len(headers), max((len(r) for r in rows), default=0), 1)
    # Estimate column widths from header and sample rows
    widths = [max(len(str(headers[c])) + 4 if c < len(headers) else 12, 12) for c in range(num_cols)]
    for row in rows[:200]:
        for c, val in enumerate(row):
            if c >= num_cols:
                continue
            s = str(val or "")
            first_line_len = max((len(part) for part in s.splitlines()[:3]), default=0)
            widths[c] = max(widths[c], min(first_line_len + 3, 52))
    widths = [min(max(w, 12), 54) for w in widths]

    cols_xml = "".join(
        f'<col min="{c + 1}" max="{c + 1}" width="{widths[c]}" customWidth="1"/>'
        for c in range(num_cols)
    )

    hyperlinks: list[tuple[str, str, str]] = []  # (cell_ref, rId, url)
    row_xml_parts: list[str] = []

    # Header row (row 1)
    hdr_cells = []
    for c, h in enumerate(headers, start=1):
        ref = f"{_col_letter(c)}1"
        hdr_cells.append(f'<c r="{ref}" t="inlineStr" s="1"><is><t>{_xml_text(h)}</t></is></c>')
    row_xml_parts.append(f'<row r="1" ht="24" customHeight="1">{"".join(hdr_cells)}</row>')

    # Data rows
    for r_idx, row in enumerate(rows, start=2):
        cells = []
        for c_idx in range(1, num_cols + 1):
            val = row[c_idx - 1] if c_idx - 1 < len(row) else ""
            ref = f"{_col_letter(c_idx)}{r_idx}"
            if isinstance(val, (int, float)) and not isinstance(val, bool):
                cells.append(f'<c r="{ref}" s="0"><v>{val}</v></c>')
            else:
                s = "" if val is None else str(val)
                if s.startswith(("https://", "http://")) and " " not in s and "\n" not in s and len(s) <= 2000:
                    rid = f"rId{len(hyperlinks) + 1}"
                    hyperlinks.append((ref, rid, s))
                    cells.append(f'<c r="{ref}" t="inlineStr" s="2"><is><t>{_xml_text(s)}</t></is></c>')
                else:
                    cells.append(f'<c r="{ref}" t="inlineStr" s="0"><is><t>{_xml_text(s)}</t></is></c>')
        row_xml_parts.append(f'<row r="{r_idx}">{"".join(cells)}</row>')

    last_col = _col_letter(num_cols)
    last_row = max(len(rows) + 1, 1)
    hl_xml = ""
    if hyperlinks:
        hl_items = "".join(f'<hyperlink ref="{ref}" r:id="{rid}"/>' for ref, rid, _ in hyperlinks)
        hl_xml = f"<hyperlinks>{hl_items}</hyperlinks>"

    sheet_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">\n'
        '  <sheetViews><sheetView workbookViewId="0">'
        '<pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/>'
        "</sheetView></sheetViews>\n"
        '  <sheetFormatPr defaultRowHeight="18"/>\n'
        f"  <cols>{cols_xml}</cols>\n"
        f'  <sheetData>{"".join(row_xml_parts)}</sheetData>\n'
        f'  <autoFilter ref="A1:{last_col}{last_row}"/>\n'
        f"  {hl_xml}\n"
        "</worksheet>\n"
    )
    return sheet_xml, [(rid, url) for _, rid, url in hyperlinks]


def write_xlsx(path: Path, sheets: Sequence[tuple[str, Sequence[str], Sequence[Sequence[Any]]]]) -> Path:
    """Write a multi-sheet .xlsx workbook to `path`.

    `sheets` is a sequence of `(sheet_name, headers, rows)`.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    used_names: set[str] = set()
    normalized = [
        (_sanitize_sheet_name(name, used_names), list(headers), list(rows))
        for name, headers, rows in sheets
    ]

    content_types_overrides = [
        '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>',
        '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>',
    ]
    workbook_sheets = []
    workbook_rels = [
        '<Relationship Id="rIdStyles" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
    ]

    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for idx, (sname, headers, rows) in enumerate(normalized, start=1):
            sheet_xml, rels = _build_sheet_xml(headers, rows)
            zf.writestr(f"xl/worksheets/sheet{idx}.xml", sheet_xml.encode("utf-8"))
            content_types_overrides.append(
                f'<Override PartName="/xl/worksheets/sheet{idx}.xml" '
                'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
            )
            workbook_sheets.append(f"<sheet name={quoteattr(sname)} sheetId=\"{idx}\" r:id=\"rId{idx}\"/>")
            workbook_rels.append(
                f'<Relationship Id="rId{idx}" '
                f'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
                f'Target="worksheets/sheet{idx}.xml"/>'
            )
            if rels:
                rel_items = "".join(
                    f'<Relationship Id="{rid}" '
                    'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink" '
                    f'Target={quoteattr(url)} TargetMode="External"/>'
                    for rid, url in rels
                )
                rels_xml = (
                    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
                    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                    f"{rel_items}</Relationships>\n"
                )
                zf.writestr(f"xl/worksheets/_rels/sheet{idx}.xml.rels", rels_xml.encode("utf-8"))

        zf.writestr("xl/styles.xml", _build_styles_xml().encode("utf-8"))
        zf.writestr(
            "xl/workbook.xml",
            (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
                '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
                'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">\n'
                f'  <sheets>{"".join(workbook_sheets)}</sheets>\n'
                "</workbook>\n"
            ).encode("utf-8"),
        )
        zf.writestr(
            "xl/_rels/workbook.xml.rels",
            (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
                '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                f'{"".join(workbook_rels)}</Relationships>\n'
            ).encode("utf-8"),
        )
        zf.writestr(
            "_rels/.rels",
            (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
                '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
                "</Relationships>\n"
            ).encode("utf-8"),
        )
        zf.writestr(
            "[Content_Types].xml",
            (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
                '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                '<Default Extension="xml" ContentType="application/xml"/>'
                f'{"".join(content_types_overrides)}</Types>\n'
            ).encode("utf-8"),
        )
    return path
