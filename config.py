"""
הגדרת ספקים ומודלים. החלפת מודל היא שינוי כאן בלבד, בלי לגעת בקוד הסוכן.

כל הספקים כאן תואמים ל-API של OpenAI (chat completions + tools), ולכן אותו קוד עובד מול כולם.
המפתחות נקראים ממשתני סביבה (.env במחשב, Secrets ב-Streamlit Cloud) ולעולם לא נכתבים בקוד.

חשוב: השכבות החינמיות ושמות המודלים משתנים. לפני ההרצה בודקים בעמוד המודלים וה-Rate limits
של הספק, ורושמים בדוח את תאריך הבדיקה.
  Groq:        https://console.groq.com/docs/models   (נבדק: 16.12.2026)
  OpenRouter:  https://openrouter.ai/models?q=free     (לבחור מודל :free שתומך ב-tools)
"""
try:  # טוען את .env במחשב המקומי, אם הקובץ קיים
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

PROVIDERS = {
    "groq": {"base_url": "https://api.groq.com/openai/v1", "key_env": "GROQ_API_KEY"},
    "openrouter": {"base_url": "https://openrouter.ai/api/v1", "key_env": "OPENROUTER_API_KEY"},
    "nvidia": {"base_url": "https://integrate.api.nvidia.com/v1", "key_env": "NVIDIA_API_KEY"},
}

# המודלים שמשווים ביניהם. השם הראשון הוא ברירת המחדל באפליקציה.
MODELS = {
    "GPT-OSS 120B (Groq)": {"provider": "groq", "model": "openai/gpt-oss-120b"},
    "Llama 3.3 70B (Groq)": {"provider": "groq", "model": "llama-3.3-70b-versatile"},
    "GPT-OSS 20B (Groq)": {"provider": "groq", "model": "openai/gpt-oss-20b"},
    # דוגמה לספק שני - להחליף במזהה של מודל חינמי שבדקתם שתומך ב-tool calling:
    # "Free model (OpenRouter)": {"provider": "openrouter", "model": "<model-id>:free"},
}

AGENT_SETTINGS = {
    "temperature": 0.0,      # עקביות חשובה יותר מיצירתיות
    "max_steps": 12,         # מקסימום קריאות למודל בתור אחד של שיחה
    "max_retries": 3,        # ניסיונות חוזרים בשגיאת 429
    "request_timeout": 60,
}
