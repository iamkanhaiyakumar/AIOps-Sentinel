import pytest

from ai.evaluate import TASKS, Task, evaluate_all, judge

TASK = Task("toy", "f1", 0.9, ())


def method(validation, test=0.5):
    return {"validation": {"f1": validation}, "test": {"f1": test, "f1_interval": [0, 1]}}


@pytest.mark.parametrize(
    ("simple", "model", "approved"),
    [(0.5, 0.95, True), (0.96, 0.95, False), (0.5, 0.8, False), (0.95, 0.95, False)],
)
def test_approval_needs_the_target_and_a_win(simple, model, approved):
    result = judge(TASK, {"Rule: x": method(simple), "Forest": method(model)})
    assert result["approved"] is approved


def test_test_scores_never_decide():
    methods = {"Rule: x": method(0.5, 0), "A": method(0.92, 0.1), "B": method(0.91, 1.0)}
    result = judge(TASK, methods)
    assert result["best_model"] == "A" and result["approved"]
    assert result["methods"]["B"]["test"] == {"f1": 1.0}


def test_a_task_without_a_baseline_is_refused():
    with pytest.raises(ValueError):
        judge(TASK, {"Forest": method(1.0)})


def test_the_saved_reports_can_be_judged():
    result = evaluate_all()
    assert set(result) == {task.name for task in TASKS}
    for row in result.values():
        assert row["approved"] == (row["beats_simple_methods"] and row["reaches_target"])
