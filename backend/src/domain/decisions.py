"""把待备料批次的预测汇总为按工地采购的整包数量。"""

from collections import defaultdict
from decimal import ROUND_CEILING, Decimal
from math import fsum

from .fitting import FittedModels
from .records import Record
from .spec import FEATURES, MATERIAL_CODE

ESTIMATE_DECIMAL_PLACES = 8


def order_quantity(estimate: float, reserve_rate: float, pack_size: int) -> tuple[int, int, int]:
    # 把计算尾差限制在八位小数，避免整数边界上的浮点噪声造成多买一包。
    pieces = Decimal(str(round(estimate, ESTIMATE_DECIMAL_PLACES)))
    reserved = pieces * (1 + Decimal(str(reserve_rate)))
    required = int(reserved.to_integral_value(rounding=ROUND_CEILING))
    packs = (required + pack_size - 1) // pack_size
    return required, packs, packs * pack_size


def plan_orders(
    rows: list[Record], models: FittedModels, training: list[Record], reserve_rate: float, pack_size: int
) -> tuple[list[dict], list[dict]]:
    bounds = {}
    for field in FEATURES:
        values = [getattr(row, field) for row in training]
        bounds[field] = min(values), max(values)
    groups = defaultdict(list)
    lot_estimates = []
    for row in rows:
        huber = models.huber.predict(row)
        ols = models.ols.predict(row)
        outside = [field for field, (low, high) in bounds.items() if not low <= getattr(row, field) <= high]
        lot = {
            "id": row.id, "site_id": row.site_id, "building_id": row.building_id,
            "huber_raw_pieces": huber, "ols_raw_pieces": ols,
            "huber_estimated_pieces": max(0.0, huber), "ols_estimated_pieces": max(0.0, ols),
            "out_of_training_range": outside,
        }
        lot_estimates.append(lot)
        groups[row.site_id].append(lot)

    orders = []
    for site, lots in sorted(groups.items()):
        huber = fsum(lot["huber_estimated_pieces"] for lot in lots)
        ols = fsum(lot["ols_estimated_pieces"] for lot in lots)
        needed, packs, pieces = order_quantity(huber, reserve_rate, pack_size)
        ols_needed, ols_packs, ols_pieces = order_quantity(ols, reserve_rate, pack_size)
        reasons = []
        if any(lot["out_of_training_range"] for lot in lots):
            reasons.append("待备料特征超出训练范围")
        if any(
            round(min(lot["huber_raw_pieces"], lot["ols_raw_pieces"]), ESTIMATE_DECIMAL_PLACES) < 0
            for lot in lots
        ):
            reasons.append("负预测按零片计入")
        if packs != ols_packs:
            reasons.append("两种模型的整包数量有差异")
        orders.append({
            "site_id": site,
            "material_code": MATERIAL_CODE,
            "building_count": len({lot["building_id"] for lot in lots}),
            "lot_count": len(lots),
            "reserve_rate": reserve_rate,
            "pack_size": pack_size,
            "huber_estimated_pieces": huber,
            "ols_estimated_pieces": ols,
            "huber_required_pieces": needed,
            "ols_required_pieces": ols_needed,
            "huber_order_packs": packs,
            "ols_order_packs": ols_packs,
            "huber_order_pieces": pieces,
            "ols_order_pieces": ols_pieces,
            "order_delta_pieces": pieces - ols_pieces,
            "review_required": bool(reasons),
            "review_reason": "、".join(reasons),
        })
    return orders, lot_estimates
