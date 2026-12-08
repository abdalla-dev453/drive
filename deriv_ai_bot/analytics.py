"""No-lookahead candle backtesting and basic risk-adjusted performance metrics."""

from __future__ import annotations

import math
import time
from pathlib import Path
from typing import Any, cast

import numpy as np

from .indicators import feature_frame
from .strategy import trend_signal


def validate_candles(candles: list[dict], *, now_epoch: int | None = None) -> list[dict]:
    required = {"epoch", "open", "high", "low", "close"}
    if not candles:
        raise ValueError("Historical candle dataset is empty")
    current = int(time.time()) if now_epoch is None else now_epoch
    result = []
    prior = -1
    for index, candle in enumerate(candles):
        missing = required - candle.keys()
        if missing:
            raise ValueError(f"Candle {index} is missing required fields: {', '.join(sorted(missing))}")
        try:
            epoch = int(candle["epoch"])
            values = {key: float(candle[key]) for key in ("open", "high", "low", "close")}
            volume = float(candle.get("volume", 0) or 0)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"Candle {index} contains a non-numeric field") from exc
        if epoch < 0 or epoch <= prior:
            raise ValueError(f"Candle {index} timestamp is duplicated or out of order")
        if epoch > current:
            raise ValueError(f"Candle {index} timestamp is in the future")
        if not all(math.isfinite(value) for value in (*values.values(), volume)):
            raise ValueError(f"Candle {index} contains a missing or non-finite value")
        if (
            min(values.values()) <= 0
            or values["high"] < max(values["open"], values["close"], values["low"])
            or values["low"] > min(values["open"], values["close"], values["high"])
            or volume < 0
        ):
            raise ValueError(f"Candle {index} has invalid OHLCV relationships")
        prior = epoch
        result.append({"epoch": epoch, **values, "volume": volume})
    return result


def load_candles(path: str | Path, *, now_epoch: int | None = None) -> list[dict]:
    """Load a validated CSV or Parquet historical candle file."""
    import pandas as pd

    source = Path(path)
    suffix = source.suffix.lower()
    if suffix == ".csv":
        frame = pd.read_csv(source)
    elif suffix in {".parquet", ".pq"}:
        frame = pd.read_parquet(source)
    else:
        raise ValueError("Historical data file must use .csv, .parquet, or .pq")
    return validate_candles(frame.to_dict("records"), now_epoch=now_epoch)


def performance(
    pnl: list[float], *, epochs: list[int] | None = None, starting_balance: float | None = None
) -> dict:
    values = np.asarray(pnl, dtype=float)
    wins, losses = values[values > 0], values[values < 0]
    initial = starting_balance or 0.0
    equity = initial + np.cumsum(values)
    peak = np.maximum.accumulate(np.r_[initial, equity])[1:] if len(equity) else np.array([])
    dd = peak - equity if len(equity) else np.array([])
    underwater = 0
    max_duration = 0
    for drawdown in dd:
        underwater = underwater + 1 if drawdown > 0 else 0
        max_duration = max(max_duration, underwater)
    gross_loss = abs(float(losses.sum()))
    downside = np.minimum(values, 0)
    downside_deviation = float(np.sqrt(np.mean(np.square(downside)))) if len(downside) else 0.0
    net = float(values.sum())
    elapsed_years = (
        max((epochs[-1] - epochs[0]) / (365.25 * 86400), 0.0) if epochs and len(epochs) > 1 else 0.0
    )
    final_balance = initial + net
    cagr = (
        float((final_balance / initial) ** (1 / elapsed_years) - 1)
        if initial > 0 and final_balance > 0 and elapsed_years > 0
        else None
    )
    return {
        "total_trades": len(values),
        "wins": len(wins),
        "losses": len(losses),
        "win_rate": float(len(wins) / len(values)) if len(values) else 0.0,
        "gross_profit": float(wins.sum()),
        "gross_loss": gross_loss,
        "net_profit": net,
        "profit_factor": float(wins.sum() / gross_loss)
        if gross_loss
        else None
        if len(wins)
        else 0.0,
        "expectancy": float(values.mean()) if len(values) else 0.0,
        "average_win": float(wins.mean()) if len(wins) else 0.0,
        "average_loss": float(losses.mean()) if len(losses) else 0.0,
        "largest_win": float(wins.max()) if len(wins) else 0.0,
        "largest_loss": float(losses.min()) if len(losses) else 0.0,
        "max_drawdown": float(dd.max()) if len(dd) else 0.0,
        "max_drawdown_duration_trades": max_duration,
        "sortino": float(values.mean() / downside_deviation * math.sqrt(252))
        if len(values) and downside_deviation > 0
        else 0.0,
        "calmar": net / float(dd.max()) if len(dd) and dd.max() > 0 else 0.0,
        "cagr": cagr,
        "sharpe": float(values.mean() / values.std(ddof=1) * math.sqrt(252))
        if len(values) > 1 and values.std(ddof=1) > 0
        else 0.0,
    }


def backtest(
    candles: list[dict],
    *,
    symbol="R_100",
    timeframe="5m",
    stake=1.0,
    spread_fraction=0.0002,
    slippage_fraction=0.0001,
    commission_per_trade=0.0,
    payout_fraction=0.8,
    starting_balance=1000.0,
    min_confidence=0.70,
    dataset_type="unverified",
) -> dict:
    candles = validate_candles(candles)
    frame = feature_frame(candles).replace({np.nan: None})
    rows = cast(list[dict[str, Any]], frame.to_dict("records"))
    trades = []
    # Signal uses data through i; settlement uses the next candle, never the signal candle's future.
    for i in range(55, len(rows) - 1):
        signal = trend_signal(
            rows[: i + 1], symbol=symbol, timeframe=timeframe, min_confidence=min_confidence
        )
        if signal.direction.value == "NO_TRADE":
            continue
        entry, expiry = rows[i]["close"], rows[i + 1]["close"]
        win = expiry > entry if signal.direction.value == "CALL" else expiry < entry
        pnl = stake * payout_fraction if win else -stake
        cost = stake * (spread_fraction + slippage_fraction) + commission_per_trade
        trades.append(
            {
                "epoch": rows[i]["epoch"],
                "direction": signal.direction.value,
                "stake": stake,
                "pnl": pnl - cost,
                "confidence": signal.confidence,
                "regime": signal.market_regime,
                "symbol": symbol,
                "timeframe": timeframe,
                "strategy": signal.strategy,
                "news_state": signal.news_state,
            }
        )
    return {
        "metrics": performance(
            [t["pnl"] for t in trades],
            epochs=[t["epoch"] for t in trades],
            starting_balance=starting_balance,
        ),
        "dataset_type": dataset_type,
        "trades": trades,
        "equity_curve": [float(x) for x in np.cumsum([t["pnl"] for t in trades])],
        "daily_pnl": _period_pnl(trades, "day"),
        "monthly_pnl": _period_pnl(trades, "month"),
        "performance_by_regime": {
            regime: performance([t["pnl"] for t in trades if t["regime"] == regime])
            for regime in sorted({t["regime"] for t in trades})
        },
        "performance_by_symbol": {
            group: performance([t["pnl"] for t in trades if t["symbol"] == group])
            for group in sorted({t["symbol"] for t in trades})
        },
        "performance_by_timeframe": {
            group: performance([t["pnl"] for t in trades if t["timeframe"] == group])
            for group in sorted({t["timeframe"] for t in trades})
        },
        "performance_by_strategy": {
            group: performance([t["pnl"] for t in trades if t["strategy"] == group])
            for group in sorted({t["strategy"] for t in trades})
        },
        "performance_by_news_state": {
            group: performance([t["pnl"] for t in trades if t["news_state"] == group])
            for group in sorted({t["news_state"] for t in trades})
        },
    }


def _period_pnl(trades: list[dict], period: str) -> dict[str, float]:
    totals: dict[str, float] = {}
    unit = {"day": "D", "month": "M"}[period]
    for trade in trades:
        at = np.datetime64(int(trade["epoch"]), "s").astype(f"datetime64[{unit}]")
        key = str(at)
        totals[key] = totals.get(key, 0.0) + float(trade["pnl"])
    return totals


def walk_forward(candles: list[dict], train_size: int, test_size: int, **kwargs) -> list[dict]:
    """Sequential out-of-sample windows; this baseline has no parameter optimizer."""
    if train_size < 60 or test_size < 2:
        raise ValueError("train_size >= 60 and test_size >= 2 required")
    result = []
    start = 0
    while start + train_size + test_size <= len(candles):
        # Include training history for indicator warm-up; score trades only in each isolated test slice.
        history = candles[start : start + train_size]
        test = candles[start + train_size : start + train_size + test_size]
        run = backtest(history + test, **kwargs)
        cutoff = test[0]["epoch"]
        trades = [trade for trade in run["trades"] if trade["epoch"] >= cutoff]
        result.append(
            {
                "test_start": cutoff,
                "metrics": performance([t["pnl"] for t in trades]),
                "trades": trades,
            }
        )
        start += test_size
    return result
