"""评估整工地留出误差，形成新工地的备料采购清单和复核明细。"""

from collections import defaultdict
from dataclasses import astuple
from hashlib import sha256
from json import dumps
from math import sqrt
from statistics import fmean, median

from .decisions import ESTIMATE_DECIMAL_PLACES, plan_orders
from .fitting import FittedModels, fit_models
from .records import Record, parse_rows, partition_rows
from .spec import DIRECTION, FEATURES, MATERIAL_CODE, TITLE, parse_options


def _scores(predictions: list[dict]) -> dict:
    values = {}
    for method in ("huber", "ols"):
        errors = [row[f"{method}_predicted_pieces"] - row["actual_shims"] for row in predictions]
        absolute = list(map(abs, errors))
        values[f"{method}_mae"] = fmean(absolute)
        values[f"{method}_rmse"] = sqrt(fmean(error * error for error in errors))
        values[f"{method}_median_absolute_error"] = float(median(absolute))
        values[f"{method}_bias"] = fmean(errors)
    return values


def _holdout(rows: list[Record], models: FittedModels) -> tuple[list[dict], list[dict]]:
    groups = defaultdict(list)
    predictions = []
    for row in rows:
        prediction = {
            "id": row.id, "site_id": row.site_id, "building_id": row.building_id,
            "actual_shims": row.actual_shims,
            "huber_predicted_pieces": models.huber.predict(row),
            "ols_predicted_pieces": models.ols.predict(row),
        }
        predictions.append(prediction)
        groups[row.site_id].append(prediction)
    by_site = [{"site_id": site, "row_count": len(site_rows), **_scores(site_rows)}
               for site, site_rows in sorted(groups.items())]
    return predictions, by_site


def _downweighted(rows: list[Record], models: FittedModels) -> list[dict]:
    flagged = []
    for row in rows:
        actual = row.actual_shims
        predicted = models.huber.predict(row)
        residual = actual - predicted
        if abs(residual) > models.cutoff:
            flagged.append({
                "id": row.id, "site_id": row.site_id, "building_id": row.building_id,
                "actual_shims": actual, "huber_predicted_pieces": predicted, "residual_pieces": residual,
                "huber_weight": models.cutoff / abs(residual),
            })
    return sorted(flagged, key=lambda row: (row["huber_weight"], row["id"]))


def analyze(rows: list[Record] | list[dict[str, str]], options: dict) -> dict:
    settings = parse_options(options)
    typed = rows if isinstance(rows, list) and all(isinstance(row, Record) for row in rows) else parse_rows(rows)
    ordered = sorted(typed, key=lambda row: (row.site_id, row.building_id, row.id))
    partitions = partition_rows(ordered)
    training, holdout, pending = (partitions[key] for key in ("train", "holdout", "pending"))
    sites = {key: sorted({row.site_id for row in group}) for key, group in partitions.items()}
    if len(training) < 6 or len(sites["train"]) < 2:
        raise ValueError("训练分区至少需要两个工地和六条结算批次。")
    if not holdout or not pending:
        raise ValueError("台账需要至少一个留出工地和一个待备料工地。")

    models = fit_models(training, settings["huber_epsilon"])
    predictions, by_site = _holdout(holdout, models)
    downweighted = _downweighted(training, models)
    items, pending_estimates = plan_orders(pending, models, training, settings["reserve_rate"], settings["pack_size"])
    ledger = dumps([astuple(row) for row in ordered], ensure_ascii=False, separators=(",", ":"))
    return {
        "metrics": {
            "train_rows": len(training), "holdout_rows": len(holdout), "pending_rows": len(pending),
            "downweighted_train_rows": len(downweighted), "review_sites": sum(item["review_required"] for item in items),
            "huber_order_pieces": sum(item["huber_order_pieces"] for item in items),
            "ols_order_pieces": sum(item["ols_order_pieces"] for item in items),
            **_scores(predictions),
        },
        "items": items,
        "details": {
            "title": TITLE, "direction": DIRECTION, "material_code": MATERIAL_CODE, "options": settings,
            "scope": "物资组用历史领退料台账估算同一料号的待备料实耗，按工地形成采购试算。",
            "features": list(FEATURES),
            "ledger_sha256": sha256(ledger.encode("utf-8")).hexdigest(),
            "sites_by_split": sites,
            "methods": {"huber": models.huber.profile(), "ols": models.ols.profile()},
            "huber_fit": {
                "scale_pieces": models.robust_scale, "cutoff_pieces": models.cutoff, "iterations": models.iterations,
                "scale_method": "用训练集最小二乘残差的 1.4826 倍 MAD 固定尺度，最小尺度为 1 片。",
                "weight_rule": "残差绝对值超过截断值时，权重等于截断值除以残差绝对值。",
            },
            "holdout_scoring": "按全部留出批次的原始预测评分，误差单位为片，偏差定义为预测减实耗。",
            "holdout_by_site": by_site,
            "holdout_predictions": predictions,
            "downweighted_training_rows": downweighted,
            "pending_estimates": pending_estimates,
            "order_rule": (
                f"批次负预测按零片计入，按工地汇总至 {ESTIMATE_DECIMAL_PLACES} 位小数，"
                "加备料余量后向上取整至片，再按供应商包规向上取整至包。"
            ),
        },
    }
