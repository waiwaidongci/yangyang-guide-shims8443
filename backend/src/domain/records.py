"""将单料号备料台账转换为带数据用途和数量单位的记录。"""

from dataclasses import dataclass

from .spec import COLUMNS, SPLITS

MAX_SUPPORT_POINTS = 10_000
MAX_ACTUAL_SHIMS = 1_000_000
COLUMN_SET = frozenset(COLUMNS)


@dataclass(frozen=True, slots=True)
class Record:
    id: str
    site_id: str
    building_id: str
    split: str
    rail_support_points: int
    survey_flagged_points: int
    actual_shims: int | None

    def __post_init__(self) -> None:
        for key in ("id", "site_id", "building_id"):
            value = getattr(self, key)
            if not isinstance(value, str) or not value.strip() or len(value) > 80 or not value.isprintable():
                raise ValueError(f"{key} 必须填写 1 到 80 个可打印字符。")
        if self.split not in SPLITS:
            raise ValueError("split 必须为 train、holdout 或 pending。")
        _check_quantity(self.rail_support_points, "rail_support_points", 1, MAX_SUPPORT_POINTS)
        _check_quantity(self.survey_flagged_points, "survey_flagged_points", 0, self.rail_support_points)
        if self.split == "pending":
            if self.actual_shims is not None:
                raise ValueError("待备料批次的 actual_shims 必须留空。")
        else:
            _check_quantity(self.actual_shims, "actual_shims", 0, MAX_ACTUAL_SHIMS)

    @property
    def features(self) -> tuple[int, int]:
        return self.rail_support_points, self.survey_flagged_points


def _check_quantity(value: int | None, key: str, lower: int, upper: int) -> None:
    if type(value) is not int or not lower <= value <= upper:
        raise ValueError(f"{key} 必须是 {lower} 到 {upper} 之间的整数。")


def _parse_integer(text: str, key: str) -> int:
    if not text.isascii() or not text.isdecimal():
        raise ValueError(f"{key} 必须填写非负整数。")
    digits = text.lstrip("0") or "0"
    if len(digits) > len(str(MAX_ACTUAL_SHIMS)):
        raise ValueError(f"{key} 超出可接受的数量范围。")
    return int(digits)


def _parse_row(raw: dict[str, str], line: int) -> Record:
    row = f"CSV 第 {line} 行"
    if not isinstance(raw, dict):
        raise ValueError(f"{row} 必须是字段对象。")
    if raw.keys() != COLUMN_SET:
        missing = "、".join(sorted(COLUMN_SET - raw.keys())) or "无"
        extra = "、".join(sorted(map(str, raw.keys() - COLUMN_SET))) or "无"
        raise ValueError(f"{row} 的字段不匹配（缺少 {missing}，多出 {extra}）。")
    if any(not isinstance(raw[key], str) for key in COLUMNS):
        raise ValueError(f"{row} 的所有字段都必须是 CSV 文本。")
    values = {key: raw[key].strip() for key in COLUMNS}
    try:
        actual_text = values["actual_shims"]
        return Record(
            values["id"], values["site_id"], values["building_id"], values["split"],
            _parse_integer(values["rail_support_points"], "rail_support_points"),
            _parse_integer(values["survey_flagged_points"], "survey_flagged_points"),
            _parse_integer(actual_text, "actual_shims") if actual_text else None,
        )
    except ValueError as error:
        raise ValueError(f"{row} 的{error}") from None


def partition_rows(rows: list[Record]) -> dict[str, list[Record]]:
    """工地是留出单位，同一工地下的楼栋和批次随工地进入同一分区。"""
    if not rows:
        raise ValueError("备料台账至少需要一行数据。")
    ids: set[str] = set()
    site_split: dict[str, str] = {}
    partitions: dict[str, list[Record]] = {split: [] for split in SPLITS}
    for record in rows:
        if record.id in ids:
            raise ValueError(f"备料批次编号 {record.id} 重复。")
        ids.add(record.id)
        if site_split.setdefault(record.site_id, record.split) != record.split:
            raise ValueError(f"工地 {record.site_id} 跨数据分区，需按整工地划分。")
        partitions[record.split].append(record)
    return partitions


def parse_rows(raw_rows: list[dict[str, str]]) -> list[Record]:
    if not isinstance(raw_rows, list):
        raise ValueError("备料台账必须是 CSV 行列表。")
    records = [_parse_row(raw, line) for line, raw in enumerate(raw_rows, start=2)]
    partition_rows(records)
    return records
