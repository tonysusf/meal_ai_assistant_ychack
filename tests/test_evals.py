"""The eval results are the claims in the pitch; keep them pinned."""
from meal_agent import evals


def test_contingency_logic_fixes_three_of_four():
    rows = evals.run_scenarios()
    assert [b.passed for _, b, _ in rows] == [True, False, False, False]
    assert all(a.passed for _, _, a in rows)
    for _, b, a in rows:
        assert a.budget_violations == b.budget_violations == 0  # hard cap holds even without repair
        assert a.restriction_violations == 0


def test_memory_removes_the_repeat_question(tmp_path):
    memory = evals.run_memory_demo(tmp_path)
    off, on = memory["memory off"], memory["memory on"]
    assert [s.questions for s in on] == [1, 0]
    assert [s.unnecessary_questions for s in off] == [0, 1]
    assert on[1].pantry_events_added == 0
    for s in off + on:
        assert s.passed is (s is not off[1])
        assert s.changed_meals == ["dinner-2"]  # first meal kept
        assert s.pantry_shortfalls == s.budget_violations == 0


def test_cli_eval_writes_report(tmp_path, monkeypatch):
    import sys
    import main
    monkeypatch.setattr(main, "load_dotenv", lambda path: None)
    monkeypatch.delenv("TRACEROOT_API_KEY", raising=False)
    monkeypatch.setattr(sys, "argv", ["main.py", "--local", "--output", str(tmp_path), "eval"])
    assert main.main() == 0
    directory, = tmp_path.iterdir()
    assert "before 1/4, after 4/4" in (directory / "results.md").read_text()
