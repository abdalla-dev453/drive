from deriv_ai_bot.analytics import performance
from deriv_ai_bot.candles import CandleBuilder
from deriv_ai_bot.domain import Direction, Signal
from deriv_ai_bot.risk import RiskState, assess


def test_candle_builder_aggregates_and_ignores_duplicate_ticks():
    builder = CandleBuilder(60)
    assert builder.add(0, 100) is None
    assert builder.add(1, 103) is None
    assert builder.add(1, 103) is None
    assert builder.add(1, 102) is None
    closed = builder.add(61, 99)
    assert closed == {"epoch": 0, "open": 100, "high": 103, "low": 100, "close": 102, "volume": 0}


def test_candle_builder_marks_gaps():
    builder = CandleBuilder(60)
    builder.add(0, 100)
    builder.add(1, 101)
    closed = builder.add(180, 103)
    assert closed is not None
    assert builder.gap_detected


def test_risk_fails_closed_for_stale_and_daily_loss():
    signal = Signal("test", "R_100", "5m", Direction.CALL, 0.9)
    decision = assess(
        signal,
        RiskState(balance=100, daily_pnl=-2),
        max_risk=0.01,
        max_daily_loss=0.02,
        max_weekly_loss=0.05,
        max_drawdown=0.1,
        max_concurrent=1,
        min_confidence=0.7,
        min_balance=5,
        data_fresh=False,
    )
    assert not decision.approved
    assert decision.stake == 0
    assert "daily loss limit reached" in decision.reasons
    assert "data stale or invalid" in decision.reasons


def test_performance_metrics():
    metrics = performance([2, -1, 3, -2])
    assert metrics["total_trades"] == 4
    assert metrics["net_profit"] == 2
    assert metrics["wins"] == 2
