"""Check local evidence links and the submission archive without API calls."""
import json
import re
from pathlib import Path
from urllib.parse import unquote
from zipfile import ZipFile

root = Path(__file__).resolve().parents[1]
page = (root / "reports/Отчёт_со_скриншотами_и_диалогами.html").read_text(encoding="utf-8")
links = re.findall(r'(?:href|src)="([^"]+)"', page)
missing = [x for x in links if not x.startswith("#") and not (root / "reports" / unquote(x)).is_file()]
assert not missing, missing
with ZipFile(root / "dist/practice-pro.zip") as archive:
    names = archive.namelist()
    assert archive.testzip() is None
    assert not any("/runtime/" in n or n.endswith(("/.env", ".sqlite3", ".db", ".pyc")) for n in names)
    assert len([n for n in names if "/screenshots/" in n]) == 22
    assert len([n for n in names if n.endswith("/dialogue.txt")]) == 12
    assert len([n for n in names if n.endswith(".docx")]) == 5
    assert "practice-pro/reports/Отчёт_со_скриншотами_и_диалогами.html" in names
    assert "practice-pro/.env.example" in names
    for n in names:
        if n.endswith((".txt", ".json", ".html", ".md", ".py", ".js")):
            assert not re.search(rb"sk-(?:proj-)?[A-Za-z0-9_-]{30,}", archive.read(n)), "Possible secret in archive"
print(json.dumps({"html_links_valid": len(links), "zip_integrity": "passed", "archive_files": len(names),
                  "screenshots": 22, "chat_folders": 12, "word_documents": 5,
                  "runtime_and_env_excluded": True, "secret_pattern_scan": "passed",
                  "archive_mib": round((root / "dist/practice-pro.zip").stat().st_size / 1048576, 2)}, indent=2))
