"""
יצירת נתונים סינתטיים ליועץ הרישום לקורסים.

הרצה:  python data/generate.py
הפלט נכתב לתיקייה data/. ה-seed קבוע, ולכן כל הרצה מייצרת בדיוק את אותם קבצים.

מקרים שהוכנסו בכוונה (כדי שלסוכן יהיה מה למצוא):
  1. דרישת קדם עם ציון מינימום: 61106 דורש ציון 70 לפחות ב-61102.
  2. דרישת קדם עם "או": 61401 דורש 61202, וגם 61204 או 61107.
  3. התנגשות מלאה: 61303 (ERP, חובה) ו-61404 (BI, בחירה) נלמדים באותו זמן בכל הקבוצות.
  4. קבוצה מלאה: לקורס 61405 יש קבוצה אחת, והיא מלאה.
  5. קורס עם קבוצה מלאה וקבוצה פנויה: 61402.
  6. קורס שנלמד רק ביום שישי: 61504.
  7. שני מבחנים באותו יום: 61202 ו-61207.
  8. קורס שלא נפתח בסמסטר הזה: 61205 (רלוונטי לסטודנטית שנכשלה בו).
  9. סטודנטים עם מקרים מיוחדים: ציון נמוך מהנדרש, כישלון, מגבלת נקודות זכות נמוכה.
"""
import csv
import json
import random
from itertools import product
from pathlib import Path

SEED = 42
OUT = Path(__file__).resolve().parent
SEMESTER = "סמסטר ב' תשפ\"ז"          # הסמסטר שאליו נרשמים
CURRENT_SEMESTER = "סמסטר א' תשפ\"ז"  # הסמסטר שבו כל הסטודנטיות לומדות עכשיו

# ---------------------------------------------------------------------------
# קטלוג הקורסים
# (קוד, שם, נ"ז, שנה, קטגוריה, דרישות קדם, ציון מינימום בקדם, נפתח בסמסטר?)
# דרישות קדם: רשימה של קבוצות. בין הקבוצות "וגם", בתוך קבוצה "או".
# ---------------------------------------------------------------------------
MAND = "חובה"
IS_EL = "בחירה במערכות מידע"
GEN_EL = "בחירה כללית"

COURSES = [
    # שנה א'
    ("61101", "מבוא למערכות מידע", 3, 1, MAND, [], {}, False),
    ("61102", "מבוא לתכנות בפייתון", 4, 1, MAND, [], {}, False),
    ("61103", "מתמטיקה בדידה", 4, 1, MAND, [], {}, False),
    ("61104", "חשבון דיפרנציאלי ואינטגרלי", 4, 1, MAND, [], {}, False),
    ("61105", "מבוא לכלכלה", 3, 1, MAND, [], {}, False),
    ("61106", "תכנות מונחה עצמים", 4, 1, MAND, [["61102"]], {"61102": 70}, True),
    ("61107", "מבוא לסטטיסטיקה", 4, 1, MAND, [["61104"]], {}, True),
    ("61108", "מבוא לחשבונאות", 3, 1, MAND, [], {}, True),
    # שנה ב'
    ("61201", "מבני נתונים ואלגוריתמים", 4, 2, MAND, [["61106"], ["61103"]], {}, True),
    ("61202", "מסדי נתונים", 4, 2, MAND, [["61102"]], {}, True),
    ("61203", "ניתוח ועיצוב מערכות", 4, 2, MAND, [["61101"]], {}, True),
    ("61204", "סטטיסטיקה למתקדמים", 3, 2, MAND, [["61107"]], {}, True),
    ("61205", "מערכות הפעלה ורשתות", 4, 2, MAND, [["61106"]], {}, False),
    ("61206", "חקר ביצועים", 4, 2, MAND, [["61104"], ["61107"]], {}, True),
    ("61207", "ניהול פרויקטים", 3, 2, MAND, [], {}, True),
    # שנה ג'
    ("61301", "פרויקט גמר במערכות מידע", 4, 3, MAND, [["61203"], ["61202"]], {}, True),
    ("61302", "אבטחת מידע", 3, 3, MAND, [["61205"]], {}, True),
    ("61303", "מערכות ERP", 3, 3, MAND, [["61203"]], {}, True),
    # בחירה במערכות מידע
    ("61401", "כריית נתונים", 3, 2, IS_EL, [["61202"], ["61204", "61107"]], {}, True),
    ("61402", "למידת מכונה יישומית", 3, 3, IS_EL, [["61201"], ["61204"]], {}, True),
    ("61403", "פיתוח אפליקציות ווב", 3, 2, IS_EL, [["61106"]], {}, True),
    ("61404", "בינה עסקית ו-BI", 3, 2, IS_EL, [["61202"]], {}, True),
    ("61405", "מודלי שפה וסוכנים", 3, 2, IS_EL, [["61102"]], {}, True),
    ("61406", "ענן ו-DevOps", 3, 3, IS_EL, [["61205"]], {}, True),
    ("61407", "חוויית משתמש UX", 3, 1, IS_EL, [], {}, True),
    ("61408", "ניתוח רשתות חברתיות", 3, 3, IS_EL, [["61204"]], {}, False),
    # בחירה כללית
    ("61501", "יזמות וחדשנות", 2, 1, GEN_EL, [], {}, True),
    ("61502", "פסיכולוגיה ארגונית", 2, 1, GEN_EL, [], {}, True),
    ("61503", "אתיקה בעידן הדיגיטלי", 2, 1, GEN_EL, [], {}, True),
    ("61504", "אנגלית לרמת מתקדמים", 2, 1, GEN_EL, [], {}, True),
    ("61505", "משפט וטכנולוגיה", 2, 1, GEN_EL, [], {}, True),
]

# התמחויות: קורסי הבחירה במערכות מידע מחולקים לשתי התמחויות
TRACK_DATA = "ניתוח נתונים"
TRACK_DEV = "פיתוח מערכות"
TRACKS = {
    "61401": TRACK_DATA, "61402": TRACK_DATA, "61404": TRACK_DATA, "61408": TRACK_DATA,
    "61403": TRACK_DEV, "61405": TRACK_DEV, "61406": TRACK_DEV, "61407": TRACK_DEV,
}

DEGREE = {
    "program": "מערכות מידע (B.A.)",
    "note": "תוכנית מקוצרת לצורכי הדגמה",
    "mandatory": [c[0] for c in COURSES if c[4] == MAND],
    "elective_requirements": {IS_EL: 12, GEN_EL: 4},
    "tracks": [TRACK_DATA, TRACK_DEV],
    "track_min_credits": 6,      # מתוך 12 נ"ז הבחירה במערכות מידע, לפחות 6 מההתמחות
    "track_chosen_from_year": 2,
    "pass_grade": 56,
    "default_max_credits": 26,
}

# ---------------------------------------------------------------------------
# קבוצות לימוד (sections) שנקבעו ידנית עבור המקרים המכוונים
# (section_id, course_id, kind, day, start, end, lecturer, capacity, enrolled)
# day: 0=ראשון ... 5=שישי
# ---------------------------------------------------------------------------
FIXED_SECTIONS = {
    "61303": [("61303-01", "61303", "הרצאה", 2, 14, 17, "ד\"ר אורנה לוי", 60, 41)],
    "61404": [("61404-01", "61404", "הרצאה", 2, 15, 18, "ד\"ר יואב שגיא", 45, 30),
              ("61404-02", "61404", "הרצאה", 2, 14, 17, "ד\"ר יואב שגיא", 45, 22)],
    "61405": [("61405-01", "61405", "הרצאה", 3, 16, 19, "ד\"ר רון כהן", 40, 40)],
    "61402": [("61402-01", "61402", "הרצאה", 1, 10, 13, "פרופ' מיכל אדר", 35, 35),
              ("61402-02", "61402", "הרצאה", 4, 12, 15, "פרופ' מיכל אדר", 35, 18)],
    "61504": [("61504-01", "61504", "הרצאה", 5, 8, 10, "גב' שרון בלום", 30, 12),
              ("61504-02", "61504", "הרצאה", 5, 10, 12, "גב' שרון בלום", 30, 25)],
}

LECTURERS = ["ד\"ר אבי נחום", "ד\"ר רינת גולן", "פרופ' דוד שמיר", "ד\"ר הילה ברק",
             "ד\"ר עמית פרץ", "ד\"ר שירן מזרחי", "פרופ' יעל רוזן", "ד\"ר גיל אורן"]
TAS = ["מאיה ש.", "עידו ק.", "נוי ר.", "תומר ב.", "ליאור מ.", "רותם א."]


def hours_for(credits):
    """שעות הרצאה ותרגול לפי נקודות זכות."""
    if credits >= 4:
        return 3, 2
    if credits == 3:
        return 3, 0
    return 2, 0


def random_slot(rng, length):
    day = rng.randint(0, 4)
    start = rng.randint(8, 19 - length)
    return day, start, start + length


def make_sections(rng):
    rows = []
    for code, name, credits, year, cat, _, _, offered in COURSES:
        if not offered:
            continue
        if code in FIXED_SECTIONS:
            rows.extend(FIXED_SECTIONS[code])
            continue
        lec_h, tut_h = hours_for(credits)
        n_lec = 2 if (cat == MAND and rng.random() < 0.6) else 1
        lecturer = rng.choice(LECTURERS)
        for i in range(n_lec):
            d, s, e = random_slot(rng, lec_h)
            cap = rng.choice([40, 50, 60, 80])
            rows.append((f"{code}-0{i + 1}", code, "הרצאה", d, s, e, lecturer,
                         cap, int(cap * rng.uniform(0.4, 0.9))))
        if tut_h:
            n_tut = rng.choice([1, 2, 2, 3])
            for j in range(n_tut):
                d, s, e = random_slot(rng, tut_h)
                cap = rng.choice([30, 35, 40])
                rows.append((f"{code}-1{j + 1}", code, "תרגול", d, s, e, rng.choice(TAS),
                             cap, int(cap * rng.uniform(0.3, 0.9))))
    return rows


def overlaps(a, b):
    return a[3] == b[3] and a[4] < b[5] and b[4] < a[5]


def always_clash(sections, c1, c2):
    """האם לשני קורסים אין אף שילוב של קבוצות בלי התנגשות."""
    def combos(code):
        lec = [s for s in sections if s[1] == code and s[2] == "הרצאה"]
        tut = [s for s in sections if s[1] == code and s[2] == "תרגול"] or [None]
        return [[x for x in (l, t) if x] for l, t in product(lec, tut)]
    for a in combos(c1):
        for b in combos(c2):
            if not any(overlaps(x, y) for x in a for y in b):
                return False
    return True


def sections_ok(sections):
    """מוודא שאין התנגשות מלאה לא מכוונת בין קורסי חובה של אותה שנה."""
    by_year = {}
    for c in COURSES:
        if c[4] == MAND and c[7]:
            by_year.setdefault(c[3], []).append(c[0])
    for codes in by_year.values():
        for i, a in enumerate(codes):
            for b in codes[i + 1:]:
                if always_clash(sections, a, b):
                    return False
    return True


# ---------------------------------------------------------------------------
# סטודנטים וגיליונות ציונים
# ---------------------------------------------------------------------------
Y1A = ["61101", "61102", "61103", "61104", "61105"]
Y1B = ["61106", "61107", "61108", "61501"]
Y2A = ["61205", "61407", "61502"]
Y2B = ["61201", "61202", "61203", "61204", "61206", "61207", "61403"]
Y3A = ["61401", "61503"]

STUDENTS = [
    # (id, name, year, max_credits, courses_taken, grade_overrides, track)
    ("S1001", "נועה לוי", 1, None, Y1A, {}, ""),
    ("S1002", "יעל כהן", 1, None, Y1A, {"61102": 64}, ""),          # מתחת ל-70 שנדרש ל-61106
    ("S1003", "מאיה אברהם", 1, None, Y1A, {"61104": 48}, ""),       # נכשלה בחדו"א
    ("S1004", "תמר מזרחי", 2, None, Y1A + Y1B + Y2A, {}, TRACK_DATA),
    ("S1005", "שירה פרידמן", 2, None, Y1A + Y1B + Y2A, {"61106": 51}, TRACK_DEV),  # נכשלה בתכנות מונחה עצמים
    ("S1006", "אור דהן", 2, 16, Y1A + Y1B + Y2A, {}, TRACK_DATA),             # סטודנטית עובדת, עד 16 נ"ז
    ("S1007", "הדר ביטון", 3, None, Y1A + Y1B + Y2A + Y2B + Y3A, {}, TRACK_DATA),
    ("S1008", "רוני אזולאי", 3, None, Y1A + Y1B + Y2A + Y2B + Y3A, {"61205": 50}, TRACK_DEV),  # נכשלה במערכות הפעלה
    ("S1009", "ליה שפירא", 3, None, Y1A + Y1B + Y2A + Y2B + Y3A + ["61402", "61504"], {}, TRACK_DATA),
    ("S1010", "עדי גבאי", 2, None, Y1A + Y1B + Y2A, {}, TRACK_DEV),
    ("S1011", "דנה קפלן", 1, None, Y1A, {}, ""),
    ("S1012", "גלי אוחיון", 3, None, Y1A + Y1B + Y2A + Y2B, {}, TRACK_DEV),
    # שנה ד' = הארכת לימודים: נכשלה בפרויקט הגמר ועוד לא לקחה ERP
    ("S1013", "מיכל רוזן", 4, None, Y1A + Y1B + Y2A + Y2B + Y3A + ["61402", "61301"], {"61301": 45}, TRACK_DATA),
]

# הסמסטר שבו נלמד כל קורס אצל סטודנטית שנה ג' (לשנים א' ו-ב' מזיזים קדימה)
SEM_OF = {}
for c in Y1A:
    SEM_OF[c] = "א' תשפ\"ה"
for c in Y1B:
    SEM_OF[c] = "ב' תשפ\"ה"
for c in Y2A:
    SEM_OF[c] = "א' תשפ\"ו"
for c in Y2B:
    SEM_OF[c] = "ב' תשפ\"ו"
for c in Y3A + ["61402", "61504", "61301"]:
    SEM_OF[c] = "א' תשפ\"ז"


def sem_for(student_year, code):
    """סמסטר שבו נלמד הקורס, יחסית לשנה של הסטודנטית."""
    shift = {1: 2, 2: 1, 3: 0, 4: -1}[student_year]
    base = SEM_OF[code]
    order = ["א' תשפ\"ד", "ב' תשפ\"ד", "א' תשפ\"ה", "ב' תשפ\"ה", "א' תשפ\"ו", "ב' תשפ\"ו", "א' תשפ\"ז"]
    return order[max(0, min(order.index(base) + shift * 2, len(order) - 1))]


def make_transcripts(rng):
    rows = []
    for sid, _, year, _, taken, overrides, _ in STUDENTS:
        for code in taken:
            grade = overrides.get(code, rng.randint(62, 98))
            rows.append((sid, code, grade, sem_for(year, code)))
    return rows


def make_exams(rng, offered_codes):
    days = [f"2027-07-{d:02d}" for d in range(1, 31)]
    rng.shuffle(days)
    exams = {}
    for code in offered_codes:
        exams[code] = days.pop() if days else "2027-07-31"
    exams["61207"] = exams["61202"]  # שני מבחנים באותו יום, בכוונה
    return exams


def write_csv(name, header, rows):
    with open(OUT / name, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)


def main():
    rng = random.Random(SEED)

    # קורסים
    write_csv("courses.csv",
              ["course_id", "name", "credits", "year", "category", "prereqs", "min_grades", "offered", "track"],
              [(c, n, cr, y, cat,
                ";".join("|".join(g) for g in pre),
                ";".join(f"{k}:{v}" for k, v in mg.items()),
                int(off), TRACKS.get(c, ""))
               for c, n, cr, y, cat, pre, mg, off in COURSES])

    # קבוצות לימוד: מגרילים מחדש עד שאין התנגשויות לא מכוונות
    for _ in range(200):
        sections = make_sections(rng)
        if sections_ok(sections):
            break
    else:
        raise RuntimeError("לא נמצא סידור קבוצות תקין")
    write_csv("sections.csv",
              ["section_id", "course_id", "kind", "day", "start", "end", "lecturer", "capacity", "enrolled"],
              [(s[0], s[1], s[2], s[3], f"{s[4]:02d}:00", f"{s[5]:02d}:00", s[6], s[7], s[8])
               for s in sections])

    offered = [c[0] for c in COURSES if c[7]]
    exams = make_exams(rng, offered)
    write_csv("exams.csv", ["course_id", "exam_date"], sorted(exams.items()))

    write_csv("students.csv", ["student_id", "name", "year", "max_credits", "track"],
              [(s[0], s[1], s[2], s[3] or DEGREE["default_max_credits"], s[6]) for s in STUDENTS])
    write_csv("transcripts.csv", ["student_id", "course_id", "grade", "semester"],
              make_transcripts(rng))

    with open(OUT / "degree_requirements.json", "w", encoding="utf-8") as f:
        json.dump({**DEGREE, "semester": SEMESTER, "current_semester": CURRENT_SEMESTER}, f, ensure_ascii=False, indent=2)

    # קובץ הרישומים מתחיל ריק (רק כותרות)
    write_csv("registrations.csv",
              ["registration_id", "student_id", "course_id", "section_id", "created_at"], [])

    print(f"נוצרו {len(COURSES)} קורסים, {len(sections)} קבוצות, {len(STUDENTS)} סטודנטים.")


if __name__ == "__main__":
    main()
