"""
עיצוב הממשק: צבעים, כותרת האתר ורכיבי HTML (תיבות, תגיות, טבלאות ומערכת שעות).
אין כאן לוגיקה של רישום, רק תצוגה. אוניברסיטת מאדים היא בדיונית.

שפת הצבעים: כחול = צבע ראשי וקורסי חובה, סגול = קורסי בחירה, אפורים לכל השאר,
וירוק / צהוב / אדום רק למצב (נשמר / שימי לב / אי אפשר), תמיד יחד עם אייקון ומילה.
"""
import base64
import html
import re

from advisor.data_store import DAYS

CSS = """
<style>
@import url('https://fonts.googleapis.com/css2?family=IBM+Plex+Sans+Hebrew:wght@400;500;600;700&display=swap');
:root { --text:#1D2433; --g1:#4A5568; --g2:#606A7B; --g3:#C9D0DB; --g4:#E3E7EE; --g5:#F6F8FC; --head:64px;
  --main:#2F5BD7; --main-d:#2347AE; --main-l:#DCE6FC; --main-0:#F1F5FE; --pur:#6A4FBF; --pur-d:#533A9E; --pur-l:#E9E2FB;
  --ok:#1F7A45; --ok-l:#D8F1E1; --ok-0:#EFFAF3; --warn:#7A5200; --warn-l:#FFE9AE; --warn-0:#FFF8E3;
  --no:#B8283D; --no-l:#F9D0D6; --no-0:#FDF0F2; }
.stApp, .stApp button, .stApp input, .stApp textarea, .stApp p, .stApp li, .stApp h1, .stApp h2, .stApp h3, .stApp label,
.stApp [data-baseweb] { font-family: 'IBM Plex Sans Hebrew', Arial, sans-serif; }
.stApp { background: var(--g5); color: var(--text); }
.stApp, [data-testid="stSidebar"], .stMarkdown, .stAlert, [data-testid="stExpander"], .stTabs, .stButton, .stSelectbox,
[data-testid="stMain"], [data-testid="stHeading"], [data-testid="stMarkdownContainer"], [data-testid="stCaptionContainer"],
h1, h2, h3, h4, h5, p, li { direction: rtl; text-align: right; }
code, pre { direction: ltr; text-align: left; }

/* כותרת האתר: שורה לבנה אחת, קבועה למעלה */
.u-head { position: fixed; inset: 0 0 auto 0; height: var(--head); z-index: 999980; background: #fff;
  border-bottom: 1px solid var(--g4); direction: rtl; display: flex; align-items: center; gap: 28px; padding: 0 28px; box-sizing: border-box; }
.u-brand { display: flex; align-items: center; gap: 12px; font-size: 19px; font-weight: 700; white-space: nowrap; }
.u-brand img { width: 40px; height: 40px; }
.u-nav { display: flex; align-self: stretch; font-size: 16px; flex: 1; overflow: hidden; }
.u-nav span { display: flex; align-items: center; padding: 3px 12px 0; border-bottom: 3px solid transparent; color: var(--g1); white-space: nowrap; }
.u-nav .on { color: var(--main); font-weight: 600; border-color: var(--main); }
.u-user { font-size: 16px; color: var(--g1); white-space: nowrap; }
[data-testid="stToolbarActions"], [data-testid="stMainMenu"], [data-testid="stAppDeployButton"], [data-testid="stDecoration"] { display: none !important; }
[data-testid="stHeader"] { background: transparent; top: var(--head); pointer-events: none; }
[data-testid="stHeader"] button { pointer-events: auto; }
[data-testid="stSidebar"] { top: var(--head); height: calc(100vh - var(--head)) !important; background: #fff; border-inline-start: 0; border-inline-end: 1px solid var(--g4); }
[data-testid="stSidebar"][aria-expanded="false"], [data-testid="stSidebar"][data-collapsed="true"] { display: none; }      /* ב-RTL הסרגל הסגור נשאר גלוי בטלפון */
[data-testid="stSidebarHeader"] { height: 36px; min-height: 0; padding-block: 0; }
[data-testid="stMainBlockContainer"] { padding-top: calc(var(--head) + 12px); max-width: 1080px; }

/* רכיבים של Streamlit */
.stButton button, .stDownloadButton button { min-height: 46px; border-radius: 8px; border: 1px solid var(--g3); background: #fff; color: var(--text); }
.stButton button p, .stDownloadButton button p { font-size: 16px; font-weight: 600; }
.stButton button:hover, .stDownloadButton button:hover { border-color: var(--main); color: var(--main-d); }
.stApp button:focus-visible { outline: 3px solid #8FAEF5; outline-offset: 2px; }
[class*="st-key-ex_"] button { background: var(--main-0); border-color: var(--main-l); color: var(--main-d); min-height: 64px; padding: 12px 18px; }
[class*="st-key-ex_"] button > div { width: 100%; justify-content: flex-start; }
[class*="st-key-ex_"] button p { font-size: 17px; font-weight: 500; text-align: right; white-space: normal; }
[class*="st-key-ex_"] .stMarkdownEllipsis { white-space: normal; overflow: visible; }
.st-key-approve button, .st-key-approve button:hover { background: var(--ok); border-color: var(--ok); color: #fff; min-height: 50px; }
.st-key-approve button:hover { background: #185F36; }
.st-key-approve button p { color: #fff; }
.st-key-cancel button { min-height: 50px; }
.st-key-pending, .st-key-opening, .st-key-choices { background: #fff; border: 1px solid var(--g4); border-radius: 12px; padding: 24px; }
[class*="st-key-sched_"], [class*="st-key-reg_"] { background: #fff; border: 1px solid var(--g4); border-radius: 12px; padding: 18px 20px; }
.stTabs [role="tab"] { min-height: 44px; padding: 0 14px; display: flex; align-items: center; }
.stTabs [role="tab"] p { font-size: 17px; font-weight: 600; }
[class*="st-key-sched_"] [role="tab"] { border-radius: 8px; }
[class*="st-key-sched_"] [role="tab"][aria-selected="true"] { background: var(--main-l); }
[class*="st-key-sched_"] .react-aria-SelectionIndicator, [class*="st-key-sched_"] [data-baseweb="tab-highlight"],
[class*="st-key-sched_"] [data-baseweb="tab-border"] { display: none; }
[class*="st-key-sched_"] [role="tablist"], [class*="st-key-sched_"] .stTabs > div { border-bottom: 0; box-shadow: none; }
[data-testid="stChatInput"] > div { border: 1px solid #8792A3; border-radius: 8px; background: #fff; }
[data-testid="stChatInput"] textarea { direction: rtl; text-align: right; font-size: 17px; }
[data-testid="stExpander"] details { background: #fff; border-color: var(--g4); border-radius: 10px; }
[data-testid="stMain"] .stMarkdown p, [data-testid="stMain"] .stMarkdown li { font-size: 17px; line-height: 1.6; }

/* רכיבי HTML שלנו */
.u { direction: rtl; text-align: right; color: var(--text); font-family: 'IBM Plex Sans Hebrew', Arial, sans-serif; line-height: 1.5; }
[data-testid="stMarkdownContainer"]:has(> .u) { margin-bottom: 0; }
.stApp h1.u-h1 { font-size: 28px; font-weight: 700; line-height: 1.25; margin: 0; padding: 0; letter-spacing: 0; }
.u-sub { font-size: 18px; color: var(--g1); margin-top: 8px; }
.u-row { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 8px 20px; }
.u-ask { display: inline-block; background: var(--main); color: #fff; border-radius: 12px; padding: 11px 18px; font-size: 17px; font-weight: 500; overflow-wrap: anywhere; }
.u-pill { display: inline-block; font-size: 14px; font-weight: 600; line-height: 1.3; padding: 3px 10px; border-radius: 6px; white-space: nowrap; }
.p-main { background: var(--main-l); color: var(--main-d); } .p-pur { background: var(--pur-l); color: var(--pur-d); }
.p-ok { background: var(--ok-l); color: #155C33; } .p-warn { background: var(--warn-l); color: #5E3F00; }
.p-no { background: var(--no-l); color: #8E1B2D; } .p-gray { background: var(--g4); color: var(--g1); }
.u-note { display: flex; gap: 12px; align-items: flex-start; border: 1px solid; border-radius: 10px; padding: 12px 16px; font-size: 16px; }
.u-note i { flex: none; width: 24px; height: 24px; background: currentColor; -webkit-mask: var(--ic) center/24px no-repeat; mask: var(--ic) center/24px no-repeat; }
.u-note > b { flex: none; } .u-note div { color: var(--text); }
.n-error { background: var(--no-0); border-color: var(--no-l); color: var(--no); }
.n-warning { background: var(--warn-0); border-color: var(--warn-l); color: var(--warn); }
.n-info { background: var(--main-0); border-color: var(--main-l); color: var(--main-d); }
.n-ok { background: var(--ok-0); border-color: var(--ok-l); color: var(--ok); }
.u-stats { display: flex; flex-wrap: wrap; gap: 4px 22px; font-size: 16px; color: var(--g1); }
.u-stats b { font-size: 20px; color: var(--text); }
.u-scroll { overflow-x: auto; }
.u-tt { min-width: 640px; display: grid; column-gap: 6px; }
.u-tt .d { font-size: 16px; font-weight: 600; text-align: center; }
.u-tt .h { font-size: 14px; line-height: 1; color: var(--g2); direction: ltr; text-align: center; }
.u-tt .l { border-top: 1px solid var(--g4); }
.u-tt .f { background: var(--g5); border-radius: 8px; display: flex; align-items: center; justify-content: center; font-size: 16px; color: var(--g2); }
.u-tt .c { margin: 1px 0 3px; border-radius: 8px; padding: 7px 10px; font-size: 14px; line-height: 1.35; background: var(--main-l); }
.u-tt .c.e { background: var(--pur-l); }
.u-tt .c b { display: block; font-size: 16px; font-weight: 600; line-height: 1.25; } .u-tt .c span { display: block; } .u-tt .c .s { color: var(--g1); }
.u-leg { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 12px; }
.stApp .u-tb { width: 100%; margin: 0; border-collapse: collapse; font-size: 16px; background: #fff; }
.u-tb th { font-size: 15px; font-weight: 600; color: var(--g1); background: var(--g5); }
.stApp .u-tb tr:last-child td { border-bottom: 0; }
.u-tb th, .u-tb td { text-align: right; padding: 10px 12px; border: 0; border-bottom: 1px solid var(--g4); vertical-align: top; }
.u-box { border: 1px solid var(--g4); border-radius: 12px; overflow-x: auto; background: #fff; }
.u-side { display: flex; flex-direction: column; gap: 15px; font-size: 16px; }
.stApp .u-side h2 { font-size: 18px; font-weight: 700; margin: 0; padding: 0; } .u-side .big { font-size: 32px; font-weight: 700; line-height: 1; }
.u-bar { height: 8px; border-radius: 4px; background: var(--g4); margin-top: 6px; } .u-bar div { height: 8px; border-radius: 4px; }
@media (max-width: 900px) { .u-nav { display: none; } .u-head { justify-content: space-between; padding: 0 16px; } }
</style>"""


def _svg(body, extra=""):
    raw = f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" {extra}>{body}</svg>'
    return "data:image/svg+xml;base64," + base64.b64encode(raw.encode()).decode()


LOGO = _svg('<circle cx="12" cy="12" r="12" fill="#2F5BD7"/><circle cx="12" cy="12" r="4.5" fill="#fff"/>'
            '<ellipse cx="12" cy="12" rx="8.2" ry="2.6" transform="rotate(-20 12 12)" fill="none" stroke="#fff" stroke-width="1.1"/>')
_LINE = 'fill="none" stroke="#000" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"'
ICONS = {
    "error": _svg('<circle cx="12" cy="12" r="9"/><path d="M9 9l6 6M15 9l-6 6"/>', _LINE),
    "warning": _svg('<path d="M12 3 22 20H2Z"/><path d="M12 10v4M12 16.8v.4"/>', _LINE),
    "info": _svg('<circle cx="12" cy="12" r="9"/><path d="M12 11v5M12 7.6v.4"/>', _LINE),
    "ok": _svg('<circle cx="12" cy="12" r="9"/><path d="M8 12.5l2.7 2.7 5.3-5.8"/>', _LINE),
}
ICON_CSS = "<style>" + "".join(f'.n-{k} i {{ --ic: url("{v}"); }}' for k, v in ICONS.items()) + "</style>"


def ltr(text):
    """עוטף קוד כמו 61202-11 כך שלא יתהפך בתוך טקסט בעברית (היה מוצג 11-61202)."""
    return f"\u2066{text}\u2069"


def rich(text):
    """טקסט רגיל ל-HTML בטוח, עם **הדגשה** בלבד."""
    return re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", html.escape(text or "", quote=False)).replace("\n", "<br>")


def header(user):
    # פריטי התפריט הם תפאורה של האתר הבדיוני. הניווט עצמו הוא בלשוניות מתחת.
    nav = "".join(f"<span>{n}</span>" for n in ("ראשי", "סטודנטים", "אזור אישי", "Moodle"))
    return (f'<div class="u u-head"><div class="u-brand"><img src="{LOGO}" alt="">אוניברסיטת מאדים</div>'
            f'<div class="u-nav" aria-hidden="true">{nav}<span class="on">ייעוץ לרישום</span></div>'
            f'<div class="u-user">{html.escape(user)}</div></div>')


def pill(text, kind="gray"):
    return f'<span class="u-pill p-{kind}">{html.escape(text)}</span>'


def title(text, badge="", sub=""):
    return (f'<div class="u"><div class="u-row"><h1 class="u-h1">{html.escape(text)}</h1>{badge}</div>'
            + (f'<div class="u-sub">{html.escape(sub)}</div>' if sub else "") + "</div>")


def question(text):
    return f'<div class="u"><div class="u-ask">{rich(text)}</div></div>'


def note(level, text):
    label = {"warning": "שימי לב:", "info": "לידיעתך:"}.get(level, "")
    return f'<div class="u u-note n-{level}"><i></i>{f"<b>{label}</b>" if label else ""}<div>{rich(text)}</div></div>'


def stats(pairs):
    return '<div class="u u-stats">' + "".join(f"<span><b>{v}</b> {html.escape(k)}</span>" for k, v in pairs) + "</div>"


def table(rows):
    """rows: רשימת מילונים עם אותן עמודות. ערך שהוא tuple הוא (טקסט, סוג תגית). העמודה הראשונה מימין."""
    if not rows:
        return ""
    def cell(v):
        return pill(*v) if isinstance(v, tuple) else rich(str(v))
    head = "".join(f"<th>{html.escape(k)}</th>" for k in rows[0])
    body = "".join("<tr>" + "".join(f"<td>{cell(v)}</td>" for v in r.values()) + "</tr>" for r in rows)
    return f'<div class="u u-box"><table class="u-tb"><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>'


def bar(name, value, share, color):
    pct = round(100 * max(0, min(1, share)))
    return (f'<div><div class="u-row"><span>{html.escape(name)}</span><b>{html.escape(value)}</b></div>'
            f'<div class="u-bar"><div style="width:{pct}%;background:{color}"></div></div></div>')


def progress(prog, track):
    colors = ["#6A4FBF", "#4A5568"]
    bars = [bar("קורסי חובה", f"{prog['mandatory_completed']} מתוך {prog['mandatory_total']}",
                prog["mandatory_completed"] / prog["mandatory_total"], "#2F5BD7")]
    for color, (cat, e) in zip(colors, prog["electives"].items()):
        done = e["completed"] >= e["required"]
        bars.append(bar(cat, "הושלמה" if done else f"{e['completed']} מתוך {e['required']} נ\"ז",
                        e["completed"] / e["required"] if e["required"] else 1, "#1F7A45" if done else color))
    return (f'<div class="u u-side"><h2>ההתקדמות שלי</h2><div><span class="big">{prog["credits_completed"]}</span> '
            f'נקודות זכות הושלמו</div><div style="color:#4A5568">התמחות: {html.escape(track or "עוד לא נבחרה")}</div>'
            + "".join(bars) + "</div>")


def timetable(sections, elective_ids=()):
    """מערכת שעות לפי ימים. כחול = קורס חובה, סגול = קורס בחירה, ויום בלי שיעורים מסומן כיום חופשי."""
    if not sections:
        return ""
    used = {DAYS.index(s["day"]) for s in sections}
    days = sorted(used | set(range(5)))
    start = min(int(s["time"][:2]) for s in sections)
    end = max(int(s["time"][6:8]) for s in sections)
    start, end = min(start, 9), max(end, 16)
    n = end - start
    out = [f'<div class="u u-scroll"><div class="u-tt" style="grid-template-columns:56px repeat({len(days)},minmax(0,1fr));'
           f'grid-template-rows:34px repeat({n},minmax(46px,auto))">']
    out += [f'<div class="h" style="grid-area:{h - start + 2}/1">{h:02d}:00</div>' for h in range(start, end)]
    for col, d in enumerate(days, 2):
        out.append(f'<div class="d" style="grid-area:1/{col}">{DAYS[d]}</div>')
        if d not in used:
            out.append(f'<div class="f" style="grid-area:2/{col}/{n + 2}/{col + 1}">יום חופשי</div>')
            continue
        out += [f'<div class="l" style="grid-area:{r}/{col}"></div>' for r in range(2, n + 2)]
        for s in sorted((s for s in sections if DAYS.index(s["day"]) == d), key=lambda s: s["time"]):
            a, b = int(s["time"][:2]), int(s["time"][6:8])
            out.append(f'<div class="c{" e" if s["course_id"] in elective_ids else ""}" '
                       f'style="grid-area:{a - start + 2}/{col}/{b - start + 2}/{col + 1}"><b>{html.escape(s["course_name"])}</b>'
                       f'<span>{a:02d}:00 עד {b:02d}:00</span><span class="s">{html.escape(s["kind"])}, {ltr(s["section_id"])}</span>'
                       f'<span class="s">{html.escape(s["lecturer"])}</span></div>')
    kinds = {s["course_id"] in elective_ids for s in sections}
    legend = (pill("קורס חובה", "main") if False in kinds else "") + (pill("קורס בחירה", "pur") if True in kinds else "")
    return "".join(out) + f'</div><div class="u-leg">{legend}</div></div>'
