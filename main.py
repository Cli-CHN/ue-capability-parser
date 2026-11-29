import argparse
import json
import re
from pathlib import Path
from typing import Dict, List, Optional


def clean_line(line: str) -> str:
    """
    清理协议树形日志中的显示符号。

    兼容类似格式：

    ├── Item 0
    │   └── bandEUTRA-r10: 2
    └── Item 1
        └── bandEUTRA-v1090: 66
    """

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
    """返回一行前面的空格数量。"""
    return len(line) - len(line.lstrip())


def parse_release(log_text: str) -> Optional[str]:
    """
    解析 LTE Access Stratum Release。

    例如：
    accessStratumRelease: rel15
    accessStratumRelease-r13: rel13
    """

    patterns = [
        r"accessStratumRelease(?:[-_]r\d+)?\s*[:=]\s*(rel[-\s]?\d+)",
        r"access[-_\s]?Stratum[-_\s]?Release\s*[:=]\s*(rel[-\s]?\d+)",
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


def parse_ue_category(log_text: str) -> Optional[int]:
    """
    解析 UE Category。

    例如：
    ue-Category: 12
    ue-Category-r12: 12
    """

    patterns = [
        r"ue[-_]Category(?:[-_]r\d+)?\s*[:=]\s*(\d+)",
        r"ue[-_]category\s*[:=]\s*(\d+)",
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


def parse_lte_bands(log_text: str) -> List[int]:
    """
    解析日志中出现的 LTE Band。

    同时读取基础字段与扩展字段：
    - bandEUTRA-r10: 2
    - bandEUTRA-v1090: 66
    """

    patterns = [
        r"bandEUTRA(?:[-_]r\d+)\s*[:=]\s*(\d+)",
        r"bandEUTRA-v1090\s*[:=]\s*(\d+)",
    ]

    bands = []

    for pattern in patterns:
        matches = re.findall(
            pattern,
            log_text,
            re.IGNORECASE,
        )

        for value in matches:
            band = int(value)

            if band not in bands:
                bands.append(band)

    return sorted(bands)


def find_parent_combination_index(
    lines: List[str],
    marker_line_index: int,
    marker_indent: int,
) -> Optional[int]:
    """
    从 BandCombinationParameters 节点向上寻找所属的外层 Item 编号。

    示例：

    Item 35
      BandCombinationParameters-v1090
        Item 0
        Item 1

    返回 35。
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
            return int(item_match.group(2))

    return None


def extract_ca_blocks_with_index(
    lines: List[str],
    marker_pattern: str,
) -> List[Dict]:
    """
    提取指定类型的 BandCombinationParameters 块，
    并为每个块记录其外层 Item 编号。

    marker_pattern 示例：
    - BandCombinationParameters-r10
    - BandCombinationParameters-v1090
    """

    blocks = []

    for line_index, raw_line in enumerate(lines):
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

        for next_raw_line in lines[line_index + 1:]:
            next_line = clean_line(next_raw_line)

            if not next_line.strip():
                block_lines.append(next_raw_line)
                continue

            next_indent = get_indent(next_line)

            # 返回到相同或更上层节点时，
            # 当前 BandCombinationParameters 块结束。
            if next_indent <= marker_indent:
                break

            block_lines.append(next_raw_line)

        blocks.append(
            {
                "combination_index": combination_index,
                "lines": block_lines,
            }
        )

    return blocks


def parse_ca_block_items(
    block_lines: List[str],
    value_pattern: str,
) -> List[Optional[int]]:
    """
    解析一个 BandCombinationParameters 块中，
    每个外层 Item 对应的 Band。

    例如：

    Item 0
      BandParameters-r10
        bandEUTRA-r10: 2

    Item 1
      BandParameters-r10
        bandEUTRA-r10: 4

    返回：

    [2, 4]

    若扩展结构中某个 Item 没有 bandEUTRA-v1090，
    则对应位置返回 None，例如：

    [None, 66]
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
                    "indent": len(match.group(1)),
                    "item_index": int(
                        match.group(2)
                    ),
                }
            )

    if not item_positions:
        return []

    # 当前组合中，缩进最小的 Item 才是
    # 直接的 Component Carrier Item。
    #
    # 更深层 Item 通常位于 DL / UL / MIMO 参数中，
    # 不应被当成独立 CA Component Carrier。
    outer_item_indent = min(
        item["indent"]
        for item in item_positions
    )

    outer_items = [
        item
        for item in item_positions
        if item["indent"] == outer_item_indent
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

        item_lines = cleaned_lines[start:end]

        value = None

        for line in item_lines:
            value_match = re.search(
                value_pattern,
                line,
                re.IGNORECASE,
            )

            if value_match:
                value = int(
                    value_match.group(1)
                )
                break

        values.append(value)

    return values


def parse_lte_ca_combinations(
    log_text: str,
) -> List[str]:
    """
    解析 LTE CA 组合，并输出去重后的频段组合。

    基础字段示例：

    Item 35
      BandCombinationParameters-r10
        Item 0
          bandEUTRA-r10: 64
        Item 1
          bandEUTRA-r10: 64

    扩展字段示例：

    Item 35
      BandCombinationParameters-v1090
        Item 0
          bandEUTRA-v1090: 66
        Item 1
          bandEUTRA-v1090: 71

    最终输出：

    B66+B71

    规则：

    1. 基础与扩展块按外层 Item 编号匹配；
    2. 存在 bandEUTRA-v1090 时，优先使用扩展 Band；
    3. 无扩展字段时，继续使用基础 bandEUTRA-rXX；
    4. 组合去重，只保留第一次出现的顺序；
    5. 不输出 Item 编号、DL/UL 信息或字段来源。
    """

    lines = log_text.splitlines()

    # 基础 CA 组合，例如 BandCombinationParameters-r10。
    base_blocks = extract_ca_blocks_with_index(
        lines=lines,
        marker_pattern=(
            r"BandCombinationParameters-r\d+\b"
        ),
    )

    # LTE Band 扩展组合，例如 BandCombinationParameters-v1090。
    extension_blocks = extract_ca_blocks_with_index(
        lines=lines,
        marker_pattern=(
            r"BandCombinationParameters-v1090\b"
        ),
    )

    base_by_index: Dict[int, List[Optional[int]]] = {}
    extension_by_index: Dict[
        int,
        List[Optional[int]],
    ] = {}

    for block in base_blocks:
        combination_index = block[
            "combination_index"
        ]

        if combination_index is None:
            continue

        bands = parse_ca_block_items(
            block_lines=block["lines"],
            value_pattern=(
                r"bandEUTRA-r\d+\s*[:=]\s*(\d+)"
            ),
        )

        if bands:
            base_by_index[
                combination_index
            ] = bands

    for block in extension_blocks:
        combination_index = block[
            "combination_index"
        ]

        if combination_index is None:
            continue

        bands = parse_ca_block_items(
            block_lines=block["lines"],
            value_pattern=(
                r"bandEUTRA-v1090\s*[:=]\s*(\d+)"
            ),
        )

        if bands:
            extension_by_index[
                combination_index
            ] = bands

    all_indexes = sorted(
        set(base_by_index)
        | set(extension_by_index)
    )

    unique_combinations = []
    seen_combinations = set()

    for combination_index in all_indexes:
        base_bands = base_by_index.get(
            combination_index,
            [],
        )

        extension_bands = extension_by_index.get(
            combination_index,
            [],
        )

        resolved_bands = []

        max_items = max(
            len(base_bands),
            len(extension_bands),
        )

        for item_index in range(max_items):
            base_band = None
            extension_band = None

            if item_index < len(base_bands):
                base_band = base_bands[
                    item_index
                ]

            if item_index < len(extension_bands):
                extension_band = extension_bands[
                    item_index
                ]

            # 优先使用 LTE 扩展频段字段。
            if extension_band is not None:
                resolved_bands.append(
                    extension_band
                )
            elif base_band is not None:
                resolved_bands.append(base_band)

        # 只保留至少两个 Component Carrier 的 CA 组合。
        if len(resolved_bands) < 2:
            continue

        display_name = "+".join(
            f"B{band}"
            for band in resolved_bands
        )

        # 保留首次出现的顺序，删除重复组合。
        if display_name not in seen_combinations:
            seen_combinations.add(display_name)
            unique_combinations.append(display_name)

    return unique_combinations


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
            parse_lte_ca_combinations(log_text)
        ),
    }


def main():
    parser = argparse.ArgumentParser(
        description=(
            "Parse LTE UE Capability Information "
            "text log."
        )
    )

    parser.add_argument(
        "input_file",
        nargs="?",
        default="sample_lte.txt",
        help=(
            "输入日志文件，例如 "
            "ue_capability_lte.txt"
        ),
    )

    parser.add_argument(
        "-o",
        "--output",
        default="lte_capability.json",
        help=(
            "输出 JSON 文件名，默认："
            "lte_capability.json"
        ),
    )

    args = parser.parse_args()

    input_path = Path(args.input_file)
    output_path = Path(args.output)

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
        print(f"读取日志文件失败：{error}")
        return

    result = parse_lte_capability(log_text)

    print("LTE UE Capability Information")
    print("=" * 55)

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

    if not combinations:
        print("  None")
    else:
        for combination in combinations:
            print(f"  {combination}")

    try:
        output_path.write_text(
            json.dumps(
                result,
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
    except OSError as error:
        print(f"写入 JSON 文件失败：{error}")
        return

    print(
        "\nJSON 结果已保存到："
        f"{output_path.resolve()}"
    )


if __name__ == "__main__":
    main()