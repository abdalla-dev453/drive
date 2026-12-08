from deriv_ai_bot.domain import Direction
from deriv_ai_bot.strategy import market_regime, trend_signal


def test_news_risk_overrides_regime_and_blocks_signal():
    row = {
        "close": 101.0,
        "ema9": 100.8,
        "ema21": 100.5,
        "ema50": 100.0,
        "rsi14": 60.0,
        "adx14": 30.0,
        "atr14": 1.0,
        "donchian_high": 100.9,
        "donchian_low": 99.0,
    }
    assert market_regime(row, news_risk=True) == "NEWS_RISK"
    signal = trend_signal([row] * 55, symbol="R_100", news_risk=True, news_state="NEWS_RISK")
    assert signal.direction is Direction.NO_TRADE
    assert signal.news_state == "NEWS_RISK"


def test_no_news_provider_is_not_reported_as_clear():
    signal = trend_signal([], symbol="R_100")
    assert signal.news_state == "UNAVAILABLE"
