"""
לולאת הסוכן: plan -> act -> observe.

בכל צעד נשלחים למודל ה-system prompt, היסטוריית השיחה והגדרות הכלים.
אם המודל מבקש להפעיל כלי, הקוד שלנו מריץ אותו ומחזיר לו את התוצאה. הלולאה נעצרת כאשר:
  1. המודל מחזיר תשובה סופית בלי בקשת כלי, או
  2. המודל מבקש פעולת כתיבה - ממתינים לאישור המשתמשת (needs_approval), או
  3. הגענו ל-max_steps, או לשגיאה שאי אפשר להתאושש ממנה (למשל 429 אחרי כל הניסיונות).
"""
import json
import os
import re
import time
from dataclasses import dataclass, field

from config import AGENT_SETTINGS, MODELS, PROVIDERS

from .tools import TOOL_SCHEMAS, WRITE_TOOLS, for_model, registration_problems, run_tool


class RateLimited(Exception):
    """הגענו למגבלת הקצב של הספק (429) גם אחרי ניסיונות חוזרים."""


class LLMError(Exception):
    """שגיאה אחרת מול הספק (מפתח שגוי, מודל לא קיים, תקלת רשת)."""


CANCEL_ANSWER = "בסדר, הרישום לא בוצע. אפשר לבחור אפשרות אחרת או להמשיך לשאול."

THINK_RE = re.compile(r"<think>.*?</think>", re.DOTALL)


def clean_content(text):
    """מנקה את טקסט ה'חשיבה' שחלק מהמודלים (למשל Qwen) מחזירים בתוך <think>...</think>."""
    if not text:
        return text
    return THINK_RE.sub("", text).strip()


# ------------------------------------------------------------- חיבור למודל
def make_chat_fn(model_name, api_key=None):
    """מחזיר פונקציה chat(messages, tools) -> {"content", "tool_calls"} עבור המודל שנבחר."""
    from openai import APIConnectionError, APIStatusError, OpenAI, RateLimitError

    cfg = MODELS[model_name]
    prov = PROVIDERS[cfg["provider"]]
    key = api_key or os.getenv(prov["key_env"])
    if not key:
        raise LLMError(f"חסר מפתח API. הגדירו את המשתנה {prov['key_env']}.")
    client = OpenAI(base_url=prov["base_url"], api_key=key,
                    timeout=AGENT_SETTINGS["request_timeout"], max_retries=0)

    def chat(messages, tools):
        bad_tool_calls = 0
        temperature = AGENT_SETTINGS["temperature"]
        for attempt in range(AGENT_SETTINGS["max_retries"] + 1):
            try:
                resp = client.chat.completions.create(
                    model=cfg["model"], messages=messages, tools=tools, tool_choice="auto",
                    temperature=temperature)
                msg = resp.choices[0].message
                return {"content": clean_content(msg.content),
                        "tool_calls": [{"id": tc.id, "name": tc.function.name,
                                        "arguments": tc.function.arguments}
                                       for tc in (msg.tool_calls or [])]}
            except RateLimitError as e:
                if attempt == AGENT_SETTINGS["max_retries"]:
                    raise RateLimited(str(e)) from e
                # מגבלת הדקה של Groq (8K טוקנים) מתאפסת רק אחרי דקה, ולכן ממתינים מספיק זמן
                wait = AGENT_SETTINGS.get("retry_waits", [5, 20, 40])[min(attempt, 2)]
                retry_after = getattr(getattr(e, "response", None), "headers", {}).get("retry-after")
                if retry_after:
                    try:
                        wait = min(float(retry_after) + 1, 60)
                    except ValueError:
                        pass
                time.sleep(wait)
            except APIStatusError as e:
                # 400 אצל Groq מגיע לרוב כשהמודל ייצר קריאת כלי לא תקינה (tool_use_failed).
                # זו תקלה רגעית של המודל, ולכן מנסים שוב עד פעמיים.
                if e.status_code == 400 and bad_tool_calls < 2:
                    # ב-temperature=0 המודל מייצר שוב בדיוק את אותה קריאה שבורה, ולכן משנים קצת
                    bad_tool_calls += 1
                    temperature = 0.4
                    continue
                if e.status_code == 400:
                    raise LLMError("המודל החזיר קריאת כלי לא תקינה כמה פעמים ברצף. נסי לנסח מחדש, או בחרי מודל אחר.") from e
                if e.status_code == 404:
                    raise LLMError("המודל הזה לא זמין אצל הספק (ייתכן שהוסר). בחרי מודל אחר בסרגל הצד.") from e
                if e.status_code == 413:
                    raise LLMError("השיחה ארוכה מדי למגבלת הספק. לחצי \"שיחה חדשה\" ונסי שוב.") from e
                if e.status_code in (401, 403):
                    raise LLMError("מפתח ה-API לא תקין או שאין לו הרשאה. בדקי את הקובץ .env.") from e
                raise LLMError(f"הספק החזיר שגיאה {e.status_code}") from e
            except APIConnectionError as e:
                raise LLMError("אין חיבור לספק המודל") from e
        raise LLMError("המודל לא הצליח להחזיר תשובה תקינה. נסי שוב.")
    return chat


# ---------------------------------------------------------------- מצב שיחה
@dataclass
class Conversation:
    """כל מה שצריך לזכור בין תורות: הודעות למודל, צעדים, ומונה בקשות."""
    system: str
    messages: list = field(default_factory=list)   # בפורמט של OpenAI, בלי ה-system
    steps: list = field(default_factory=list)      # צעדי הסוכן של התור הנוכחי (לתצוגה)
    pending: dict | None = None                    # פעולת כתיבה שממתינה לאישור
    requests: int = 0                              # כמה בקשות נשלחו למודל בתור הנוכחי
    turn_start: int = 0                            # איפה מתחיל התור הנוכחי בתוך messages

    def api_messages(self):
        """ההודעות שנשלחות למודל.

        התור הנוכחי נשלח במלואו, כולל קריאות הכלים והתוצאות שלהן.
        מתורות קודמים נשלחות רק השאלות והתשובות הסופיות: התשובה כבר מסכמת את מה שהכלים החזירו,
        ותוצאות הכלים הן החלק הכבד. בלי זה כל שאלה נוספת מגדילה את הבקשה, ובשכבה החינמית
        (8K טוקנים לדקה) שיחה של כמה שאלות נחסמת בשגיאות 429 ו-413.
        """
        old, current = self.messages[:self.turn_start], self.messages[self.turn_start:]
        history = []
        for m in old:
            if m["role"] == "user":
                history.append(m)
            elif m["role"] == "assistant" and m.get("content"):
                history.append({"role": "assistant", "content": m["content"]})
        user_idx = [i for i, m in enumerate(history) if m["role"] == "user"]
        keep = AGENT_SETTINGS.get("history_turns", 6)
        if len(user_idx) > keep:
            history = history[user_idx[-keep]:]
        return [{"role": "system", "content": self.system}] + history + current


# ------------------------------------------------------------------ הלולאה
def _parse_args(raw):
    if raw in (None, "", "null"):
        return {}
    try:
        args = json.loads(raw)
    except json.JSONDecodeError:
        return None
    return args if isinstance(args, dict) else None


def _tool_result(conv, call_id, name, args, result):
    """התוצאה המלאה נשמרת לתצוגה. למודל נשלחת גרסה מקוצרת (for_model), כדי לעמוד במגבלת הטוקנים."""
    conv.steps.append({"tool": name, "args": args, "result": result})
    conv.messages.append({"role": "tool", "tool_call_id": call_id,
                          "content": json.dumps(for_model(name, result), ensure_ascii=False,
                                                separators=(",", ":"))})


def _loop(conv, ctx, chat):
    for _ in range(AGENT_SETTINGS["max_steps"]):
        conv.requests += 1
        reply = chat(conv.api_messages(), TOOL_SCHEMAS)
        calls = reply["tool_calls"]
        conv.messages.append({
            "role": "assistant", "content": reply["content"] or "",
            **({"tool_calls": [{"id": c["id"], "type": "function",
                                "function": {"name": c["name"], "arguments": c["arguments"] or "{}"}}
                               for c in calls]} if calls else {})})
        if not calls:
            return {"status": "done", "answer": reply["content"] or ""}

        pending = None
        for c in calls:
            args = _parse_args(c["arguments"])
            if args is None:
                _tool_result(conv, c["id"], c["name"], c["arguments"],
                             {"error": "הארגומנטים אינם JSON תקין. נסה שוב עם אובייקט JSON."})
            elif c["name"] in WRITE_TOOLS:
                problems = registration_problems(ctx, args.get("section_ids"))
                if problems:
                    # בודקים לפני תיבת האישור, כדי לא לבקש אישור על רישום שייכשל (למשל רישום כפול)
                    _tool_result(conv, c["id"], c["name"], args,
                                 {"error": "אי אפשר לרשום את הקבוצות האלה", "violations": problems})
                elif pending is None:
                    pending = {"id": c["id"], "name": c["name"], "args": args}
                else:
                    _tool_result(conv, c["id"], c["name"], args,
                                 {"error": "אפשר לבצע רק פעולת כתיבה אחת בכל פעם"})
            else:
                _tool_result(conv, c["id"], c["name"], args, run_tool(ctx, c["name"], args))
        if pending:
            conv.pending = pending
            return {"status": "needs_approval", "pending": pending}
    return {"status": "max_steps",
            "answer": "לא הצלחתי להשלים את הבקשה בכמות הצעדים המותרת. נסי לנסח אותה בצורה ממוקדת יותר."}


def ask(conv, ctx, chat, user_text):
    """תור חדש של המשתמשת."""
    conv.steps, conv.requests, conv.pending = [], 0, None
    conv.turn_start = len(conv.messages)
    conv.messages.append({"role": "user", "content": user_text})
    return _loop(conv, ctx, chat)


def resolve_pending(conv, ctx, chat, approved):
    """אחרי שהמשתמשת לחצה "אשר" או "בטל": מריצים (או לא) את הפעולה וממשיכים את הלולאה."""
    p = conv.pending
    if p is None:
        return {"status": "done", "answer": ""}
    conv.pending = None
    if not approved:
        # בביטול לא חוזרים למודל: התשובה קבועה, כדי שהסוכן לא ישאל שוב אם לרשום
        _tool_result(conv, p["id"], p["name"], p["args"],
                     {"error": "המשתמשת ביטלה את הפעולה. אל תנסה שוב בלי בקשה חדשה ממנה."})
        conv.messages.append({"role": "assistant", "content": CANCEL_ANSWER})
        return {"status": "done", "answer": CANCEL_ANSWER}
    result = run_tool(ctx, p["name"], p["args"])
    _tool_result(conv, p["id"], p["name"], p["args"], result)
    # גם אחרי "אשר" התשובה קבועה: אין צורך בעוד בקשה למודל, והניסוח תמיד מדויק
    if result.get("status") == "saved":
        answer = (f"טיוטת הרישום נשמרה: {len(result['sections'])} קבוצות, {result['total_credits']} נקודות זכות. "
                  "אפשר לראות אותה בלשונית \"הרישומים שלי\".")
    else:
        answer = "הרישום לא נשמר: " + "; ".join(result.get("violations") or [result.get("error", "")])
    conv.messages.append({"role": "assistant", "content": answer})
    return {"status": "done", "answer": answer}
