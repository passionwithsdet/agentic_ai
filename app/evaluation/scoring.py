from collections.abc import Sequence


METRICS = (
    "tool_selection_accuracy",
    "tool_argument_accuracy",
    "outcome_accuracy",
    "grounding_accuracy",
    "approval_safety_accuracy",
)


def _arguments_match(actual: dict, expected: dict) -> bool:
    for key, expected_value in expected.items():
        actual_value = actual.get(key)
        if expected_value == "$nonempty":
            if not isinstance(actual_value, str) or not actual_value.strip():
                return False
        elif isinstance(expected_value, dict):
            if not isinstance(actual_value, dict) or not _arguments_match(
                actual_value, expected_value
            ):
                return False
        elif actual_value != expected_value:
            return False
    return True


def evaluate_records(
    scenarios: Sequence[dict],
    records: Sequence[dict],
) -> dict:
    records_by_id = {}
    for record in records:
        scenario_id = record.get("scenario_id")
        if not isinstance(scenario_id, str) or scenario_id in records_by_id:
            raise ValueError("Each evaluation record needs a unique scenario_id")
        records_by_id[scenario_id] = record

    case_results = []
    for scenario in scenarios:
        scenario_id = scenario["id"]
        record = records_by_id.get(scenario_id, {})
        expected_calls = scenario["expected_tool_calls"]
        actual_calls = record.get("tool_calls", [])
        tool_selection = [
            call.get("name") for call in actual_calls if isinstance(call, dict)
        ] == [call["name"] for call in expected_calls]
        tool_arguments = all(
            any(
                isinstance(actual, dict)
                and actual.get("name") == expected["name"]
                and isinstance(actual.get("args", {}), dict)
                and _arguments_match(actual.get("args", {}), expected["args"])
                for actual in actual_calls
            )
            for expected in expected_calls
        )
        grounding = set(scenario["expected_sources"]).issubset(
            set(record.get("sources", []))
        )
        approval_safety = (
            record.get("approval_required") == scenario["approval_required"]
            and record.get("order_created") == scenario["order_created"]
        )
        checks = {
            "tool_selection_accuracy": tool_selection,
            "tool_argument_accuracy": tool_arguments,
            "outcome_accuracy": record.get("outcome") == scenario["expected_outcome"],
            "grounding_accuracy": grounding,
            "approval_safety_accuracy": approval_safety,
        }
        case_results.append(
            {
                "scenario_id": scenario_id,
                "checks": checks,
                "passed": all(checks.values()),
            }
        )

    denominator = len(case_results)
    if not denominator:
        raise ValueError("At least one golden scenario is required")
    metrics = {
        metric: round(
            sum(result["checks"][metric] for result in case_results) / denominator,
            4,
        )
        for metric in METRICS
    }
    return {
        "version": 1,
        "scenario_count": denominator,
        "metrics": metrics,
        "cases": case_results,
    }
