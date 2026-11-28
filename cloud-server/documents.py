"""
Create (and lightly edit) Word, PDF, and Excel documents — written by
DeepSeek, delivered straight to the phone over the existing socket
connection. This runs entirely on the cloud server, not the laptop, so it
works even with the laptop fully shut down.

Honest scope: "edit" here means asking Jarvis to revise something HE just
created in this session (stored in memory, per device) — not opening and
editing an arbitrary file that's already sitting on your phone. Editing a
real existing file would need the phone to upload it first, which isn't
built. Ask to create something new, then ask for changes, and it'll work.
"""
import io
import csv

from docx import Document
from fpdf import FPDF
import openpyxl

# Keyed by source ("phone", "web-portal", etc.) so each device's last
# document is tracked separately. Lost on server restart — genuinely a
# session-scoped feature, not permanent storage.
_last_document: dict[str, dict] = {}


def remember_last(source: str, doc_type: str, title: str, content: str):
    _last_document[source] = {"doc_type": doc_type, "title": title, "content": content}


def get_last(source: str) -> dict | None:
    return _last_document.get(source)


def create_word_bytes(title: str, content: str) -> bytes:
    doc = Document()
    doc.add_heading(title, level=1)
    for paragraph in content.split("\n\n"):
        if paragraph.strip():
            doc.add_paragraph(paragraph.strip())
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def create_pdf_bytes(title: str, content: str) -> bytes:
    pdf = FPDF()
    pdf.add_page()
    pdf.set_font("Helvetica", "B", 16)
    pdf.multi_cell(0, 10, title)
    pdf.ln(4)
    pdf.set_font("Helvetica", "", 12)
    for line in content.split("\n"):
        pdf.multi_cell(0, 8, line)
    output = pdf.output(dest="S")
    return bytes(output) if isinstance(output, bytearray) else output.encode("latin-1")


def create_excel_bytes(title: str, csv_text: str) -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = title[:31] or "Sheet1"  # Excel sheet names cap at 31 chars
    for row in csv.reader(io.StringIO(csv_text)):
        ws.append(row)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


EXTENSIONS = {"word": "docx", "pdf": "pdf", "excel": "xlsx"}
EXTENSIONS["docx"] = "docx"
EXTENSIONS["doc"] = "docx"


def build_file(doc_type: str, title: str, content: str) -> tuple[bytes, str]:
    """Returns (file_bytes, filename) for whichever type was asked for."""
    ext = EXTENSIONS.get(doc_type.lower(), "docx")
    safe_title = "".join(c for c in title if c.isalnum() or c in " -_").strip() or "Document"
    filename = f"{safe_title}.{ext}"
    if ext == "pdf":
        return create_pdf_bytes(title, content), filename
    if ext == "xlsx":
        return create_excel_bytes(title, content), filename
    return create_word_bytes(title, content), filename


# --- Reading existing files (new: real edit support, not just "redo what I made") ---

def extract_text(file_bytes: bytes, extension: str) -> str:
    """Pulls plain text out of an existing file so it can be handed to
    DeepSeek for revision. Supports the same three types this project can
    create, plus plain text files."""
    extension = extension.lower().lstrip(".")
    if extension == "docx":
        doc = Document(io.BytesIO(file_bytes))
        return "\n\n".join(p.text for p in doc.paragraphs if p.text.strip())
    if extension == "pdf":
        from pypdf import PdfReader
        reader = PdfReader(io.BytesIO(file_bytes))
        return "\n\n".join(page.extract_text() or "" for page in reader.pages)
    if extension == "xlsx":
        wb = openpyxl.load_workbook(io.BytesIO(file_bytes))
        ws = wb.active
        lines = [",".join(str(c) if c is not None else "" for c in row) for row in ws.iter_rows(values_only=True)]
        return "\n".join(lines)
    if extension in ("txt", "md", "csv"):
        return file_bytes.decode("utf-8", errors="replace")
    raise ValueError(f"Don't know how to read a .{extension} file")


def doc_type_for_extension(extension: str) -> str:
    return {"docx": "word", "doc": "word", "pdf": "pdf", "xlsx": "excel", "xls": "excel"}.get(
        extension.lower().lstrip("."), "word"
    )
