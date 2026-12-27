import os
import sys
import tempfile
from email.message import EmailMessage
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "agent"))
import mail_assistant as ma

from docx import Document
from openpyxl import Workbook
from reportlab.pdfgen import canvas


with tempfile.TemporaryDirectory(prefix="mail_attachments_test_") as tmp:
    tmp_path = Path(tmp)
    docx_path = tmp_path / "Повестка ЦКР.docx"
    doc = Document()
    doc.add_paragraph("Повестка заседания ЦКР-ТПИ")
    table = doc.add_table(rows=1, cols=2)
    table.rows[0].cells[0].text = "Проект"
    table.rows[0].cells[1].text = "Березовский"
    doc.save(docx_path)

    xlsx_path = tmp_path / "Реестр.xlsx"
    book = Workbook()
    sheet = book.active
    sheet.title = "Проекты"
    sheet.append(["Номер", "Предприятие"])
    sheet.append([114, "Березовский"])
    book.save(xlsx_path)

    pdf_path = tmp_path / "Письмо.pdf"
    pdf = canvas.Canvas(str(pdf_path))
    pdf.drawString(72, 760, "CKR agenda 114")
    pdf.save()

    msg = EmailMessage()
    msg["From"] = "sender@example.com"
    msg["To"] = "owner@yandex.ru"
    msg["Subject"] = "Документы"
    msg["Message-ID"] = "<attachments@example.com>"
    msg.set_content("Во вложении документы.")
    for path in (docx_path, xlsx_path, pdf_path):
        msg.add_attachment(path.read_bytes(), maintype="application", subtype="octet-stream", filename=path.name)

    message, attachments = ma.parse_message(msg.as_bytes(), "INBOX", 1, "1", tmp_path / "stored")
    assert message["subject"] == "Документы" and "Во вложении" in message["body_text"]
    assert len(attachments) == 3
    texts = {item["filename"]: item["extracted_text"] for item in attachments}
    assert "Повестка заседания" in texts["Повестка ЦКР.docx"]
    assert "Березовский" in texts["Повестка ЦКР.docx"]
    assert "114" in texts["Реестр.xlsx"]
    assert "CKR agenda 114" in texts["Письмо.pdf"]
    for item in attachments:
        assert item["path"] and Path(item["path"]).is_file()
        assert Path(item["path"]).stat().st_mode & 0o077 == 0
        assert Path(tmp_path / "stored") in Path(item["path"]).parents

    html_msg = EmailMessage()
    html_msg["From"] = "sender@example.com"
    html_msg["Subject"] = "HTML"
    html_msg.set_content("plain")
    html_msg.add_alternative("<html><style>secret</style><body><p>Первый абзац</p><p>Второй абзац</p></body></html>", subtype="html")
    # text/plain приоритетен и используется штатно.
    parsed, _ = ma.parse_message(html_msg.as_bytes(), "INBOX", 2, "1", tmp_path / "stored")
    assert "Первый абзац" not in parsed["body_text"]  # plain alternative — просто «plain».
    assert ma.html_to_text("<p>А</p><style>B</style><p>В</p>") == "А\n\nВ"

print("MAIL ATTACHMENT TESTS PASSED")
