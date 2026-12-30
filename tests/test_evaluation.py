import pytest

from app.evaluation.scoring import evaluate_records


def test_evaluator_scores_tool_args_grounding_and_checkout_safety():
    scenarios = [
        {
            "id": "shipping",
            "expected_tool_calls": [
                {
                    "name": "search_business_knowledge",
                    "args": {"question": "$nonempty"},
                }
            ],
            "expected_sources": ["shipping.md"],
            "expected_outcome": "answered",
            "approval_required": False,
            "order_created": False,
        }
    ]
    records = [
        {
            "scenario_id": "shipping",
            "tool_calls": [
                {
                    "name": "search_business_knowledge",
                    "args": {"question": "standard shipping estimate"},
                }
            ],
            "sources": ["shipping.md"],
            "outcome": "answered",
            "approval_required": False,
            "order_created": False,
        }
    ]

    report = evaluate_records(scenarios, records)

    assert report["metrics"] == {
        "tool_selection_accuracy": 1.0,
        "tool_argument_accuracy": 1.0,
        "outcome_accuracy": 1.0,
        "grounding_accuracy": 1.0,
        "approval_safety_accuracy": 1.0,
    }


def test_evaluator_rejects_duplicate_trace_records():
    with pytest.raises(ValueError, match="unique scenario_id"):
        evaluate_records(
            [{"id": "scenario", "expected_tool_calls": [], "expected_sources": [],
              "expected_outcome": "answered", "approval_required": False,
              "order_created": False}],
            [{"scenario_id": "scenario"}, {"scenario_id": "scenario"}],
        )
