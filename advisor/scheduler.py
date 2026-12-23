"""
פותר מערכת שעות: מקבל רשימת קורסים ואילוצים, ומחזיר עד 3 מערכות תקינות, מדורגות.

שיטה: חיפוש עם חזרה לאחור (backtracking), כמו בבעיות CSP.
  משתנים  - הקורסים.
  ערכים   - "חבילות": שילוב של קבוצת הרצאה אחת וקבוצת תרגול אחת (אם יש).
  אילוצים - אין חפיפה בזמנים, אין קבוצה מלאה, ימים וחלון שעות לפי בקשת הסטודנטית.
המערכות התקינות מדורגות לפי ציון (נמוך = טוב יותר): ימים בקמפוס, שעות חלון, ובקרים מוקדמים.
"""
from itertools import product

from .data_store import DAYS, course_label, fmt_date

MAX_SOLUTIONS = 5000          # תקרה לחיפוש, כדי שלא יימשך זמן רב
W_DAYS, W_GAPS, W_EARLY = 10, 2, 1


def bundles_for(store, course_id, exclude_days=(), earliest=None, latest=None):
    """כל השילובים האפשריים של הרצאה+תרגול לקורס, אחרי סינון. מחזיר גם סיבות לסינון."""
    secs = store.sections.get(course_id, [])
    removed = {"full": [], "excluded_day": [], "outside_hours": []}

    def keep(s):
        if s.is_full:
            removed["full"].append(s.section_id)
            return False
        if s.day in exclude_days:
            removed["excluded_day"].append(s.section_id)
            return False
        if (earliest is not None and s.start < earliest) or (latest is not None and s.end > latest):
            removed["outside_hours"].append(s.section_id)
            return False
        return True

    lectures = [s for s in secs if s.kind == "הרצאה" and keep(s)]
    has_tut = any(s.kind == "תרגול" for s in secs)
    tutorials = [s for s in secs if s.kind == "תרגול" and keep(s)] if has_tut else [None]
    bundles = []
    for lec, tut in product(lectures, tutorials):
        b = [x for x in (lec, tut) if x is not None]
        if len(b) == 2 and b[0].overlaps(b[1]):
            continue
        bundles.append(b)
    return bundles, {k: v for k, v in removed.items() if v}


def score(sections):
    by_day = {}
    for s in sections:
        by_day.setdefault(s.day, []).append(s)
    gaps = 0
    for day_secs in by_day.values():
        day_secs.sort(key=lambda s: s.start)
        for a, b in zip(day_secs, day_secs[1:]):
            gaps += max(0, b.start - a.end)
    early = sum(1 for s in sections if s.start <= 8)
    return {"days_on_campus": len(by_day), "gap_hours": gaps, "early_starts": early,
            "score": W_DAYS * len(by_day) + W_GAPS * gaps + W_EARLY * early}


def _search(domains):
    """backtracking: מחזיר רשימה של פתרונות (כל פתרון = רשימת חבילות)."""
    order = sorted(range(len(domains)), key=lambda i: len(domains[i]))
    solutions = []

    def rec(k, chosen, used):
        if len(solutions) >= MAX_SOLUTIONS:
            return
        if k == len(order):
            solutions.append(list(chosen))
            return
        for bundle in domains[order[k]]:
            if any(s.overlaps(u) for s in bundle for u in used):
                continue
            chosen.append(bundle)
            rec(k + 1, chosen, used + bundle)
            chosen.pop()

    rec(0, [], [])
    return solutions


def solve(store, course_ids, exclude_days=(), earliest=None, latest=None, max_options=3):
    """הפותר עצמו. לא בודק זכאות - את זה עושה build_schedule בכלים."""
    domains, filtered, empty = [], {}, {}
    for cid in course_ids:
        b, removed = bundles_for(store, cid, exclude_days, earliest, latest)
        domains.append(b)
        if removed:
            filtered[cid] = removed
        if not b:
            empty[cid] = removed or {"no_sections": True}

    if empty:
        why = {"full": "קבוצות מלאות", "excluded_day": "קבוצות בימים שביקשת להימנע מהם",
               "outside_hours": "קבוצות מחוץ לשעות שביקשת", "no_sections": "אין לקורס קבוצות לימוד"}
        explanation = [f"{course_label(store.courses[c])}: אין קבוצה מתאימה. נפסלו: "
                       + ", ".join(why[k] for k in r if k in why) for c, r in empty.items()]
        return {"status": "infeasible",
                "reason": "לחלק מהקורסים אין אף קבוצה פנויה שעומדת באילוצים",
                "courses_without_valid_sections": empty, "explanation": explanation}

    solutions = _search(domains)
    if not solutions:
        return {"status": "infeasible", "reason": "אין שילוב של קבוצות בלי התנגשות",
                **explain_conflicts(store, course_ids, domains, exclude_days, earliest, latest)}

    ranked = []
    for sol in solutions:
        secs = [s for b in sol for s in b]
        ranked.append((score(secs), secs))
    ranked.sort(key=lambda x: (x[0]["score"], [s.section_id for s in x[1]]))

    options = []
    for i, (sc, secs) in enumerate(ranked[:max_options], 1):
        secs = sorted(secs, key=lambda s: (s.day, s.start))
        options.append({
            "option": i,
            **sc,
            "sections": [{"course_id": s.course_id, "course_name": store.courses[s.course_id].name,
                          **s.to_dict()} for s in secs],
        })
    return {"status": "ok", "total_valid_schedules": len(solutions), "options": options,
            "filtered_sections": filtered}


def explain_conflicts(store, course_ids, domains, exclude_days, earliest, latest):
    """כשאין פתרון: אילו זוגות קורסים מתנגשים תמיד, ואילו הסרות פותרות את הבעיה."""
    pairs = []
    for i in range(len(course_ids)):
        for j in range(i + 1, len(course_ids)):
            if not _search([domains[i], domains[j]]):
                pairs.append([course_ids[i], course_ids[j]])
    fixes = []
    for i, cid in enumerate(course_ids):
        rest = domains[:i] + domains[i + 1:]
        if rest and _search(rest):
            fixes.append(cid)
    return {"always_conflicting_pairs": pairs, "removing_one_of_these_makes_it_feasible": fixes}


def validate(store, student_id, section_ids, max_credits):
    """בודק מערכת מוגמרת (רשימת קבוצות). מחזיר רשימת הפרות - ריקה אם הכול תקין."""
    violations = []
    secs = []
    for sid in section_ids:
        s = store.find_section(sid)
        if s is None:
            violations.append(f"קבוצה {sid} לא קיימת")
        else:
            secs.append(s)
    by_course = {}
    for s in secs:
        by_course.setdefault(s.course_id, []).append(s)
    for cid, cs in by_course.items():
        course = store.courses[cid]
        lec = [s for s in cs if s.kind == "הרצאה"]
        tut = [s for s in cs if s.kind == "תרגול"]
        needs_tut = any(s.kind == "תרגול" for s in store.sections.get(cid, []))
        if len(lec) != 1:
            violations.append(f"בקורס {cid} צריך בדיוק הרצאה אחת")
        if needs_tut and len(tut) != 1:
            violations.append(f"בקורס {cid} צריך בדיוק תרגול אחד")
        if not course.offered:
            violations.append(f"הקורס {cid} לא נפתח בסמסטר הזה")
        if not store.is_eligible(student_id, cid):
            violations.append(f"אין זכאות לקורס {cid} {course.name}")
    for s in secs:
        if s.is_full:
            violations.append(f"הקבוצה {s.section_id} מלאה")
    for i, a in enumerate(secs):
        for b in secs[i + 1:]:
            if a.overlaps(b):
                violations.append(f"התנגשות: {a.section_id} ו-{b.section_id} ביום {DAYS[a.day]}")
    credits = sum(store.courses[c].credits for c in by_course)
    if credits > max_credits:
        violations.append(f"סך נקודות הזכות ({credits}) גבוה מהמותר ({max_credits})")
    return violations


def exam_warnings(store, course_ids):
    by_date = {}
    for c in course_ids:
        if c in store.exams:
            by_date.setdefault(store.exams[c], []).append(c)
    return [{"date": fmt_date(d), "courses": cs,
             "message": f"⚠️ שני מבחנים באותו יום ({fmt_date(d)}): "
                        + ", ".join(course_label(store.courses[c]) for c in cs)}
            for d, cs in sorted(by_date.items()) if len(cs) > 1]
