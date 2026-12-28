"""
הרצת סט ההערכה על מודל אחד או יותר.

  python eval/run_eval.py                         # כל המודלים שב-config.MODELS
  python eval/run_eval.py --models "Llama 3.3 70B (Groq)" --sleep 3
  python eval/run_eval.py --limit 5               # ריצת ניסיון קצרה

כל שאלה רצה בשיחה חדשה. פעולת כתיבה לא מתבצעת בהערכה: הסוכן נעצר ב-needs_approval,
ובודקים שהוא ביקש לרשום קבוצות תקינות. התוצאות נשמרות ב-eval/results/.
"""
import argparse
import json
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
        return "שגיאת API"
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


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--models", nargs="*", default=list(MODELS))
    ap.add_argument("--questions", default=str(ROOT / "eval" / "questions.json"))
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--sleep", type=float, default=2.0, help="השהיה בין שאלות, בגלל מגבלת הקצב")
    ap.add_argument("--ids", nargs="*", default=None, help="להריץ רק את השאלות האלה, למשל Q03 Q07")
    args = ap.parse_args()

    questions = json.load(open(args.questions, encoding="utf-8"))
    if args.ids:
        questions = [q for q in questions if q["id"] in set(args.ids)]
    questions = questions[: args.limit]
    RESULTS.mkdir(exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M")

    # עותק זמני של הנתונים, כדי שההערכה לא תשנה את data/
    tmp = Path(tempfile.mkdtemp())
    for f in DATA_DIR.iterdir():
        if f.suffix in (".csv", ".json"):
            shutil.copy(f, tmp / f.name)
    store = Store.load(tmp)

    summary = []
    for model_name in args.models:
        chat = agent.make_chat_fn(model_name)
        out = RESULTS / f"{stamp}_{model_name.replace(' ', '_').replace('(', '').replace(')', '')}.jsonl"
        rows = []
        with open(out, "w", encoding="utf-8") as f:
            for q in questions:
                run = run_question(model_name, q, store, chat)
                ok, fails = is_correct(q, run, store)
                row = {"id": q["id"], "type": q["type"], "correct": ok, "fails": fails,
                       "failure_kind": None if ok else failure_kind(q, run, fails),
                       "requests": run["requests"], "seconds": run["seconds"],
                       "rate_limited": run["rate_limited"], "question": q["question"],
                       "answer": run["answer"], "tools": [s["tool"] for s in run["steps"]],
                       "error": run.get("error")}
                rows.append(row)
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
                print(f"[{model_name}] {q['id']}: {'✓' if ok else '✗'} {'; '.join(fails)}")
                time.sleep(args.sleep)
        k, n = sum(r["correct"] for r in rows), len(rows)
        lo, hi = wilson(k, n)
        by_type = {t: f"{sum(r['correct'] for r in rows if r['type'] == t)}/"
                      f"{sum(1 for r in rows if r['type'] == t)}"
                   for t in ("regular", "edge", "no_answer")}
        reqs = sum(r["requests"] for r in rows)
        secs = sum(r["seconds"] for r in rows)
        summary.append({"model": model_name, "k": k, "n": n, "p_hat": round(k / n, 3),
                        "wilson_lo": round(lo, 3), "wilson_hi": round(hi, 3), **by_type,
                        "total_requests": reqs, "avg_requests_per_run": round(reqs / n, 2),
                        "avg_seconds_per_run": round(secs / n, 1),
                        "rate_limited_runs": sum(1 for r in rows if r["rate_limited"]),
                        "results_file": out.name})
        print(f"== {model_name}: {k}/{n}  Wilson 95% [{lo:.2f}, {hi:.2f}]  requests={reqs}")

    with open(RESULTS / f"{stamp}_summary.json", "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)
    shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
