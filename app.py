"""
יועץ הרישום - אפליקציית Streamlit.
הרצה מקומית:  streamlit run app.py
"""
import csv
import html
import os
import re
from datetime import date, datetime

import pandas as pd
import streamlit as st

from advisor import agent
from advisor.data_store import DAYS, Store
from advisor.prompts import system_prompt
from advisor.tools import ToolContext, check_eligibility
from config import MODELS, PROVIDERS

st.set_page_config(page_title="יועץ הרישום", page_icon="🎓", layout="wide")

# ------------------------------------------------------------------ עיצוב RTL
st.markdown("""
<style>
.stApp, [data-testid="stSidebar"], [data-testid="stChatMessage"], .stMarkdown, .stAlert,
[data-testid="stExpander"], .stTabs, .stButton, .stSelectbox, .stRadio { direction: rtl; text-align: right; }
[data-testid="stMain"], [data-testid="stHeading"], [data-testid="stHeadingWithActionElements"],
[data-testid="stMarkdownContainer"], [data-testid="stCaptionContainer"], [data-testid="stMetric"],
h1, h2, h3, h4, h5, p, li { direction: rtl; text-align: right; }
[data-testid="stChatInput"] textarea { direction: rtl; text-align: right; }
code, pre { direction: ltr; text-align: left; }
table.tt { border-collapse: collapse; width: 100%; table-layout: fixed; font-size: 0.85rem; }
table.tt th, table.tt td { border: 1px solid rgba(128,128,128,.25); padding: 2px 4px; vertical-align: top; }
table.tt th { background: rgba(128,128,128,.12); }
table.tt td.hour { width: 52px; color: gray; text-align: center; }
table.tt div.cls { border-radius: 6px; padding: 4px; height: 100%; color: #111; line-height: 1.25; }
</style>""", unsafe_allow_html=True)

PALETTE = ["#BFDBFE", "#BBF7D0", "#FDE68A", "#FBCFE8", "#DDD6FE", "#FED7AA", "#A5F3FC", "#E5E7EB"]
EXAMPLES = [
    "מה נשאר לי לסיים בתואר?",
    "אילו קורסי בחירה במערכות מידע פתוחים לי בסמסטר הזה?",
    "אפשר לבנות לי מערכת עם קורסי החובה שאני יכולה לקחת, בלי ימי שישי?",
    "אני יכולה להירשם לתכנות מונחה עצמים?",
    "מתי המבחן במסדי נתונים, ובאילו ימים יש הרצאות?",
]


@st.cache_resource
def get_store():
    return Store.load()


store = get_store()


def api_key_for(model_name):
    env = PROVIDERS[MODELS[model_name]["provider"]]["key_env"]
    try:
        return st.secrets.get(env) or os.getenv(env)
    except Exception:  # אין קובץ secrets במחשב המקומי
        return os.getenv(env)


# ----------------------------------------------------------------- מצב השיחה
def new_conversation():
    sid = st.session_state.student_id
    st.session_state.conv = agent.Conversation(
        system=system_prompt(store.students[sid], store.degree["semester"], date.today().isoformat()))
    st.session_state.display = []


# ------------------------------------------------------------------ סרגל צד
with st.sidebar:
    st.header("🎓 יועץ הרישום")
    st.caption(f"עכשיו: {store.degree['current_semester']} · רישום ל{store.degree['semester']}")
    options = {f"{s['name']} · {s['year_label']}": sid for sid, s in store.students.items()}
    label = st.selectbox("מחוברת כ:", list(options), help="סימולציה של התחברות. הסוכן רואה רק את הנתונים שלה.")
    if st.session_state.get("student_id") != options[label]:
        st.session_state.student_id = options[label]
        new_conversation()
    model_name = st.selectbox("מודל", list(MODELS), help="המודלים שהשווינו בסט ההערכה")
    if st.button("🔄 שיחה חדשה", width="stretch"):
        new_conversation()
        st.rerun()

    st.divider()
    prog = check_eligibility(ToolContext(store, st.session_state.student_id))["degree_progress"]
    st.subheader("ההתקדמות שלי")
    st.caption(f"התמחות: {store.students[st.session_state.student_id]['track']}")
    st.metric("נקודות זכות שהושלמו", prog["credits_completed"])
    st.progress(prog["mandatory_completed"] / prog["mandatory_total"],
                text=f"קורסי חובה: {prog['mandatory_completed']} מתוך {prog['mandatory_total']}")
    for cat, e in prog["electives"].items():
        st.caption(f"{cat}: {e['completed']} מתוך {e['required']} נ\"ז")
    st.divider()
    st.caption("בשכבה החינמית האפליקציה \"נרדמת\" אחרי זמן בלי שימוש, והטעינה הראשונה יכולה לקחת עשרות שניות.")


ctx = ToolContext(store, st.session_state.student_id)


# -------------------------------------------------------------- רכיבי תצוגה
SECTION_RE = re.compile(r"(?<![\d\u2066])(\d{5}-\d{2})(?!\d)")


def ltr(text):
    """עוטף קוד כמו 61202-11 כך שלא יתהפך בתוך טקסט בעברית (היה מוצג 11-61202)."""
    return f"\u2066{text}\u2069"


def fix_bidi(text):
    return SECTION_RE.sub(lambda m: ltr(m.group(1)), text or "")


def he_datetime(iso):
    try:
        d = datetime.fromisoformat(iso)
        return f"{d.day}.{d.month}.{d.year}, {d:%H:%M}"   # בלי %-d, שלא עובד ב-Windows
    except (TypeError, ValueError):
        return iso


def sections_for_display(section_ids):
    out = []
    for sec_id in section_ids:
        sec = store.find_section(sec_id)
        if sec:
            out.append({"course_id": sec.course_id, "course_name": store.courses[sec.course_id].name,
                        **sec.to_dict()})
    return out
def timetable_html(sections):
    used_days = sorted({DAYS.index(s["day"]) for s in sections} | set(range(5)))
    start = min(8, *(int(s["time"][:2]) for s in sections))
    end = max(18, *(int(s["time"][6:8]) for s in sections))
    colors = {}
    for s in sections:
        colors.setdefault(s["course_id"], PALETTE[len(colors) % len(PALETTE)])
    grid = {(DAYS.index(s["day"]), int(s["time"][:2])): s for s in sections}
    covered = set()
    rows = ["<table class='tt'><tr><th></th>" + "".join(f"<th>{DAYS[d]}</th>" for d in used_days) + "</tr>"]
    for h in range(start, end):
        cells = [f"<td class='hour'>{h:02d}:00</td>"]
        for d in used_days:
            if (d, h) in covered:
                continue
            s = grid.get((d, h))
            if s:
                span = int(s["time"][6:8]) - h
                covered.update((d, h + k) for k in range(1, span))
                cells.append(
                    f"<td rowspan='{span}'><div class='cls' style='background:{colors[s['course_id']]}'>"
                    f"<b>{html.escape(s['course_name'])}</b><br>{s['kind']} · {ltr(s['section_id'])}<br>"
                    f"<small>{html.escape(s['lecturer'])} · {s.get('hours_he', s['time'])}</small></div></td>")
            else:
                cells.append("<td></td>")
        rows.append("<tr>" + "".join(cells) + "</tr>")
    return "".join(rows) + "</table>"


def collect_alerts(steps):
    """אזהרות מתוך תוצאות הכלים, כדי להציג אותן בבירור מעל התשובה ולא לקבור אותן בטקסט.
    מחזיר רשימה של (רמה, טקסט). רמה: error / warning / info."""
    alerts, seen = [], set()

    def add(level, text):
        text = (text or "").lstrip("⚠️ ").strip()      # האייקון כבר מוצג בתיבה
        if text and text not in seen:
            seen.add(text)
            alerts.append((level, text))

    for s in steps:
        r = s["result"] or {}
        if s["tool"] == "check_eligibility":
            for e in r.get("results", []):
                if e.get("can_register_now") is False:
                    add("error", f"**{e.get('label', e['course_id'])}** – אי אפשר להירשם: "
                                 + "; ".join(e.get("reasons_cannot_register", [])))
                if e.get("not_needed_for_degree"):
                    add("warning", f"**{e.get('label', e['course_id'])}** – {e['not_needed_for_degree']}")
            plan = r.get("recommended_plan") or {}
            for bl in plan.get("blocked_mandatory", []):
                blocks = f" (חוסם: {', '.join(bl['blocks'])})" if bl.get("blocks") else ""
                add("error", f"קורס חובה שאי אפשר לקחת עכשיו: **{bl['name']} ({bl['course_id']})** – {bl['reason']}{blocks}")
            for no in plan.get("mandatory_not_offered_this_semester", []):
                blocks = f" (חוסם: {', '.join(no['blocks'])})" if no.get("blocks") else ""
                add("warning", f"קורס חובה שלא נפתח בסמסטר הזה: **{no['name']} ({no['course_id']})**{blocks}")
            if r.get("existing_registration_drafts"):
                add("info", "כבר יש לך טיוטת רישום ל: " + ", ".join(r["existing_registration_drafts"]))
        if s["tool"] == "build_schedule":
            status = r.get("status")
            if status == "not_allowed":
                for pr in r.get("problems", []):
                    reasons = pr.get("reasons_cannot_register") or [pr.get("message", "")]
                    # אותו נוסח כמו ב-check_eligibility, כדי שאותה סיבה לא תוצג פעמיים (QA4, Y1)
                    add("error", f"**{pr.get('label', pr.get('course_id'))}** – אי אפשר להירשם: " + "; ".join(reasons))
            elif status == "over_credit_limit":
                add("error", r.get("message", "חריגה מהמגבלה האישית של נקודות הזכות"))
            elif status == "constraints_block_core":
                fix = r.get("allowing_one_of_these_days_fixes_it") or []
                extra = f" שחרור של אחד הימים האלה פותר את זה: {', '.join(fix)}." if fix else ""
                if r.get("removing_hour_limits_fixes_it"):
                    extra += " ביטול מגבלת השעות פותר את זה."
                add("error", r.get("message", "") + extra)
            elif status in ("infeasible", "core_conflict"):
                lines = r.get("explanation") or [r.get("reason", "אין מערכת אפשרית")]
                add("error", "אין מערכת אפשרית. " + " | ".join(lines))
            for x in r.get("not_included", []):
                add("warning", f"**{x['name']} ({x['course_id']})** לא נכנס למערכת: {x['reason']}")
            for nn in r.get("not_needed", []):
                add("warning", f"**{nn['course']}** – {nn['reason']}")
            if r.get("core_not_added_credit_limit"):
                add("warning", "קורסי ליבה שלא נכנסו בגלל המגבלה האישית שלך: " + ", ".join(r["core_not_added_credit_limit"]))
            for w in r.get("exam_warnings", []):
                add("warning", w.get("message") or f"שני מבחנים באותו יום ({w['date']})")
            if r.get("added_core_message"):
                add("info", r["added_core_message"])
        if s["tool"] == "save_registration" and r.get("violations"):
            add("error", "הרישום לא בוצע: " + "; ".join(r["violations"]))
    return alerts


def render_visuals(steps):
    """טבלאות וגרפים לפי מה שהכלים החזירו בתור הזה."""
    plan = next((s["result"]["recommended_plan"] for s in reversed(steps)
                 if s["tool"] == "check_eligibility" and "recommended_plan" in s["result"]), None)
    if plan:
        st.dataframe(pd.DataFrame([{
            "קורס": p["name"], "קוד": p["course_id"], "נ\"ז": p["credits"], "קבוצה": p["group"],
            "למה": p["reason"], "פותח קורסים": len(p["unlocks"])} for p in plan["plan"]]),
            hide_index=True, width="stretch")
    sched = next((s["result"] for s in reversed(steps)
                  if s["tool"] == "build_schedule" and s["result"].get("options")), None)
    if sched:
        tabs = st.tabs([f"אפשרות {o['option']}" for o in sched["options"]])
        for tab, o in zip(tabs, sched["options"]):
            with tab:
                c1, c2, c3 = st.columns(3)
                c1.metric("ימים בקמפוס", o["days_on_campus"])
                c2.metric("שעות חלון", o["gap_hours"])
                c3.metric("נקודות זכות", sched["total_credits"])
                st.markdown(timetable_html(o["sections"]), unsafe_allow_html=True)
        return
    if plan:
        return
    elig = next((s["result"] for s in reversed(steps)
                 if s["tool"] == "check_eligibility" and "results" in s["result"]), None)
    if elig:
        status_he = {"eligible": "✅ זכאית", "missing_prereqs": "❌ חסרות דרישות קדם",
                     "already_passed": "✔️ כבר עברת", "not_found": "⚠️ לא נמצא"}
        st.dataframe(pd.DataFrame([{
            "קורס": r.get("name", ""), "קוד": r["course_id"],
            "דרישות קדם": status_he.get(r["status"], r["status"]),
            "אפשר להירשם": "✅ כן" if r.get("can_register_now") else "❌ לא",
            "סיבות": "; ".join(r.get("reasons_cannot_register", []))} for r in elig["results"]]),
            hide_index=True, width="stretch")
        return
    found = next((s["result"] for s in reversed(steps)
                  if s["tool"] == "search_courses" and s["result"].get("courses")), None)
    if found and len(found["courses"]) > 1:
        st.dataframe(pd.DataFrame([{
            "קורס": c["name"], "קוד": c["course_id"], "נ\"ז": c["credits"], "קטגוריה": c["category"],
            "נפתח": "כן" if c["offered_this_semester"] else "לא",
            "הרצאות": ", ".join(f"{s['day']} {s.get('hours_he', s['time'])}" for s in c["sections"] if s["kind"] == "הרצאה"),
            "מבחן": c["exam_date"] or ""} for c in found["courses"]]),
            hide_index=True, width="stretch")


def summarize_step(s):
    """שורה קצרה לכל הפעלת כלי: שם, ארגומנטים עיקריים ומה חזר. נועד להעתקה לגיליון הבדיקות."""
    a, r = s["args"] if isinstance(s["args"], dict) else {}, s["result"] or {}
    name = s["tool"]
    if name == "search_courses":
        q = a.get("query") or ", ".join(f"{k}={v}" for k, v in a.items())
        call = f"search_courses({q})"
        out = r.get("error") or f"{r.get('count', 0)} תוצאות"
    elif name == "check_eligibility":
        ids = a.get("course_ids")
        call = f"check_eligibility({','.join(ids) if ids else ''})"
        if "recommended_plan" in r:
            out = "תוכנית: " + ",".join(r["recommended_plan"]["plan_course_ids_in_priority_order"])
        elif "results" in r:
            out = ", ".join(f"{x['course_id']}:{x['status']}" for x in r["results"])
        else:
            out = r.get("error", "")
    elif name == "build_schedule":
        extra = []
        if a.get("exclude_days"):
            extra.append("בלי: " + ",".join(a["exclude_days"]))
        if a.get("earliest_start") or a.get("latest_end"):
            extra.append(f"שעות: {a.get('earliest_start') or ''}-{a.get('latest_end') or ''}")
        call = f"build_schedule([{','.join(map(str, a.get('course_ids', [])))}]{', ' + '; '.join(extra) if extra else ''})"
        out = r.get("status") or r.get("error", "")
        if r.get("not_included"):
            out += " | לא נכנסו: " + ",".join(x["course_id"] for x in r["not_included"])
        if r.get("allowing_one_of_these_days_fixes_it"):
            out += " | לשחרר: " + ",".join(r["allowing_one_of_these_days_fixes_it"])
    elif name == "save_registration":
        call = f"save_registration({len(a.get('section_ids', []))} קבוצות)"
        out = r.get("status") or r.get("error", "")
    else:
        call, out = name, str(r)[:60]
    return f"{call} → {out}"


def render_steps(steps):
    if not steps:
        return
    with st.expander(f"🔍 צעדי הסוכן ({len(steps)} הפעלות כלים)"):
        st.caption("סיכום להעתקה (כפתור ההעתקה בפינה של התיבה):")
        st.code("כלים: " + " → ".join(summarize_step(s) for s in steps), language=None, wrap_lines=True)
        st.caption("הפירוט המלא (לחיצה על {...} פותחת):")
        for i, s in enumerate(steps, 1):
            st.markdown(f"**{i}.** `{summarize_step(s)}`")
            st.json({"ארגומנטים": s["args"], "תוצאה": s["result"]}, expanded=False)


def render_alerts(steps):
    for level, text in collect_alerts(steps):
        if level == "info":
            st.info(fix_bidi(text), icon="ℹ️")
        else:
            (st.error if level == "error" else st.warning)(fix_bidi(text), icon="⚠️")


def show_message(m):
    with st.chat_message(m["role"], avatar="🎓" if m["role"] == "assistant" else "🙂"):
        if m.get("error"):
            st.error(m["text"])
        else:
            if m["role"] == "assistant":
                render_alerts(m.get("steps", []))
                # קודם המערכת והטבלאות, ואחריהן ההסבר: כך רואים את התמונה המלאה במבט אחד
                render_visuals(m.get("steps", []))
            # מודלים לפעמים כותבים <br> בתוך הטקסט - מציגים כשורה חדשה
            st.markdown(fix_bidi(re.sub(r"<br\s*/?>", "  \n", m["text"] or "")))
        if m["role"] == "assistant" and not m.get("error"):
            render_steps(m.get("steps", []))


# --------------------------------------------------------------- הפעלת הסוכן
def run_agent(fn, *args):
    conv = st.session_state.conv
    try:
        chat = agent.make_chat_fn(model_name, api_key_for(model_name))
        with st.spinner("היועץ בודק... (כשהספק עמוס זה יכול לקחת עד דקה)"):
            result = fn(conv, ctx, chat, *args)
    except agent.RateLimited:
        st.session_state.display.append({"role": "assistant", "error": True, "text":
            "הגענו למגבלת הבקשות של ספק המודל (שגיאה 429). חכי דקה ונסי שוב, או בחרי מודל אחר בסרגל הצד."})
        return
    except agent.LLMError as e:
        st.session_state.display.append({"role": "assistant", "error": True,
                                         "text": f"לא הצלחתי לדבר עם המודל: {e}"})
        return
    except Exception as e:  # noqa: BLE001 - לא מציגים traceback למשתמשת
        print("agent error:", repr(e))
        st.session_state.display.append({"role": "assistant", "error": True,
                                         "text": "משהו השתבש בצד שלנו. נסי שוב, או התחילי שיחה חדשה."})
        return
    if result["status"] in ("done", "max_steps"):
        st.session_state.display.append({"role": "assistant", "text": result["answer"],
                                         "steps": list(conv.steps)})


# ----------------------------------------------------------------- מסך ראשי
tab_chat, tab_regs = st.tabs(["💬 שיחה עם היועץ", "📋 הרישומים שלי"])

with tab_chat:
    st.title("יועץ הרישום לקורסים")
    st.caption("שאלי על קורסים, דרישות קדם ומערכת שעות. כל תשובה מבוססת על הכלים, ואפשר לראות כל צעד.")

    if not st.session_state.display:
        st.markdown("**נסי לשאול:**")
        cols = st.columns(len(EXAMPLES))
        for col, q in zip(cols, EXAMPLES):
            if col.button(q, width="stretch"):
                st.session_state.queued = q
                st.rerun()

    for m in st.session_state.display:
        show_message(m)

    conv = st.session_state.conv
    if conv.pending:
        p = conv.pending
        with st.container(border=True):
            st.markdown("### ✋ נדרש אישור לפני רישום")
            # האזהרות של התור הזה (מבחנים באותו יום, ליבה שנוספה...) מוצגות כבר עכשיו, לפני האישור (QA4)
            render_alerts([s for s in conv.steps if s["tool"] != "save_registration"])
            rows = []
            for sec_id in p["args"].get("section_ids", []):
                s = store.find_section(sec_id)
                if s:
                    rows.append({"קבוצה": ltr(sec_id), "קורס": store.courses[s.course_id].name, "סוג": s.kind,
                                 "יום": DAYS[s.day], "שעות": f"{s.start:02d}:00 עד {s.end:02d}:00"})
                else:
                    rows.append({"קבוצה": sec_id, "קורס": "לא נמצא"})
            # מערכת ציורית לפי ימים ושעות, כמו בשיחה ובלשונית "הרישומים שלי" (QA4). הטבלה המפורטת מקופלת מתחת.
            secs = sections_for_display(p["args"].get("section_ids", []))
            if secs:
                st.markdown(timetable_html(secs), unsafe_allow_html=True)
            with st.expander("פירוט לפי קבוצות"):
                st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
            codes = {store.find_section(x).course_id for x in p["args"].get("section_ids", []) if store.find_section(x)}
            st.markdown(f"**סך הכול: {len(codes)} קורסים, {sum(store.courses[c].credits for c in codes)} נקודות זכות.** "
                        "שום דבר לא נשמר לפני האישור.")
            c1, c2 = st.columns(2)
            if c1.button("✅ אשר רישום", type="primary", width="stretch"):
                run_agent(agent.resolve_pending, True)
                st.rerun()
            if c2.button("❌ בטל", width="stretch"):
                run_agent(agent.resolve_pending, False)
                st.rerun()

    prompt = st.chat_input("כתבי שאלה...", disabled=bool(conv.pending))
    prompt = prompt or st.session_state.pop("queued", None)
    if prompt:
        st.session_state.display.append({"role": "user", "text": prompt})
        show_message(st.session_state.display[-1])
        run_agent(agent.ask, prompt)
        st.rerun()

with tab_regs:
    st.subheader("טיוטות רישום שנשמרו")
    path = store.data_dir / "registrations.csv"
    regs = [r for r in csv.DictReader(open(path, encoding="utf-8"))
            if r["student_id"] == st.session_state.student_id] if path.exists() else []
    if not regs:
        st.info("עדיין אין טיוטות רישום. בקשי מהיועץ לבנות מערכת ולרשום אותך.")
    else:
        by_reg = {}
        for r in regs:
            by_reg.setdefault(r["registration_id"], []).append(r)
        for reg_id, rows in by_reg.items():
            secs = sections_for_display([r["section_id"] for r in rows])
            credits = sum(store.courses[c].credits for c in {r["course_id"] for r in rows})
            st.markdown(f"**טיוטה {ltr(reg_id)}** · נשמרה ב-{he_datetime(rows[0]['created_at'])} · "
                        f"{len({r['course_id'] for r in rows})} קורסים, {credits} נקודות זכות")
            if secs:
                st.markdown(timetable_html(secs), unsafe_allow_html=True)
            st.divider()
        df = pd.DataFrame(regs)
        df["קורס"] = df["course_id"].map(lambda c: store.courses[c].name)
        df["נוצר"] = df["created_at"].map(he_datetime)
        st.download_button("⬇️ הורדה כ-CSV", df.to_csv(index=False).encode("utf-8-sig"),
                           "registrations.csv", "text/csv")
