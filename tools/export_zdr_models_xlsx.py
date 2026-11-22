"""Export OpenRouter's public ZDR endpoint catalog & pricing to a filterable Excel (.xlsx) file."""

from __future__ import annotations

import argparse
import json
import urllib.request
import zipfile
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape

ZDR_ENDPOINTS_URL = "https://openrouter.ai/api/v1/endpoints/zdr"


def _col_letter(idx: int) -> str:
    letters = ""
    while idx > 0:
        idx, rem = divmod(idx - 1, 26)
        letters = chr(65 + rem) + letters
    return letters


def _fetch_zdr_json(url: str) -> list[dict[str, Any]]:
    req = urllib.request.Request(url, headers={"User-Agent": "session-kb-tools/1.0"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        payload = json.loads(resp.read().decode("utf-8"))
    data = payload.get("data")
    if not isinstance(data, list):
        raise ValueError("unexpected ZDR response shape: missing 'data' list")
    return data


def _build_rows(endpoints: list[dict[str, Any]]) -> list[list[object]]:
    scored: list[tuple[float, list[object]]] = []
    for e in endpoints:
        model_id = str(e.get("model_id") or "")
        family = model_id.split("/", 1)[0] if "/" in model_id else ""
        name = str(e.get("model_name") or model_id)
        provider = str(e.get("provider_name") or "")
        pricing = e.get("pricing") or {}
        pin = float(pricing.get("prompt", 0) or 0) * 1_000_000
        pout = float(pricing.get("completion", 0) or 0) * 1_000_000
        ctx = int(e.get("context_length") or 0)
        params = set(e.get("supported_parameters") or [])
        structured = (
            "Yes" if ("structured_outputs" in params or "response_format" in params) else "No"
        )
        tools = "Yes" if "tools" in params else "No"
        reasoning = "Yes" if ("reasoning" in params or "reasoning_effort" in params) else "No"
        safety_ret = "Yes" if e.get("safety_retention") else "No"
        scored.append(
            (
                pin + pout,
                [
                    family,
                    name,
                    model_id,
                    provider,
                    round(pin, 4),
                    round(pout, 4),
                    round(pin + pout, 4),
                    ctx,
                    structured,
                    tools,
                    reasoning,
                    safety_ret,
                ],
            )
        )
    scored.sort(key=lambda item: (item[0], str(item[1][1]), str(item[1][3])))
    return [item[1] for item in scored]


def write_xlsx(rows: list[list[object]], out_path: Path) -> None:
    """Write a minimal OOXML .xlsx workbook with frozen header, currency format, and AutoFilter."""
    headers = [
        "Family",
        "Model Name",
        "OpenRouter Model ID",
        "Provider",
        "Input $/1M",
        "Output $/1M",
        "Sum $/1M (In+Out)",
        "Context Length",
        "Structured JSON",
        "Tools",
        "Reasoning",
        "Safety Retention",
    ]
    widths = [16, 42, 42, 18, 13, 13, 17, 15, 16, 9, 11, 16]
    all_rows: list[list[object]] = [list(headers), *rows]
    last_col = _col_letter(len(headers))
    last_row = len(all_rows)

    cols_xml = "".join(
        f'<col min="{i}" max="{i}" width="{w}" customWidth="1"/>'
        for i, w in enumerate(widths, start=1)
    )

    sheet_rows: list[str] = []
    for r_idx, row in enumerate(all_rows, start=1):
        cells: list[str] = []
        for c_idx, val in enumerate(row, start=1):
            ref = f"{_col_letter(c_idx)}{r_idx}"
            if r_idx == 1:
                cells.append(
                    f'<c r="{ref}" t="inlineStr" s="1"><is><t>{escape(str(val))}</t></is></c>'
                )
            elif c_idx in (5, 6, 7):
                cells.append(f'<c r="{ref}" s="2"><v>{val}</v></c>')
            elif c_idx == 8:
                cells.append(f'<c r="{ref}" s="3"><v>{val}</v></c>')
            else:
                cells.append(f'<c r="{ref}" t="inlineStr"><is><t>{escape(str(val))}</t></is></c>')
        sheet_rows.append(f'<row r="{r_idx}">{"".join(cells)}</row>')

    sheet_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        '<sheetViews><sheetView workbookViewId="0">'
        '<pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/>'
        "</sheetView></sheetViews>"
        f"<cols>{cols_xml}</cols>"
        f"<sheetData>{''.join(sheet_rows)}</sheetData>"
        f'<autoFilter ref="A1:{last_col}{last_row}"/>'
        "</worksheet>"
    )

    styles_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        '<numFmts count="2">'
        '<numFmt numFmtId="164" formatCode="$#,##0.000"/>'
        '<numFmt numFmtId="165" formatCode="#,##0"/>'
        "</numFmts>"
        '<fonts count="2">'
        '<font><sz val="11"/><name val="Calibri"/></font>'
        '<font><b/><sz val="11"/><name val="Calibri"/></font>'
        "</fonts>"
        '<fills count="3">'
        '<fill><patternFill patternType="none"/></fill>'
        '<fill><patternFill patternType="gray125"/></fill>'
        '<fill><patternFill patternType="solid"><fgColor rgb="FFE8EEF5"/></patternFill></fill>'
        "</fills>"
        '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>'
        '<cellStyleXfs count="1">'
        '<xf numFmtId="0" fontId="0" fillId="0" borderId="0"/>'
        "</cellStyleXfs>"
        '<cellXfs count="4">'
        '<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
        '<xf numFmtId="0" fontId="1" fillId="2" borderId="0" xfId="0" applyFont="1" applyFill="1"/>'
        '<xf numFmtId="164" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/>'
        '<xf numFmtId="165" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/>'
        "</cellXfs>"
        "</styleSheet>"
    )

    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" '
        'ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/xl/workbook.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
        '<Override PartName="/xl/worksheets/sheet1.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        '<Override PartName="/xl/styles.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
        "</Types>"
    )

    rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
        'Target="xl/workbook.xml"/>'
        "</Relationships>"
    )

    wb_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
        'Target="worksheets/sheet1.xml"/>'
        '<Relationship Id="rId2" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" '
        'Target="styles.xml"/>'
        "</Relationships>"
    )

    workbook = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        '<sheets><sheet name="OpenRouter ZDR Models" sheetId="1" r:id="rId1"/></sheets>'
        "</workbook>"
    )

    out_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("_rels/.rels", rels)
        zf.writestr("xl/workbook.xml", workbook)
        zf.writestr("xl/_rels/workbook.xml.rels", wb_rels)
        zf.writestr("xl/styles.xml", styles_xml)
        zf.writestr("xl/worksheets/sheet1.xml", sheet_xml)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Export OpenRouter ZDR models to .xlsx")
    parser.add_argument(
        "--input",
        type=Path,
        help="Optional local zdr.json file (otherwise fetches from OpenRouter)",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=Path("openrouter_zdr_models.xlsx"),
        help="Output .xlsx path (default: openrouter_zdr_models.xlsx)",
    )
    args = parser.parse_args(argv)

    if args.input is not None:
        endpoints = json.loads(args.input.read_text(encoding="utf-8"))["data"]
    else:
        endpoints = _fetch_zdr_json(ZDR_ENDPOINTS_URL)

    rows = _build_rows(endpoints)
    write_xlsx(rows, args.out)
    print(f"Wrote {args.out} ({len(rows)} endpoints)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
