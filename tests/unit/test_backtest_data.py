import csv

import pytest

from deriv_ai_bot.analytics import backtest, load_candles, performance, validate_candles


def valid_bars():
    return [
        {"epoch": 100, "open": 10, "high": 11, "low": 9, "close": 10.5, "volume": 1},
        {"epoch": 160, "open": 10.5, "high": 12, "low": 10, "close": 11.5, "volume": 2},
    ]


@pytest.mark.parametrize(
    ("bars", "reason"),
    [
        ([{"epoch": 1, "open": 1}], "missing required fields"),
        ([valid_bars()[0], valid_bars()[0]], "duplicated or out of order"),
        ([valid_bars()[0], {**valid_bars()[1], "epoch": 99}], "duplicated or out of order"),
        ([{**valid_bars()[0], "close": float("nan")}], "non-finite"),
        ([{**valid_bars()[0], "high": 8}], "invalid OHLCV relationships"),
        ([{**valid_bars()[0], "epoch": 101}], "in the future"),
    ],
)
def test_historical_data_validation_rejects_invalid_candles(bars, reason):
    with pytest.raises(ValueError, match=reason):
        validate_candles(bars, now_epoch=100)


def test_csv_loader_validates_and_normalizes_rows(tmp_path):
    path = tmp_path / "candles.csv"
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=valid_bars()[0].keys())
        writer.writeheader()
        writer.writerows(valid_bars())
    assert load_candles(path, now_epoch=200) == valid_bars()


def test_metrics_match_known_pnl_answer():
    result = performance([2, -1, 3, -2], starting_balance=100)
    assert result["total_trades"] == 4
    assert result["wins"] == 2
    assert result["losses"] == 2
    assert result["win_rate"] == 0.5
    assert result["gross_profit"] == 5
    assert result["gross_loss"] == 3
    assert result["net_profit"] == 2
    assert result["profit_factor"] == pytest.approx(5 / 3)
    assert result["expectancy"] == 0.5
    assert result["average_win"] == 2.5
    assert result["average_loss"] == -1.5
    assert result["max_drawdown"] == 2


def test_backtest_results_default_to_unverified_dataset_label():
    result = backtest(valid_bars())
    assert result["dataset_type"] == "unverified"
