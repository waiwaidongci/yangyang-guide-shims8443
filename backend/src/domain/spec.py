"""电梯井道导轨垫片备料试算的台账字段和运行参数。"""

from decimal import Decimal, InvalidOperation

TITLE = "电梯井道导轨垫片备料试算"
DIRECTION = "稳健回归"
PROJECT = {
    "id": "yangyang-guide-shims",
    "title": TITLE,
    "direction": DIRECTION,
    "method": "Huber 回归与分组留出对比",
    "entities": "井道测量、批次试算、采购备料单",
    "dataset_name": "yangyang-guide-shims-demo",
}
MATERIAL_CODE = "GRS-STD"
FEATURES = ("rail_support_points", "survey_flagged_points")
SPLITS = ("train", "holdout", "pending")
COLUMNS = ("id", "site_id", "building_id", "split", *FEATURES, "actual_shims")

COLUMN_LABELS = {
    "id": "备料批次编号",
    "site_id": "工地编号",
    "building_id": "楼栋编号（工地内）",
    "split": "数据用途（train / holdout / pending）",
    "rail_support_points": "计划导轨支点数",
    "survey_flagged_points": "初测偏差标记点数",
    "actual_shims": "仓库实耗片数（领料减退料，待备料批次留空）",
}

PARAMETERS = {
    "huber_epsilon": {"label": "Huber 截断倍数", "type": "number", "default": 1.5, "min": 1.0, "max": 5.0, "step": 0.1},
    "reserve_rate": {"label": "备料余量比例", "type": "number", "default": 0.1, "min": 0.0, "max": 1.0, "step": 0.01},
    "pack_size": {"label": "供应商整包片数", "type": "integer", "default": 25, "min": 1, "max": 10000, "step": 1},
}
EXAMPLE_OPTIONS = {key: parameter["default"] for key, parameter in PARAMETERS.items()}


def parse_options(options: dict) -> dict[str, int | float]:
    if not isinstance(options, dict):
        raise ValueError("运行参数必须是对象。")
    unknown = options.keys() - PARAMETERS.keys()
    if unknown:
        raise ValueError("未知运行参数 " + "、".join(sorted(map(str, unknown))) + "。")

    result = {}
    for key, parameter in PARAMETERS.items():
        value = options.get(key, parameter["default"])
        if type(value) not in (int, float, str):
            raise ValueError(f"{key} 必须填写数值。")
        try:
            number = Decimal(str(value).strip())
        except InvalidOperation:
            raise ValueError(f"{key} 必须填写数值。") from None
        if not number.is_finite() or not parameter["min"] <= number <= parameter["max"]:
            raise ValueError(f"{key} 必须在 {parameter['min']} 到 {parameter['max']} 之间。")
        if parameter["type"] == "integer":
            if number != number.to_integral_value():
                raise ValueError(f"{key} 必须填写整数。")
            result[key] = int(number)
        else:
            result[key] = float(number)
    return result
