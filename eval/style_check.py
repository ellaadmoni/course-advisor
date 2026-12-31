"""בדיקת כללי התצוגה והעברית על התשובות שנשמרו ב-eval/results. לא קורא למודל.

  python eval/style_check.py

תשובה תקינה אם היא לא מפרה אף כלל מה-system prompt שאפשר לבדוק בקוד.
ריצה שנעצרה בבקשת רישום בלי טקסט לא נספרת, כי אז האפליקציה מציגה תיבת אישור.
"""
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path.cwd()))
from config import MODELS  # noqa: E402
from eval.run_eval import all_rows  # noqa: E402

HEB = r"\u0590-\u05FF"
RULES = {
    "תשובה ריקה": r"\A\s*\Z",
    "טבלה או HTML": r"\|---|<\w+>",
    "העתקת אזהרה": r"אזהר|שני מבחנים באותו יום",
    "הסבר על הממשק": r"כפתור|[\"“]אשר[\"”]|תיבת|האפליקציה",
    "שם שדה מהקוד": r"\b[a-z]+_[a-z_]+\b",
    "פנייה בזכר": rf"(?<![{HEB}])(?<!המערכת )(אתה|תוכל|בחר|פתח|יכול|תרצה)(?![{HEB}])",
    "מקף ארוך": r"—",
}


def main():
    for model in MODELS:
        rows = [r for r in all_rows(model) if r["answer"].strip() or not r["pending"]]
        bad = {r["id"]: [k for k, p in RULES.items() if re.search(p, r["answer"])] for r in rows}
        bad = {k: v for k, v in bad.items() if v}
        print(f"== {model}: {len(rows) - len(bad)}/{len(rows)}")
        for k, v in bad.items():
            print(f"   {k}: {', '.join(v)}")


if __name__ == "__main__":
    main()
