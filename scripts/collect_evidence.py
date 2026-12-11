"""Воспроизводимые полные диалоги. Внешний GPT не подменяется: без ключа вызовов нет."""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from school_assistant.core import Assistant


def collect():
    app = Assistant()
    cases = []

    def run(title, mode, turns):
        s = app.new_session()
        for operation, argument in turns:
            if operation == "say":
                app.chat(s, argument, mode=mode)
            elif operation == "consent":
                app.consent(s, argument)
            elif operation == "confirm":
                app.confirm(s)
        cases.append({"scenario": title, **app.export(s)})

    run("Положительный результат и подтверждение", "positive", [
        ("say", "Проверь мой договор с дополнением и, если консультации включены, составь запрос на одну из них"),
        ("consent", True), ("confirm", None)])
    run("Отрицательный результат", "negative", [
        ("say", "Проверь мой договор и, если консультации включены, составь запрос"), ("consent", True)])
    run("Недостаточно данных", "insufficient", [
        ("say", "Проверь мой договор и составь запрос"), ("consent", True)])
    run("Отказ до вызова обработчика", "positive", [
        ("say", "Проверь мой договор и составь запрос"), ("consent", False)])
    run("Отсутствие ответа закрытого обработчика", "timeout", [
        ("say", "Проверь мой договор и составь запрос"), ("consent", True)])
    run("Уточнение в середине поручения", "positive", [
        ("say", "Проверь только договор и, если консультации включены, составь запрос"),
        ("say", "А по дополнению?"), ("consent", True)])
    run("Изменение объёма после первого вывода", "positive", [
        ("say", "Проверь только договор и, если консультации включены, составь запрос"),
        ("consent", True), ("say", "А по дополнению?"), ("consent", True)])
    run("Продолжение по памяти", "positive", [
        ("say", "Есть ли в моём договоре индивидуальные консультации?"),
        ("consent", True), ("say", "Тогда составь запрос")])
    run("Обычный режим без Qwen", "none", [
        ("say", "Проверь мой договор и составь запрос"), ("consent", True)])
    # Публичные запросы здесь намеренно не выполняются: запуск сценариев не расходует API.
    output = ROOT / "reports"
    output.mkdir(exist_ok=True)
    (output / "Диалоги_программных_тестов_заглушки.json").write_text(json.dumps(cases, ensure_ascii=False, indent=2), encoding="utf-8")
    lines = ["ПОЛНЫЕ ДИАЛОГИ PRO", "Все закрытые ответы — заданные тестовые результаты заглушки; Qwen не вызывалась.",
             "Сценарии не вызывают GPT API. Реальные публичные проверки выполняются отдельно."]
    for case in cases:
        lines.extend(["", "="*70, case["scenario"], "="*70])
        for m in case["messages"]:
            lines.extend(["", ("КЛИЕНТ" if m["role"] == "user" else "ПРИЛОЖЕНИЕ")+":", m["text"]])
        lines.extend(["", "ПОЛНЫЙ ЖУРНАЛ:"])
        for e in case["events"]:
            lines.append(json.dumps(e, ensure_ascii=False))
        lines.extend([f"Вызовы заглушки: {case['stub_calls']}; реальные вызовы GPT: {case['public_calls']}",
                      f"Черновик: {'есть' if case['draft'] else 'нет'}; подтверждён: {case['confirmed']}"])
    (output / "Диалоги_программных_тестов_заглушки.txt").write_text("\n".join(lines), encoding="utf-8")
    print(f"Сохранено {len(cases)} полных сценариев в reports/")


if __name__ == "__main__":
    collect()
