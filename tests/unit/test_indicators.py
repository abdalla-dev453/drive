import math

from deriv_ai_bot.indicators import feature_frame


def test_indicators_are_ordered_and_have_expected_columns():
    rows = [
        {
            "epoch": i,
            "open": 100 + i * 0.1,
            "high": 101 + i * 0.1,
            "low": 99 + i * 0.1,
            "close": 100 + i * 0.1,
            "volume": 1,
        }
        for i in range(250)
    ]
    frame = feature_frame(rows)
    assert list(frame.epoch) == list(range(250))
    assert frame.iloc[-1].ema200 > frame.iloc[0].ema200
    assert "rsi14" in frame and "adx14" in frame and "donchian_high" in frame


def test_indicator_values_at_time_t_do_not_use_later_candles():
    rows = [
        {
            "epoch": i,
            "open": 100 + i * 0.1,
            "high": 101 + i * 0.1,
            "low": 99 + i * 0.1,
            "close": 100 + i * 0.1,
            "volume": 1,
        }
        for i in range(250)
    ]
    partial = feature_frame(rows[:180]).iloc[-1]
    full = feature_frame(rows).iloc[179]
    for column in ("ema21", "rsi14", "atr14", "adx14", "donchian_high", "rolling_z"):
        left, right = partial[column], full[column]
        assert (math.isnan(left) and math.isnan(right)) or left == right
