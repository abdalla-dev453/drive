"""Explainable trend-following rules; never treats a score as a prediction probability."""

from __future__ import annotations

import math
from typing import Any

from .domain import Direction, Signal


def market_regime(row: dict[str, Any], news_risk: bool = False) -> str:
    if news_risk:
        return "NEWS_RISK"
    if not row or any(
        not isinstance(row.get(k), (int, float)) or not math.isfinite(row[k])
        for k in ("close", "ema21", "ema50", "adx14", "atr14")
    ):
        return "UNDEFINED"
    vol_pct = row.get("volatility_percentile")
    if isinstance(vol_pct, (int, float)) and math.isfinite(vol_pct):
        if vol_pct >= 0.90:
            return "HIGH_VOLATILITY"
        if vol_pct <= 0.10:
            return "LOW_VOLATILITY"
    if row["adx14"] < 18:
        return "RANGE"
    if row["ema21"] > row["ema50"]:
        return "STRONG_UPTREND" if row["adx14"] >= 25 else "WEAK_UPTREND"
    if row["ema21"] < row["ema50"]:
        return "STRONG_DOWNTREND" if row["adx14"] >= 25 else "WEAK_DOWNTREND"
    return "UNDEFINED"


def trend_signal(
    rows: list[dict[str, Any]],
    *,
    symbol: str,
    timeframe: str = "5m",
    min_confidence: float = 0.70,
    news_risk: bool = False,
    news_state: str | None = None,
    stale: bool = False,
) -> Signal:
    news_state = news_state or ("BLACKOUT" if news_risk else "UNAVAILABLE")
    if stale or len(rows) < 55:
        return Signal(
            strategy="trend_following_v1",
            symbol=symbol,
            timeframe=timeframe,
            direction=Direction.NO_TRADE,
            confidence=0.0,
            blocking_reasons=["stale or insufficient completed candles"],
            data_freshness="STALE" if stale else "INVALID",
            news_state=news_state,
        )
    row = rows[-1]
    regime = market_regime(row, news_risk)
    reasons, blocks = [], []
    if news_risk:
        blocks.append("high-impact news blackout")
    if regime in ("UNDEFINED", "NEWS_RISK", "RANGE"):
        blocks.append(f"regime {regime} is disabled")
    vals = [
        row.get(k)
        for k in (
            "close",
            "ema9",
            "ema21",
            "ema50",
            "rsi14",
            "adx14",
            "atr14",
            "donchian_high",
            "donchian_low",
        )
    ]
    if any(not isinstance(v, (int, float)) or not math.isfinite(v) for v in vals):
        blocks.append("indicator warm-up incomplete")
    if blocks:
        return Signal(
            strategy="trend_following_v1",
            symbol=symbol,
            timeframe=timeframe,
            direction=Direction.NO_TRADE,
            confidence=0.0,
            blocking_reasons=blocks,
            indicator_snapshot=row,
            market_regime=regime,
            news_state=news_state,
        )
    direction = Direction.NO_TRADE
    trend_score = momentum = confirmation = 0
    if regime.endswith("UPTREND"):
        trend_score = int(
            row["ema9"] > row["ema21"]
            and row["ema21"] > row["ema50"]
            and row["close"] > row["ema50"]
        )
        momentum = int(50 < row["rsi14"] < 72)
        confirmation = int(row["close"] > row["donchian_high"] or row["close"] > row["ema9"])
        direction = (
            Direction.CALL if trend_score and momentum and confirmation else Direction.NO_TRADE
        )
    elif regime.endswith("DOWNTREND"):
        trend_score = int(
            row["ema9"] < row["ema21"]
            and row["ema21"] < row["ema50"]
            and row["close"] < row["ema50"]
        )
        momentum = int(28 < row["rsi14"] < 50)
        confirmation = int(row["close"] < row["donchian_low"] or row["close"] < row["ema9"])
        direction = (
            Direction.PUT if trend_score and momentum and confirmation else Direction.NO_TRADE
        )
    strength = min(float(row["adx14"]) / 40, 1.0)
    confidence = 0.4 * trend_score + 0.3 * momentum + 0.2 * strength + 0.1 * confirmation
    if direction == Direction.NO_TRADE or confidence < min_confidence:
        blocks.append("trend, momentum, confirmation, or confidence threshold not met")
        direction = Direction.NO_TRADE
    else:
        reasons = [
            "EMA alignment",
            "RSI momentum",
            "ADX trend strength",
            "price continuation",
        ]
    return Signal(
        strategy="trend_following_v1",
        symbol=symbol,
        timeframe=timeframe,
        direction=direction,
        confidence=confidence,
        entry_reason=reasons,
        blocking_reasons=blocks,
        indicator_snapshot=row,
        market_regime=regime,
        news_state=news_state,
    )
