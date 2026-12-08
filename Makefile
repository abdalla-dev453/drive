.PHONY: install lint typecheck test paper backtest walkforward dashboard live
install:
	python -m pip install -e '.[dev]'
lint:
	ruff check .
typecheck:
	mypy deriv_ai_bot
test:
	pytest
paper:
	python app.py paper
backtest:
	python scripts/backtest.py $(CSV)
walkforward:
	python scripts/walk_forward.py $(CSV)
dashboard:
	python app.py dashboard
live:
	@echo "LIVE execution is disabled in v1; use PAPER mode."
