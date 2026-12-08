"""No-lookahead candle backtesting and basic risk-adjusted performance metrics."""

from __future__ import annotations

import hashlib
import itertools
import json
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
            raw_epoch = candle["epoch"]
            epoch = int(raw_epoch)
            if isinstance(raw_epoch, float) and raw_epoch != epoch:
                raise ValueError("timestamp is not an integer epoch")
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
    """Load validated CSV, Parquet, or canonical JSON candle data."""
    import pandas as pd

    source = Path(path)
    suffix = source.suffix.lower()
    if suffix == ".csv":
        frame = pd.read_csv(source)
    elif suffix in {".parquet", ".pq"}:
        try:
            frame = pd.read_parquet(source)
        except ImportError as exc:
            raise ValueError("Parquet input requires the optional dependency: pip install .[parquet]") from exc
    elif suffix == ".json":
        value = json.loads(source.read_text(encoding="utf-8"))
        if not isinstance(value, list):
            raise ValueError("JSON historical candle data must be a list of candle objects")
        frame = pd.DataFrame(value)
    else:
        raise ValueError("Historical data file must use .csv, .parquet, .pq, or .json")
    return validate_candles(frame.to_dict("records"), now_epoch=now_epoch)


def performance(
    pnl: list[float], *, epochs: list[int] | None = None, starting_balance: float | None = None
) -> dict:
    values = np.asarray(pnl, dtype=float)
    if not np.isfinite(values).all():
        raise ValueError("PnL values must be finite")
    if epochs is not None and len(epochs) != len(values):
        raise ValueError("Each PnL value must have exactly one timestamp")
    if epochs is not None and any(left > right for left, right in itertools.pairwise(epochs)):
        raise ValueError("PnL timestamps must be chronological")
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
    net = float(values.sum())
    elapsed_years = (
        max((epochs[-1] - epochs[0]) / (365.25 * 86400), 0.0) if epochs and len(epochs) > 1 else 0.0
    )
    final_balance = initial + net
    cagr = (
        float((final_balance / initial) ** (1 / elapsed_years) - 1)
        if initial > 0 and final_balance > 0 and elapsed_years >= 1
        else None
    )
    daily_returns: list[float] = []
    if epochs and len(values):
        daily = _period_pnl(
            [{"epoch": int(epoch), "pnl": float(value)} for epoch, value in zip(epochs, values)],
            "day",
        )
        balance = initial
        for daily_profit in daily.values():
            if balance > 0:
                daily_returns.append(daily_profit / balance)
            balance += daily_profit
    returns = np.asarray(daily_returns, dtype=float)
    downside_returns = np.minimum(returns, 0)
    downside_deviation = (
        float(np.sqrt(np.mean(np.square(downside_returns)))) if len(returns) else 0.0
    )
    sharpe = (
        float(returns.mean() / returns.std(ddof=1) * math.sqrt(252))
        if len(returns) > 1 and returns.std(ddof=1) > 0
        else None
    )
    sortino = (
        float(returns.mean() / downside_deviation * math.sqrt(252))
        if len(returns) > 1 and downside_deviation > 0
        else None
    )
    drawdown_fraction = (
        float(np.max(np.divide(dd, peak, out=np.zeros_like(dd), where=peak > 0)))
        if len(dd) and initial > 0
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
        "max_drawdown_fraction": drawdown_fraction,
        "max_drawdown_duration_trades": max_duration,
        "sortino_daily": sortino,
        "sortino": sortino,
        "sharpe_daily": sharpe,
        "calmar": net / float(dd.max()) if len(dd) and dd.max() > 0 else None,
        "cagr": cagr,
        "sharpe": sharpe,
        "metric_return_period": "daily UTC; zero risk-free rate",
        "equity_curve": [float(x) for x in equity],
        "drawdown_curve": [float(x) for x in dd],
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
    dataset_manifest: dict | None = None,
) -> dict:
    candles = validate_candles(candles)
    numeric_parameters = {
        "stake": stake,
        "spread_fraction": spread_fraction,
        "slippage_fraction": slippage_fraction,
        "commission_per_trade": commission_per_trade,
        "payout_fraction": payout_fraction,
        "starting_balance": starting_balance,
        "min_confidence": min_confidence,
    }
    if any(not math.isfinite(value) for value in numeric_parameters.values()):
        raise ValueError("Backtest parameters must be finite")
    if (
        stake <= 0
        or min(spread_fraction, slippage_fraction, commission_per_trade) < 0
        or payout_fraction < 0
        or starting_balance <= 0
        or not 0 <= min_confidence <= 1
    ):
        raise ValueError("Backtest stake, costs, payout, balance, or confidence is invalid")
    if dataset_type not in {"unverified", "synthetic", "provider_history"}:
        raise ValueError("dataset_type must be unverified, synthetic, or provider_history")
    frame = feature_frame(candles).replace({np.nan: None})
    rows = cast(list[dict[str, Any]], frame.to_dict("records"))
    trades = []
    # The live PAPER runner enters at the last completed close and settles at the next completed close.
    for i in range(55, len(rows) - 1):
        signal = trend_signal(
            rows[: i + 1], symbol=symbol, timeframe=timeframe, min_confidence=min_confidence
        )
        if signal.direction.value == "NO_TRADE":
            continue
        entry, expiry = rows[i]["close"], rows[i + 1]["close"]
        win = expiry > entry if signal.direction.value == "CALL" else expiry < entry
        pnl = stake * payout_fraction if win else -stake
        spread_cost = stake * spread_fraction
        slippage_cost = stake * slippage_fraction
        cost = spread_cost + slippage_cost + commission_per_trade
        duration_seconds = _timeframe_seconds(timeframe)
        entry_epoch = int(rows[i]["epoch"]) + duration_seconds
        expiry_epoch = int(rows[i + 1]["epoch"]) + duration_seconds
        trades.append(
            {
                "epoch": int(rows[i]["epoch"]),
                "entry_epoch": entry_epoch,
                "expiry_epoch": expiry_epoch,
                "direction": signal.direction.value,
                "stake": stake,
                "gross_pnl": pnl,
                "spread_cost": spread_cost,
                "slippage_cost": slippage_cost,
                "commission": commission_per_trade,
                "total_cost": cost,
                "pnl": pnl - cost,
                "entry_price": float(entry),
                "exit_price": float(expiry),
                "outcome": "WIN" if win else "LOSS",
                "confidence": signal.confidence,
                "regime": signal.market_regime,
                "signal_reasons": signal.entry_reason,
                "indicator_snapshot": signal.indicator_snapshot,
                "symbol": symbol,
                "timeframe": timeframe,
                "strategy": signal.strategy,
                "news_state": signal.news_state,
                "assumptions": {
                    "expiry_candles": 1,
                    "payout_fraction": payout_fraction,
                    "spread_fraction_of_stake": spread_fraction,
                    "slippage_fraction_of_stake": slippage_fraction,
                    "commission_per_trade": commission_per_trade,
                },
            }
        )
    if dataset_type == "provider_history" and not dataset_manifest:
        raise ValueError("Provider historical backtests require an ingested dataset manifest")
    if dataset_manifest and dataset_manifest.get("dataset_kind") != dataset_type:
        raise ValueError("Backtest dataset type does not match its ingested manifest")
    canonical = json.dumps(
        candles, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")
    dataset_identity = {
        "dataset_id": hashlib.sha256(canonical).hexdigest(),
        "checksum_sha256": hashlib.sha256(canonical).hexdigest(),
        "dataset_type": dataset_type,
    }
    if dataset_manifest is not None:
        dataset_identity = {
            "dataset_id": dataset_manifest["dataset_id"],
            "checksum_sha256": dataset_manifest["checksum_sha256"],
            "dataset_type": dataset_manifest["dataset_kind"],
        }
    run_config = {
        "engine_version": 2,
        "strategy": "trend_following_v1",
        "entry_model": "signal candle close",
        "settlement_model": "next completed candle close",
        "expiry_candles": 1,
        "symbol": symbol,
        "timeframe": timeframe,
        "stake": stake,
        "spread_fraction": spread_fraction,
        "slippage_fraction": slippage_fraction,
        "commission_per_trade": commission_per_trade,
        "payout_fraction": payout_fraction,
        "starting_balance": starting_balance,
        "min_confidence": min_confidence,
    }
    return {
        "metrics": performance(
            [t["pnl"] for t in trades],
            epochs=[t["epoch"] for t in trades],
            starting_balance=starting_balance,
        ),
        "dataset_type": dataset_type,
        "dataset": dataset_identity,
        "run_config": run_config,
        "trades": trades,
        "equity_curve": performance(
            [t["pnl"] for t in trades], starting_balance=starting_balance
        )["equity_curve"],
        "drawdown_curve": performance(
            [t["pnl"] for t in trades], starting_balance=starting_balance
        )["drawdown_curve"],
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


def _timeframe_seconds(timeframe: str) -> int:
    if len(timeframe) < 2 or timeframe[-1] not in {"s", "m", "h", "d"}:
        raise ValueError("Timeframe must use seconds, minutes, hours, or days (for example 5m)")
    try:
        amount = int(timeframe[:-1])
    except ValueError as exc:
        raise ValueError("Timeframe must use seconds, minutes, hours, or days") from exc
    multiplier = {"s": 1, "m": 60, "h": 3600, "d": 86400}[timeframe[-1]]
    if amount < 1:
        raise ValueError("Timeframe must be positive")
    return amount * multiplier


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
                "metrics": performance(
                    [t["pnl"] for t in trades],
                    epochs=[int(t["epoch"]) for t in trades],
                    starting_balance=kwargs.get("starting_balance", 1000.0),
                ),
                "daily_pnl": _period_pnl(trades, "day"),
                "monthly_pnl": _period_pnl(trades, "month"),
                "trades": trades,
            }
        )
        start += test_size
    return result
