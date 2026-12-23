"""
ארבעת הכלים של הסוכן.

כל כלי הוא פונקציה דטרמיניסטית שמחזירה dict (שנשלח למודל כ-JSON).
בשגיאה הכלי מחזיר {"error": "..."} ולא זורק חריגה.

אבטחה: מזהה הסטודנטית לא מגיע מהמודל. הוא נלקח מ-ToolContext, שהאפליקציה קובעת
לפי המשתמשת המחוברת. כך המודל לא יכול לקרוא או לרשום נתונים של סטודנטית אחרת,
גם אם מישהו ינסה לשכנע אותו בפרומפט.
"""
import csv
import difflib
from dataclasses import dataclass
from datetime import datetime

from . import scheduler
from .data_store import DAYS, Store, fmt_date, parse_year, year_he

WRITE_TOOLS = {"save_registration"}   # כלים שמבצעים פעולה ודורשים אישור של המשתמשת


@dataclass
class ToolContext:
    store: Store
    student_id: str


# ---------------------------------------------------------------- עזרים
def _parse_days(days):
    out = set()
    for d in days or []:
        if isinstance(d, int) and 0 <= d <= 5:
            out.add(d)
        elif isinstance(d, str):
            name = d.strip().replace("יום ", "")
            if name in DAYS:
                out.add(DAYS.index(name))
            else:
                raise ValueError(f"יום לא מוכר: {d}. ימים אפשריים: {', '.join(DAYS)}")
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
        recommended = []
        for c in store.courses.values():
            if c.offered and c.course_id not in store.passed(sid) and store.is_eligible(sid, c.course_id):
                recommended.append({"course_id": c.course_id, "name": c.name, "credits": c.credits,
                                    "category": c.category, "year": c.year})
        recommended.sort(key=lambda r: (r["category"] != "חובה", r["year"], r["course_id"]))
        for r in recommended:
            r["year"] = year_he(r["year"])
        return {"student": student, "degree_progress": progress,
                "recommended_plan": store.recommended_plan(sid),
                "eligible_courses_offered_this_semester": recommended}
    return {"student": {"name": student["name"], "year": student["year_label"],
                        "max_credits": student["max_credits"]},
            "results": [store.eligibility(sid, str(c)) for c in course_ids]}


# --------------------------------------------------------------- כלי 3
def build_schedule(ctx, course_ids, exclude_days=None, earliest_start=None, latest_end=None,
                   max_options=3):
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
        elif e["status"] != "eligible":
            problems.append(e)
    if problems:
        return {"status": "not_allowed",
                "message": "אי אפשר לבנות מערכת עם הקורסים האלה. צריך להסיר או להחליף אותם.",
                "problems": problems}

    credits = sum(store.courses[c].credits for c in course_ids)
    if credits > student["max_credits"]:
        return {"status": "over_credit_limit", "total_credits": credits,
                "max_credits": student["max_credits"],
                "message": f"סך הכול {credits} נ\"ז, והמקסימום לסטודנטית הוא {student['max_credits']}."}

    n_opts = max(1, min(int(max_options or 3), 3))
    result = scheduler.solve(store, course_ids, excl, earliest, latest, n_opts)
    if result["status"] != "ok":
        result = _resolve_infeasible(store, sid, course_ids, excl, earliest, latest, n_opts, result)
    result["total_credits"] = sum(store.courses[c].credits for c in result.get("included", course_ids))
    result["constraints"] = {"exclude_days": [DAYS[d] for d in sorted(excl)],
                             "earliest_start": earliest, "latest_end": latest}
    if result.get("options"):
        result["exam_warnings"] = scheduler.exam_warnings(store, result.get("included", course_ids))
    return result


def _feasible(store, ids, excl, earliest, latest):
    return not ids or scheduler.solve(store, ids, excl, earliest, latest, 1)["status"] == "ok"


def _resolve_infeasible(store, sid, course_ids, excl, earliest, latest, n_opts, original):
    """
    כשאין מערכת לכל הקורסים יחד:
      1. קורסי ליבה (חובה של השנה שלה ומטה) לא יורדים לעולם.
      2. אם הליבה לבדה לא נכנסת בגלל האילוצים של הסטודנטית - מדווחים איזה אילוץ צריך לשחרר.
      3. אם הליבה נכנסת - מוסיפים את שאר הקורסים לפי הסדר שהתקבל (סדר עדיפות), כל עוד יש פתרון.
    """
    core = [c for c in course_ids if store.is_core(sid, c)]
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
            not_included.append({"course_id": c, "name": store.courses[c].name,
                                 "reason": "מתנגש עם קורסים שכבר במערכת" if alone_ok
                                 else "אין קבוצה פנויה שעומדת באילוצים (מלאה, או ביום/שעה שביקשת להימנע מהם)"})
    if not included:
        return original
    res = scheduler.solve(store, included, excl, earliest, latest, n_opts)
    return {**res, "status": "ok_partial", "included": included, "not_included": not_included,
            "core_courses": core,
            "message": "לא כל הקורסים נכנסו. קורסי הליבה נשמרו, ושאר הקורסים נוספו לפי סדר העדיפות."}


# --------------------------------------------------------------- כלי 4
def save_registration(ctx, section_ids):
    """שומר טיוטת רישום. נקרא רק אחרי שהמשתמשת לחצה "אשר" באפליקציה."""
    store, sid = ctx.store, ctx.student_id
    student = store.students.get(sid)
    if student is None:
        return {"error": f"סטודנטית {sid} לא קיימת במערכת"}
    if not section_ids:
        return {"error": "לא נבחרו קבוצות לרישום"}
    violations = scheduler.validate(store, sid, section_ids, student["max_credits"])
    path = store.data_dir / "registrations.csv"
    existing = list(csv.DictReader(open(path, encoding="utf-8"))) if path.exists() else []
    already = {r["course_id"] for r in existing if r["student_id"] == sid}
    for s in section_ids:
        code = s.split("-")[0]
        if code in already:
            violations.append(f"כבר קיים רישום לקורס {code}")
    if violations:
        return {"error": "הרישום לא נשמר", "violations": sorted(set(violations))}

    reg_id = "R" + datetime.now().strftime("%Y%m%d%H%M%S")
    now = datetime.now().isoformat(timespec="seconds")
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


# ------------------------------------------------------------- הגדרות למודל
TOOLS = {
    "search_courses": search_courses,
    "check_eligibility": check_eligibility,
    "build_schedule": build_schedule,
    "save_registration": save_registration,
}

DAY_ENUM = DAYS

TOOL_SCHEMAS = [
    {"type": "function", "function": {
        "name": "search_courses",
        "description": "Search the course catalog of the current semester. Returns course code, name, "
                       "credits, category, prerequisites, exam date and all sections (day, time, seats left). "
                       "Use it to find course codes when you do not know them. Supports partial or misspelled names. "
                       "Do not use it to check courses one by one: check_eligibility without arguments lists all allowed courses.",
        "parameters": {"type": "object", "properties": {
            "query": {"type": "string", "description": "Course name (or part of it) or 5-digit course code"},
            "year": {"type": "string", "enum": ["א'", "ב'", "ג'"], "description": "Recommended study year"},
            "category": {"type": "string", "enum": ["חובה", "בחירה במערכות מידע", "בחירה כללית"]},
            "exclude_days": {"type": "array", "items": {"type": "string", "enum": DAY_ENUM},
                             "description": "Hide courses whose lectures are only on these days"},
            "only_with_open_seats": {"type": "boolean"},
        }},
    }},
    {"type": "function", "function": {
        "name": "check_eligibility",
        "description": "Check the logged-in student. Without course_ids: returns her profile, degree progress, "
                       "and recommended_plan - a semester plan computed by the university rules: core courses "
                       "(mandatory for her year, never to be dropped), then next-year mandatory courses ordered by how "
                       "many courses they unlock, then electives of her track; plus blocked_mandatory with reasons. "
                       "Use recommended_plan.plan_course_ids_in_priority_order as-is for build_schedule. With course_ids: returns for each course eligible / missing_prereqs "
                       "(with the exact reason) / already_passed / not_found.",
        "parameters": {"type": "object", "properties": {
            "course_ids": {"type": "array", "items": {"type": "string"},
                           "description": "5-digit course codes. Omit to get the full progress report."},
        }},
    }},
    {"type": "function", "function": {
        "name": "build_schedule",
        "description": "Run the timetable solver for a list of courses, given in PRIORITY ORDER. Checks "
                       "eligibility and the credit limit, then finds up to 3 conflict-free combinations of "
                       "lecture+tutorial sections, ranked by fewest days on campus and fewest gap hours. "
                       "Statuses: ok; ok_partial (core courses kept, lower-priority courses that do not fit are listed "
                       "in not_included with a reason); constraints_block_core (the student's day/hour constraints "
                       "make a core course impossible - tell her which constraint to relax, never drop the core "
                       "course); not_allowed; over_credit_limit; infeasible. Never build a timetable yourself.",
        "parameters": {"type": "object", "required": ["course_ids"], "properties": {
            "course_ids": {"type": "array", "items": {"type": "string"}},
            "exclude_days": {"type": "array", "items": {"type": "string", "enum": DAY_ENUM}},
            "earliest_start": {"type": "integer", "description": "Earliest hour, e.g. 10 for 10:00"},
            "latest_end": {"type": "integer", "description": "Latest hour, e.g. 16 for 16:00"},
            "max_options": {"type": "integer", "minimum": 1, "maximum": 3},
        }},
    }},
    {"type": "function", "function": {
        "name": "save_registration",
        "description": "Save a registration draft for the logged-in student with the chosen section_ids "
                       "(taken from one of the build_schedule options). This is a WRITE action: the app asks "
                       "the student to approve before it runs. Call it only when the student asked to register.",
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
    try:
        return fn(ctx, **args)
    except TypeError as e:
        return {"error": f"ארגומנטים שגויים לכלי {name}: {e}"}
    except Exception as e:  # noqa: BLE001 - כלי לעולם לא מפיל את הסוכן
        return {"error": f"הכלי {name} נכשל: {type(e).__name__}"}
