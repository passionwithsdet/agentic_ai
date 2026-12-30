import argparse
import asyncio
import json
from pathlib import Path
from uuid import uuid4

from app.agent.runtime import run_agent_turn
from app.evaluation.scoring import evaluate_records


GOLDEN_FILE = Path(__file__).resolve().parents[2] / "evaluation" / "golden_v1.json"


def _load_scenarios(path: Path) -> list[dict]:
    dataset = json.loads(path.read_text(encoding="utf-8"))
    if dataset.get("version") != 1 or not isinstance(dataset.get("scenarios"), list):
        raise ValueError("Golden dataset must use the supported version 1 format")
    return dataset["scenarios"]


async def _run_scenarios(customer_id: int, scenarios: list[dict]) -> list[dict]:
    records = []
    for scenario in scenarios:
        turn = await run_agent_turn(
            customer_id,
            uuid4().hex,
            message=scenario["prompt"],
        )
        records.append({"scenario_id": scenario["id"], **(turn.trace or {})})
    return records


def main() -> None:
    parser = argparse.ArgumentParser(description="Run or score deterministic agent evaluations.")
    subparsers = parser.add_subparsers(dest="command", required=True)

    run_parser = subparsers.add_parser("run", help="Run golden prompts against the live agent")
    run_parser.add_argument("--customer-id", type=int, required=True)
    run_parser.add_argument("--output", type=Path, required=True)

    score_parser = subparsers.add_parser("score", help="Score saved JSONL run records")
    score_parser.add_argument("--runs", type=Path, required=True)
    score_parser.add_argument("--report", type=Path, required=True)
    score_parser.add_argument("--golden", type=Path, default=GOLDEN_FILE)
    args = parser.parse_args()
    scenarios = _load_scenarios(
        args.golden if args.command == "score" else GOLDEN_FILE
    )

    if args.command == "run":
        records = asyncio.run(_run_scenarios(args.customer_id, scenarios))
        args.output.write_text(
            "".join(json.dumps(record) + "\n" for record in records),
            encoding="utf-8",
        )
        print(f"Recorded {len(records)} agent traces to {args.output}.")
        return

    records = [
        json.loads(line)
        for line in args.runs.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    report = evaluate_records(scenarios, records)
    args.report.write_text(
        json.dumps(report, indent=2) + "\n",
        encoding="utf-8",
    )
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
