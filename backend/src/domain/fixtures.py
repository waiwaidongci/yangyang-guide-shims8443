"""生成海岳电梯物资组的单料号试算台账，复现异常历史领退料和新工地备料。"""

from random import Random

from .spec import COLUMNS

DEMO_SEED = 20261129


def demo_rows() -> list[dict[str, str]]:
    rng = Random(DEMO_SEED)
    rows = []
    # 五个训练工地、两个留出工地，每个工地包含三个楼栋的多个备料批次。
    history = (
        ("HY-FJ", "train", 0), ("HY-HW", "train", 2), ("HY-QY", "train", -2),
        ("HY-YA", "train", 1), ("HY-JH", "train", -1),
        ("HY-WS", "holdout", -1), ("HY-XL", "holdout", 1),
    )
    adjustments = {
        "HY-FJ-01-01": 94,  # 仓库一次补领使实耗偏高。
        "HY-HW-02-03": 147,
        "HY-YA-03-04": -64,  # 集中退料使实耗偏低。
        "HY-XL-01-02": 41,  # 留出集中保留一次异常实耗。
    }
    for site, split, site_shift in history:
        for building in range(1, 4):
            for lot in range(1, 5):
                lot_id = f"{site}-{building:02}-{lot:02}"
                supports = rng.randint(34, 135)
                flagged = rng.randint(5, 31)
                actual = round(4 + 0.58 * supports + 1.65 * flagged + site_shift + rng.gauss(0, 2.5))
                actual += adjustments.get(lot_id, 0)
                values = (lot_id, site, f"{building:02}", split, supports, flagged, actual)
                rows.append(dict(zip(COLUMNS, map(str, values), strict=True)))

    pending = (
        ("HY-CB", "01", "01", 76, 14), ("HY-CB", "02", "01", 91, 23),
        ("HY-LF", "01", "01", 125, 28), ("HY-LF", "01", "02", 152, 37),
        ("HY-LF", "02", "01", 63, 11),
    )
    for site, building, lot, supports, flagged in pending:
        values = (f"{site}-{building}-{lot}", site, building, "pending", supports, flagged, "")
        rows.append(dict(zip(COLUMNS, map(str, values), strict=True)))
    return rows
