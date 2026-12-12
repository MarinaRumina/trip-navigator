"""Читатель входных источников расписания: произвольный текст, `.txt`/`.md`, `.docx`, `.pdf` и публичные ссылки Google Docs / Drive."""

import io
import re
import xml.etree.ElementTree as ET
import zipfile

from app.services.booking_sync_service import (
    MAX_PDF_INLINE_PARSE_BYTES,
    extract_text_from_pdf_bytes,
)
from app.services.osm_poi_fallback import create_ipv4_async_client

GOOGLE_DOC_ID_RE = re.compile(
    r"(?:docs\.google\.com/document/d/|drive\.google\.com/file/d/)([A-Za-z0-9_-]{15,})"
)

WORD_NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


class ScheduleSourceError(ValueError):
    """Человекочитаемая ошибка чтения или доступа к документу расписания (для возврата `HTTP 422`)."""


def extract_text_from_docx_bytes(docx_bytes: bytes, max_chars: int = 24000) -> str:
    """Извлекает все параграфы и ячейки таблиц из `word/document.xml` файла `.docx` через `zipfile` + `ElementTree`."""
    if not docx_bytes:
        raise ScheduleSourceError("Файл .docx пуст.")

    try:
        with zipfile.ZipFile(io.BytesIO(docx_bytes)) as zf:
            if "word/document.xml" not in zf.namelist():
                raise ScheduleSourceError(
                    "Некорректный файл .docx (отсутствует word/document.xml)."
                )
            xml_bytes = zf.read("word/document.xml")
    except zipfile.BadZipFile as exc:
        raise ScheduleSourceError(
            "Не удалось открыть файл .docx (поврежденный архив документа)."
        ) from exc

    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError as exc:
        raise ScheduleSourceError("Ошибка разбора XML внутри файла .docx.") from exc

    body = root.find(f"{WORD_NS}body")
    container = body if body is not None else root

    def _read_paragraph_text(p_elem: ET.Element) -> str:
        chunks: list[str] = []
        for node in p_elem.iter():
            tag = node.tag
            if tag == f"{WORD_NS}t" and node.text:
                chunks.append(node.text)
            elif tag == f"{WORD_NS}tab":
                chunks.append("\t")
            elif tag in (f"{WORD_NS}br", f"{WORD_NS}cr"):
                chunks.append("\n")
        return re.sub(r"[ \t]+", " ", "".join(chunks)).strip()

    lines: list[str] = []
    for child in list(container):
        if child.tag == f"{WORD_NS}p":
            txt = _read_paragraph_text(child)
            if txt:
                lines.append(txt)
        elif child.tag == f"{WORD_NS}tbl":
            for tr in child.findall(f".//{WORD_NS}tr"):
                row_cells: list[str] = []
                for tc in tr.findall(f"./{WORD_NS}tc"):
                    cell_paras = [
                        _read_paragraph_text(p)
                        for p in tc.findall(f".//{WORD_NS}p")
                    ]
                    cell_txt = " ".join(x for x in cell_paras if x).strip()
                    if cell_txt:
                        row_cells.append(cell_txt)
                if row_cells:
                    lines.append(" | ".join(row_cells))

    if not lines:
        # Фоллбэк: собрать все <w:t> на случай нестандартного контейнера
        all_t = [n.text.strip() for n in root.iter(f"{WORD_NS}t") if n.text and n.text.strip()]
        if all_t:
            lines.append(" ".join(all_t))

    joined = "\n".join(lines).strip()
    if not joined:
        raise ScheduleSourceError("В файле .docx не обнаружено текстового содержимого.")
    return joined[:max_chars]


def extract_google_doc_id(raw_url: str) -> str:
    """Извлекает `document_id` из ссылки `docs.google.com/document/d/{ID}/...` или `drive.google.com/file/d/{ID}/...`."""
    clean = (raw_url or "").strip()
    m = GOOGLE_DOC_ID_RE.search(clean)
    if not m:
        raise ScheduleSourceError(
            "Некорректная ссылка Google Docs. Поддерживаются ссылки вида docs.google.com/document/d/{ID}/..."
        )
    return m.group(1)


async def fetch_google_doc_plain_text(doc_url: str, max_chars: int = 24000) -> str:
    """Скачивает текстовую версию публичного документа Google Docs через `/document/d/{ID}/export?format=txt`."""
    doc_id = extract_google_doc_id(doc_url)
    export_url = f"https://docs.google.com/document/d/{doc_id}/export?format=txt"

    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
        )
    }

    try:
        async with create_ipv4_async_client(timeout=12.0) as client:
            resp = await client.get(export_url, headers=headers, follow_redirects=True)
    except Exception as exc:
        raise ScheduleSourceError(
            f"Не удалось подключиться к Google Docs: {exc}"
        ) from exc

    final_url = str(resp.url).lower()
    content_type = str(resp.headers.get("content-type") or "").lower()
    body_text = resp.text or ""

    is_login_html = (
        resp.status_code in (401, 403)
        or "accounts.google.com" in final_url
        or "servicelogin" in final_url
        or ("text/html" in content_type and ("<html" in body_text[:400].lower() or "sign in" in body_text[:1500].lower()))
    )
    if is_login_html:
        raise ScheduleSourceError(
            "Откройте доступ к документу по ссылке (Просмотр для всех, у кого есть ссылка) или загрузите файл с компьютера"
        )

    if resp.status_code == 404:
        raise ScheduleSourceError("Документ Google Docs не найден (HTTP 404). Проверьте ссылку.")
    if resp.status_code >= 400:
        raise ScheduleSourceError(
            f"Google Docs отклонил экспорт текста (HTTP {resp.status_code}). Откройте доступ по ссылке или загрузите файл."
        )

    cleaned = body_text.lstrip("\ufeff").strip()
    if not cleaned:
        raise ScheduleSourceError("Документ Google Docs пуст.")
    return cleaned[:max_chars]


IMAGE_EXT_MIME: dict[str, str] = {
    "png": "image/png",
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "webp": "image/webp",
    "gif": "image/gif",
}


def _detect_image_mime(file_bytes: bytes, ext: str, content_type: str | None) -> str | None:
    """Определяет MIME-тип изображения по сигнатуре байтов, расширению или Content-Type."""
    if file_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if file_bytes.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if len(file_bytes) >= 12 and file_bytes[:4] == b"RIFF" and file_bytes[8:12] == b"WEBP":
        return "image/webp"
    if file_bytes.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if ext in IMAGE_EXT_MIME:
        return IMAGE_EXT_MIME[ext]
    if content_type and content_type.lower().startswith("image/"):
        raw_mime = content_type.split(";", 1)[0].strip().lower()
        if raw_mime in ("image/png", "image/jpeg", "image/jpg", "image/webp", "image/gif"):
            return "image/jpeg" if raw_mime == "image/jpg" else raw_mime
    return None


async def extract_schedule_source_payload(
    raw_text: str | None = None,
    google_doc_url: str | None = None,
    file_name: str | None = None,
    file_bytes: bytes | None = None,
    content_type: str | None = None,
) -> tuple[str, tuple[str, bytes] | None, str]:
    """Универсально извлекает `(extracted_text, inline_pdf_doc, source_label)` из текста, файла или ссылки Google Docs."""
    inline_doc: tuple[str, bytes] | None = None
    chunks: list[str] = []
    source_label = "text"

    if google_doc_url and google_doc_url.strip():
        gdoc_text = await fetch_google_doc_plain_text(google_doc_url.strip())
        chunks.append(gdoc_text)
        source_label = "google_docs"

    if file_bytes:
        fname = (file_name or "schedule").strip()
        ext = fname.rsplit(".", 1)[-1].lower() if "." in fname else ""
        mime = (content_type or "").lower()

        if ext == "docx" or "wordprocessingml.document" in mime:
            chunks.append(extract_text_from_docx_bytes(file_bytes))
            source_label = f"docx:{fname}"
        elif ext == "pdf" or "application/pdf" in mime or file_bytes.startswith(b"%PDF"):
            pdf_txt = extract_text_from_pdf_bytes(file_bytes, max_chars=22000)
            if pdf_txt:
                chunks.append(pdf_txt)
            if len(file_bytes) <= MAX_PDF_INLINE_PARSE_BYTES:
                inline_doc = ("application/pdf", file_bytes)
            if not pdf_txt and inline_doc is None:
                raise ScheduleSourceError(
                    "Не удалось извлечь текст из PDF-файла расписания (размер превышает 5 МБ и текстовый слой пуст)."
                )
            source_label = f"pdf:{fname}"
        elif (img_mime := _detect_image_mime(file_bytes, ext, mime)) is not None:
            if len(file_bytes) > 15 * 1024 * 1024:
                raise ScheduleSourceError("Размер изображения превышает 15 МБ.")
            inline_doc = (img_mime, file_bytes)
            source_label = f"image:{fname}"
        elif ext in ("txt", "md", "csv") or mime.startswith("text/") or not ext:
            decoded = file_bytes.decode("utf-8", errors="ignore").strip()
            if not decoded:
                raise ScheduleSourceError(f"Текстовый файл «{fname}» пуст.")
            chunks.append(decoded[:24000])
            source_label = f"file:{fname}"
        else:
            raise ScheduleSourceError(
                f"Формат файла «.{ext}» не поддерживается. Загрузите .txt, .md, .docx, .pdf, изображение (.png/.jpg/.webp/.gif) или вставьте ссылку Google Docs."
            )

    if raw_text and raw_text.strip():
        chunks.append(raw_text.strip()[:24000])
        if source_label == "text":
            source_label = "pasted_text"

    combined = "\n\n".join(c for c in chunks if c).strip()
    if not combined and inline_doc is None:
        raise ScheduleSourceError(
            "Передайте текст расписания, ссылку на Google Docs, скриншот/фото или файл (.txt, .md, .docx, .pdf)."
        )
    return combined, inline_doc, source_label
