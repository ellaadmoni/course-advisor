"""
יועץ הרישום - אפליקציית Streamlit.
הרצה מקומית:  streamlit run app.py
"""
import csv
import os
import re
from datetime import date, datetime

import pandas as pd
import streamlit as st

import ui
from advisor import agent
from advisor.data_store import DAYS, Store
from advisor.prompts import system_prompt
from advisor.tools import ToolContext, check_eligibility
from config import MODELS, PROVIDERS

st.set_page_config(page_title="יועץ הרישום", page_icon=ui.LOGO, layout="wide")

st.markdown(ui.CSS + ui.ICON_CSS, unsafe_allow_html=True)      # כל העיצוב נמצא ב-ui.py

EXAMPLES = [
    "תציע לי מה לקחת בסמסטר הבא",
    "מה נשאר לי לסיים בתואר?",
    "תציע לי מערכת לסמסטר, בלי ימי שלישי ושישי",
    "אני יכולה להירשם לתכנות מונחה עצמים?",
]


@st.cache_resource
def get_store():
    return Store.load()


store = get_store()


def show(html_text):
    st.markdown(html_text, unsafe_allow_html=True)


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
    options = {f"{s['name']}, {s['year_label']}": sid for sid, s in store.students.items()}
    label = st.selectbox("מחוברת בתור", list(options), help="סימולציה של התחברות. הסוכן רואה רק את הנתונים שלה.")
    if st.session_state.get("student_id") != options[label]:
        st.session_state.student_id = options[label]
        new_conversation()
    model_name = st.selectbox("מודל", list(MODELS), help="המודלים שהשווינו בסט ההערכה")
    if st.button("שיחה חדשה", width="stretch"):
        new_conversation()
        st.rerun()
    st.divider()
    student = store.students[st.session_state.student_id]
    show(ui.progress(check_eligibility(ToolContext(store, st.session_state.student_id))["degree_progress"], student["track"]))
    st.divider()
    st.caption(f"עכשיו: {store.degree['current_semester']}. הרישום הוא ל{store.degree['semester']}.")
    st.caption("בשכבה החינמית האפליקציה \"נרדמת\" אחרי זמן בלי שימוש, והטעינה הראשונה יכולה לקחת עשרות שניות.")

show(ui.header(student["name"]))
ctx = ToolContext(store, st.session_state.student_id)


# -------------------------------------------------------------- רכיבי תצוגה
SECTION_RE = re.compile(r"(?<![\d\u2066])(\d{5})[-\u2010-\u2013](\d{2})(?!\d)")   # המודל כותב לפעמים מקף מיוחד


ltr = ui.ltr
ELECTIVE_IDS = {c for c, course in store.courses.items() if course.category != "חובה"}


def fix_bidi(text):
    return SECTION_RE.sub(lambda m: ltr(f"{m[1]}-{m[2]}"), text or "")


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
    return ui.timetable(sections, ELECTIVE_IDS)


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


def render_visuals(steps, key="now"):
    """טבלאות וגרפים לפי מה שהכלים החזירו בתור הזה."""
    plan = next((s["result"]["recommended_plan"] for s in reversed(steps)
                 if s["tool"] == "check_eligibility" and "recommended_plan" in s["result"]), None)
    if plan:
        show(ui.table([{
            "קורס": p["name"], "קוד": p["course_id"], "נ\"ז": p["credits"], "קבוצה": p["group"],
            "למה": p["reason"], "פותח קורסים": len(p["unlocks"]) or "אין"} for p in plan["plan"]]))
    sched = next((s["result"] for s in reversed(steps)
                  if s["tool"] == "build_schedule" and s["result"].get("options")), None)
    if sched:
        with st.container(key=f"sched_{key}"):
            tabs = st.tabs([f"אפשרות {o['option']}" for o in sched["options"]])
            for tab, o in zip(tabs, sched["options"]):
                with tab:
                    show(ui.stats([("נקודות זכות", sched["total_credits"]), ("ימים בקמפוס", o["days_on_campus"]),
                                   ("שעות חלון", o["gap_hours"])]))
                    show(timetable_html(o["sections"]))
        return
    if plan:
        return
    elig = next((s["result"] for s in reversed(steps)
                 if s["tool"] == "check_eligibility" and "results" in s["result"]), None)
    if elig:
        status_he = {"eligible": ("זכאית", "ok"), "missing_prereqs": ("חסרות דרישות קדם", "no"),
                     "already_passed": ("כבר עברת", "gray"), "not_found": ("לא נמצא", "warn")}
        show(ui.table([{
            "קורס": r.get("name", ""), "קוד": r["course_id"],
            "דרישות קדם": status_he.get(r["status"], (r["status"], "gray")),
            "אפשר להירשם": ("כן", "ok") if r.get("can_register_now") else ("לא", "no"),
            "סיבות": fix_bidi("; ".join(r.get("reasons_cannot_register", [])))} for r in elig["results"]]))
        return
    found = next((s["result"] for s in reversed(steps)
                  if s["tool"] == "search_courses" and s["result"].get("courses")), None)
    if found and len(found["courses"]) > 1:
        show(ui.table([{
            "קורס": c["name"], "קוד": c["course_id"], "נ\"ז": c["credits"], "קטגוריה": c["category"],
            "נפתח": ("כן", "ok") if c["offered_this_semester"] else ("לא", "gray"),
            "הרצאות": ", ".join(f"{s['day']} {s.get('hours_he', s['time'])}" for s in c["sections"] if s["kind"] == "הרצאה"),
            "מבחן": c["exam_date"] or ""} for c in found["courses"]]))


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
    with st.expander(f"צעדי הסוכן ({len(steps)} הפעלות כלים)"):
        st.caption("סיכום להעתקה (כפתור ההעתקה בפינה של התיבה):")
        st.code("כלים: " + " → ".join(summarize_step(s) for s in steps), language=None, wrap_lines=True)
        st.caption("הפירוט המלא (לחיצה על {...} פותחת):")
        for i, s in enumerate(steps, 1):
            st.markdown(f"**{i}.** `{summarize_step(s)}`")
            st.json({"ארגומנטים": s["args"], "תוצאה": s["result"]}, expanded=False)


def render_alerts(steps):
    for level, text in collect_alerts(steps):
        show(ui.note(level, fix_bidi(text)))


def show_message(m, key="now"):
    if m["role"] == "user":
        show(ui.question(m["text"]))
        return
    if m.get("error"):
        show(ui.note("error", m["text"]))
        return
    steps = m.get("steps", [])
    last = steps[-1] if steps else None
    if last and last["tool"] == "save_registration" and (last["result"] or {}).get("status") == "saved":
        show(ui.note("ok", m["text"]))
    # קודם האזהרות והמערכת, ואחריהן ההסבר: כך רואים את התמונה המלאה במבט אחד
    render_alerts(steps)
    render_visuals(steps, key)
    if not (last and last["tool"] == "save_registration" and (last["result"] or {}).get("status") == "saved"):
        # מודלים לפעמים כותבים <br> בתוך הטקסט - מציגים כשורה חדשה
        st.markdown(fix_bidi(re.sub(r"<br\s*/?>", "  \n", m["text"] or "")))
    render_steps(steps)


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


def open_options():
    """האפשרויות שאפשר להירשם אליהן עכשיו, והצעדים שבנו אותן: מהתשובה האחרונה, או מזו שלפני "בטל"."""
    for m in reversed(st.session_state.display):
        if m["role"] == "user":
            continue
        steps = m.get("steps", [])
        sched = next((s["result"] for s in reversed(steps)
                      if s["tool"] == "build_schedule" and s["result"].get("options")), None)
        if sched and steps[-1]["tool"] != "save_registration":
            return sched["options"], steps
        if not (steps and steps[-1]["tool"] == "save_registration" and "error" in (steps[-1]["result"] or {})
                and m["text"] == agent.CANCEL_ANSWER):
            break
    return [], []


def choose_option(number, text):
    """פותח את תיבת האישור לאפשרות שנבחרה. לא פונה למודל, ולא שומר כלום לפני "אשר"."""
    options, steps = open_options()
    option = next(o for o in options if o["option"] == number)
    st.session_state.display.append({"role": "user", "text": text})
    conv = st.session_state.conv
    result = agent.propose_registration(conv, ctx, text, [s["section_id"] for s in option["sections"]])
    if result["status"] == "done":
        st.session_state.display.append({"role": "assistant", "text": result["answer"], "steps": list(conv.steps)})
    else:
        st.session_state.choice_steps = steps        # האזהרות של המערכת מוצגות גם בתיבת האישור


def render_choices():
    """כפתורי רישום מתחת לתשובה: אפשרות אחת - "אשר רישום" מיד. כמה אפשרויות - כפתור לכל אחת."""
    options, _ = open_options()
    if not options:
        return
    with st.container(key="choices"):
        if len(options) == 1:
            st.markdown("**לשמור את המערכת הזו כטיוטת רישום?** שום דבר לא נשמר לפני האישור.")
            if st.button("אשר רישום", key="approve", width="stretch"):
                choose_option(options[0]["option"], "אשר רישום")
                if st.session_state.conv.pending:
                    run_agent(agent.resolve_pending, True)
                st.rerun()
            return
        st.markdown("**לאיזו אפשרות לרשום אותך?** לפני השמירה תוצג תיבת אישור.")
        for col, o in zip(st.columns(len(options)), options):
            if col.button(f"אפשרות {o['option']}", key=f"choose_{o['option']}", width="stretch"):
                choose_option(o["option"], f"תרשום אותי לאפשרות {o['option']}")
                st.rerun()


# ----------------------------------------------------------------- מסך ראשי
tab_chat, tab_regs = st.tabs(["שיחה עם היועץ", "הרישומים שלי"])

with tab_chat:
    if not st.session_state.display:
        with st.container(key="opening"):
            show(ui.title(f"היי {student['name'].split()[0]}, מה נבדוק לסמסטר הבא?", sub=
                          "אני יועץ הרישום. אני בודק זכאות, בונה מערכת בלי התנגשויות ושומר טיוטת רישום. "
                          "שום דבר לא נשמר בלי האישור שלך."))
            cols = st.columns(2)
            for i, q in enumerate(EXAMPLES):
                if cols[i % 2].button(q, key=f"ex_{i}", width="stretch"):
                    st.session_state.queued = q
                    st.rerun()

    for i, m in enumerate(st.session_state.display):
        show_message(m, str(i))

    conv = st.session_state.conv
    if conv.pending:
        p = conv.pending
        with st.container(key="pending"):
            show(ui.title("לאשר את הרישום?", ui.pill("ממתין לאישור שלך", "warn")))
            # האזהרות של התור הזה (מבחנים באותו יום, ליבה שנוספה...) מוצגות כבר עכשיו, לפני האישור (QA4)
            render_alerts([s for s in (conv.steps or st.session_state.get("choice_steps") or [])
                           if s["tool"] != "save_registration"])
            rows = []
            for sec_id in p["args"].get("section_ids", []):
                s = store.find_section(sec_id)
                if s:
                    rows.append({"קורס": store.courses[s.course_id].name, "קבוצה": ltr(sec_id), "סוג": s.kind,
                                 "יום": DAYS[s.day], "שעות": f"{s.start:02d}:00 עד {s.end:02d}:00"})
                else:
                    rows.append({"קורס": "לא נמצא", "קבוצה": ltr(sec_id), "סוג": "", "יום": "", "שעות": ""})
            # מערכת ציורית לפי ימים ושעות, כמו בשיחה ובלשונית "הרישומים שלי" (QA4). הטבלה המפורטת מקופלת מתחת.
            secs = sections_for_display(p["args"].get("section_ids", []))
            if secs:
                show(timetable_html(secs))
            with st.expander("פירוט לפי קבוצות"):
                show(ui.table(rows))
            codes = {store.find_section(x).course_id for x in p["args"].get("section_ids", []) if store.find_section(x)}
            st.markdown(f"**סך הכול: {len(codes)} קורסים, {sum(store.courses[c].credits for c in codes)} נקודות זכות.** "
                        "שום דבר לא נשמר לפני האישור.")
            c1, c2 = st.columns([2, 1])
            if c1.button("אשר רישום", key="approve", width="stretch"):
                run_agent(agent.resolve_pending, True)
                st.rerun()
            if c2.button("בטל", key="cancel", width="stretch"):
                run_agent(agent.resolve_pending, False)
                st.rerun()

    else:
        render_choices()

    prompt = st.chat_input("מה תרצי לבדוק?", disabled=bool(conv.pending))
    prompt = prompt or st.session_state.pop("queued", None)
    choice = agent.option_choice(prompt, len(open_options()[0])) if prompt else None
    if choice:
        choose_option(choice, prompt)
        st.rerun()
    if prompt:
        st.session_state.choice_steps = []
        st.session_state.display.append({"role": "user", "text": prompt})
        show_message(st.session_state.display[-1])
        run_agent(agent.ask, prompt)
        st.rerun()

with tab_regs:
    path = store.data_dir / "registrations.csv"
    regs = [r for r in csv.DictReader(open(path, encoding="utf-8"))
            if r["student_id"] == st.session_state.student_id] if path.exists() else []
    if not regs:
        show(ui.note("info", "עדיין אין טיוטות רישום. בקשי מהיועץ לבנות מערכת ולרשום אותך."))
    else:
        by_reg = {}
        for r in regs:
            by_reg.setdefault(r["registration_id"], []).append(r)
        for reg_id, rows in by_reg.items():
            secs = sections_for_display([r["section_id"] for r in rows])
            credits = sum(store.courses[c].credits for c in {r["course_id"] for r in rows})
            with st.container(key=f"reg_{reg_id}"):
                show(ui.title(f"רישום ל{store.degree['semester']}", ui.pill("נשמר כטיוטה", "ok"),
                              f"טיוטה {ltr(reg_id)}. נשמרה ב-{he_datetime(rows[0]['created_at'])}"))
                show(ui.stats([("קורסים", len({r["course_id"] for r in rows})), ("נקודות זכות", credits)]))
                show(timetable_html(secs))
        st.caption("זו טיוטה בלבד. לביטול או לשינוי, פני למזכירות.")
        df = pd.DataFrame(regs)
        df["קורס"] = df["course_id"].map(lambda c: store.courses[c].name)
        df["נוצר"] = df["created_at"].map(he_datetime)
        st.download_button("הורדה כ-CSV", df.to_csv(index=False).encode("utf-8-sig"),
                           "registrations.csv", "text/csv")
