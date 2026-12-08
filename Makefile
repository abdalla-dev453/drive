.PHONY: install lint typecheck test paper ingest-history backtest walkforward paper-report dashboard live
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
	python scripts/backtest.py $(DATASET_ID)
walkforward:
	python scripts/walk_forward.py $(DATASET_ID)
ingest-history:
	python scripts/ingest_history.py $(ARGS)
paper-report:
	python scripts/paper_report.py $(ARGS)
dashboard:
	python app.py dashboard
live:
	@echo "LIVE execution is disabled in v1; use PAPER mode."
