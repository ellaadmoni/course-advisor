"""טסטים ללולאת הסוכן עם מודל מדומה (בלי API), כדי לבדוק את הטיפול בכלים, באישור ובשגיאות."""
import json
import shutil

import pytest

from advisor import agent
from advisor.agent import Conversation, ask, resolve_pending
from advisor.data_store import DATA_DIR, Store
from advisor.tools import ToolContext


@pytest.fixture
def ctx(tmp_path):
    for f in DATA_DIR.iterdir():
        if f.suffix in (".csv", ".json"):
            shutil.copy(f, tmp_path / f.name)
    return ToolContext(Store.load(tmp_path), "S1007")


def scripted(*replies):
    """מודל מדומה שמחזיר תשובות מוכנות מראש, לפי הסדר."""
    it = iter(replies)
    seen = []

    def chat(messages, tools):
        seen.append(messages)
        return next(it)
    chat.seen = seen
    return chat


def call(name, args, cid="c1"):
    return {"content": None, "tool_calls": [{"id": cid, "name": name, "arguments": json.dumps(args)}]}


def final(text):
    return {"content": text, "tool_calls": []}


def test_tool_then_answer(ctx):
    chat = scripted(call("search_courses", {"query": "מסדי נתונים"}), final("61202 מסדי נתונים"))
    conv = Conversation(system="sys")
    r = ask(conv, ctx, chat, "מתי מסדי נתונים?")
    assert r["status"] == "done" and "61202" in r["answer"]
    assert conv.steps[0]["tool"] == "search_courses" and conv.requests == 2
    # תוצאת הכלי נשלחה חזרה למודל
    assert chat.seen[1][-1]["role"] == "tool"


def test_write_needs_approval_and_runs_after_approve(ctx):
    opt = agent.run_tool(ctx, "build_schedule", {"course_ids": ["61301", "61303"]})["options"][0]
    ids = [s["section_id"] for s in opt["sections"]]
    chat = scripted(call("save_registration", {"section_ids": ids}), final("נרשמת בהצלחה"))
    conv = Conversation(system="sys")
    r = ask(conv, ctx, chat, "תרשום אותי")
    assert r["status"] == "needs_approval"
    assert conv.steps == []                     # שום דבר לא נכתב לפני האישור
    r = resolve_pending(conv, ctx, chat, approved=True)
    assert r["status"] == "done"
    assert conv.steps[-1]["result"]["status"] == "saved"


def test_write_rejected(ctx):
    chat = scripted(call("save_registration", {"section_ids": ["61303-01"]}), final("בסדר, לא נרשמת"))
    conv = Conversation(system="sys")
    ask(conv, ctx, chat, "תרשום אותי")
    resolve_pending(conv, ctx, chat, approved=False)
    assert "error" in conv.steps[-1]["result"]


def test_bad_json_arguments(ctx):
    bad = {"content": None, "tool_calls": [{"id": "x", "name": "search_courses", "arguments": "{oops"}]}
    chat = scripted(bad, final("סליחה"))
    conv = Conversation(system="sys")
    r = ask(conv, ctx, chat, "?")
    assert r["status"] == "done" and "error" in conv.steps[0]["result"]


def test_max_steps(ctx):
    chat = scripted(*[call("check_eligibility", {}, cid=f"c{i}") for i in range(20)])
    r = ask(Conversation(system="sys"), ctx, chat, "?")
    assert r["status"] == "max_steps"


def test_think_text_is_removed():
    # מודלים כמו Qwen מחזירים "חשיבה" בתוך <think>. היא לא אמורה להגיע לסטודנטית
    assert agent.clean_content("<think>בודק קורסים...</think>\nהנה המערכת") == "הנה המערכת"
    assert agent.clean_content(None) is None
