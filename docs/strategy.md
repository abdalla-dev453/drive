# trend_following_v1

Signals require at least 55 completed candles. Regime is NEWS_RISK when explicitly flagged; otherwise ADX below 18 is RANGE, ADX 18–24 is weak trend, and ADX 25+ is strong trend by EMA21/EMA50 alignment. Conflicting or missing state is UNDEFINED.

CALL requires bullish regime, EMA9 > EMA21 > EMA50, close above EMA50, RSI14 in (50,72), and close above prior 20-candle Donchian high or above EMA9. PUT mirrors this with RSI14 in (28,50) and bearish alignment. Score is 0.4 trend + 0.3 momentum + 0.2 min(ADX/40,1) + 0.1 candle continuation. A signal is emitted only at or above minimum confidence (default 0.70). This score summarizes rule agreement and is not a calibrated win probability.

No signal is emitted when candle history is insufficient, data is stale, news is flagged, regime is disabled, conditions disagree, or confidence is below threshold. There is no automated exit logic because contract execution/monitoring is not enabled.
