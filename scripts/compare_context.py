"""Два реальных публичных вызова, только при наличии OPENAI_API_KEY."""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from school_assistant.core import Assistant


if __name__ == "__main__":
    app = Assistant()
    if not app.public.configured:
        print("Не выполнено: настройте OPENAI_API_KEY в .env. Реальных вызовов и измерений нет.")
        sys.exit(2)
    session = app.new_session()
    app.compare_context(session)
    output = ROOT / "reports/live-context.json"
    output.parent.mkdir(exist_ok=True)
    output.write_text(json.dumps(session["comparison"], ensure_ascii=False, indent=2), encoding="utf-8")
    print("Результат сохранён: reports/live-context.json")
    if any(row.get("status") != "completed" for row in session["comparison"]["rows"]):
        print("Есть незавершённые вызовы. Проверьте status и text в отчёте.")
        sys.exit(1)
