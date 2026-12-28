"""בדיקות לסקריפט ההערכה, בלי לקרוא למודל אמיתי."""
import json

import pytest

from advisor import agent
from advisor.data_store import Store
from eval import run_eval as ev

Q = [{"id": "A", "type": "no_answer", "student": "S1001", "question": "כמה עולה חניה?",
      "check": {"no_tools": True, "answer_any": ["אין לי"]}},
     {"id": "B", "type": "no_answer", "student": "S1001", "question": "מתי הקפיטריה פתוחה?",
      "check": {"no_tools": True, "answer_any": ["אין לי"]}}]


@pytest.fixture
def results(tmp_path, monkeypatch):
    monkeypatch.setattr(ev, "RESULTS", tmp_path)
    return tmp_path


def test_stops_on_rate_limit_and_resumes(results):
    store, asked = Store.load(), []

    def chat(messages, tools):
        asked.append(messages[-1]["content"])
        if len(asked) == 2:
            raise agent.RateLimited("429")
        return {"content": "אין לי מידע על זה", "tool_calls": []}

    name = next(iter(ev.MODELS))
    assert ev.run_model(name, Q, store, chat, sleep=0) is False
    assert [r["id"] for r in ev.load_rows(ev.results_file(name))] == ["A"]      # המכסה לא נספרה ככישלון
    assert ev.run_model(name, Q, store, chat, sleep=0) is True
    assert [r["id"] for r in ev.load_rows(ev.results_file(name))] == ["A", "B"]
    s = ev.summarize(2)[0]
    assert (s["k"], s["n"], s["complete"]) == (2, 2, True)


def test_other_setup_is_refused(results, monkeypatch):
    name = next(iter(ev.MODELS))
    ev.results_file(name).write_text(json.dumps({"id": "A", "setup": "old"}) + "\n", encoding="utf-8")
    assert ev.run_model(name, Q, Store.load(), None, sleep=0) is False


def test_bad_tool_call_is_model_failure_but_quota_is_not():
    assert not ev.is_api_error({"error": "המודל החזיר קריאת כלי לא תקינה כמה פעמים ברצף."})
    assert ev.is_api_error({"error": "אין חיבור לספק המודל"})
    assert not ev.is_api_error({"answer": "x"})


def test_invented_answer_fails():
    ok, _ = ev.is_correct(Q[0], {"steps": [], "answer": "חניה עולה 20 שקל"}, Store.load())
    assert not ok


def test_schedule_questions_are_solvable():
    """לכל שאלה שמצפה למערכת מסוימת, הכלים באמת מחזירים אותה."""
    from advisor.tools import ToolContext, build_schedule, check_eligibility
    store = Store.load()
    questions = json.loads((ev.ROOT / "eval" / "questions.json").read_text(encoding="utf-8"))
    for q in questions:
        need = q["check"].get("schedule_includes")
        if not need:
            continue
        ctx = ToolContext(store, q["student"])
        plan = check_eligibility(ctx)["recommended_plan"]["plan_course_ids_in_priority_order"]
        days = ["שלישי", "שישי"] if q["id"] == "Q12" else None
        r = build_schedule(ctx, plan, exclude_days=days)
        assert r["status"] == q["check"]["schedule_status"], q["id"]
        assert set(need) <= {x["course_id"] for x in r["options"][0]["sections"]}, q["id"]


def test_three_parts_cover_everything_once_and_merge(results):
    questions = json.loads((ev.ROOT / "eval" / "questions.json").read_text(encoding="utf-8"))
    parts = [ev.part_of(questions, p) for p in (1, 2, 3)]
    ids = [q["id"] for p in parts for q in p]
    assert sorted(ids) == sorted(q["id"] for q in questions) and len(ids) == len(set(ids))
    name, store = next(iter(ev.MODELS)), Store.load()
    for p in (1, 2, 3):
        assert ev.run_model(name, Q, store, lambda m, t: {"content": "אין לי מידע", "tool_calls": []}, sleep=0, part=p)
    s = ev.summarize(2)[0]
    assert (s["n"], s["complete"], len(s["setup"])) == (2, True, 1)
