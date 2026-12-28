"""טעינת הנתונים מקבצי ה-CSV, ולוגיקה משותפת של זכאות והתקדמות בתואר."""
import csv
import json
from dataclasses import dataclass, field
from pathlib import Path

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
DAYS = ["ראשון", "שני", "שלישי", "רביעי", "חמישי", "שישי"]
WEEKDAYS = ["שני", "שלישי", "רביעי", "חמישי", "שישי", "שבת", "ראשון"]   # לפי date.weekday(): 0=שני
YEARS = {1: "א'", 2: "ב'", 3: "ג'", 4: "ד'"}


def fmt_date(iso):
    """'2027-07-14' -> 'יום רביעי, 14.7.2027'. תאריך בפורמט ישראלי, עם היום בשבוע."""
    if not iso:
        return None
    from datetime import date
    d = date.fromisoformat(iso)
    return f"יום {WEEKDAYS[d.weekday()]}, {d.day}.{d.month}.{d.year}"


def course_label(course):
    """שם הקורס ואחריו הקוד בסוגריים: 'מסדי נתונים (61202)'."""
    return f"{course.name} ({course.course_id})"


def year_he(n):
    """שנת לימוד באותיות: 3 -> "ג'"."""
    return YEARS.get(int(n), str(n))


def parse_year(y):
    """מקבל שנה כמספר או כאות (ג, ג', שנה ג') ומחזיר מספר."""
    if y is None or y == "":
        return None
    if isinstance(y, int):
        return y
    t = str(y).replace("שנה", "").replace("'", "").replace("׳", "").strip()
    if t.isdigit():
        return int(t)
    for n, label in YEARS.items():
        if t == label.rstrip("'"):
            return n
    raise ValueError(f"שנה לא מוכרת: {y}. אפשרויות: א', ב', ג'")


@dataclass
class Course:
    course_id: str
    name: str
    credits: int
    year: int
    category: str
    prereqs: list            # רשימת קבוצות: בין קבוצות "וגם", בתוך קבוצה "או"
    min_grades: dict         # {קוד קדם: ציון מינימום}
    offered: bool
    track: str = ""          # התמחות (רק לקורסי בחירה במערכות מידע)


@dataclass
class Section:
    section_id: str
    course_id: str
    kind: str                # הרצאה / תרגול
    day: int                 # 0=ראשון
    start: int               # שעה עגולה
    end: int
    lecturer: str
    capacity: int
    enrolled: int

    @property
    def seats_left(self):
        return max(0, self.capacity - self.enrolled)

    @property
    def is_full(self):
        return self.seats_left == 0

    def overlaps(self, other):
        return self.day == other.day and self.start < other.end and other.start < self.end

    def to_dict(self):
        return {"section_id": self.section_id, "kind": self.kind, "day": DAYS[self.day],
                "time": f"{self.start:02d}:00-{self.end:02d}:00",
                "hours_he": f"{self.start:02d}:00 עד {self.end:02d}:00",
                "lecturer": self.lecturer, "seats_left": self.seats_left}


@dataclass
class Store:
    courses: dict
    sections: dict           # course_id -> [Section]
    exams: dict
    students: dict
    transcripts: dict        # student_id -> {course_id: best grade}
    degree: dict
    data_dir: Path = field(default=DATA_DIR)

    # ------------------------------------------------------------------ טעינה
    @classmethod
    def load(cls, data_dir=DATA_DIR):
        data_dir = Path(data_dir)

        def rows(name):
            with open(data_dir / name, encoding="utf-8") as f:
                return list(csv.DictReader(f))

        courses = {}
        for r in rows("courses.csv"):
            pre = [g.split("|") for g in r["prereqs"].split(";")] if r["prereqs"] else []
            mg = dict(p.split(":") for p in r["min_grades"].split(";")) if r["min_grades"] else {}
            courses[r["course_id"]] = Course(r["course_id"], r["name"], int(r["credits"]),
                                             int(r["year"]), r["category"], pre,
                                             {k: int(v) for k, v in mg.items()}, r["offered"] == "1",
                                             r.get("track", ""))
        sections = {}
        for r in rows("sections.csv"):
            s = Section(r["section_id"], r["course_id"], r["kind"], int(r["day"]),
                        int(r["start"][:2]), int(r["end"][:2]), r["lecturer"],
                        int(r["capacity"]), int(r["enrolled"]))
            sections.setdefault(s.course_id, []).append(s)
        exams = {r["course_id"]: r["exam_date"] for r in rows("exams.csv")}
        students = {r["student_id"]: {"student_id": r["student_id"], "name": r["name"],
                                      "year": int(r["year"]), "max_credits": int(r["max_credits"]),
                                      "year_label": f"שנה {year_he(r['year'])}",
                                      "track": r.get("track") or "טרם נבחרה"}
                    for r in rows("students.csv")}
        transcripts = {}
        for r in rows("transcripts.csv"):
            t = transcripts.setdefault(r["student_id"], {})
            t[r["course_id"]] = max(int(r["grade"]), t.get(r["course_id"], 0))
        with open(data_dir / "degree_requirements.json", encoding="utf-8") as f:
            degree = json.load(f)
        for st in students.values():
            st["current_semester"] = degree.get("current_semester", "")
            st["registering_for"] = degree.get("semester", "")
        return cls(courses, sections, exams, students, transcripts, degree, data_dir)

    # --------------------------------------------------------------- עזרים
    @property
    def pass_grade(self):
        return self.degree["pass_grade"]

    def grades(self, student_id):
        return self.transcripts.get(student_id, {})

    def passed(self, student_id):
        return {c for c, g in self.grades(student_id).items() if g >= self.pass_grade}

    def find_section(self, section_id):
        code = section_id.split("-")[0]
        for s in self.sections.get(code, []):
            if s.section_id == section_id:
                return s
        return None

    def prereq_text(self, course):
        parts = []
        for group in course.prereqs:
            names = []
            for c in group:
                need = course.min_grades.get(c)
                label = course_label(self.courses[c])
                names.append(f"{label} (ציון {need} לפחות)" if need else label)
            parts.append(names[0] if len(names) == 1 else "(" + " או ".join(names) + ")")
        return " וגם ".join(parts) if parts else "אין"

    # ------------------------------------------------------------ זכאות
    def eligibility(self, student_id, course_id):
        """
        מחזיר את סטטוס הזכאות של הסטודנטית לקורס.
        status מתייחס לדרישות הקדם בלבד (eligible / missing_prereqs / already_passed / not_found).
        can_register_now ו-reasons_cannot_register מאחדים את כל הסיבות: דרישות קדם, קורס שלא נפתח, וקורס מלא.
        """
        course = self.courses.get(course_id)
        if course is None:
            return {"course_id": course_id, "status": "not_found", "can_register_now": False,
                    "reasons_cannot_register": [f"אין קורס עם הקוד {course_id}"],
                    "message": f"אין קורס עם הקוד {course_id}"}
        grades = self.grades(student_id)
        base = {"course_id": course_id, "name": course.name, "label": course_label(course),
                "credits": course.credits, "category": course.category,
                "prereqs": self.prereq_text(course), "offered_this_semester": course.offered}
        if grades.get(course_id, 0) >= self.pass_grade:
            return {**base, "status": "already_passed", "grade": grades[course_id],
                    "can_register_now": False,
                    "reasons_cannot_register": [f"כבר עברת את הקורס (ציון {grades[course_id]}). לשיפור ציון או לרישום חוזר פונים למזכירות"]}

        missing = []
        for group in course.prereqs:
            ok = False
            reasons = []
            for c in group:
                need = course.min_grades.get(c, self.pass_grade)
                g = grades.get(c)
                if g is not None and g >= need:
                    ok = True
                    break
                label = course_label(self.courses[c])
                not_offered = "" if self.courses[c].offered else " (והוא לא נפתח בסמסטר הזה)"
                if g is None:
                    reasons.append(f"{label}: עוד לא נלמד{not_offered}")
                elif g < self.pass_grade:
                    reasons.append(f"{label}: נכשלה (ציון {g}){not_offered}")
                else:
                    reasons.append(f"{label}: ציון {g}, נדרש {need}{not_offered}")
            if not ok:
                missing.append(" או ".join(reasons))
        status = "eligible" if not missing else "missing_prereqs"
        out = {**base, "status": status}
        if missing:
            out["missing"] = missing

        blockers = [f"חסרה דרישת קדם: {m}" for m in missing]
        if not course.offered:
            out["note"] = "הקורס לא נפתח בסמסטר הזה"
            blockers.append("הקורס לא נפתח בסמסטר הזה")
        elif not self.has_open_seats(course_id):
            blockers.append("הקורס מלא: אין מקום פנוי באף קבוצה")
        if course_id in self.registered_courses(student_id):
            out["already_registered"] = True
            blockers.append("כבר קיימת לך טיוטת רישום לקורס הזה. היא כבר שמורה ואין צורך לאשר אותה שוב "
                            "(אפשר לראות אותה בלשונית \"הרישומים שלי\")")
        out["can_register_now"] = not blockers
        out["reasons_cannot_register"] = blockers
        nn = self.not_needed_reason(student_id, course_id)
        if nn:
            out["not_needed_for_degree"] = nn
        return out

    def registered_courses(self, student_id):
        """קורסים שיש לסטודנטית עליהם טיוטת רישום שמורה."""
        path = self.data_dir / "registrations.csv"
        if not path.exists():
            return set()
        with open(path, encoding="utf-8") as f:
            return {r["course_id"] for r in csv.DictReader(f) if r.get("student_id") == student_id}

    def not_needed_reason(self, student_id, course_id):
        """קורס בחירה שהסטודנטית כבר לא צריכה, כי השלימה את דרישת הבחירה שלו. None אם הוא נדרש."""
        c = self.courses.get(course_id)
        if c is None or c.category == "חובה":
            return None
        need = self.degree["elective_requirements"].get(c.category)
        if need is None:
            return None
        passed = self.passed(student_id)
        have = sum(self.courses[x].credits for x in passed if self.courses[x].category == c.category)
        if have >= need:
            return (f"כבר השלמת את דרישת {c.category} ({have} מתוך {need} נ\"ז), "
                    "ולכן הקורס הזה לא נדרש לתואר. אפשר לקחת אותו בכל זאת, כהעשרה.")
        return None

    def is_eligible(self, student_id, course_id):
        return self.eligibility(student_id, course_id)["status"] == "eligible"

    # ------------------------------------------------- התקדמות בתואר
    def degree_progress(self, student_id):
        passed = self.passed(student_id)
        mandatory = self.degree["mandatory"]
        done_m = [c for c in mandatory if c in passed]
        left_m = [c for c in mandatory if c not in passed]
        electives = {}
        for cat, need in self.degree["elective_requirements"].items():
            have = sum(self.courses[c].credits for c in passed if self.courses[c].category == cat)
            electives[cat] = {"required": need, "completed": have, "remaining": max(0, need - have)}
        total = sum(self.courses[c].credits for c in passed)
        track = self.students[student_id].get("track", "")
        track_done = sum(self.courses[c].credits for c in passed if self.courses[c].track == track)
        return {
            "credits_completed": total,
            "mandatory_completed": len(done_m),
            "mandatory_total": len(mandatory),
            "mandatory_remaining": [{"course_id": c, "name": self.courses[c].name,
                                     "year": year_he(self.courses[c].year),
                                     "offered_this_semester": self.courses[c].offered}
                                    for c in left_m],
            "electives": electives,
            "track": {"name": track, "required": self.degree.get("track_min_credits", 0),
                      "completed": track_done},
        }

    # --------------------------------------------- קורסים חוסמים ותוכנית
    def unlocks(self, course_id, student_id=None):
        """אילו קורסים דורשים את הקורס הזה כקדם (לא כולל קורסים שהסטודנטית כבר עברה)."""
        passed = self.passed(student_id) if student_id else set()
        return [c.course_id for c in self.courses.values()
                if c.course_id not in passed and any(course_id in g for g in c.prereqs)]

    def has_open_seats(self, course_id):
        """האם יש לקורס לפחות הרצאה פנויה אחת (ותרגול פנוי, אם יש לו תרגולים)."""
        secs = self.sections.get(course_id, [])
        lec = [s for s in secs if s.kind == "הרצאה"]
        tut = [s for s in secs if s.kind == "תרגול"]
        return any(not s.is_full for s in lec) and (not tut or any(not s.is_full for s in tut))

    def is_core(self, student_id, course_id):
        """קורס ליבה = חובה של השנה של הסטודנטית או של שנה קודמת. לא מורידים אותו מהמערכת."""
        c = self.courses[course_id]
        return c.category == "חובה" and c.year <= self.students[student_id]["year"]

    def recommended_plan(self, student_id):
        """תוכנית מומלצת לסמסטר, לפי סדר עדיפויות קבוע. מחושבת בקוד, לא על ידי המודל."""
        st = self.students[student_id]
        year, track = st["year"], st.get("track", "")
        passed, grades = self.passed(student_id), self.grades(student_id)
        progress = self.degree_progress(student_id)
        target = min(st["max_credits"], 21)

        def item(c, group, reason):
            unl = self.unlocks(c.course_id, student_id)
            return {"course_id": c.course_id, "name": c.name, "credits": c.credits, "group": group,
                    "core": group == "ליבה", "reason": reason,
                    "unlocks": [course_label(self.courses[u]) for u in unl]}

        core, nxt, electives, blocked, full = [], [], [], [], []
        for c in self.courses.values():
            if c.course_id in passed:
                continue
            eligible = c.offered and self.is_eligible(student_id, c.course_id)
            if c.category == "חובה" and c.year <= year and not eligible:
                e = self.eligibility(student_id, c.course_id)
                why = "; ".join(e.get("missing", [])) or ("הקורס לא נפתח בסמסטר הזה" if not c.offered else "")
                blocked.append({"course_id": c.course_id, "name": c.name, "year": year_he(c.year),
                                "reason": why or "אין זכאות",
                                "blocks": [course_label(self.courses[u]) for u in self.unlocks(c.course_id, student_id)]})
                continue
            if not eligible:
                continue
            if not self.has_open_seats(c.course_id):
                alt = item(c, "מלא", "אין מקום פנוי באף קבוצה")
                full.append(alt)
                continue
            if c.category == "חובה" and c.year <= year:
                retake = c.course_id in grades
                core.append(item(c, "ליבה", "חזרה על קורס שנכשלה בו" if retake else f"חובה של שנה {year_he(c.year)}"))
            elif c.category == "חובה" and c.year == year + 1:
                nxt.append(item(c, "חובה של השנה הבאה", f"חובה של שנה {year_he(c.year)}"))
            elif c.category == "בחירה במערכות מידע" and progress["electives"][c.category]["remaining"] > 0:
                in_track = bool(track) and c.track == track
                electives.append(item(c, "בחירה במערכות מידע",
                                      f"קורס בהתמחות {track}" if in_track else f"בחירה (התמחות {c.track})"))
                electives[-1]["_rank"] = 0 if in_track else 1
            elif c.category == "בחירה כללית" and progress["electives"][c.category]["remaining"] > 0:
                electives.append(item(c, "בחירה כללית", "בחירה כללית"))
                electives[-1]["_rank"] = 2

        core.sort(key=lambda x: (-len(x["unlocks"]), x["course_id"]))
        nxt.sort(key=lambda x: (-len(x["unlocks"]), x["course_id"]))
        electives.sort(key=lambda x: (x.pop("_rank"), -len(x["unlocks"]), x["course_id"]))

        plan, alternatives, credits = [], [], 0
        for it in core:                      # הליבה נכנסת תמיד (עד מגבלת נ"ז)
            if credits + it["credits"] <= st["max_credits"]:
                plan.append(it)
                credits += it["credits"]
            else:
                alternatives.append(it)
        need = {cat: e["remaining"] for cat, e in progress["electives"].items()}
        for it in nxt + electives:           # השאר לפי סדר, עד היעד
            cat = it["group"]
            if cat in need and need[cat] <= 0:   # דרישת הבחירה כבר מכוסה בתוכנית
                alternatives.append(it)
            elif credits + it["credits"] <= target:
                plan.append(it)
                credits += it["credits"]
                if cat in need:
                    need[cat] -= it["credits"]
            else:
                alternatives.append(it)
        alternatives += full
        blocked_ids = {b["course_id"] for b in blocked}
        not_offered = [{"course_id": c, "name": self.courses[c].name, "year": year_he(self.courses[c].year),
                        "blocks": [course_label(self.courses[u]) for u in self.unlocks(c, student_id)]}
                       for c in self.degree["mandatory"]
                       if c not in passed and c not in blocked_ids and not self.courses[c].offered]
        done_electives = [cat for cat, e in progress["electives"].items() if e["remaining"] <= 0]
        return {"target_credits": target, "max_credits": st["max_credits"], "track": track,
                "plan": plan, "plan_credits": credits,
                "plan_course_ids_in_priority_order": [p["course_id"] for p in plan],
                "alternatives": alternatives, "blocked_mandatory": blocked,
                "mandatory_not_offered_this_semester": not_offered,
                "elective_requirements_completed": done_electives}
