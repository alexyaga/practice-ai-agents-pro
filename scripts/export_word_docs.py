"""Экспорт учебных источников в Word. Для этого отдельного скрипта нужен python-docx."""
import json
from pathlib import Path

from docx import Document
from docx.oxml.ns import qn
from docx.shared import Inches, Pt, RGBColor

ROOT = Path(__file__).resolve().parents[1]
NAMES = {
    "program": "01_Программа_и_правила_курса.docx",
    "contract": "02_Личный_договор_УЦ-2026-014.docx",
    "addendum": "03_Дополнение_1_три_консультации.docx",
    "cancelled": "04_ТЕСТ_Дополнение_отмена_консультаций.docx",
    "registry": "05_ТЕСТ_Реестр_отсутствующее_дополнение.docx",
}
TITLES = {
    "program": "Программа и правила курса",
    "contract": "Личный договор УЦ-2026-014",
    "addendum": "Дополнение №1 к договору",
    "cancelled": "Тестовое дополнение №1",
    "registry": "Тестовый реестр документов",
}


def export():
    sources = json.loads((ROOT / "data/documents.json").read_text(encoding="utf-8"))
    destination = ROOT / "Docs"
    destination.mkdir(exist_ok=True)
    for source in sources:
        doc = Document()
        section = doc.sections[0]
        section.page_width, section.page_height = Inches(8.5), Inches(11)
        section.top_margin = section.bottom_margin = Inches(1)
        section.left_margin = section.right_margin = Inches(1)
        for name in ("Normal", "Title", "Heading 1", "Header", "Footer"):
            style = doc.styles[name]
            style.font.name = "Times New Roman"
            style.font.color.rgb = RGBColor(0, 0, 0)
            style.font.size = Pt(12)
            fonts = style.element.get_or_add_rPr().get_or_add_rFonts()
            for attr in ("ascii", "hAnsi", "eastAsia", "cs"):
                fonts.set(qn("w:" + attr), "Times New Roman")
            for attr in ("asciiTheme", "hAnsiTheme", "eastAsiaTheme", "cstheme"):
                fonts.attrib.pop(qn("w:" + attr), None)
            style.paragraph_format.line_spacing = 1.1
            style.paragraph_format.space_before = Pt(0)
            style.paragraph_format.space_after = Pt(6)
        title = doc.styles["Title"]
        title.font.size = Pt(18)
        title.paragraph_format.keep_with_next = True
        for border in title.element.xpath("./w:pPr/w:pBdr/w:bottom"):
            border.set(qn("w:val"), "nil")
        doc.core_properties.author = "Учебный центр «Практика»"
        doc.core_properties.title = source["title"]
        doc.core_properties.subject = "Программа курса и условия обучения"
        doc.add_paragraph(TITLES[source["id"]], style="Title")
        if source["title"] != TITLES[source["id"]]:
            subtitle = doc.add_paragraph(source["title"])
            subtitle.paragraph_format.space_after = Pt(12)
            subtitle.runs[0].bold = True
        doc.add_paragraph("Учебный центр «Практика»")
        access = "Открытый источник" if source["access"] == "open" else "Закрытый источник"
        doc.add_paragraph(f"{access}. Версия: {source['version']}. Идентификатор: {source['id']}.")
        if source["id"] == "cancelled":
            note = "ТЕСТОВЫЙ ОТРИЦАТЕЛЬНЫЙ СЦЕНАРИЙ. Этот вариант заменяет основное дополнение №1 только в тесте; одновременно они не применяются."
        elif source["id"] == "registry":
            note = "ТЕСТОВЫЙ СЦЕНАРИЙ «НЕДОСТАТОЧНО ДАННЫХ». Реестр фиксирует отсутствие документа и не заменяет текст дополнения."
        else:
            note = None
        if note:
            p = doc.add_paragraph()
            p.add_run(note).bold = True
        for number, text in source["sections"].items():
            p = doc.add_paragraph()
            p.paragraph_format.space_before = Pt(6)
            p.paragraph_format.widow_control = True
            p.paragraph_format.keep_together = True
            p.add_run(f"{number}. ").bold = True
            p.add_run(text)
        footer = section.footer.paragraphs[0]
        footer.text = "Учебный центр «Практика»"
        footer.runs[0].font.size = Pt(10)
        output = destination / NAMES[source["id"]]
        doc.save(output)
        # Сверяем каждый исходный пункт без изменения формулировок.
        saved = Document(output)
        paragraphs = [p.text for p in saved.paragraphs]
        for number, text in source["sections"].items():
            assert f"{number}. {text}" in paragraphs
        print(output.name)


if __name__ == "__main__":
    export()
