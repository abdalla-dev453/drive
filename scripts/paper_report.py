"""Write a daily or final PAPER observation report from SQLite and the local API app."""

import argparse
import asyncio
import hashlib
import json
from datetime import UTC, date, datetime
from pathlib import Path
from types import SimpleNamespace

from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr

from deriv_ai_bot.api import create_api
from deriv_ai_bot.config import public_database_url
from deriv_ai_bot.observation_reports import build_observation_report
from deriv_ai_bot.storage import Store


async def check_api_database_consistency(store: Store, starting_balance: float) -> str:
    settings = SimpleNamespace(
        dashboard_api_key=SecretStr("report-read-only"),
        starting_paper_balance=starting_balance,
    )
    app = create_api(settings, store, run_worker=False)
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://paper-report"
    ) as client:
        status = (await client.get("/status")).json()
        api_trades = (await client.get("/trades")).json()
    db_trades = store.trades()
    api_identity = [
        (row.get("intent_id"), row.get("status"), row.get("profit_loss"))
        for row in api_trades
    ]
    db_identity = [
        (row.get("intent_id"), row.get("status"), row.get("profit_loss"))
        for row in db_trades
    ]
    if status.get("mode") != "PAPER" or api_identity != db_identity:
        return "FAIL"
    return "PASS_IN_PROCESS_API_MATCHES_DATABASE"


def main() -> None:
    parser = argparse.ArgumentParser()
    period = parser.add_mutually_exclusive_group()
    period.add_argument("--day", type=date.fromisoformat, help="UTC day in YYYY-MM-DD")
    period.add_argument("--final", action="store_true", help="Report all persisted observations")
    parser.add_argument("--starting-balance", type=float, default=100)
    parser.add_argument("--output-dir", default="observation_reports")
    args = parser.parse_args()
    store = Store(public_database_url())
    report = build_observation_report(
        store, starting_balance=args.starting_balance, report_day=args.day
    )
    report["api_database_consistency"] = asyncio.run(
        check_api_database_consistency(store, args.starting_balance)
    )
    report["dashboard_process_availability"] = "NOT_PROBED_BY_OFFLINE_REPORT"
    report["report_id"] = hashlib.sha256(
        json.dumps(report, sort_keys=True, separators=(",", ":"), default=str).encode()
    ).hexdigest()
    report["generated_at"] = datetime.now(UTC).isoformat()
    output = Path(args.output_dir)
    output.mkdir(parents=True, exist_ok=True)
    filename = f"paper-{report['period']}.json".replace(" ", "-")
    (output / filename).write_text(
        json.dumps(report, indent=2, allow_nan=False), encoding="utf-8"
    )
    store.add_record("performance_snapshots", report, status=report["report_type"].upper())
    print(json.dumps({"report_id": report["report_id"], "path": str(output / filename)}))


if __name__ == "__main__":
    main()
