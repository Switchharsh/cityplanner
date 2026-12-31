"""Travel mode choice: logit shares and perceived time W (design sections 4.4, 5)."""

from __future__ import annotations

from collections.abc import Mapping

import numpy as np

from metro.rail import FloatArray


def _utility_weights(
    times: Mapping[str, FloatArray], constants: Mapping[str, float], theta: float
) -> tuple[dict[str, FloatArray], FloatArray, FloatArray]:
    """Return exp(-theta (time + constant)) per mode, the row minimum and the row sums.

    Each weight is scaled by the row minimum of (time + constant) before exp, so no
    overflow occurs. Unavailable modes (inf time) get weight 0. A row where every mode is
    unavailable has total 0.
    """
    if theta <= 0:
        raise ValueError(f"theta must be positive, got {theta}")
    names = list(times)
    cost = {m: np.asarray(times[m], dtype=np.float64) + constants[m] for m in names}
    stacked = np.stack([cost[m] for m in names])
    finite = np.isfinite(stacked)
    has = np.any(finite, axis=0)
    best = np.where(has, np.min(np.where(finite, stacked, np.inf), axis=0), 0.0)
    weights: dict[str, FloatArray] = {}
    for i, m in enumerate(names):
        weights[m] = np.where(finite[i], np.exp(-theta * (stacked[i] - best)), 0.0)
    total = np.zeros_like(best)
    for w in weights.values():
        total = total + w
    return weights, best, total


def shares(
    times: Mapping[str, FloatArray], constants: Mapping[str, float], *, theta: float
) -> dict[str, FloatArray]:
    """Logit share per mode. Each row sums to 1, or to 0 when every mode is unavailable."""
    weights, _, total = _utility_weights(times, constants, theta)
    result: dict[str, FloatArray] = {}
    for m, w in weights.items():
        share = np.zeros_like(total)
        np.divide(w, total, out=share, where=total > 0)
        result[m] = share
    return result


def perceived_time(
    times: Mapping[str, FloatArray], constants: Mapping[str, float], *, theta: float
) -> FloatArray:
    """W = -(1/theta) ln(sum over modes of exp(-theta (time + constant))), in minutes.

    Returns inf where every mode is unavailable.
    """
    _, best, total = _utility_weights(times, constants, theta)
    has = total > 0
    log_total = np.log(np.where(has, total, 1.0))
    # best is the row minimum, so total >= 1 wherever a mode is available.
    w = best - log_total / theta
    return np.asarray(np.where(has, w, np.inf), dtype=np.float64)


def shares_and_perceived_time(
    times: Mapping[str, FloatArray], constants: Mapping[str, float], *, theta: float
) -> tuple[dict[str, FloatArray], FloatArray]:
    """Shares and perceived time together, from one pass over the mode weights.

    Gives the same values as `shares` and `perceived_time` called separately.
    """
    weights, best, total = _utility_weights(times, constants, theta)
    has = total > 0
    chosen: dict[str, FloatArray] = {}
    for mode, w in weights.items():
        share = np.zeros_like(total)
        np.divide(w, total, out=share, where=has)
        chosen[mode] = share
    log_total = np.log(np.where(has, total, 1.0))
    w_min = np.asarray(np.where(has, best - log_total / theta, np.inf), dtype=np.float64)
    return chosen, w_min
