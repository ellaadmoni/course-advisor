"""
טסטים לכלים ולפותר. התוצאות הצפויות נגזרות מהמפרט ומהמקרים שהוכנסו בכוונה ב-data/generate.py,
ולא מהרצה של הקוד.  הרצה:  python -m pytest -q
"""
import csv
import shutil
from pathlib import Path

import pytest

from advisor import scheduler
from advisor.data_store import DATA_DIR, Store
from advisor.tools import TOOL_SCHEMAS, TOOLS, ToolContext, build_schedule, check_eligibility, for_model, registration_problems, \
    run_tool, save_registration, search_courses


@pytest.fixture(scope="module")
def store():
    return Store.load()


@pytest.fixture
def tmp_store(tmp_path):
    """עותק של הנתונים בתיקייה זמנית, כדי שטסטי הכתיבה לא ישנו את data/."""
    for f in DATA_DIR.iterdir():
        if f.suffix in (".csv", ".json"):
            shutil.copy(f, tmp_path / f.name)
    return Store.load(tmp_path)


def ctx(store, sid):
    return ToolContext(store, sid)


# ------------------------------------------------------------- מבנה
def test_two_to_four_tools():
    assert 2 <= len(TOOLS) <= 4
    assert {s["function"]["name"] for s in TOOL_SCHEMAS} == set(TOOLS)


def test_student_id_is_not_a_tool_argument():
    # המודל לא יכול לבחור סטודנטית אחרת: אין student_id באף סכמה
    for s in TOOL_SCHEMAS:
        assert "student_id" not in s["function"]["parameters"].get("properties", {})


def test_run_tool_never_raises(store):
    c = ctx(store, "S1001")
    assert "error" in run_tool(c, "no_such_tool", {})
    assert "error" in run_tool(c, "build_schedule", {"bad_arg": 1})
    assert "error" in run_tool(c, "build_schedule", "not a dict")


# ----------------------------------------------------------- זכאות
def test_min_grade_prereq(store):
    # S1002 קיבלה 64 במבוא לתכנות, ו-61106 דורש 70
    r = check_eligibility(ctx(store, "S1002"), ["61106"])["results"][0]
    assert r["status"] == "missing_prereqs"
    assert "64" in r["missing"][0] and "70" in r["missing"][0]


def test_failed_prereq(store):
    # S1003 נכשלה בחדו"א, ולכן אין לה זכאות למבוא לסטטיסטיקה
    r = check_eligibility(ctx(store, "S1003"), ["61107"])["results"][0]
    assert r["status"] == "missing_prereqs"


def test_or_prereq(store):
    # 61401 דורש 61202 וגם (61204 או 61107). S1012 עברה את כולם
    r = check_eligibility(ctx(store, "S1012"), ["61401"])["results"][0]
    assert r["status"] == "eligible"


def test_unknown_course(store):
    r = check_eligibility(ctx(store, "S1001"), ["99999"])["results"][0]
    assert r["status"] == "not_found"


def test_progress_report(store):
    r = check_eligibility(ctx(store, "S1001"))
    assert r["degree_progress"]["mandatory_completed"] == 5
    codes = r["recommended_plan"]["plan_course_ids_in_priority_order"]
    assert "61106" in codes and "61101" not in codes      # 61101 כבר עבר
    assert "eligible_courses_offered_this_semester" not in r   # הרשימה הכפולה הוסרה (413)


# ------------------------------------------------------------- חיפוש
def test_search_typo(store):
    r = search_courses(ctx(store, "S1001"), query="מבני נתונים ואלגורתמים")
    assert r["courses"][0]["course_id"] == "61201"


def test_search_friday_only_course_excluded(store):
    r = search_courses(ctx(store, "S1001"), category="בחירה כללית", exclude_days=["שישי"])
    assert "61504" not in {c["course_id"] for c in r["courses"]}


# ------------------------------------------------------------- פותר
def test_options_are_valid(store):
    r = build_schedule(ctx(store, "S1007"), ["61301", "61302", "61303"])
    assert r["status"] == "ok" and 1 <= len(r["options"]) <= 3
    for o in r["options"]:
        ids = [s["section_id"] for s in o["sections"]]
        assert scheduler.validate(store, "S1007", ids, 26) == []


def test_options_are_ranked(store):
    r = build_schedule(ctx(store, "S1007"), ["61301", "61302", "61303"])
    scores = [o["score"] for o in r["options"]]
    assert scores == sorted(scores)


def test_always_conflicting_pair_keeps_core(store):
    # ERP (חובה, ליבה בשנה ג') ו-BI (בחירה) נלמדים באותו זמן בכל הקבוצות: ERP נשאר, BI יוצא,
    # ושאר הליבה (61301, 61302) נוספת גם כשהקורסים שביקשה מתנגשים ביניהם (QA3, R19)
    r = build_schedule(ctx(store, "S1007"), ["61303", "61404"])
    assert r["status"] == "ok_partial"
    assert sorted(r["included"]) == ["61301", "61302", "61303"]
    assert r["not_included"][0]["course_id"] == "61404"
    assert "מערכות ERP (61303)" in r["not_included"][0]["reason"]


def test_core_not_added_when_requested_course_cannot_fit_alone(store):
    # אנגלית נלמדת רק בשישי: בלי שישי אין לה מקום, ואז מציגים רק את הבעיה ולא מוסיפים ליבה (R03)
    r = build_schedule(ctx(store, "S1001"), ["61504"], exclude_days=["שישי"])
    assert "added_core" not in r


def test_full_optional_course_is_listed(store):
    # שני קורסי בחירה, אחד מהם מלא: מקבלים מערכת עם הפנוי, והמלא מופיע ב-not_included
    r = build_schedule(ctx(store, "S1012"), ["61404", "61405"])
    assert r["status"] == "ok_partial"
    assert r["included"] == ["61404"] and r["not_included"][0]["course_id"] == "61405"


def test_full_course(store):
    r = build_schedule(ctx(store, "S1010"), ["61405"])
    assert r["status"] == "infeasible"
    assert "61405" in r["courses_without_valid_sections"]


def test_full_section_is_skipped(store):
    # ל-61402 יש קבוצה מלאה (01) וקבוצה פנויה (02)
    r = build_schedule(ctx(store, "S1007"), ["61402"])
    used = {s["section_id"] for o in r["options"] for s in o["sections"]}
    assert "61402-01" not in used and "61402-02" in used


def test_excluded_day(store):
    r = build_schedule(ctx(store, "S1001"), ["61504"], exclude_days=["שישי"])
    assert r["status"] == "infeasible"


def test_credit_limit(store):
    # S1006 מוגבלת ל-16 נ"ז
    r = build_schedule(ctx(store, "S1006"), ["61201", "61202", "61203", "61204", "61206"])
    assert r["status"] == "over_credit_limit"


def test_not_eligible_blocks_schedule(store):
    r = build_schedule(ctx(store, "S1002"), ["61106"])
    assert r["status"] == "not_allowed"


def test_not_offered_blocks_schedule(store):
    r = build_schedule(ctx(store, "S1008"), ["61205"])
    assert r["status"] == "not_allowed"


def test_exam_same_day_warning(store):
    r = build_schedule(ctx(store, "S1004"), ["61202", "61207"])
    assert r["exam_warnings"] and set(r["exam_warnings"][0]["courses"]) == {"61202", "61207"}


# ------------------------------------------------------------- כתיבה
def test_save_valid_registration(tmp_store):
    c = ctx(tmp_store, "S1007")
    opt = build_schedule(c, ["61301", "61303"])["options"][0]
    ids = [s["section_id"] for s in opt["sections"]]
    r = save_registration(c, ids)
    assert r["status"] == "saved"
    rows = list(csv.DictReader(open(Path(tmp_store.data_dir) / "registrations.csv", encoding="utf-8")))
    assert {x["section_id"] for x in rows} == set(ids)
    # רישום כפול לאותו קורס נדחה
    assert "error" in save_registration(c, ids)


def test_save_rejects_conflict(tmp_store):
    r = save_registration(ctx(tmp_store, "S1007"), ["61303-01", "61404-02"])
    assert "error" in r and any("התנגשות" in v for v in r["violations"])


def test_save_rejects_ineligible(tmp_store):
    secs = [s.section_id for s in tmp_store.sections["61106"]][:1]
    r = save_registration(ctx(tmp_store, "S1002"), secs)
    assert "error" in r


# ------------------------------------------------------------- ליבה ותוכנית
def test_core_never_dropped(store):
    # יעל, בלי שלישי ושישי: מבוא לסטטיסטיקה (ליבה) נשאר, קורסי שנה ב' יוצאים
    plan = store.recommended_plan("S1002")["plan_course_ids_in_priority_order"]
    r = build_schedule(ctx(store, "S1002"), plan, exclude_days=["שלישי", "שישי"])
    assert r["status"] == "ok_partial"
    assert {"61107", "61108"} <= set(r["included"])
    for o in r["options"]:
        assert {"61107", "61108"} <= {s["course_id"] for s in o["sections"]}


def test_constraints_block_core(store):
    # 61106 נלמד רק ביום ראשון: אי אפשר לבקש "בלי ראשון" בלי לוותר על ליבה
    r = build_schedule(ctx(store, "S1001"), ["61106", "61107", "61108"], exclude_days=["ראשון"])
    assert r["status"] == "constraints_block_core"
    assert r["allowing_one_of_these_days_fixes_it"] == ["ראשון"]


def test_plan_order_and_groups(store):
    p = store.recommended_plan("S1002")
    groups = [x["group"] for x in p["plan"]]
    assert groups[:2] == ["ליבה", "ליבה"]                     # הליבה קודם
    assert p["plan_credits"] <= p["target_credits"]
    assert [b["course_id"] for b in p["blocked_mandatory"]] == ["61106"]


def test_plan_skips_full_courses(store):
    for sid in store.students:
        assert "61405" not in store.recommended_plan(sid)["plan_course_ids_in_priority_order"]


def test_plan_respects_credit_limit(store):
    p = store.recommended_plan("S1006")      # עד 16 נ"ז
    assert p["plan_credits"] <= 16


def test_plan_prefers_track(store):
    # S1007 בהתמחות ניתוח נתונים: הבחירה הראשונה בתוכנית היא מההתמחות שלה
    el = [x for x in store.recommended_plan("S1007")["plan"] if x["group"] == "בחירה במערכות מידע"]
    assert el and store.courses[el[0]["course_id"]].track == "ניתוח נתונים"


# ---------------------------------------------------------- שנים וסמסטרים
def test_years_shown_as_letters(store):
    assert store.students["S1007"]["year_label"] == "שנה ג'"
    assert store.students["S1013"]["year_label"] == "שנה ד'"
    r = search_courses(ctx(store, "S1001"), year="ב'")
    assert r["courses"] and all(c["year"] == "ב'" for c in r["courses"])


def test_registration_is_for_next_semester(store):
    s = store.students["S1007"]
    assert s["current_semester"].startswith("סמסטר א'") and s["registering_for"].startswith("סמסטר ב'")


def test_year_four_retake_is_core(store):
    # S1013 בשנה ד' (הארכת לימודים): נכשלה בפרויקט הגמר, ולכן הוא ליבה כחזרה
    plan = {p["course_id"]: p for p in store.recommended_plan("S1013")["plan"]}
    assert plan["61301"]["core"] and "חזרה" in plan["61301"]["reason"]


# ------------------------------------------------- כל הסיבות ופורמט תאריכים
def test_full_course_cannot_register(store):
    r = check_eligibility(ctx(store, "S1010"), ["61405"])["results"][0]
    assert r["status"] == "eligible"                      # דרישות הקדם מתקיימות
    assert r["can_register_now"] is False                 # אבל הקורס מלא
    assert any("מלא" in x for x in r["reasons_cannot_register"])


def test_all_reasons_are_listed(store):
    # 61408 עבור S1001: חסרה דרישת קדם וגם הקורס לא נפתח - שתי סיבות
    r = check_eligibility(ctx(store, "S1001"), ["61408"])["results"][0]
    reasons = r["reasons_cannot_register"]
    assert len(reasons) == 2
    assert any("דרישת קדם" in x for x in reasons) and any("לא נפתח" in x for x in reasons)


def test_eligible_and_open_can_register(store):
    r = check_eligibility(ctx(store, "S1007"), ["61301"])["results"][0]
    assert r["can_register_now"] is True and r["reasons_cannot_register"] == []


def test_course_names_come_before_codes(store):
    r = check_eligibility(ctx(store, "S1002"), ["61106"])["results"][0]
    assert r["label"] == "תכנות מונחה עצמים (61106)"
    assert r["missing"][0].startswith("מבוא לתכנות בפייתון (61102)")


def test_israeli_date_format(store):
    from advisor.data_store import fmt_date
    assert fmt_date("2027-07-14") == "יום רביעי, 14.7.2027"
    r = search_courses(ctx(store, "S1004"), query="מסדי נתונים")
    assert r["courses"][0]["exam_date"] == "יום רביעי, 14.7.2027"
    assert r["courses"][0]["sections"][0]["hours_he"].count("עד") == 1


def test_search_puts_closest_match_first(store):
    r = search_courses(ToolContext(store, "S1004"), query="כריית תונים")
    assert r["courses"][0]["course_id"] == "61401"


# ------------------------------------------------- תיקונים אחרי סבב QA 2
def test_core_over_limit_suggests_defer(store):
    # R16: אור (S1006) מבקשת 5 קורסי ליבה, 19 נ"ז מול מגבלה אישית של 16
    r = build_schedule(ctx(store, "S1006"), ["61201", "61202", "61203", "61204", "61206"])
    assert r["status"] == "over_credit_limit"
    assert r["suggested_defer"] and r["options"]                 # הצעה מה לדחות + מערכת בלעדיו
    assert r["total_credits"] <= 16
    assert "המגבלה האישית שלך" in r["message"]


def test_core_courses_are_added(store):
    # R20: הדר מבקשת רק למידת מכונה, וקורסי הליבה שלה נוספים
    r = build_schedule(ctx(store, "S1007"), ["61402"])
    assert r["status"] == "ok"
    assert {"61301", "61302", "61303"} <= {s["course_id"] for s in r["options"][0]["sections"]}
    assert len(r["added_core"]) == 3


def test_add_core_can_be_turned_off(store):
    r = build_schedule(ctx(store, "S1007"), ["61402"], add_core=False)
    assert {s["course_id"] for s in r["options"][0]["sections"]} == {"61402"}


def test_clash_names_the_course(store):
    # R19: הסיבה אומרת עם איזה קורס יש התנגשות
    r = build_schedule(ctx(store, "S1007"), ["61303", "61404"])
    assert "מערכות ERP (61303)" in r["not_included"][0]["reason"]


def test_not_needed_elective_warns_but_builds(store):
    # ליה (S1009) השלימה את הבחירה: ענן ו-DevOps לא נדרש, אבל אפשר לבנות
    r = build_schedule(ctx(store, "S1009"), ["61406"])
    assert r["options"] and r["not_needed"][0]["course"].startswith("ענן")
    e = check_eligibility(ctx(store, "S1009"), ["61406"])["results"][0]
    assert "לא נדרש לתואר" in e["not_needed_for_degree"]


def test_conflicting_alternative_is_removed(store):
    # R25: בינה עסקית מתנגשת תמיד עם ERP, ולכן היא לא מוצעת כחלופה להדר
    plan = check_eligibility(ctx(store, "S1007"))["recommended_plan"]
    assert "61404" not in [a["course_id"] for a in plan["alternatives"]]


def test_mandatory_not_offered_is_listed(store):
    # R01: מערכות הפעלה ורשתות לא נפתח, ונועה צריכה לדעת את זה
    plan = check_eligibility(ctx(store, "S1001"))["recommended_plan"]
    assert "61205" in [x["course_id"] for x in plan["mandatory_not_offered_this_semester"]]


def test_prereq_not_offered_is_mentioned(store):
    # R26: דרישת הקדם שנכשלה בה גם לא נפתחת בסמסטר
    e = check_eligibility(ctx(store, "S1008"), ["61302"])["results"][0]
    assert "לא נפתח" in e["reasons_cannot_register"][0]


def test_registration_problems_before_approval(tmp_store):
    c = ctx(tmp_store, "S1007")
    assert registration_problems(c, ["61303-01"]) == []
    assert save_registration(c, ["61303-01"])["status"] == "saved"
    probs = registration_problems(c, ["61303-01"])               # R22: רישום כפול נתפס לפני התיבה
    assert probs and "כבר קיימת" in probs[0]
    e = check_eligibility(c, ["61303"])["results"][0]           # R23: והזכאות מזכירה את הטיוטה
    assert e["can_register_now"] is False and e.get("already_registered")


def test_model_gets_compact_output(store):
    full = check_eligibility(ctx(store, "S1002"))
    small = for_model("check_eligibility", full)
    import json as _j
    assert len(_j.dumps(small, ensure_ascii=False)) < 0.7 * len(_j.dumps(full, ensure_ascii=False))
    r = build_schedule(ctx(store, "S1007"), ["61402"])
    assert isinstance(for_model("build_schedule", r)["options"][0]["sections"][0], str)


def test_null_arguments_are_ignored(store):
    # R01: מודל ששולח course_ids=null לא מקבל שגיאה
    r = run_tool(ctx(store, "S1001"), "check_eligibility", {"course_ids": None})
    assert "recommended_plan" in r


def test_day_names_in_many_forms():
    # QA4 R07: המודל שלח שם יום בצורה שלא הייתה ברשימה הסגורה, ו-Groq דחה את הקריאה
    from advisor.tools import _parse_days
    assert _parse_days(["שלישי", "שישי"]) == {2, 5}
    assert _parse_days(["יום שלישי", "ימי שישי"]) == {2, 5}
    assert _parse_days(["ג'", "יום ו׳"]) == {2, 5}
    assert _parse_days(["Tuesday", "fri"]) == {2, 5}
    assert _parse_days(["שלישי ושישי"]) == {2, 5}
    assert _parse_days("שלישי, שישי") == {2, 5}
    with pytest.raises(ValueError):
        _parse_days(["שבת"])


def test_day_parameters_have_no_closed_list():
    from advisor.tools import TOOL_SCHEMAS
    for t in TOOL_SCHEMAS:
        days = t["function"]["parameters"]["properties"].get("exclude_days")
        if days:
            assert "enum" not in days["items"]


def test_model_sees_options_shown_and_credits(store):
    from advisor.tools import for_model
    r = build_schedule(ctx(store, "S1007"), ["61301", "61302", "61303"])
    m = for_model("build_schedule", r)
    assert "total_valid_schedules" not in m
    assert m["options_shown"] == len(r["options"])
    assert m["credits_by_course"]["פרויקט גמר במערכות מידע (61301)"] == store.courses["61301"].credits
