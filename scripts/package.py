"""Архив с явным списком разрешённых файлов: секреты и окружение не включаются."""
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED

ROOT = Path(__file__).resolve().parents[1]
FILES = ["app.py", "README.md", "ПРОВЕРКА_КОМПЛЕКТА_СДАЧИ.md", "ОТЧЁТ_ПО_ДОМАШНЕМУ_ЗАДАНИЮ.md", "СХЕМА_АГЕНТОВ_И_ПЕРЕДАЧИ_ДАННЫХ.md", "AGENTS.md", ".env.example", ".gitignore", "requirements.txt", "start.ps1"]
FOLDERS = ["school_assistant", "static", "data", "Docs", "tests", "scripts", "reports"]


if __name__ == "__main__":
    output = ROOT / "dist"
    output.mkdir(exist_ok=True)
    paths = [ROOT / f for f in FILES]
    for folder in FOLDERS:
        paths.extend(p for p in (ROOT / folder).rglob("*") if p.is_file()
                     and "__pycache__" not in p.parts and p.suffix not in (".pyc", ".env", ".sqlite3", ".db")
                     and not p.name.endswith((".sqlite3-journal", ".sqlite3-wal", ".sqlite3-shm")))
    with ZipFile(output / "practice-pro.zip", "w", ZIP_DEFLATED) as archive:
        for path in sorted(set(paths)):
            archive.write(path, "practice-pro/"+path.relative_to(ROOT).as_posix())
    print("Готово: dist/practice-pro.zip (без .env, ключей и окружения)")
