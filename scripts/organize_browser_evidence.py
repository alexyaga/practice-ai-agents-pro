"""Organize actual UI downloads; never generate requests or simulated chat results."""
import html
import json
import re
import shutil
import struct
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPORTS = ROOT / "reports"
MANUAL = REPORTS / "manual"
CASE_DIRS = ['01_Публичный_вопрос', '02_Положительный_исход', '03_Личный_вопрос', '04_Смешанный_вопрос', '05_Уточнение_по_дополнению', '06_Продолжение_по_памяти', '07_Отрицательный_исход', '08_Недостаточно_данных', '09_Отказ_от_обработки', '10_Обработчик_недоступен', '11_Обычная_заглушка', '12_Сравнение_контекста']
RAW = MANUAL / "original_downloads"
RAW.mkdir(exist_ok=True)
for path in list(MANUAL.iterdir()):
    if path.is_file() and (path.name.startswith("practice-") or re.match(r"\d\d_dialogue\.", path.name)):
        shutil.move(str(path), str(RAW / path.name))
before = json.loads((RAW / "practice-all-chats.json").read_text(encoding="utf-8-sig"))
after = json.loads((RAW / "practice-all-chats (1).json").read_text(encoding="utf-8-sig"))
assert before["chats"] == after["chats"], "Persistence check failed"
chats = sorted(before["chats"], key=lambda c: c["title"])
assert len(chats) == 12
expected = [(0,1),(1,0),(1,0),(1,1),(2,0),(1,0),(1,0),(1,0),(0,0),(1,0),(1,0),(0,2)]
checks, cards = [], []
esc = html.escape
outcomes = [
    "GPT ответил по открытой программе, заглушка не вызывалась.",
    "После согласия: три консультации по 45 минут, черновик отредактирован и подтверждён.",
    "Внешне общий вопрос направлен на личные источники с согласием.",
    "Открытая часть — GPT; личная часть — после согласия, заглушка Qwen.",
    "Только договор: две консультации. После уточнения и нового согласия: три; черновик пересоздан.",
    "«Тогда составь запрос»: черновик по памяти, повторного вызова заглушки нет.",
    "Альтернативное дополнение отменяет консультации; черновика нет.",
    "Не хватает текста дополнения; черновика нет.",
    "Отказ принят: оба счётчика нулевые, черновика нет.",
    "Имитация недоступности: зависимая задача остановлена, GPT не вызывался.",
    "Обычная заглушка сообщает о неподключённой Qwen; содержательного вывода и черновика нет.",
    "Два реальных ответа GPT: полный и краткий открытый контекст.",
]
for n, (chat, calls, outcome) in enumerate(zip(chats, expected, outcomes), 1):
    s = chat["state"]
    assert chat["title"].startswith(f"ДЗ-{n:02}")
    assert (s["stub_calls"], s["public_calls"]) == calls
    granted, invoked = set(), 0
    for event in s["events"]:
        if event["status"] == "granted":
            granted.update(event["sources"])
        if event["handler"] == "Заглушка Qwen":
            invoked += 1
            assert set(event["sources"]) <= granted
        if event["handler"] == "GPT API":
            assert event["sources"] == ["program"]
    assert invoked == s["stub_calls"]
    if n in (7,8,9,10,11):
        assert not s["draft"] and not s["confirmed"]
    if n in (2,3,4,5,6):
        assert s["conclusion"]["status"] == "positive" and s["conclusion"]["count"] == 3
    if n == 2:
        assert s["confirmed"] and "Функции в Python" in s["draft"]
    if n == 5:
        assert any("включены 2" in m["text"] for m in s["messages"])
        assert sum(e["status"] == "granted" for e in s["events"]) == 2
    case = MANUAL / CASE_DIRS[n - 1]
    case.mkdir(exist_ok=True)
    (case / "dialogue.json").write_text(json.dumps(chat, ensure_ascii=False, indent=2), encoding="utf-8")
    lines = [chat["title"], "Источник: общий JSON, скачанный через интерфейс Chrome.", "Режим: " + s["mode"], ""]
    for m in s["messages"]:
        lines += [("КЛИЕНТ" if m["role"] == "user" else "ПРИЛОЖЕНИЕ") + ":", m["text"], ""]
    lines += ["ПОЛНЫЙ ЖУРНАЛ ВЫПОЛНЕНИЯ:"]
    lines += [json.dumps(e, ensure_ascii=False) for e in s["events"]]
    lines += [f"Вызовы заглушки: {s['stub_calls']}; GPT API: {s['public_calls']}", f"Черновик подтверждён: {s['confirmed']}"]
    if s["draft"]:
        lines += ["ТЕКУЩИЙ ЧЕРНОВИК:", s["draft"]]
    if s["comparison"]:
        lines += ["СРАВНЕНИЕ КОНТЕКСТА:", json.dumps(s["comparison"], ensure_ascii=False, indent=2)]
    (case / "dialogue.txt").write_text("\n".join(lines), encoding="utf-8-sig")
    shots = sorted((REPORTS / "screenshots").glob(f"{n:02}_*.jpg"))
    assert shots
    checks.append({"number": n, "title": chat["title"], "passed": True, "stub_calls": calls[0], "gpt_calls": calls[1], "outcome": outcome,
                   "screenshots": [p.relative_to(REPORTS).as_posix() for p in shots]})
    gallery = ''.join(f'<a href="{p.relative_to(REPORTS).as_posix()}" target="_blank"><img loading="lazy" src="{p.relative_to(REPORTS).as_posix()}" alt="{esc(p.stem)}"></a>' for p in shots)
    transcript = ''.join(f'<div class="message {esc(m["role"])}"><strong>{"Клиент" if m["role"]=="user" else "Приложение"}</strong><pre>{esc(m["text"])}</pre></div>' for m in s["messages"])
    if s["comparison"]:
        transcript += ''.join(f'<h3>{esc(r["variant"])}</h3><pre>{esc(r["text"])}</pre>' for r in s["comparison"]["rows"])
    cards.append(f'<section id="case-{n:02}"><h2>{esc(chat["title"])}</h2><p>{esc(outcome)}</p><p class="badge">Пройдено · Заглушка: {calls[0]} · GPT: {calls[1]}</p><p><a href="manual/{CASE_DIRS[n - 1]}/dialogue.txt">Полный TXT</a> · <a href="manual/{CASE_DIRS[n - 1]}/dialogue.json">JSON с состоянием и журналом</a></p>{gallery}<details><summary>Читать полную переписку и ответы</summary>{transcript}<h3>Последовательность ролей</h3><pre>{esc(json.dumps(s["events"],ensure_ascii=False,indent=2))}</pre></details></section>')

rows = chats[-1]["state"]["comparison"]["rows"]
assert len(rows) == 2
for r in rows:
    assert r["real_call"] and r["status"] == "completed"
    assert all(x in r["text"] for x in ("24", "[program:1]", "[program:3]", "не входят", "дополнени"))
all_metrics = [m for c in chats for m in c["state"]["metrics"]] + rows
assert len(all_metrics) == 4 and all(m["real_call"] and m["status"] == "completed" for m in all_metrics)
dimensions = []
for p in (REPORTS / "screenshots").glob("*.jpg"):
    raw = p.read_bytes()
    assert raw[:2] == b'\xff\xd8'
    offset = 2
    while offset < len(raw):
        assert raw[offset] == 255
        marker = raw[offset + 1]
        length = int.from_bytes(raw[offset + 2:offset + 4], 'big')
        if marker in (0xC0, 0xC1, 0xC2):
            height, width = struct.unpack('>HH', raw[offset + 5:offset + 9])
            break
        offset += length + 2
    else:
        raise ValueError(f'No JPEG dimensions: {p}')
    assert (width, height) == (1600, 900), (p.name, width, height)
    dimensions.append({"file": p.name, "width": width, "height": height})
validation = {"date": "2026-12-11", "browser": "Chrome fullscreen, 1600x900", "cases": checks,
              "restart": {"equal_chat_records": True, "count": len(chats), "before_export": before["exported_at"], "after_export": after["exported_at"], "computer_reboot_performed": False},
              "real_gpt_calls": len(all_metrics), "metrics": all_metrics, "comparison": rows, "screenshots": dimensions,
              "quality_review": "Both comparison answers preserve 24 lessons, 12 assignments, project, 12 weeks; personal consultations excluded from general course and depend on contract/addenda; references program:1 and program:3 verified against JSON and visible browser answers."}
(REPORTS / "validation" / "Результаты_проверок_в_браузере.json").write_text(json.dumps(validation, ensure_ascii=False, indent=2), encoding="utf-8")
table = '<table><tr><th>Вариант</th><th>Символы</th><th>Время, мс</th><th>Вход / выход, токены</th></tr>' + ''.join(f'<tr><td>{esc(r["variant"])}</td><td>{r["context_chars"]}</td><td>{r["elapsed_ms"]}</td><td>{r["input_tokens"]} / {r["output_tokens"]}</td></tr>' for r in rows) + '</table>'
nav = ''.join(f'<a href="#case-{n:02}">{n:02}</a>' for n in range(1,13))
document = '''<!doctype html><html lang="ru"><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>Практика — отчёт по ДЗ Pro</title><style>
*{box-sizing:border-box}body{margin:0;background:#f3f6fb;color:#183047;font:17px/1.6 system-ui,sans-serif}main{max-width:1280px;margin:auto;padding:36px 28px}h1{font-size:38px;line-height:1.2}h2{font-size:25px}a{color:#244fc1}header,section{background:white;border:1px solid #dce4ef;border-radius:16px;padding:28px;margin-bottom:24px}nav{display:flex;gap:12px;flex-wrap:wrap}nav a{padding:7px 12px;background:#edf2ff;border-radius:8px}img{display:block;width:100%;height:auto;margin:18px 0;border:1px solid #dce4ef;border-radius:8px}pre{white-space:pre-wrap;overflow-wrap:anywhere;font:15px/1.6 system-ui,sans-serif}.badge{display:inline-block;background:#e8f6ef;color:#17623c;border-radius:7px;padding:5px 12px}summary{cursor:pointer;color:#244fc1}table{width:100%;border-collapse:collapse}th,td{text-align:left;padding:12px;border-bottom:1px solid #dce4ef}.message{padding:12px 18px;margin:12px 0;background:#f5f7fb;border-left:3px solid #c5d3ec}.user{background:#edf3ff}section{scroll-margin:20px}@media print{details{display:block}section{break-inside:avoid}nav{display:none}}
</style><main><header><p>УЧЕБНЫЙ ЦЕНТР «ПРАКТИКА» · 11.12.2026</p><h1>Проверка домашнего задания Pro</h1><p>12 сценариев выполнены через интерфейс полноэкранного Chrome. Четыре реальных вызова GPT через API; закрытая ветка — явно обозначенная заглушка Qwen. Настоящая Qwen не подключалась.</p><p>Снимки 1600 × 900: нажмите на изображение, чтобы открыть оригинал. Ниже — полные диалоги, журналы и состояние каждого сценария.</p><nav>''' + nav + '''</nav><h2>Сравнение контекста</h2>''' + table + '''<p>Оба ответа сохраняют 24 занятия, 12 заданий, итоговый проект, 12 недель и правило о личных консультациях со ссылками [program:1], [program:3]. Входных токенов на 89,6% меньше. Один прогон на вариант; скорость не является статистической оценкой. Стоимость не вычислялась.</p><h2>Сохранение после перезапуска</h2><p>Сервер остановлен и запущен повторно; страница обновлена. Общие экспорты до и после содержат идентичные записи всех 12 чатов, включая сообщения, режимы, результаты, согласия, черновики, журналы и счётчики. Компьютер не перезагружался.</p><p><a href="manual/original_downloads/practice-all-chats.json">Исходный экспорт до перезапуска</a> · <a href="manual/original_downloads/practice-all-chats%20(1).json">После перезапуска</a> · <a href="validation/Результаты_проверок_в_браузере.json">Проверка результатов</a></p></header>''' + ''.join(cards) + '''<section><h2>После перезапуска</h2><img src="screenshots/13_after_restart.jpg" alt="История после перезапуска"><p>История доступна по cookie того же браузера. SQLite хранится на диске в runtime/chats.sqlite3; база и ключ API в сдаваемый архив не включены. В архиве сохранены экспорты учебных чатов.</p></section></main></html>'''
(REPORTS / "Отчёт_со_скриншотами_и_диалогами.html").write_text(document, encoding="utf-8")
print(f"Validated {len(chats)} browser scenarios; {len(all_metrics)} real GPT calls; {len(dimensions)} screenshots; restart states identical.")
