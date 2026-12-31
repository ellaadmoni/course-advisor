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
    assert agent.clean_content("האם תרצי שנרשום? (המערכת תציג לך אפשרות לאשר/לבטל).") == "האם תרצי שנרשום?"
    assert agent.clean_content('כל קורסי הליבה (group "ליבה") נוספו') == "כל קורסי הליבה נוספו"
    assert agent.clean_content("המערכת מוכנה.\n⚠️ יש שני מבחנים באותו יום.\nהאם לרשום?") == "המערכת מוכנה.\nהאם לרשום?"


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


def test_masculine_secretary_and_hyphen_fixed():
    assert agent.clean_content("אם תרצי לשנות משהו, פנה למזכירות.") == "אם תרצי לשנות משהו, פני למזכירות."
    assert agent.clean_content("אי אפשר להירשם ל\u2011יזמות וחדשנות") == "אי אפשר להירשם ליזמות וחדשנות"


def test_mentions_course(ctx):
    assert agent._mentions_course("אני רוצה ללמוד גם ERP וגם בינה עסקית, תבנה לי מערכת", ctx.store)
    assert agent._mentions_course("תבנה לי מערכת עם ענן ו-DevOps", ctx.store)
    assert agent._mentions_course("אפשר 61202?", ctx.store)
    assert not agent._mentions_course("תבנה לי מערכת", ctx.store)
    assert not agent._mentions_course("תציע לי מה לקחת בסמסטר הבא", ctx.store)


def test_clarifying_question_with_course_name_is_retried_with_tools(ctx):
    # QA4 R19/R36: המודל שאל "איזה קורסים?" למרות שהיא כתבה שם קורס -> עוד ניסיון עם חובת כלי
    seen = []

    def chat(messages, tools, force_tools=False):
        seen.append(force_tools)
        if len(seen) == 1:
            return final("איזה קורסים ספציפיים את רוצה?")
        if len(seen) == 2:
            return call("search_courses", {"query": "ERP"})
        return final("מצאתי את מערכות ERP (61303)")

    conv = agent.Conversation(system="s")
    r = agent.ask(conv, ctx, chat, "אני רוצה ERP, תבנה לי מערכת")
    assert seen[:2] == [False, True]
    assert r["answer"] == "מצאתי את מערכות ERP (61303)"


def test_vague_request_keeps_clarifying_question(ctx):
    calls = []

    def chat(messages, tools, force_tools=False):
        calls.append(force_tools)
        return final("אילו קורסים תרצי?")

    conv = agent.Conversation(system="s")
    assert agent.ask(conv, ctx, chat, "תבנה לי מערכת")["answer"] == "אילו קורסים תרצי?"
    assert calls == [False]


def test_clean_content_button_explanation_and_empty_marks():
    """הסבר על הכפתורים וסימנים ריקים שהופיעו באתר החי (31.12)."""
    c = agent.clean_content
    assert c("האם לאשר את הרישום? (המערכת תציג כפתור “אשר” / “בטל”).") == "האם לאשר את הרישום?"
    assert c('האם ברצונך לשמור? (המערכת תציג לך כפתור "אשר"/"בטל").') == "האם ברצונך לשמור?"
    assert c("הקורסים נרשמים עם `added_core=true`.") == "הקורסים נרשמים."
    assert c("הקורסים נרשמים עם ` `.") == "הקורסים נרשמים."
    assert c("אין מקומות פנויים, ולכן ****. פני למזכירות.") == "אין מקומות פנויים. פני למזכירות."
    # טקסט תקין לא משתנה
    for ok in ("**מסדי נתונים** **61202**", "`61202` `61203`", "אבטחת מידע (61302), 3 נקודות זכות."):
        assert c(ok) == ok


def test_option_choice_understands_short_answers():
    f = agent.option_choice
    for text in ("אפשרות 2", "אפשרות שנייה", "תרשום אותי לאפשרות השנייה", "תרשום אותי לאפשרות 2.", "2", "אני רוצה את אפשרות 2"):
        assert f(text, 2) == 2, text
    for text in ("אשר", "מאשרת", "תרשום אותי", "תרשום אותי לאפשרות הראשונה", "האפשרות הראשונה", "אפשרות 1"):
        assert f(text, 2) == 1, text
    # הודעה רגילה הולכת לסוכן
    for text in ("אפשרות 1 אבל בלי חמישי", "אפשרות 3", "כן", "תרשום אותי ל-ERP", "מה ההבדל בין אפשרות 1 ל-2?", "", None):
        assert f(text, 2) is None, text
    assert f("אשר", 0) is None and f("1", 0) is None


def _option(ctx):
    from advisor.tools import run_tool
    r = run_tool(ctx, "build_schedule", {"course_ids": ["61301", "61302", "61303", "61402"]})
    return [s["section_id"] for s in r["options"][0]["sections"]]


def test_choice_waits_for_approval_and_saves_only_after_it(ctx):
    ctx.student_id = "S1007"
    conv, ids = Conversation(system="x"), _option(ctx)
    r = agent.propose_registration(conv, ctx, "אפשרות 1", ids)
    assert r["status"] == "needs_approval" and conv.pending["args"]["section_ids"] == ids
    assert not ctx.store.registered_courses("S1007")            # עוד לא נשמר כלום
    r = resolve_pending(conv, ctx, None, True)                  # בלי פנייה למודל
    assert "נשמרה" in r["answer"] and "61301" in ctx.store.registered_courses("S1007")
    # בפעם השנייה כבר יש טיוטה, ולכן אין תיבת אישור
    r = agent.propose_registration(conv, ctx, "אפשרות 1", ids)
    assert r["status"] == "done" and conv.pending is None and "טיוטת רישום" in r["answer"]
    # כל קריאת כלי בהיסטוריה קיבלה תוצאה, אחרת הספק דוחה את ההודעה הבאה
    called = {c["id"] for m in conv.messages for c in m.get("tool_calls", [])}
    assert called == {m["tool_call_id"] for m in conv.messages if m["role"] == "tool"}


def test_choice_can_be_cancelled(ctx):
    ctx.student_id = "S1007"
    conv = Conversation(system="x")
    agent.propose_registration(conv, ctx, "אשר", _option(ctx))
    assert resolve_pending(conv, ctx, None, False)["answer"] == agent.CANCEL_ANSWER
    assert not ctx.store.registered_courses("S1007")
