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

from .tools import TOOL_SCHEMAS, WRITE_TOOLS, run_tool


class RateLimited(Exception):
    """הגענו למגבלת הקצב של הספק (429) גם אחרי ניסיונות חוזרים."""


class LLMError(Exception):
    """שגיאה אחרת מול הספק (מפתח שגוי, מודל לא קיים, תקלת רשת)."""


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
        for attempt in range(AGENT_SETTINGS["max_retries"] + 1):
            try:
                resp = client.chat.completions.create(
                    model=cfg["model"], messages=messages, tools=tools, tool_choice="auto",
                    temperature=AGENT_SETTINGS["temperature"])
                msg = resp.choices[0].message
                return {"content": clean_content(msg.content),
                        "tool_calls": [{"id": tc.id, "name": tc.function.name,
                                        "arguments": tc.function.arguments}
                                       for tc in (msg.tool_calls or [])]}
            except RateLimitError as e:
                if attempt == AGENT_SETTINGS["max_retries"]:
                    raise RateLimited(str(e)) from e
                wait = 2 ** (attempt + 1)
                retry_after = getattr(getattr(e, "response", None), "headers", {}).get("retry-after")
                if retry_after:
                    try:
                        wait = min(float(retry_after), 20)
                    except ValueError:
                        pass
                time.sleep(wait)
            except APIStatusError as e:
                # 400 אצל Groq מגיע לרוב כשהמודל ייצר קריאת כלי לא תקינה (tool_use_failed).
                # זו תקלה רגעית של המודל, ולכן מנסים שוב עד פעמיים.
                if e.status_code == 400 and bad_tool_calls < 2:
                    bad_tool_calls += 1
                    continue
                if e.status_code == 400:
                    raise LLMError("המודל החזיר קריאת כלי לא תקינה כמה פעמים ברצף. נסי לנסח מחדש, או בחרי מודל אחר.") from e
                if e.status_code == 404:
                    raise LLMError("המודל הזה לא זמין אצל הספק (ייתכן שהוסר). בחרי מודל אחר בסרגל הצד.") from e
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

    def api_messages(self):
        return [{"role": "system", "content": self.system}] + self.messages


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
    conv.steps.append({"tool": name, "args": args, "result": result})
    conv.messages.append({"role": "tool", "tool_call_id": call_id,
                          "content": json.dumps(result, ensure_ascii=False)})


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
                if pending is None:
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
    conv.messages.append({"role": "user", "content": user_text})
    return _loop(conv, ctx, chat)


def resolve_pending(conv, ctx, chat, approved):
    """אחרי שהמשתמשת לחצה "אשר" או "בטל": מריצים (או לא) את הפעולה וממשיכים את הלולאה."""
    p = conv.pending
    if p is None:
        return {"status": "done", "answer": ""}
    conv.pending = None
    if approved:
        result = run_tool(ctx, p["name"], p["args"])
    else:
        result = {"error": "המשתמשת ביטלה את הפעולה. אל תנסה שוב בלי בקשה חדשה ממנה."}
    _tool_result(conv, p["id"], p["name"], p["args"], result)
    return _loop(conv, ctx, chat)
