"""
ארבעת הכלים של הסוכן.

כל כלי הוא פונקציה דטרמיניסטית שמחזירה dict (שנשלח למודל כ-JSON).
בשגיאה הכלי מחזיר {"error": "..."} ולא זורק חריגה.

אבטחה: מזהה הסטודנטית לא מגיע מהמודל. הוא נלקח מ-ToolContext, שהאפליקציה קובעת
לפי המשתמשת המחוברת. כך המודל לא יכול לקרוא או לרשום נתונים של סטודנטית אחרת,
גם אם מישהו ינסה לשכנע אותו בפרומפט.
"""
import csv
import re
import difflib
from dataclasses import dataclass
from datetime import datetime


def _now_israel():
    """השעה בישראל. בענן (Streamlit Cloud) השעון של השרת הוא UTC, ולכן טיוטה נשמרה שעתיים "אחורה" (QA3, R22)."""
    try:
        from zoneinfo import ZoneInfo
        return datetime.now(ZoneInfo("Asia/Jerusalem")).replace(tzinfo=None)
    except Exception:          # ב-Windows בלי חבילת tzdata: השעון המקומי של המחשב, שהוא כבר שעון ישראל
        return datetime.now()

from . import scheduler
from .data_store import DAYS, Store, course_label, fmt_date, parse_year, year_he

WRITE_TOOLS = {"save_registration"}   # כלים שמבצעים פעולה ודורשים אישור של המשתמשת


@dataclass
class ToolContext:
    store: Store
    student_id: str


# ---------------------------------------------------------------- עזרים
DAY_LETTERS = {"א": 0, "ב": 1, "ג": 2, "ד": 3, "ה": 4, "ו": 5}
DAY_ENGLISH = {"sunday": 0, "sun": 0, "monday": 1, "mon": 1, "tuesday": 2, "tue": 2, "tues": 2,
               "wednesday": 3, "wed": 3, "thursday": 4, "thu": 4, "thurs": 4, "friday": 5, "fri": 5}


def _day_index(token):
    """שם יום בכל צורה סבירה ("שלישי", "יום שלישי", "ימי שלישי", "ג'", "Tuesday") -> 0..5, או None."""
    t = token.strip().lower().replace("׳", "'").replace("״", '"').strip("'\" .")
    t = re.sub(r"^(?:ב?ימי|ב?יום)\s+", "", t).strip("'\" ")
    if t in DAYS:
        return DAYS.index(t)
    if t in DAY_LETTERS:
        return DAY_LETTERS[t]
    if t in DAY_ENGLISH:
        return DAY_ENGLISH[t]
    if t.startswith("ו") and len(t) > 1:            # "ושישי" מתוך "שלישי ושישי"
        return _day_index(t[1:])
    return None


def _parse_days(days):
    if isinstance(days, str):
        days = [days]
    out = set()
    for d in days or []:
        if isinstance(d, int) and 0 <= d <= 5:
            out.add(d)
        elif isinstance(d, str):
            # גם כמה ימים במחרוזת אחת: "שלישי, שישי" / "שלישי ושישי"
            parts = [p for p in re.split(r"\s*(?:,|/|\band\b)\s*|\s+(?=ו[\u0590-\u05FF]{2,})", d.strip()) if p.strip()]
            for part in parts:
                i = _day_index(part)
                if i is None:
                    raise ValueError(f"יום לא מוכר: {d}. ימים אפשריים: {', '.join(DAYS)}")
                out.add(i)
    return out


def _parse_hour(h):
    if h is None or h == "":
        return None
    if isinstance(h, (int, float)):
        return int(h)
    return int(str(h).split(":")[0])


def _course_summary(store, c):
    return {
        "course_id": c.course_id, "name": c.name, "credits": c.credits, "year": year_he(c.year),
        "category": c.category, "track": c.track or None, "prereqs": store.prereq_text(c),
        "offered_this_semester": c.offered,
        "exam_date": fmt_date(store.exams.get(c.course_id)),
        "sections": [s.to_dict() for s in store.sections.get(c.course_id, [])],
    }


# --------------------------------------------------------------- כלי 1
def search_courses(ctx, query=None, year=None, category=None, exclude_days=None,
                   only_with_open_seats=False):
    store = ctx.store
    try:
        excl = _parse_days(exclude_days)
        year = parse_year(year)
    except ValueError as e:
        return {"error": str(e)}
    results = []
    for c in store.courses.values():
        if year is not None and c.year != year:
            continue
        if category and category not in c.category:
            continue
        if query:
            q = query.strip()
            if q not in c.name and q != c.course_id and \
                    difflib.SequenceMatcher(None, q, c.name).ratio() < 0.6:
                continue
        secs = store.sections.get(c.course_id, [])
        if excl and secs and all(s.day in excl for s in secs if s.kind == "הרצאה"):
            continue
        if only_with_open_seats and not any(not s.is_full for s in secs if s.kind == "הרצאה"):
            continue
        results.append(_course_summary(store, c))

    if not results and query:
        names = {c.name: c.course_id for c in store.courses.values()}
        close = difflib.get_close_matches(query, names.keys(), n=3, cutoff=0.5)
        return {"count": 0, "courses": [],
                "did_you_mean": [{"course_id": names[n], "name": n} for n in close]}
    if query:
        # הקורס הכי דומה למה שנכתב מופיע ראשון ("כריית תונים" -> כריית נתונים, לא מסדי נתונים)
        q = query.strip()
        results.sort(key=lambda r: (r["course_id"] != q,
                                    -difflib.SequenceMatcher(None, q, r["name"]).ratio()))
    return {"count": len(results), "courses": results[:15],
            "truncated": len(results) > 15}


# --------------------------------------------------------------- כלי 2
def check_eligibility(ctx, course_ids=None):
    store, sid = ctx.store, ctx.student_id
    student = store.students.get(sid)
    if student is None:
        return {"error": f"סטודנטית {sid} לא קיימת במערכת"}
    if not course_ids:
        progress = store.degree_progress(sid)
        plan = store.recommended_plan(sid)
        # חלופה שמתנגשת תמיד עם התוכנית (למשל בינה עסקית מול ERP) היא לא חלופה אמיתית
        core = [p["course_id"] for p in plan["plan"] if p["core"]]
        kept, dropped = [], []
        for alt in plan["alternatives"]:
            if core and not _feasible(store, core + [alt["course_id"]], set(), None, None):
                dropped.append(course_label(store.courses[alt["course_id"]]))
            else:
                kept.append(alt)
        plan["alternatives"] = kept
        if dropped:
            plan["alternatives_removed_conflict_with_core"] = dropped
        regs = sorted(store.registered_courses(sid))
        return {"student": student, "degree_progress": progress, "recommended_plan": plan,
                "existing_registration_drafts": [course_label(store.courses[c]) for c in regs
                                                 if c in store.courses]}
    return {"student": {"name": student["name"], "year": student["year_label"],
                        "max_credits": student["max_credits"]},
            "results": [store.eligibility(sid, str(c)) for c in course_ids]}


# --------------------------------------------------------------- כלי 3
def _credits(store, ids):
    return sum(store.courses[c].credits for c in ids)


def _core_to_defer(store, sid, core, limit):
    """כשקורסי הליבה לבדם עוברים את המגבלה: אילו לדחות. קודם את מי שחוסם הכי מעט קורסים אחרים."""
    order = sorted(core, key=lambda c: (len(store.unlocks(c, sid)), -store.courses[c].credits, c))
    deferred, left = [], list(core)
    for c in order:
        if _credits(store, left) <= limit:
            break
        deferred.append(c)
        left.remove(c)
    return deferred, left


def build_schedule(ctx, course_ids, exclude_days=None, earliest_start=None, latest_end=None,
                   max_options=3, add_core=True):
    store, sid = ctx.store, ctx.student_id
    student = store.students.get(sid)
    if student is None:
        return {"error": f"סטודנטית {sid} לא קיימת במערכת"}
    if not course_ids:
        return {"error": "צריך לבחור לפחות קורס אחד"}
    course_ids = list(dict.fromkeys(str(c) for c in course_ids))
    try:
        excl = _parse_days(exclude_days)
        earliest, latest = _parse_hour(earliest_start), _parse_hour(latest_end)
    except ValueError as e:
        return {"error": str(e)}

    problems = []
    for cid in course_ids:
        e = store.eligibility(sid, cid)
        if e["status"] == "not_found":
            problems.append(e)
        elif e["status"] == "already_passed":
            problems.append({**e, "message": "הקורס כבר עבר בהצלחה"})
        elif not e["offered_this_semester"]:
            problems.append({**e, "message": "הקורס לא נפתח בסמסטר הזה"})
        elif e.get("already_registered"):
            problems.append({**e, "message": "כבר קיימת לך טיוטת רישום לקורס הזה"})
        elif e["status"] != "eligible":
            problems.append(e)
    if problems:
        return {"status": "not_allowed",
                "message": "אי אפשר לבנות מערכת עם הקורסים האלה. צריך להסיר או להחליף אותם.",
                "problems": problems}

    # קורסי ליבה שהסטודנטית יכולה לקחת ולא ביקשה - נוספים, כי אותם לא דוחים
    added_core = []
    # מוסיפים ליבה רק כשכל קורס שביקשה נכנס לבד עם האילוצים שלה (למשל לא קורס שנלמד רק בשישי כשביקשה בלי שישי).
    # התנגשות בין הקורסים שביקשה לא עוצרת את הליבה: הפותר משאיר את הליבה ומוציא את הקורס המתנגש.
    if add_core and all(_feasible(store, [c], excl, earliest, latest) for c in course_ids):
        for c in store.courses.values():
            cid = c.course_id
            if cid in course_ids or not store.is_core(sid, cid):
                continue
            if store.eligibility(sid, cid)["can_register_now"]:
                added_core.append(cid)
    core_req = [c for c in course_ids if store.is_core(sid, c)]
    optional = [c for c in course_ids if c not in core_req]
    limit = student["max_credits"]

    extra, over = {}, []
    if _credits(store, core_req) > limit:
        # קורסי הליבה שביקשה לבדם עוברים את המגבלה: מציעים מה לדחות, ולא מוסיפים עוד ליבה
        deferred, core = _core_to_defer(store, sid, core_req, limit)
        added_core = []
        extra["suggested_defer"] = [
            {"course": course_label(store.courses[c]), "credits": store.courses[c].credits,
             "blocks_courses": len(store.unlocks(c, sid))} for c in deferred]
        names = ", ".join(x["course"] for x in extra["suggested_defer"])
        verb = "הוא חוסם" if len(deferred) == 1 else "הם חוסמים"
        extra["over_limit_message"] = (
            f"קורסי הליבה שביקשת הם {_credits(store, core_req)} נ\"ז, והמגבלה האישית שלך היא {limit} נ\"ז. "
            f"מוצע לדחות לסמסטר הבא את {names}, כי {verb} הכי מעט קורסים אחרים. המערכת בנויה בלי {names}.")
        over, optional = optional, []
    else:
        core, skipped_core = list(core_req), []
        for c in added_core:
            if _credits(store, core + [c]) <= limit:
                core.append(c)
            else:
                skipped_core.append(c)
        added_core = [c for c in added_core if c in core]
        kept = []
        for c in optional:
            if _credits(store, core + kept + [c]) <= limit:
                kept.append(c)
            else:
                over.append(c)
        optional = kept
        if skipped_core:
            extra["core_not_added_credit_limit"] = [course_label(store.courses[c]) for c in skipped_core]
    if added_core:
        extra["added_core"] = [course_label(store.courses[c]) for c in added_core]
        extra["added_core_message"] = ("הוספתי את קורסי הליבה שלך שעוד לא נלמדו, כי אותם אי אפשר לדחות: "
                                       + ", ".join(extra["added_core"]))
    not_needed = [{"course": course_label(store.courses[c]), "reason": store.not_needed_reason(sid, c)}
                  for c in course_ids if store.not_needed_reason(sid, c)]
    if not_needed:
        extra["not_needed"] = not_needed

    ids = core + optional
    n_opts = max(1, min(int(max_options or 3), 3))
    result = scheduler.solve(store, ids, excl, earliest, latest, n_opts)
    if result["status"] != "ok":
        result = _resolve_infeasible(store, sid, ids, excl, earliest, latest, n_opts, result, core)
    if over:
        result.setdefault("not_included", [])
        for c in over:
            result["not_included"].append({"course_id": c, "name": store.courses[c].name,
                                           "reason": f"חורג מהמגבלה האישית שלך ({limit} נ\"ז)"})
        result.setdefault("included", [c for c in ids])
        if result["status"] == "ok":
            result["status"] = "ok_partial"
    if extra.get("suggested_defer"):
        result.setdefault("included", list(ids))
        result["status"] = "over_credit_limit"
        result["max_credits"] = limit
        result["message"] = extra["over_limit_message"]
    result.update({k: v for k, v in extra.items() if k != "over_limit_message"})
    result["total_credits"] = _credits(store, result.get("included", ids))
    result["max_credits"] = limit
    result["constraints"] = {"exclude_days": [DAYS[d] for d in sorted(excl)],
                             "earliest_start": earliest, "latest_end": latest}
    if result.get("options"):
        result["exam_warnings"] = scheduler.exam_warnings(store, result.get("included", ids))
        # נ"ז לכל קורס, כדי שהמודל לא ינחש (QA4: כתב 3 נ"ז לפרויקט גמר במקום 4)
        result["credits_by_course"] = {course_label(store.courses[c]): store.courses[c].credits
                                       for c in result.get("included", ids) if c in store.courses}
    return result


def _feasible(store, ids, excl, earliest, latest):
    return not ids or scheduler.solve(store, ids, excl, earliest, latest, 1)["status"] == "ok"


def _resolve_infeasible(store, sid, course_ids, excl, earliest, latest, n_opts, original, core=None):
    """
    כשאין מערכת לכל הקורסים יחד:
      1. קורסי ליבה (חובה של השנה שלה ומטה) לא יורדים לעולם.
      2. אם הליבה לבדה לא נכנסת בגלל האילוצים של הסטודנטית - מדווחים איזה אילוץ צריך לשחרר.
      3. אם הליבה נכנסת - מוסיפים את שאר הקורסים לפי הסדר שהתקבל (סדר עדיפות), כל עוד יש פתרון.
    """
    if core is None:
        core = [c for c in course_ids if store.is_core(sid, c)]
    core = [c for c in course_ids if c in core]
    optional = [c for c in course_ids if c not in core]

    if core and not _feasible(store, core, excl, earliest, latest):
        if not _feasible(store, core, set(), None, None):
            return {**original, "status": "core_conflict", "core_courses": core,
                    "message": "יש התנגשות בין קורסי הליבה עצמם, גם בלי אילוצים. צריך לפנות למזכירות."}
        days_fix = [DAYS[d] for d in sorted(excl)
                    if _feasible(store, core, excl - {d}, earliest, latest)]
        hours_fix = _feasible(store, core, excl, None, None)
        return {"status": "constraints_block_core", "core_courses": core,
                "message": "האילוצים שביקשת לא מאפשרים לשבץ את כל קורסי הליבה, ואותם אי אפשר לדחות.",
                "allowing_one_of_these_days_fixes_it": days_fix,
                "removing_hour_limits_fixes_it": hours_fix and (earliest is not None or latest is not None),
                "details": {k: v for k, v in original.items() if k != "status"}}

    included, not_included = list(core), []
    for c in optional:
        if _feasible(store, included + [c], excl, earliest, latest):
            included.append(c)
        else:
            alone_ok = _feasible(store, [c], excl, earliest, latest)
            if alone_ok:
                clash = [course_label(store.courses[i]) for i in included
                         if not _feasible(store, [i, c], excl, earliest, latest)]
                reason = ("מתנגש בכל הקבוצות עם " + ", ".join(clash)) if clash \
                    else "אין שילוב שלו עם שאר הקורסים במערכת בלי התנגשות"
            else:
                reason = "אין קבוצה פנויה שעומדת באילוצים (מלאה, או ביום/שעה שביקשת להימנע מהם)"
            not_included.append({"course_id": c, "name": store.courses[c].name, "reason": reason})
    if not included:
        return original
    res = scheduler.solve(store, included, excl, earliest, latest, n_opts)
    return {**res, "status": "ok_partial", "included": included, "not_included": not_included,
            "core_courses": core,
            "message": "לא כל הקורסים נכנסו. קורסי הליבה נשמרו, ושאר הקורסים נוספו לפי סדר העדיפות."}


# --------------------------------------------------------------- כלי 4
def registration_problems(ctx, section_ids):
    """בודק בקשת רישום לפני שמציגים למשתמשת את תיבת האישור. מחזיר רשימת בעיות (ריקה אם תקין)."""
    store, sid = ctx.store, ctx.student_id
    student = store.students.get(sid)
    if student is None:
        return [f"סטודנטית {sid} לא קיימת במערכת"]
    if not section_ids:
        return ["לא נבחרו קבוצות לרישום"]
    violations = scheduler.validate(store, sid, section_ids, student["max_credits"])
    already = store.registered_courses(sid)
    for s in section_ids:
        code = str(s).split("-")[0]
        if code in already and code in store.courses:
            violations.append(f"כבר קיימת לך טיוטת רישום ל{course_label(store.courses[code])}")
    return sorted(set(violations))


def save_registration(ctx, section_ids):
    """שומר טיוטת רישום. נקרא רק אחרי שהמשתמשת לחצה "אשר" באפליקציה."""
    store, sid = ctx.store, ctx.student_id
    violations = registration_problems(ctx, section_ids)
    if violations:
        return {"error": "הרישום לא נשמר", "violations": violations}
    path = store.data_dir / "registrations.csv"

    stamp = _now_israel()
    reg_id = "R" + stamp.strftime("%Y%m%d%H%M%S")
    now = stamp.isoformat(timespec="seconds")
    new_file = not path.exists()
    with open(path, "a", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        if new_file:
            w.writerow(["registration_id", "student_id", "course_id", "section_id", "created_at"])
        for s in section_ids:
            w.writerow([reg_id, sid, s.split("-")[0], s, now])
    credits = sum(store.courses[c].credits for c in {s.split("-")[0] for s in section_ids})
    return {"status": "saved", "registration_id": reg_id, "sections": section_ids,
            "total_credits": credits}


# ------------------------------------------------------ פלט מקוצר למודל
# התוצאה המלאה נשמרת בצעדים ומוצגת באפליקציה. למודל נשלחת גרסה מקוצרת, כי במגבלה של
# 8K טוקנים לדקה (Groq, שכבה חינמית) תוצאות מלאות גרמו לשגיאות 429 ו-413 כבר בשאלה הראשונה.
def _sec_line(s, with_seats=False):
    line = f"{s['section_id']} {s['kind']}, יום {s['day']}, {s['hours_he']}"
    return line + (f", {s['seats_left']} מקומות" if with_seats else "")


def _drop_empty(d):
    return {k: v for k, v in d.items() if v not in (None, [], {}, "")}


def for_model(name, result):
    if not isinstance(result, dict) or "error" in result:
        return result
    r = dict(result)
    if name == "search_courses":
        r["courses"] = [_drop_empty({
            "course": f"{c['name']} ({c['course_id']})", "credits": c["credits"], "category": c["category"],
            "year": c["year"], "track": c.get("track"), "prereqs": c["prereqs"],
            "offered_this_semester": c["offered_this_semester"], "exam_date": c["exam_date"],
            "sections": [_sec_line(x, True) for x in c["sections"]]}) for c in r.get("courses", [])]
    elif name == "check_eligibility" and "recommended_plan" in r:
        prog, plan = r["degree_progress"], dict(r["recommended_plan"])
        r["student"] = {k: r["student"].get(k) for k in ("name", "year_label", "max_credits", "track")}
        r["degree_progress"] = {
            "credits_completed": prog["credits_completed"],
            "mandatory": (f"הושלמו {prog['mandatory_completed']} מתוך {prog['mandatory_total']} קורסי חובה, "
                          f"נשארו {prog['mandatory_total'] - prog['mandatory_completed']}"),
            "mandatory_remaining": [f"{m['name']} ({m['course_id']}), שנה {m['year']}"
                                    + ("" if m["offered_this_semester"] else ", לא נפתח בסמסטר הזה")
                                    for m in prog["mandatory_remaining"]],
            "electives": {k: f"{v['completed']} מתוך {v['required']} נ\"ז" for k, v in prog["electives"].items()},
        }
        plan["plan"] = [_drop_empty({"course": f"{p['name']} ({p['course_id']})", "credits": p["credits"],
                                     "group": p["group"], "reason": p["reason"],
                                     "unlocks": p["unlocks"][:3]}) for p in plan["plan"]]
        plan["alternatives"] = [f"{a['name']} ({a['course_id']}): {a['reason']}" for a in plan["alternatives"]]
        r["recommended_plan"] = _drop_empty(plan)
    elif name == "build_schedule":
        r.pop("filtered_sections", None)
        r.pop("details", None)
        if r.get("options"):
            r["options"] = [{"option": o["option"], "days_on_campus": o["days_on_campus"],
                             "gap_hours": o["gap_hours"], "early_starts": o["early_starts"],
                             "sections": [f"{x['course_name']} ({x['course_id']}): " + _sec_line(x)
                                          for x in o["sections"]]} for o in r["options"]]
        if r.get("options"):
            r["options_shown"] = len(r["options"])
        # למודל: כמה מערכות מוצגות, ולא כמה קיימות בכלל (QA4: כתב "ארבע אפשרויות" כשהוצגו 3)
        r.pop("total_valid_schedules", None)
        if r.get("exam_warnings"):
            r["exam_warnings"] = [w.get("message") for w in r["exam_warnings"]]
        if r.get("problems"):
            r["problems"] = [{"course": p.get("label", p.get("course_id")),
                              "reasons": p.get("reasons_cannot_register") or [p.get("message", "")]}
                             for p in r["problems"]]
    return _drop_empty(r)


# ------------------------------------------------------------- הגדרות למודל
TOOLS = {
    "search_courses": search_courses,
    "check_eligibility": check_eligibility,
    "build_schedule": build_schedule,
    "save_registration": save_registration,
}

DAY_DESCRIPTION = "Hebrew day names: ראשון, שני, שלישי, רביעי, חמישי, שישי"

TOOL_SCHEMAS = [
    {"type": "function", "function": {
        "name": "search_courses",
        "description": "Find courses (partial or misspelled names OK). Returns code, name, credits, "
                       "prerequisites, exam date and sections (day, hours, seats).",
        "parameters": {"type": "object", "properties": {
            "query": {"type": ["string", "null"], "description": "Course name (or part of it) or 5-digit course code"},
            "year": {"type": ["string", "null"], "description": "Recommended study year: א' / ב' / ג'"},
            "category": {"type": ["string", "null"], "description": "חובה / בחירה במערכות מידע / בחירה כללית"},
            "exclude_days": {"type": ["array", "null"], "items": {"type": "string"},
                             "description": "Hide courses whose lectures are only on these days. " + DAY_DESCRIPTION},
            "only_with_open_seats": {"type": ["boolean", "null"]},
        }},
    }},
    {"type": "function", "function": {
        "name": "check_eligibility",
        "description": "Without course_ids: degree progress and recommended_plan (computed by the rules: core "
                       "courses first, never dropped), blocked/not-offered mandatory courses, existing drafts. "
                       "With course_ids: per course can_register_now and all reasons_cannot_register.",
        "parameters": {"type": "object", "properties": {
            "course_ids": {"type": ["array", "null"], "items": {"type": "string"},
                           "description": "5-digit course codes. Omit to get the full progress report."},
        }},
    }},
    {"type": "function", "function": {
        "name": "build_schedule",
        "description": "Timetable solver. Courses in priority order. Up to 3 conflict-free options. Statuses: ok, "
                       "ok_partial (see not_included), constraints_block_core, over_credit_limit (see suggested_defer), "
                       "not_allowed, infeasible. Also added_core, not_needed.",
        "parameters": {"type": "object", "required": ["course_ids"], "properties": {
            "course_ids": {"type": "array", "items": {"type": "string"}},
            # בלי enum: Groq דוחה קריאה שלא תואמת רשימה סגורה עוד לפני הקוד שלנו (QA4, R07). הקוד מבין כל צורה.
            "exclude_days": {"type": ["array", "null"], "items": {"type": "string"}, "description": DAY_DESCRIPTION},
            "earliest_start": {"type": ["integer", "null"], "description": "Earliest hour, e.g. 10 for 10:00"},
            "latest_end": {"type": ["integer", "null"], "description": "Latest hour, e.g. 16 for 16:00"},
            "max_options": {"type": ["integer", "null"], "minimum": 1, "maximum": 3},
            "add_core": {"type": ["boolean", "null"], "description": "Default true. False only if she asked for ONLY these courses"},
        }},
    }},
    {"type": "function", "function": {
        "name": "save_registration",
        "description": "Save a registration draft with section_ids from one build_schedule option. "
                       "WRITE action: the app shows the student Approve/Cancel. Call only when she asked to register.",
        "parameters": {"type": "object", "required": ["section_ids"], "properties": {
            "section_ids": {"type": "array", "items": {"type": "string"}},
        }},
    }},
]


def run_tool(ctx, name, args):
    """מריץ כלי לפי שם. לא נופל: כל שגיאה חוזרת כ-{"error": ...}."""
    fn = TOOLS.get(name)
    if fn is None:
        return {"error": f"אין כלי בשם {name}"}
    if not isinstance(args, dict):
        return {"error": "הארגומנטים צריכים להיות אובייקט JSON"}
    args = {k: v for k, v in args.items() if v is not None}   # null = לא נשלח
    try:
        return fn(ctx, **args)
    except TypeError as e:
        return {"error": f"ארגומנטים שגויים לכלי {name}: {e}"}
    except Exception as e:  # noqa: BLE001 - כלי לעולם לא מפיל את הסוכן
        return {"error": f"הכלי {name} נכשל: {type(e).__name__}"}
