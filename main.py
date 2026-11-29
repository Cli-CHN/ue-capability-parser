import argparse
import html
import json
import re
from pathlib import Path
from typing import Dict, List, Optional


# ============================================================
# 通用文本处理
# ============================================================


def clean_line(line: str) -> str:
    """清理协议树形文本中的显示符号。"""

    replacements = {
        "│": " ",
        "├": " ",
        "└": " ",
        "─": " ",
        "┤": " ",
        "┬": " ",
        "┴": " ",
        "┼": " ",
    }

    for old, new in replacements.items():
        line = line.replace(old, new)

    return line.rstrip()


def get_indent(line: str) -> int:
    """获取一行文本前面的空格数量。"""
    return len(line) - len(line.lstrip())


def unique_sorted(values: List[int]) -> List[int]:
    """去重并按数字排序。"""
    return sorted(set(values))


# ============================================================
# Release 和 UE Category
# ============================================================


def parse_release(
    log_text: str,
) -> Optional[str]:
    """
    解析 LTE Access Stratum Release。

    支持 MTK：

    accessStratumRelease: rel15

    支持 QXDM：

    accessStratumRelease rel10,
    """

    patterns = [
        r"accessStratumRelease(?:[-_]r\d+)?\s*[:=]\s*(rel[-\s]?\d+)",
        r"access[-_\s]?Stratum[-_\s]?Release\s*[:=]\s*(rel[-\s]?\d+)",
        r"accessStratumRelease(?:[-_]r\d+)?\s+(rel[-\s]?\d+)",
    ]

    for pattern in patterns:
        match = re.search(
            pattern,
            log_text,
            re.IGNORECASE,
        )

        if match:
            release = match.group(1)
            release = release.replace(" ", "")
            release = release.replace("-", "")
            return release.lower()

    return None


def parse_ue_category(
    log_text: str,
) -> Optional[int]:
    """
    解析 UE Category。

    支持 MTK：

    ue-Category: 4
    ue-Category-r12: 12

    支持 QXDM：

    ue-Category 4,
    """

    patterns = [
        r"ue[-_]Category(?:[-_]r\d+)?\s*[:=]\s*(\d+)",
        r"ue[-_]category(?:[-_]r\d+)?\s+(\d+)",
    ]

    for pattern in patterns:
        match = re.search(
            pattern,
            log_text,
            re.IGNORECASE,
        )

        if match:
            return int(match.group(1))

    return None


# ============================================================
# QXDM 花括号列表解析
# ============================================================


def extract_brace_block(
    log_text: str,
    marker_pattern: str,
) -> Optional[str]:
    """
    提取指定字段后面的花括号内容。

    例如：

    supportedBandListEUTRA
    {
      {
        bandEUTRA 2,
      },
      {
        bandEUTRA 64,
      }
    }
    """

    marker_match = re.search(
        marker_pattern,
        log_text,
        re.IGNORECASE,
    )

    if not marker_match:
        return None

    opening_brace = log_text.find(
        "{",
        marker_match.end(),
    )

    if opening_brace < 0:
        return None

    depth = 0

    for index in range(
        opening_brace,
        len(log_text),
    ):
        character = log_text[index]

        if character == "{":
            depth += 1

        elif character == "}":
            depth -= 1

            if depth == 0:
                return log_text[
                    opening_brace + 1:index
                ]

    return None


def split_top_level_items(
    block_text: str,
) -> List[str]:
    """
    将 QXDM 列表拆成顶层 Item。

    例如：

    {
      bandEUTRA 2
    },
    {
      bandEUTRA 5
    }

    返回两个 Item 的文本。
    """

    items = []
    current = []
    depth = 0
    item_started = False

    for character in block_text:
        if character == "{":
            depth += 1

            if depth == 1:
                current = []
                item_started = True
                continue

        elif character == "}":
            depth -= 1

            if depth == 0 and item_started:
                items.append("".join(current))
                current = []
                item_started = False
                continue

        if item_started:
            current.append(character)

    return items


def parse_qxdm_band_list(
    log_text: str,
    list_marker_pattern: str,
    band_pattern: str,
) -> List[Optional[int]]:
    """
    解析 QXDM 的一个 Band 列表。

    返回值保留列表位置，例如：

    基础列表：
    [2, 5, 13, 4, 12, 25, 26, 64, 64]

    扩展列表：
    [None, None, None, None, None, None, None, 66, 71]
    """

    block = extract_brace_block(
        log_text=log_text,
        marker_pattern=list_marker_pattern,
    )

    if block is None:
        return []

    items = split_top_level_items(block)
    values = []

    for item in items:
        match = re.search(
            band_pattern,
            item,
            re.IGNORECASE,
        )

        if match:
            values.append(
                int(match.group(1))
            )
        else:
            values.append(None)

    return values


def parse_qxdm_lte_bands(
    log_text: str,
) -> List[int]:
    """
    解析 QXDM LTE Band。

    QXDM 基础字段：

    supportedBandListEUTRA
    {
      {
        bandEUTRA 2,
      },
      {
        bandEUTRA 64,
      }
    }

    QXDM 扩展字段：

    supportedBandListEUTRA-v9e0
    {
      {
      },
      {
        bandEUTRA-v9e0 66,
      }
    }

    注意：
    v9e0 是数字和字母混合的版本后缀，
    因此使用 [0-9A-Za-z]+ 匹配。
    """

    # 基础字段不能误匹配扩展字段。
    base_marker = (
        r"\bsupportedBandListEUTRA"
        r"(?![-_]v[0-9A-Za-z]+)"
    )

    # 扩展字段支持 v9e0、v1090、v1250 等形式。
    extension_marker = (
        r"\bsupportedBandListEUTRA"
        r"[-_]v[0-9A-Za-z]+"
    )

    base_band_pattern = (
        r"\bbandEUTRA\s+(\d+)"
    )

    extension_band_pattern = (
        r"\bbandEUTRA"
        r"[-_]v[0-9A-Za-z]+"
        r"\s+(\d+)"
    )

    base_values = parse_qxdm_band_list(
        log_text=log_text,
        list_marker_pattern=base_marker,
        band_pattern=base_band_pattern,
    )

    extension_values = parse_qxdm_band_list(
        log_text=log_text,
        list_marker_pattern=extension_marker,
        band_pattern=extension_band_pattern,
    )

    if not base_values:
        return []

    resolved_bands = []

    for index, base_band in enumerate(
        base_values
    ):
        extension_band = None

        if index < len(extension_values):
            extension_band = extension_values[
                index
            ]

        # 扩展字段存在时，优先使用扩展 Band。
        if extension_band is not None:
            resolved_bands.append(
                extension_band
            )
        elif base_band is not None:
            resolved_bands.append(
                base_band
            )

    return unique_sorted(
        resolved_bands
    )


# ============================================================
# MTK LTE Band 解析
# ============================================================


def parse_mtk_lte_bands(
    log_text: str,
) -> List[int]:
    """
    解析 MTK LTE Band。

    支持：

    bandEUTRA-r10: 2
    bandEUTRA-r10: 64
    bandEUTRA-v1090: 66
    """

    base_pattern = (
        r"\bbandEUTRA"
        r"(?:[-_]r\d+)?"
        r"\s*[:=]\s*(\d+)"
    )

    extension_pattern = (
        r"\bbandEUTRA"
        r"[-_]v[0-9A-Za-z]+"
        r"\s*[:=]\s*(\d+)"
    )

    bands = []

    for value in re.findall(
        base_pattern,
        log_text,
        re.IGNORECASE,
    ):
        bands.append(int(value))

    for value in re.findall(
        extension_pattern,
        log_text,
        re.IGNORECASE,
    ):
        bands.append(int(value))

    return unique_sorted(bands)


def parse_lte_bands(
    log_text: str,
) -> List[int]:
    """
    自动判断 MTK 或 QXDM 格式并解析 LTE Band。
    """

    has_qxdm_list = re.search(
        r"\bsupportedBandListEUTRA\b",
        log_text,
        re.IGNORECASE,
    )

    if has_qxdm_list:
        qxdm_bands = parse_qxdm_lte_bands(
            log_text
        )

        if qxdm_bands:
            return qxdm_bands

    return parse_mtk_lte_bands(
        log_text
    )


# ============================================================
# MTK LTE CA 组合解析
# ============================================================


def find_parent_combination_index(
    lines: List[str],
    marker_line_index: int,
    marker_indent: int,
) -> Optional[int]:
    """
    向上寻找当前 BandCombinationParameters
    所属的外层 Item 编号。
    """

    for previous_index in range(
        marker_line_index - 1,
        -1,
        -1,
    ):
        previous_line = clean_line(
            lines[previous_index]
        )

        if not previous_line.strip():
            continue

        previous_indent = get_indent(
            previous_line
        )

        item_match = re.match(
            r"^(\s*)Item\s+(\d+)\b",
            previous_line,
            re.IGNORECASE,
        )

        if (
            item_match
            and previous_indent < marker_indent
        ):
            return int(
                item_match.group(2)
            )

    return None


def extract_ca_blocks_with_index(
    lines: List[str],
    marker_pattern: str,
) -> List[Dict]:
    """
    提取 MTK 的 CA 组合块，并记录外层 Item 编号。
    """

    blocks = []

    for line_index, raw_line in enumerate(
        lines
    ):
        line = clean_line(raw_line)

        if not re.search(
            marker_pattern,
            line,
            re.IGNORECASE,
        ):
            continue

        marker_indent = get_indent(line)

        combination_index = (
            find_parent_combination_index(
                lines=lines,
                marker_line_index=line_index,
                marker_indent=marker_indent,
            )
        )

        block_lines = []

        for next_raw_line in lines[
            line_index + 1:
        ]:
            next_line = clean_line(
                next_raw_line
            )

            if not next_line.strip():
                block_lines.append(
                    next_raw_line
                )
                continue

            next_indent = get_indent(
                next_line
            )

            if next_indent <= marker_indent:
                break

            block_lines.append(
                next_raw_line
            )

        blocks.append(
            {
                "combination_index": (
                    combination_index
                ),
                "lines": block_lines,
            }
        )

    return blocks


def parse_ca_block_items(
    block_lines: List[str],
    value_pattern: str,
) -> List[Optional[int]]:
    """
    解析一个 MTK CA 组合块中的外层 Item。
    """

    cleaned_lines = [
        clean_line(line)
        for line in block_lines
    ]

    item_positions = []

    for line_index, line in enumerate(
        cleaned_lines
    ):
        match = re.match(
            r"^(\s*)Item\s+(\d+)\b",
            line,
            re.IGNORECASE,
        )

        if match:
            item_positions.append(
                {
                    "line_index": line_index,
                    "indent": len(
                        match.group(1)
                    ),
                }
            )

    if not item_positions:
        return []

    outer_indent = min(
        item["indent"]
        for item in item_positions
    )

    outer_items = [
        item
        for item in item_positions
        if item["indent"] == outer_indent
    ]

    values = []

    for position, item in enumerate(
        outer_items
    ):
        start = item["line_index"]

        if position + 1 < len(outer_items):
            end = outer_items[
                position + 1
            ]["line_index"]
        else:
            end = len(cleaned_lines)

        item_lines = cleaned_lines[
            start:end
        ]

        value = None

        for line in item_lines:
            match = re.search(
                value_pattern,
                line,
                re.IGNORECASE,
            )

            if match:
                value = int(
                    match.group(1)
                )
                break

        values.append(value)

    return values


def parse_mtk_ca_combinations(
    log_text: str,
) -> List[str]:
    """
    解析 MTK LTE CA 组合并去重。

    支持：

    bandEUTRA-r10: 64
    bandEUTRA-v1090: 66
    """

    lines = log_text.splitlines()

    base_blocks = extract_ca_blocks_with_index(
        lines=lines,
        marker_pattern=(
            r"BandCombinationParameters-r\d+\b"
        ),
    )

    extension_blocks = (
        extract_ca_blocks_with_index(
            lines=lines,
            marker_pattern=(
                r"BandCombinationParameters"
                r"-v[0-9A-Za-z]+\b"
            ),
        )
    )

    base_by_index = {}
    extension_by_index = {}

    for block in base_blocks:
        index = block[
            "combination_index"
        ]

        if index is None:
            continue

        bands = parse_ca_block_items(
            block_lines=block["lines"],
            value_pattern=(
                r"bandEUTRA-r\d+"
                r"\s*[:=]\s*(\d+)"
            ),
        )

        if bands:
            base_by_index[index] = bands

    for block in extension_blocks:
        index = block[
            "combination_index"
        ]

        if index is None:
            continue

        bands = parse_ca_block_items(
            block_lines=block["lines"],
            value_pattern=(
                r"bandEUTRA"
                r"-v[0-9A-Za-z]+"
                r"\s*[:=]\s*(\d+)"
            ),
        )

        if bands:
            extension_by_index[index] = bands

    all_indexes = sorted(
        set(base_by_index)
        | set(extension_by_index)
    )

    combinations = []
    seen = set()

    for index in all_indexes:
        base_bands = base_by_index.get(
            index,
            [],
        )

        extension_bands = (
            extension_by_index.get(
                index,
                [],
            )
        )

        resolved_bands = []

        max_items = max(
            len(base_bands),
            len(extension_bands),
        )

        for item_index in range(
            max_items
        ):
            base_band = None
            extension_band = None

            if item_index < len(
                base_bands
            ):
                base_band = base_bands[
                    item_index
                ]

            if item_index < len(
                extension_bands
            ):
                extension_band = (
                    extension_bands[
                        item_index
                    ]
                )

            if extension_band is not None:
                resolved_bands.append(
                    extension_band
                )
            elif base_band is not None:
                resolved_bands.append(
                    base_band
                )

        if len(resolved_bands) < 2:
            continue

        combination_name = "+".join(
            f"B{band}"
            for band in resolved_bands
        )

        if combination_name not in seen:
            seen.add(combination_name)
            combinations.append(
                combination_name
            )

    return combinations


def parse_lte_ca_combinations(
    log_text: str,
) -> List[str]:
    """
    自动解析 LTE CA 组合。

    QXDM 日志如果只有 supportedBandListEUTRA，
    没有 BandCombinationParameters，
    则返回空列表。
    """

    if not re.search(
        r"BandCombinationParameters",
        log_text,
        re.IGNORECASE,
    ):
        return []

    return parse_mtk_ca_combinations(
        log_text
    )


# ============================================================
# 主解析
# ============================================================


def parse_lte_capability(
    log_text: str,
) -> Dict:
    """解析 LTE UE Capability Information。"""

    return {
        "access_stratum_release": parse_release(
            log_text
        ),
        "ue_category": parse_ue_category(
            log_text
        ),
        "lte_bands": parse_lte_bands(
            log_text
        ),
        "lte_ca_combinations": (
            parse_lte_ca_combinations(
                log_text
            )
        ),
    }


# ============================================================
# JSON 报告
# ============================================================


def write_json_report(
    result: Dict,
    output_file: Path,
) -> None:
    """生成 JSON 报告。"""

    output_file.write_text(
        json.dumps(
            result,
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )


# ============================================================
# HTML 报告
# ============================================================


def generate_html_report(
    result: Dict,
    input_file: Path,
    output_file: Path,
) -> None:
    """生成 HTML 报告。"""

    release = result.get(
        "access_stratum_release"
    ) or "Not found"

    ue_category = result.get(
        "ue_category"
    )

    if ue_category is None:
        ue_category = "Not found"

    bands = result.get(
        "lte_bands",
        [],
    )

    combinations = result.get(
        "lte_ca_combinations",
        [],
    )

    if bands:
        band_html = "".join(
            (
                '<span class="band-tag">'
                f"B{band}"
                "</span>"
            )
            for band in bands
        )
    else:
        band_html = (
            '<span class="empty">'
            "No LTE Band found"
            "</span>"
        )

    if combinations:
        ca_rows = "".join(
            (
                "<tr>"
                f"<td>{number}</td>"
                f"<td>{html.escape(name)}</td>"
                "</tr>"
            )
            for number, name in enumerate(
                combinations,
                start=1,
            )
        )
    else:
        ca_rows = (
            "<tr>"
            '<td colspan="2" class="empty">'
            "No LTE CA combination found"
            "</td>"
            "</tr>"
        )

    html_content = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport"
      content="width=device-width, initial-scale=1.0">
<title>LTE UE Capability Report</title>

<style>
body {{
    margin: 0;
    padding: 30px;
    background: #f4f7fb;
    color: #1f2937;
    font-family: "Segoe UI",
        "Microsoft YaHei",
        Arial,
        sans-serif;
}}

.container {{
    max-width: 1000px;
    margin: auto;
}}

.header {{
    padding: 26px;
    color: white;
    background: linear-gradient(
        135deg,
        #075985,
        #2563eb
    );
    border-radius: 14px;
}}

.header h1 {{
    margin: 0 0 10px;
}}

.header p {{
    margin: 0;
    word-break: break-all;
}}

.cards {{
    display: grid;
    grid-template-columns: repeat(
        auto-fit,
        minmax(210px, 1fr)
    );
    gap: 16px;
    margin: 20px 0;
}}

.card,
.section {{
    padding: 22px;
    background: white;
    border: 1px solid #dbe4ee;
    border-radius: 12px;
    box-shadow: 0 3px 12px
        rgba(15, 23, 42, 0.06);
}}

.card-title {{
    color: #64748b;
    font-size: 13px;
    font-weight: 600;
}}

.card-value {{
    margin: 8px 0 0;
    color: #075985;
    font-size: 26px;
    font-weight: 700;
}}

.section {{
    margin-bottom: 20px;
}}

.section h2 {{
    margin-top: 0;
    padding-bottom: 10px;
    border-bottom: 2px solid #e0f2fe;
}}

.band-list {{
    display: flex;
    flex-wrap: wrap;
    gap: 10px;
}}

.band-tag {{
    padding: 8px 14px;
    color: #075985;
    background: #e0f2fe;
    border: 1px solid #bae6fd;
    border-radius: 18px;
    font-weight: 700;
}}

table {{
    width: 100%;
    border-collapse: collapse;
}}

th,
td {{
    padding: 11px 14px;
    border: 1px solid #dbe4ee;
    text-align: left;
}}

th {{
    color: white;
    background: #075985;
}}

tr:nth-child(even) {{
    background: #f8fafc;
}}

.empty {{
    color: #64748b;
    font-style: italic;
}}

.notice {{
    margin-top: 18px;
    padding: 12px;
    color: #7c2d12;
    background: #fff7ed;
    border-left: 4px solid #f97316;
    line-height: 1.6;
}}

.footer {{
    color: #64748b;
    font-size: 12px;
    text-align: center;
}}
</style>
</head>

<body>
<div class="container">

<header class="header">
    <h1>LTE UE Capability Information Report</h1>
    <p>
        Input file:
        {html.escape(input_file.name)}
    </p>
</header>

<section class="cards">
    <div class="card">
        <div class="card-title">
            Access Stratum Release
        </div>
        <div class="card-value">
            {html.escape(str(release))}
        </div>
    </div>

    <div class="card">
        <div class="card-title">
            UE Category
        </div>
        <div class="card-value">
            {html.escape(str(ue_category))}
        </div>
    </div>

    <div class="card">
        <div class="card-title">
            LTE Band Count
        </div>
        <div class="card-value">
            {len(bands)}
        </div>
    </div>

    <div class="card">
        <div class="card-title">
            LTE CA Count
        </div>
        <div class="card-value">
            {len(combinations)}
        </div>
    </div>
</section>

<section class="section">
    <h2>Supported LTE Bands</h2>

    <div class="band-list">
        {band_html}
    </div>
</section>

<section class="section">
    <h2>Supported LTE CA Combinations</h2>

    <table>
        <thead>
            <tr>
                <th>No.</th>
                <th>CA Combination</th>
            </tr>
        </thead>

        <tbody>
            {ca_rows}
        </tbody>
    </table>

    <div class="notice">
        本报告表示从 UE Capability Information 中解析出的
        UE 能力声明，不等于当前网络已经实际激活对应 CA。
    </div>
</section>

<div class="footer">
    Generated by UE Capability Parser
</div>

</div>
</body>
</html>
"""

    output_file.write_text(
        html_content,
        encoding="utf-8",
    )


# ============================================================
# Excel 报告
# ============================================================


def generate_excel_report(
    result: Dict,
    input_file: Path,
    output_file: Path,
) -> None:
    """
    生成 Excel 报告。

    依赖：
    python -m pip install openpyxl
    """

    try:
        from openpyxl import Workbook
        from openpyxl.styles import (
            Alignment,
            Font,
            PatternFill,
        )
        from openpyxl.utils import get_column_letter

    except ImportError:
        raise RuntimeError(
            "未安装 openpyxl，请执行："
            "python -m pip install openpyxl"
        )

    workbook = Workbook()

    summary_sheet = workbook.active
    summary_sheet.title = "Summary"

    bands_sheet = workbook.create_sheet(
        "LTE Bands"
    )

    ca_sheet = workbook.create_sheet(
        "LTE CA Combinations"
    )

    header_fill = PatternFill(
        fill_type="solid",
        fgColor="075985",
    )

    header_font = Font(
        color="FFFFFF",
        bold=True,
    )

    title_font = Font(
        bold=True,
        size=14,
    )

    def format_header(
        worksheet,
        row_number: int = 1,
    ):
        for cell in worksheet[row_number]:
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = Alignment(
                horizontal="center"
            )

    def auto_width(worksheet):
        for column_cells in worksheet.columns:
            max_length = 0

            column_letter = get_column_letter(
                column_cells[0].column
            )

            for cell in column_cells:
                value = (
                    ""
                    if cell.value is None
                    else str(cell.value)
                )

                max_length = max(
                    max_length,
                    len(value),
                )

            worksheet.column_dimensions[
                column_letter
            ].width = min(
                max(max_length + 2, 12),
                50,
            )

    # Summary
    summary_sheet["A1"] = (
        "LTE UE Capability Information"
    )
    summary_sheet["A1"].font = title_font

    summary_sheet.append([])
    summary_sheet.append(
        ["Field", "Value"]
    )

    format_header(
        summary_sheet,
        3,
    )

    summary_rows = [
        [
            "Input File",
            input_file.name,
        ],
        [
            "Access Stratum Release",
            result.get(
                "access_stratum_release"
            ),
        ],
        [
            "UE Category",
            result.get("ue_category"),
        ],
        [
            "LTE Band Count",
            len(
                result.get(
                    "lte_bands",
                    [],
                )
            ),
        ],
        [
            "LTE CA Combination Count",
            len(
                result.get(
                    "lte_ca_combinations",
                    [],
                )
            ),
        ],
    ]

    for row in summary_rows:
        summary_sheet.append(row)

    # LTE Bands
    bands_sheet.append(
        ["No.", "LTE Band"]
    )

    format_header(
        bands_sheet,
        1,
    )

    for number, band in enumerate(
        result.get("lte_bands", []),
        start=1,
    ):
        bands_sheet.append(
            [number, f"B{band}"]
        )

    bands_sheet.freeze_panes = "A2"
    bands_sheet.auto_filter.ref = (
        bands_sheet.dimensions
    )

    # LTE CA Combinations
    ca_sheet.append(
        ["No.", "LTE CA Combination"]
    )

    format_header(
        ca_sheet,
        1,
    )

    for number, combination in enumerate(
        result.get(
            "lte_ca_combinations",
            [],
        ),
        start=1,
    ):
        ca_sheet.append(
            [number, combination]
        )

    ca_sheet.freeze_panes = "A2"
    ca_sheet.auto_filter.ref = (
        ca_sheet.dimensions
    )

    auto_width(summary_sheet)
    auto_width(bands_sheet)
    auto_width(ca_sheet)

    workbook.save(output_file)


# ============================================================
# 主程序
# ============================================================


def main():
    parser = argparse.ArgumentParser(
        description=(
            "Parse MTK/QXDM LTE UE Capability "
            "Information logs."
        )
    )

    parser.add_argument(
        "input_file",
        nargs="?",
        default="sample_lte.txt",
        help=(
            "输入 MTK/QXDM 解码文本日志"
        ),
    )

    parser.add_argument(
        "-o",
        "--output",
        default="lte_capability.json",
        help="JSON 输出文件名",
    )

    parser.add_argument(
        "--html-report",
        default=None,
        help="HTML 输出文件名",
    )

    parser.add_argument(
        "--excel-report",
        default=None,
        help="Excel 输出文件名",
    )

    args = parser.parse_args()

    input_path = Path(
        args.input_file
    )

    json_output = Path(
        args.output
    )

    if args.html_report:
        html_output = Path(
            args.html_report
        )
    else:
        html_output = json_output.with_name(
            f"{json_output.stem}_report.html"
        )

    if args.excel_report:
        excel_output = Path(
            args.excel_report
        )
    else:
        excel_output = json_output.with_name(
            f"{json_output.stem}_report.xlsx"
        )

    if not input_path.exists():
        print(
            "错误：找不到输入文件："
            f"{input_path.resolve()}"
        )
        return

    try:
        log_text = input_path.read_text(
            encoding="utf-8",
            errors="replace",
        )

    except OSError as error:
        print(
            f"读取日志文件失败：{error}"
        )
        return

    result = parse_lte_capability(
        log_text
    )

    print(
        "LTE UE Capability Information"
    )
    print("=" * 60)

    print(
        "Access Stratum Release: "
        f"{result['access_stratum_release']}"
    )

    print(
        "UE Category: "
        f"{result['ue_category']}"
    )

    print(
        "LTE Bands: "
        f"{result['lte_bands']}"
    )

    print("\nLTE CA Combinations:")

    combinations = result[
        "lte_ca_combinations"
    ]

    if combinations:
        for combination in combinations:
            print(
                f"  {combination}"
            )
    else:
        print("  None")

    try:
        write_json_report(
            result=result,
            output_file=json_output,
        )

        generate_html_report(
            result=result,
            input_file=input_path,
            output_file=html_output,
        )

        generate_excel_report(
            result=result,
            input_file=input_path,
            output_file=excel_output,
        )

    except RuntimeError as error:
        print(
            f"报告生成失败：{error}"
        )
        return

    except OSError as error:
        print(
            f"写入报告失败：{error}"
        )
        return

    print(
        "\nJSON 报告已生成："
        f"{json_output.resolve()}"
    )

    print(
        "HTML 报告已生成："
        f"{html_output.resolve()}"
    )

    print(
        "Excel 报告已生成："
        f"{excel_output.resolve()}"
    )


if __name__ == "__main__":
    main()