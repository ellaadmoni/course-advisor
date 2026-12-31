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
import logging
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

log = logging.getLogger("course_advisor")
THINK_RE = re.compile(r"<think>.*?</think>", re.DOTALL)
# טעויות עברית ששני המודלים חוזרים עליהן גם כשה-prompt אוסר אותן (סבב QA 3)
HEBREW_FIXES = [
    (re.compile(r"לא אפשר(?![\u0590-\u05FF])"), "אי אפשר"),
    (re.compile(r"\s+[—–]\s+"), ", "),
    # "12:00-15:00" מתהפך בתצוגה מימין לשמאל, ולכן כותבים "12:00 עד 15:00"
    (re.compile(r"(\d{1,2}:\d{2})\s*[-–‑]\s*(\d{1,2}:\d{2})"), r"\1 עד \2"),
    # המונח הקבוע הוא "שעות חלון" (QA3, R20 ו-R25)
    (re.compile(r"שעות פער"), "שעות חלון"),
    (re.compile(r"ללא פערים|בלי פערים"), "בלי שעות חלון"),
    (re.compile(r"פער של (\d+) שעות"), r"\1 שעות חלון"),
    # שמות שדות ומונחים באנגלית שדלפו מהכלים (QA3, R14)
    (re.compile(r"(?:\s+עם)?\s*\(?`?\b[a-z]+(?:_[a-z]+)+\s*=\s*(?:true|false|\d+)\b`?\)?"), ""),
    (re.compile(r"(?:ה-)?section IDs?", re.IGNORECASE), "קודי הקבוצות"),
    (re.compile(r"\s*\((?:[a-z_]+)\s*\"[^\"]*\"\)"), ""),               # (group "ליבה")
    # פנייה בזכר שהמודל חוזר עליה (QA4, R22 ו-Y1)
    (re.compile(r"(?<![\u0590-\u05FF])פנה(?= ל)"), "פני"),
    # "ל‑יזמות" עם מקף שלא נשבר (U+2011) בין אות שימוש למילה בעברית
    (re.compile(r"(?<![\u0590-\u05FF])([לבמהוכש])\u2011(?=[\u0590-\u05FF])"), r"\1"),
    # הסבר על הממשק שהמודל מוסיף, למשל "(המערכת תציג לך אפשרות לאשר/לבטל)": התיבה כבר שם (QA4)
    (re.compile(r"\s*\([^()]*(?:לאשר|אשר)\s*/\s*(?:לבטל|בטל)[^()]*\)\.?"), ""),
    # אותו הסבר עם מירכאות או עם המילה "כפתור": (המערכת תציג לך כפתור "אשר"/"בטל")
    (re.compile(r"\s*\([^()]*(?:כפתור|אשר[\"“”״']*\s*/\s*[\"“”״']*(?:ל)?בטל)[^()]*\)\.?"), ""),
    # סימני קוד או הדגשה שנשארו ריקים אחרי הניקוי: ` ` או ****
    (re.compile(r"(?:\s+עם|,?\s+ולכן)?(?:\s+|^)(?:`\s*`|\*{4})(?![\w*`])"), ""),
    # שורה שמתחילה ב-⚠️ היא העתקה של אזהרה שכבר מוצגת בתיבה צבעונית
    (re.compile(r"(?m)^[ \t]*⚠️?[^\n]*\n?"), ""),
    (re.compile(r"\n{3,}"), "\n\n"),
]


def clean_content(text):
    """מנקה את טקסט ה'חשיבה' (<think>...</think>, למשל ב-Qwen) ומתקן טעויות עברית קבועות."""
    if not text:
        return text
    text = THINK_RE.sub("", text).strip()
    for pattern, fix in HEBREW_FIXES:
        text = pattern.sub(fix, text)
    return text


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

    def chat(messages, tools, force_tools=False):
        # שני מונים נפרדים: ניסיונות על 429 (עומס) לא "אוכלים" את הניסיונות על 400 (קריאת כלי שבורה), ולהפך
        rate_limited, bad_tool_calls = 0, 0
        temperature = AGENT_SETTINGS["temperature"]
        while True:
            try:
                resp = client.chat.completions.create(
                    model=cfg["model"], messages=messages, tools=tools,
                    tool_choice="required" if force_tools else "auto",
                    temperature=temperature)
                msg = resp.choices[0].message
                return {"content": clean_content(msg.content),
                        "tool_calls": [{"id": tc.id, "name": tc.function.name,
                                        "arguments": tc.function.arguments}
                                       for tc in (msg.tool_calls or [])]}
            except RateLimitError as e:
                log.warning("Groq 429 (%s, ניסיון %d): %s", cfg["model"], rate_limited + 1, _error_detail(e))
                if rate_limited == AGENT_SETTINGS["max_retries"]:
                    raise RateLimited(str(e)) from e
                # מגבלת הדקה של Groq (8K טוקנים) מתאפסת רק אחרי דקה, ולכן ממתינים מספיק זמן
                waits = AGENT_SETTINGS.get("retry_waits", [5, 20, 40])
                wait = waits[min(rate_limited, len(waits) - 1)]
                retry_after = getattr(getattr(e, "response", None), "headers", {}).get("retry-after")
                if retry_after:
                    try:
                        wait = min(float(retry_after) + 1, 60)
                    except ValueError:
                        pass
                rate_limited += 1
                time.sleep(wait)
            except APIStatusError as e:
                log.warning("Groq %s (%s): %s", e.status_code, cfg["model"], _error_detail(e))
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
                log.warning("אין חיבור לספק (%s): %s", cfg["model"], e)
                raise LLMError("אין חיבור לספק המודל") from e
    return chat


def _error_detail(e):
    """הטקסט המקורי של השגיאה מ-Groq (למשל tool_use_failed או rate_limit_exceeded), ללוג בטרמינל."""
    body = getattr(e, "body", None)
    if isinstance(body, dict):
        err = body.get("error", body)
        if isinstance(err, dict):
            detail = f"{err.get('code') or err.get('type')}: {str(err.get('message', ''))[:300]}"
            if err.get("failed_generation"):            # מה המודל ניסה לשלוח בפועל (QA4, R07)
                detail += f" | failed_generation: {str(err['failed_generation'])[:300]}"
            return detail
    return str(e)[:300]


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
        if not reply["tool_calls"] and not conv.steps and _mentions_course(_last_user_text(conv), ctx.store):
            # הזכירה קורס, והמודל ענה בלי שום כלי (בדרך כלל שאלת הבהרה מיותרת, QA4 R19/R36): עוד ניסיון אחד עם חובת כלי
            forced = _force_tools(chat, conv)
            if forced and forced["tool_calls"]:
                conv.requests += 1
                reply = forced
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


def _last_user_text(conv):
    return next((m["content"] for m in reversed(conv.messages) if m["role"] == "user"), "") or ""


def _mentions_course(text, store):
    """האם בהודעה יש קוד קורס או שם של קורס (גם חלקי: "ERP", "DevOps", "למידת מכונה")."""
    if re.search(r"(?<!\d)6\d{4}(?!\d)", text):
        return True
    t = text.lower()
    for c in store.courses.values():
        name = c.name.lower()
        if name in t:
            return True
        words = [w for w in re.split(r"[\s\-–,()]+", name) if len(w) >= 2 and w != "ו"]
        if any(re.fullmatch(r"[a-z]+", w) and re.search(rf"(?<![a-z]){w}(?![a-z])", t) for w in words):
            return True
        if len(words) >= 2 and " ".join(words[:2]) in t:
            return True
    return False


def _force_tools(chat, conv):
    try:
        return chat(conv.api_messages(), TOOL_SCHEMAS, force_tools=True)
    except (TypeError, LLMError):      # פונקציה בלי האפשרות הזו, או ספק שלא תומך: נשארים עם התשובה הראשונה
        return None


def ask(conv, ctx, chat, user_text):
    """תור חדש של המשתמשת."""
    conv.steps, conv.requests, conv.pending = [], 0, None
    conv.turn_start = len(conv.messages)
    conv.messages.append({"role": "user", "content": user_text})
    return _loop(conv, ctx, chat)


# בחירה באפשרות שכבר מוצגת על המסך: "אפשרות 2", "תרשום אותי לאפשרות הראשונה", "אשר"
_NUMBERS = {"1": 1, "2": 2, "3": 3, "אחת": 1, "שתיים": 2, "שלוש": 3,
            "ראשונה": 1, "שנייה": 2, "שניה": 2, "שלישית": 3}
_CHOICE_RE = re.compile(r"(?:(?:תרשום|תרשמי|רשום|רשמי|תאשר|אשר)(?: אותי)?(?: את)? |אני (?:רוצה|בוחרת)(?: את)? |בחרתי )?"
                        r"(?:[לב]?ה?אפשרות (?:מספר )?)?ה?(" + "|".join(_NUMBERS) + ")")
_APPROVE_WORDS = {"אשר", "אשרי", "תאשר", "מאשרת", "מאשר", "אישור", "אשר רישום", "תרשום אותי", "תרשמי אותי"}


def option_choice(text, count):
    """מספר האפשרות שהסטודנטית בחרה מתוך count שמוצגות, או None אם זו הודעה רגילה לסוכן.

    מזהה רק הודעה שכולה בחירה. "אפשרות 1 אבל בלי חמישי" היא בקשה חדשה והולכת למודל.
    "אשר" בלי מספר היא האפשרות הראשונה, הנוחה ביותר. בכל מקרה מוצגת קודם תיבת האישור.
    """
    t = re.sub(r"\s+", " ", re.sub(r"[.!,\"'“”]", " ", text or "")).strip()
    if t in _APPROVE_WORDS:
        return 1 if count else None
    m = _CHOICE_RE.fullmatch(t)
    n = _NUMBERS[m.group(1)] if m else None
    return n if n and n <= count else None


def propose_registration(conv, ctx, text, section_ids):
    """בקשת רישום לאפשרות שכבר מוצגת, בלי עוד פנייה למודל. לא שומר כלום: מחכה ל"אשר" כמו כל רישום."""
    conv.turn_start = len(conv.messages)
    conv.steps, conv.requests, conv.pending = [], 0, None
    call = {"id": f"choice_{len(conv.messages)}", "name": "save_registration", "args": {"section_ids": list(section_ids)}}
    conv.messages.append({"role": "user", "content": text})
    conv.messages.append({"role": "assistant", "content": "", "tool_calls": [{
        "id": call["id"], "type": "function",
        "function": {"name": call["name"], "arguments": json.dumps(call["args"])}}]})
    problems = registration_problems(ctx, call["args"]["section_ids"])
    if problems:
        _tool_result(conv, call["id"], call["name"], call["args"],
                     {"error": "אי אפשר לרשום את הקבוצות האלה", "violations": problems})
        answer = "אי אפשר לרשום את האפשרות הזו: " + "; ".join(problems)
        conv.messages.append({"role": "assistant", "content": answer})
        return {"status": "done", "answer": answer}
    conv.pending = call
    return {"status": "needs_approval", "pending": call}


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
