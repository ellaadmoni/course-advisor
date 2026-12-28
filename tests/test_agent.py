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


def test_clean_content_fixes_common_hebrew_mistakes():
    assert agent.clean_content("לא אפשר להירשם — כבר עברת") == "אי אפשר להירשם, כבר עברת"
    assert agent.clean_content("זה לא אפשרי") == "זה לא אפשרי"
    assert agent.clean_content("יום שני 12:00-15:00") == "יום שני 12:00 עד 15:00"


def test_cancel_gives_fixed_answer_without_calling_model(ctx):
    chat = scripted(call("save_registration", {"section_ids": ["61303-01"]}))  # אין תשובה נוספת בתסריט
    conv = Conversation(system="sys")
    ask(conv, ctx, chat, "תרשום אותי")
    r = resolve_pending(conv, ctx, chat, approved=False)
    assert r["status"] == "done"
    assert r["answer"] == agent.CANCEL_ANSWER
    assert "error" in conv.steps[-1]["result"]


def test_old_tool_results_are_not_resent(ctx):
    chat = scripted(call("search_courses", {"query": "ERP"}), final("ERP הוא 61303"),
                    call("search_courses", {"query": "אבטחת מידע"}), final("61302"))
    conv = Conversation(system="sys")
    ask(conv, ctx, chat, "מה הקוד של ERP?")
    ask(conv, ctx, chat, "ושל אבטחת מידע?")
    msgs = conv.api_messages()
    tool_msgs = [m for m in msgs if m["role"] == "tool"]
    assert len(tool_msgs) == 1                        # רק תוצאת הכלי של התור הנוכחי
    assert any(m["role"] == "assistant" and m.get("content") == "ERP הוא 61303" for m in msgs)
    assert all("tool_calls" not in m for m in msgs[:3])  # בתורות קודמים אין קריאות כלים


def test_history_is_capped():
    conv = Conversation(system="sys")
    for i in range(10):
        conv.messages += [{"role": "user", "content": f"q{i}"}, {"role": "assistant", "content": f"a{i}"}]
    conv.turn_start = len(conv.messages)
    users = [m for m in conv.api_messages() if m["role"] == "user"]
    assert len(users) == agent.AGENT_SETTINGS["history_turns"]
    assert users[-1]["content"] == "q9"


def test_approve_gives_fixed_answer(ctx):
    chat = scripted(call("save_registration", {"section_ids": ["61303-01"]}))   # אין עוד בקשה למודל
    conv = Conversation(system="sys")
    ask(conv, ctx, chat, "תרשום אותי")
    r = resolve_pending(conv, ctx, chat, approved=True)
    assert r["status"] == "done" and "נשמרה" in r["answer"]


def test_duplicate_registration_caught_before_approval(ctx):
    # R22: אם כבר יש טיוטה, לא מציגים תיבת אישור בכלל
    from advisor.tools import save_registration
    save_registration(ctx, ["61303-01"])
    chat = scripted(call("save_registration", {"section_ids": ["61303-01"]}), final("כבר רשומה"))
    conv = Conversation(system="sys")
    r = ask(conv, ctx, chat, "תרשום אותי ל-ERP")
    assert r["status"] == "done" and conv.pending is None
    assert "violations" in conv.steps[-1]["result"]


def test_tool_results_sent_to_model_are_compact(ctx):
    chat = scripted(call("check_eligibility", {}), final("הנה"))
    conv = Conversation(system="sys")
    ask(conv, ctx, chat, "מה נשאר לי?")
    sent = [m for m in conv.messages if m["role"] == "tool"][0]["content"]
    assert len(sent) < len(json.dumps(conv.steps[0]["result"], ensure_ascii=False))


def _api_error(cls, code):
    httpx = pytest.importorskip("httpx")
    body = {"error": {"code": "test", "message": "boom"}}
    resp = httpx.Response(code, request=httpx.Request("POST", "https://example.test"), json=body)
    return cls("boom", response=resp, body=body)


def test_429_and_400_retries_are_counted_separately(monkeypatch):
    # QA3 R07: שתי שגיאות 400 ואז שתי שגיאות 429 לא אמורות לגמור את הניסיונות (פעם היה מונה אחד משותף)
    openai = pytest.importorskip("openai")
    from types import SimpleNamespace
    errors = [_api_error(openai.APIStatusError, 400), _api_error(openai.APIStatusError, 400),
              _api_error(openai.RateLimitError, 429), _api_error(openai.RateLimitError, 429)]
    ok = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="תשובה", tool_calls=None))])

    def create(**kw):
        if errors:
            raise errors.pop(0)
        return ok

    fake = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    monkeypatch.setattr(openai, "OpenAI", lambda **kw: fake)
    monkeypatch.setattr(agent.time, "sleep", lambda s: None)
    chat = agent.make_chat_fn(next(iter(agent.MODELS)), api_key="test-key")
    assert chat([], [])["content"] == "תשובה"
