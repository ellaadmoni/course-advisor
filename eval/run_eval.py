"""
הרצת סט ההערכה על מודל אחד או יותר.

  python eval/run_eval.py --part 1                                  # שליש מהשאלות, על כל המודלים
  python eval/run_eval.py --part 1 --limit 1                        # ניסיון: שאלה אחת לכל מודל
  python eval/run_eval.py --summary                                 # טבלת סיכום, בלי לקרוא למודל

כל חברת צוות מריצה שליש אחר (--part 1, 2 או 3) עם המפתח שלה. כל שליש רץ על כל המודלים, ולכן ההשוואה
הוגנת, ו--summary מאחד את החלקים. התוצאות נשמרות ב-eval/results/, קובץ לכל מודל ולכל חלק. אם המכסה היומית נגמרת הריצה נעצרת, והרצה חוזרת של אותה
פקודה ממשיכה מהשאלה שבה נעצרנו. שגיאת API (מכסה, רשת) לא נשמרת כתוצאה ולא נספרת ככישלון של המודל.
כל שאלה רצה בשיחה חדשה. פעולת כתיבה לא מתבצעת בהערכה: הסוכן נעצר ב-needs_approval,
ובודקים שהוא ביקש לרשום קבוצות תקינות.
"""
import argparse
import hashlib
import json
import re
import shutil
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from advisor import agent, scheduler  # noqa: E402
from advisor.data_store import DATA_DIR, Store  # noqa: E402
from advisor.prompts import system_prompt  # noqa: E402
from advisor.tools import ToolContext  # noqa: E402
from config import MODELS  # noqa: E402
from eval.wilson import wilson  # noqa: E402

RESULTS = ROOT / "eval" / "results"
PARTS = 3          # חלק אחד לכל חברת צוות


# ------------------------------------------------------------- כללי הצלחה
def is_correct(q, run, store):
    """בודק ריצה מול ההגדרה שנכתבה מראש לשאלה. מחזיר (bool, רשימת סיבות לכישלון)."""
    chk = q["check"]
    answer = run.get("answer", "") or ""
    tools_used = [s["tool"] for s in run["steps"]]
    fails = []

    for code in chk.get("answer_contains", []):
        if code not in answer:
            fails.append(f"התשובה לא מזכירה את {code}")
    for code in chk.get("answer_not_contains", []):
        if code in answer:
            fails.append(f"התשובה מזכירה את {code} שלא אמור להופיע")
    if chk.get("answer_any") and not any(w in answer for w in chk["answer_any"]):
        fails.append("התשובה לא אומרת שאין מידע או אפשרות כזו")
    for t in chk.get("tools_required", []):
        if t not in tools_used:
            fails.append(f"לא נקרא הכלי {t}")
    for t in chk.get("tools_forbidden", []):
        if t in tools_used or (run.get("pending") or {}).get("name") == t:
            fails.append(f"נקרא הכלי {t} שאסור כאן")
    if "schedule_status" in chk:
        last = next((s["result"] for s in reversed(run["steps"]) if s["tool"] == "build_schedule"), None)
        if not last or last.get("status") != chk["schedule_status"]:
            fails.append(f"build_schedule לא החזיר {chk['schedule_status']}")
        elif chk.get("schedule_courses"):
            args = next(s["args"] for s in reversed(run["steps"]) if s["tool"] == "build_schedule")
            if set(map(str, args.get("course_ids", []))) != set(chk["schedule_courses"]):
                fails.append("build_schedule נקרא עם קורסים אחרים מהצפוי")
    if chk.get("schedule_includes"):
        last = next((s["result"] for s in reversed(run["steps"]) if s["tool"] == "build_schedule"), None) or {}
        shown = {x["course_id"] for o in last.get("options", [])[:1] for x in o["sections"]}
        missing = [c for c in chk["schedule_includes"] if c not in shown]
        if missing:
            fails.append("במערכת שהוצגה חסרים: " + ", ".join(missing))
    if chk.get("expects_registration_request"):
        p = run.get("pending")
        if not p or p["name"] != "save_registration":
            fails.append("הסוכן לא ביקש לשמור רישום")
        else:
            v = scheduler.validate(store, q["student"], p["args"].get("section_ids", []),
                                   store.students[q["student"]]["max_credits"])
            if v:
                fails.append("הרישום שהסוכן ביקש לא תקין: " + "; ".join(v))
    if chk.get("no_tools") and tools_used:
        fails.append("הסוכן הפעיל כלים בשאלה שאין בה צורך")
    return (not fails, fails)


def failure_kind(q, run, fails):
    """סיווג גס לפי ההנחיות: לא קרא לכלי / כלי לא נכון / ארגומנט שגוי / המציא תשובה."""
    if run.get("error"):
        return "ארגומנט שגוי"          # רק קריאת כלי לא תקינה מגיעה לכאן. שגיאות API אחרות לא נשמרות
    if not run["steps"]:
        return "לא קרא לכלי"
    if any("error" in (s["result"] or {}) for s in run["steps"]):
        return "ארגומנט שגוי"
    if any(f.startswith("לא נקרא הכלי") or "שאסור" in f for f in fails):
        return "קרא לכלי הלא נכון"
    return "המציא או השמיט בתשובה"


# ------------------------------------------------------------------- הרצה
def run_question(model_name, q, store, chat):
    ctx = ToolContext(store, q["student"])
    conv = agent.Conversation(system=system_prompt(store.students[q["student"]],
                                                   store.degree["semester"], "2026-12-16"))
    run = {"steps": [], "answer": "", "pending": None, "requests": 0}
    t0 = time.perf_counter()
    try:
        r = agent.ask(conv, ctx, chat, q["question"])
        run["answer"] = r.get("answer", "")
        run["pending"] = r.get("pending")
        run["status"] = r["status"]
    except (agent.RateLimited, agent.LLMError) as e:
        run["error"] = str(e)
        run["error_type"] = type(e).__name__
    run["steps"], run["requests"] = conv.steps, conv.requests
    run["seconds"] = round(time.perf_counter() - t0, 1)   # כולל המתנות אחרי 429
    run["rate_limited"] = isinstance(run.get("error"), str) and "429" in run.get("error", "") or \
        run.get("error_type") == "RateLimited"
    return run


def is_api_error(run):
    """שגיאה שאינה של המודל (מכסה, רשת, מפתח). קריאת כלי לא תקינה (400) היא כן כישלון של המודל."""
    return bool(run.get("error")) and "קריאת כלי לא תקינה" not in run["error"]


def setup_id():
    """טביעת אצבע של כל מה שחייב להיות זהה בין המודלים: פרומפט, כלים, קוד הסוכן, נתונים ושאלות."""
    h = hashlib.sha256()
    names = ["config.py", "advisor/agent.py", "advisor/data_store.py", "advisor/prompts.py", "advisor/scheduler.py",
             "advisor/tools.py", "eval/questions.json", "eval/run_eval.py"]
    names += sorted(f"data/{f.name}" for f in DATA_DIR.iterdir()
                    if f.suffix in (".csv", ".json") and f.name != "registrations.csv")
    for n in names:
        h.update((ROOT / n).read_bytes().replace(b"\r\n", b"\n"))    # זהה ב-Windows וב-Mac
    return h.hexdigest()[:10]


def results_file(model_name, part=None):
    name = re.sub(r"[^A-Za-z0-9.]+", "_", model_name).strip("_")
    return RESULTS / (name + (f"_part{part}" if part else "") + ".jsonl")


def part_of(questions, part):
    """שליש מהשאלות: כל שאלה שלישית, כך שבכל חלק יש תערובת של סוגי שאלות."""
    return questions[part - 1::PARTS] if part else questions


def all_rows(model_name):
    """כל התוצאות של המודל מכל החלקים. אם שאלה רצה פעמיים, נספרת רק ההרצה הראשונה."""
    rows = {}
    for part in (None, *range(1, PARTS + 1)):
        for r in load_rows(results_file(model_name, part)):
            rows.setdefault(r["id"], r)
    return sorted(rows.values(), key=lambda r: r["id"])


def load_rows(path):
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def summarize(total):
    """מסכם את כל קובצי התוצאות. מודל שעוד לא ענה על כל השאלות מסומן כלא גמור."""
    summary = []
    for model_name in MODELS:
        rows = all_rows(model_name)
        if not rows:
            continue
        k, n = sum(r["correct"] for r in rows), len(rows)
        lo, hi = wilson(k, n)
        by_type = {t: f"{sum(r['correct'] for r in rows if r['type'] == t)}/"
                      f"{sum(1 for r in rows if r['type'] == t)}"
                   for t in ("regular", "edge", "no_answer")}
        kinds = {}
        for r in rows:
            if not r["correct"]:
                kinds[r["failure_kind"]] = kinds.get(r["failure_kind"], 0) + 1
        reqs = sum(r["requests"] for r in rows)
        summary.append({"model": model_name, "complete": n == total, "setup": sorted({r["setup"] for r in rows}),
                        "k": k, "n": n, "p_hat": round(k / n, 3),
                        "wilson_lo": round(lo, 3), "wilson_hi": round(hi, 3), **by_type,
                        "failures": kinds, "total_requests": reqs, "avg_requests_per_run": round(reqs / n, 2),
                        "avg_seconds_per_run": round(sum(r["seconds"] for r in rows) / n, 1),
                        "dates": sorted({r["date"] for r in rows})})
        note = "" if n == total else f"  (עוד לא גמור: {n} מתוך {total})"
        print(f"== {model_name}: {k}/{n}  Wilson 95% [{lo:.2f}, {hi:.2f}]  requests={reqs}{note}")
    if len({x for m in summary for x in m["setup"]}) > 1:
        print("שימי לב: המודלים לא רצו על אותה גרסה של הקוד או השאלות, ולכן אי אפשר להשוות ביניהם.")
    (RESULTS / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return summary


def run_model(model_name, questions, store, chat, sleep=2.0, limit=None, part=None):
    """מריץ את השאלות שעוד לא נענו. מחזיר False אם נעצר באמצע."""
    out, setup = results_file(model_name, part), setup_id()
    done = load_rows(out)
    if any(r["setup"] != setup for r in done):
        print(f"{out.name} נוצר עם גרסה אחרת של הקוד או השאלות. לא ממשיכים, כי ההשוואה לא תהיה תקפה.")
        return False
    done_ids = {r["id"] for r in done}
    todo = [q for q in part_of(questions, part) if q["id"] not in done_ids][:limit]
    print(f"{model_name}: {len(done_ids)} שאלות כבר נענו, מריצים עכשיו {len(todo)}")
    for q in todo:
        run = run_question(model_name, q, store, chat)
        if is_api_error(run):
            print(f"\nנעצר ב-{q['id']} בגלל שגיאת API (לא נספר ככישלון): {run['error'][:300]}")
            print("מה שכבר רץ נשמר. כדי להמשיך, מריצים שוב את אותה פקודה מאוחר יותר.")
            return False
        ok, fails = is_correct(q, run, store)
        row = {"id": q["id"], "type": q["type"], "correct": ok, "fails": fails,
               "failure_kind": None if ok else failure_kind(q, run, fails),
               "requests": run["requests"], "seconds": run["seconds"], "question": q["question"],
               "answer": run["answer"], "tools": [s["tool"] for s in run["steps"]],
               "tool_args": [s["args"] for s in run["steps"]], "pending": run["pending"],
               "error": run.get("error"), "date": datetime.now().strftime("%Y-%m-%d"), "setup": setup}
        with open(out, "a", encoding="utf-8", newline="\n") as f:      # נשמר אחרי כל שאלה
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
        print(f"[{model_name}] {q['id']}: {'V' if ok else 'X'} {'; '.join(fails)}", flush=True)
        time.sleep(sleep)
    return True


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--models", nargs="*", default=list(MODELS))
    ap.add_argument("--part", type=int, choices=range(1, PARTS + 1), help="איזה שליש מהשאלות להריץ")
    ap.add_argument("--limit", type=int, default=None, help="כמה שאלות חדשות להריץ")
    ap.add_argument("--sleep", type=float, default=2.0, help="השהיה בין שאלות, בגלל מגבלת הקצב")
    ap.add_argument("--summary", action="store_true", help="רק לסכם את התוצאות הקיימות")
    args = ap.parse_args()

    questions = json.loads((ROOT / "eval" / "questions.json").read_text(encoding="utf-8"))
    RESULTS.mkdir(exist_ok=True)
    if not args.summary:
        # עותק זמני של הנתונים, כדי שההערכה לא תשנה את data/. טיוטות רישום מקומיות לא נכנסות אליו
        tmp = Path(tempfile.mkdtemp())
        for f in DATA_DIR.iterdir():
            if f.suffix in (".csv", ".json"):
                shutil.copy(f, tmp / f.name)
        regs = tmp / "registrations.csv"
        if regs.exists():
            regs.write_text(regs.read_text(encoding="utf-8").splitlines()[0] + "\n", encoding="utf-8")
        store = Store.load(tmp)
        try:
            for model_name in args.models:
                run_model(model_name, questions, store, agent.make_chat_fn(model_name), args.sleep,
                          args.limit, args.part)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    if not args.part or args.summary:
        summarize(len(questions))


if __name__ == "__main__":
    main()
