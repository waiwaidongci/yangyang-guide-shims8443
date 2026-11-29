"""在同一个训练设计矩阵上拟合普通最小二乘和固定尺度 Huber 回归。"""

from dataclasses import dataclass

import numpy as np

from .records import Record
from .spec import FEATURES

SCALE_FLOOR_PIECES = 1.0
MAX_ITERATIONS = 2000
FIT_TOLERANCE_PIECES = 1e-8


@dataclass(frozen=True, slots=True)
class LinearModel:
    intercept: float
    center: tuple[float, ...]
    scale: tuple[float, ...]
    centered_coefficients: tuple[float, ...]

    def predict(self, row: Record) -> float:
        return self.intercept + sum(
            coefficient * (value - center) / scale
            for coefficient, value, center, scale in zip(
                self.centered_coefficients, row.features, self.center, self.scale, strict=True
            )
        )

    def profile(self) -> dict:
        coefficients = [value / scale for value, scale in zip(self.centered_coefficients, self.scale, strict=True)]
        intercept = self.intercept - sum(value * center for value, center in zip(coefficients, self.center, strict=True))
        return {"intercept_pieces": intercept, "coefficients": dict(zip(FEATURES, coefficients, strict=True))}


@dataclass(frozen=True, slots=True)
class FittedModels:
    huber: LinearModel
    ols: LinearModel
    robust_scale: float
    cutoff: float
    iterations: int


def _model(standardized: np.ndarray, center: np.ndarray, scale: np.ndarray) -> LinearModel:
    return LinearModel(
        float(standardized[0]), tuple(map(float, center)), tuple(map(float, scale)), tuple(map(float, standardized[1:])),
    )


def fit_models(rows: list[Record], epsilon: float) -> FittedModels:
    """用 OLS 残差的 1.4826 × MAD 估计一次尺度，再用 IRLS 最小化 Huber 损失。"""
    features = np.array([row.features for row in rows], dtype=float)
    target = np.array([row.actual_shims for row in rows], dtype=float)
    center = features.mean(axis=0)
    scale = features.std(axis=0)
    if np.any(scale == 0):
        raise ValueError("训练特征需要变化，请补充不同支点数和偏差标记数的批次。")
    design = np.column_stack((np.ones(len(rows)), (features - center) / scale))

    try:
        ols, _, rank, _ = np.linalg.lstsq(design, target, rcond=None)
        if rank != design.shape[1]:
            raise ValueError("训练特征线性相关，无法分别估计支点数和偏差标记数的影响。")
        residuals = target - design @ ols
        mad = float(np.median(np.abs(residuals - np.median(residuals))))
        robust_scale = max(SCALE_FLOOR_PIECES, 1.4826 * mad)
        cutoff = epsilon * robust_scale
        huber = ols
        for iteration in range(1, MAX_ITERATIONS + 1):
            roots = np.sqrt(cutoff / np.maximum(cutoff, np.abs(residuals)))
            updated, _, _, _ = np.linalg.lstsq(design * roots[:, None], target * roots, rcond=None)
            delta = float(np.max(np.abs(design @ (updated - huber))))
            huber = updated
            residuals = target - design @ huber
            if delta <= FIT_TOLERANCE_PIECES:
                break
        else:
            raise ValueError("Huber 回归未在迭代上限内收敛，请核对训练记录或调整截断倍数。")
    except np.linalg.LinAlgError as error:
        raise ValueError("回归求解失败，请核对训练数据。") from error

    return FittedModels(_model(huber, center, scale), _model(ols, center, scale), robust_scale, cutoff, iteration)
