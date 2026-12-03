"""Extract bounded rows in a short-lived process. Uploaded files never reach disk."""

import csv
import io
import json
import os
import re
import subprocess
import sys
import textwrap
import zipfile
from contextlib import closing
from datetime import date, datetime, time
from pathlib import Path


MAX_BYTES = 1024 * 1024
MAX_ROWS = 3000
MAX_COLS = 80
MAX_TEXT = 360_000
FILE_TYPES = {"csv", "tsv", "xls", "xlsx", "pdf", "docx", "txt", "md", "jpg", "jpeg", "png", "webp"}


class FileProblem(ValueError):
    pass


def _vertical_merges(sheet):
    from defusedxml.ElementTree import iterparse
    from openpyxl.utils.cell import range_boundaries

    # ReadOnlyWorksheet exposes cell values but omits merge metadata. Read just
    # the explicit coordinates from the same sheet XML, avoiding forward-fill.
    merged, count = {}, 0
    with sheet._get_source() as source:
        for _, element in iterparse(source):
            if element.tag.endswith("}mergeCell"):
                left, top, right, bottom = range_boundaries(element.attrib["ref"])
                if left == right and top < bottom:
                    count += bottom - top
                    if count > 30_000 or bottom > MAX_ROWS or right > MAX_COLS:
                        raise FileProblem("Разделите книгу на части с меньшим количеством объединённых ячеек.")
                    for number in range(top, bottom + 1):
                        merged.setdefault(number, []).append((left - 1, top))
            element.clear()
    return merged


def decode_text(data):
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        text = data.decode("utf-16")
    else:
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = data.decode("cp1251")
    if any(ord(char) < 32 and char not in "\r\n\t\f" for char in text):
        raise FileProblem("Проверьте кодировку текста. Поддерживаются UTF-8, UTF-16 и Windows-1251.")
    return text


def _lines(text, label, *, wrap=False):
    for number, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        parts = (line,)
        if wrap and len(line) > 2048:
            parts = textwrap.wrap(line, width=2048, replace_whitespace=False, expand_tabs=False)
        for part in parts:
            yield label, number, re.split(r"\s*[;|]\s*|\t+| {2,}", part.strip())


def _ocr(image):
    from tesserocr import PyTessBaseAPI

    with PyTessBaseAPI(path=str(Path(__file__).with_name("tessdata")), lang="rus+eng") as api:
        api.SetImage(image)
        api.SetVariable("preserve_interword_spaces", "1")
        return api.GetUTF8Text()


def _pdf_document(data):
    from pypdf import PdfReader

    if not data.startswith(b"%PDF-"):
        raise FileProblem("Файл не удалось прочитать как PDF.")
    document = PdfReader(io.BytesIO(data))
    if document.is_encrypted:
        raise FileProblem("Сохраните копию PDF без защиты паролем.")
    if len(document.pages) > 40:
        raise FileProblem("Разделите PDF на части до 40 страниц.")
    return document


def _pdf_text(data):
    pages, size = [], 0
    for page in _pdf_document(data).pages:
        text = page.extract_text().strip()
        if text:
            pages.append(text)
            size += len(text) + 2
            if size > 80_002:
                raise FileProblem("Разделите материал на файлы до 80 000 символов.")
    return "\n\n".join(pages)


def _pdf_rows(data):
    import pypdfium2 as pdfium

    document = _pdf_document(data)
    scans = 0
    with pdfium.PdfDocument(data) as renderable:
        for number, page in enumerate(document.pages, 1):
            text = page.extract_text(extraction_mode="layout", layout_mode_space_vertically=False)
            if not text.strip():
                text = page.extract_text()
            # A scanned page can include a digital page number or short heading.
            if not text.strip() or (len(text.strip()) < 100 and page.images.keys()):
                scans += 1
                if scans > 8:
                    raise FileProblem("Разделите скан на части до восьми страниц.")
                with closing(renderable[number - 1]) as raster:
                    width, height = raster.get_size()
                    if min(width, height) <= 0:
                        raise FileProblem("У страницы PDF некорректный размер.")
                    bitmap = raster.render(scale=min(3, 2400 / max(width, height)), grayscale=True)
                    try:
                        with bitmap.to_pil() as image:
                            recognized = _ocr(image)
                    finally:
                        bitmap.close()
                if len(recognized.strip()) > len(text.strip()):
                    text = recognized
            if not text.strip():
                yield f"Стр. {number}", 0, []
            yield from _lines(text, f"Стр. {number}")


def _check_archive(archive):
    entries = archive.infolist()
    if (len(entries) > 300 or sum(info.file_size for info in entries) > 12 * MAX_BYTES
            or any(info.flag_bits & 1 for info in entries)):
        raise FileProblem("Документ слишком велик после распаковки или защищён паролем.")


def _docx_rows(data):
    from defusedxml.ElementTree import fromstring

    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        _check_archive(archive)
        body = fromstring(archive.read("word/document.xml")).find("{*}body")
    if body is None:
        raise FileProblem("В документе Word отсутствует основной текст.")
    def paragraph_text(paragraph):
        fragments = []
        for node in paragraph.iter():
            tag = node.tag.rpartition("}")[2]
            if tag == "t":
                fragments.append(node.text or "")
            elif tag in ("tab", "br", "cr"):
                fragments.append("\t" if tag == "tab" else "\n")
        return "".join(fragments)

    number = 0
    for block in body:
        if block.tag.endswith("}p"):
            for _, _, cells in _lines(paragraph_text(block), "Word"):
                number += 1
                yield "Word", number, cells
        elif block.tag.endswith("}tbl"):
            for row in block.findall("{*}tr"):
                number += 1
                cells = [" ".join(paragraph_text(p) for p in cell.findall("{*}p")) for cell in row.findall("{*}tc")]
                yield "Word", number, cells


def _xls_rows(data):
    import xlrd

    with xlrd.open_workbook(file_contents=data, on_demand=True) as book:
        if book.nsheets > 32:
            raise FileProblem("Разделите книгу на файлы до 32 листов.")
        for index in range(book.nsheets):
            sheet = book.sheet_by_index(index)
            if sheet.visibility:
                continue
            if sheet.nrows > MAX_ROWS or sheet.ncols > MAX_COLS:
                raise FileProblem("Разделите таблицу на части до 3000 строк и 80 столбцов.")
            for row in range(sheet.nrows):
                cells = []
                for cell in sheet.row(row):
                    value = cell.value
                    if cell.ctype == xlrd.XL_CELL_DATE:
                        stamp = xlrd.xldate_as_datetime(value, book.datemode)
                        value = stamp.time() if 0 <= value < 1 else stamp
                    cells.append(value)
                yield sheet.name, row + 1, cells
            book.unload_sheet(index)


def _table_rows(data, kind):
    if kind in {"txt", "md"}:
        yield from _lines(decode_text(data), "Текст", wrap=True)
        return
    if kind in {"png", "jpg", "jpeg", "webp"}:
        from PIL import Image, ImageOps

        with Image.open(io.BytesIO(data), formats=["PNG", "JPEG", "WEBP"]) as image:
            if image.width * image.height > 16_000_000 or image.n_frames != 1:
                raise FileProblem("Приложите одиночное изображение до 16 мегапикселей.")
            # Reduce peak OCR memory before applying the orientation from a phone camera.
            image.thumbnail((2600, 2600))
            yield from _lines(_ocr(ImageOps.exif_transpose(image)), "Изображение")
        return
    if kind in {"csv", "tsv"}:
        text = decode_text(data)
        delimiters = ";\t,|"
        try:
            delimiter = csv.Sniffer().sniff(text[:8192], delimiters=delimiters).delimiter
        except csv.Error:
            delimiter = max(delimiters, key=text[:8192].count)
        reader = csv.reader(io.StringIO(text, newline=""), delimiter="\t" if kind == "tsv" else delimiter, strict=True)
        for cells in reader:
            yield kind.upper(), reader.line_num, cells
        return

    if kind == "pdf":
        yield from _pdf_rows(data)
        return
    if kind == "docx":
        yield from _docx_rows(data)
        return
    if kind == "xls":
        yield from _xls_rows(data)
        return

    from openpyxl import load_workbook

    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        _check_archive(archive)
    workbook = load_workbook(io.BytesIO(data), read_only=True, data_only=True, keep_links=False)
    try:
        if len(workbook.worksheets) > 32:
            raise FileProblem("Разделите книгу на файлы до 32 листов.")
        for sheet in workbook.worksheets:
            if sheet.sheet_state != "visible":
                continue
            sheet.reset_dimensions()
            merged, values = _vertical_merges(sheet), {}
            for number, cells in enumerate(sheet.values, 1):
                if number > MAX_ROWS or len(cells) > MAX_COLS:
                    raise FileProblem("Разделите таблицу на части до 3000 строк и 80 столбцов.")
                if number in merged and any(value is not None for value in cells):
                    cells = list(cells)
                    for col, top in merged[number]:
                        if col >= len(cells):
                            cells.extend([None] * (col - len(cells) + 1))
                        if top == number:
                            values[col, top] = cells[col]
                        else:
                            cells[col] = values.get((col, top))
                yield sheet.title, number, cells
    finally:
        workbook.close()


def _cell_text(value):
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.date().isoformat() if value.time() == time.min else value.isoformat(timespec="minutes")
    if isinstance(value, time):
        return value.isoformat(timespec="minutes")
    if isinstance(value, date):
        return value.isoformat()
    return str(value).strip()


def _read(data, kind):
    rows, chars = [], 0
    for sheet, number, cells in _table_rows(data, kind):
        if len(cells) > MAX_COLS:
            raise FileProblem("В таблице больше 80 столбцов.")
        cells = [_cell_text(value) for value in cells]
        if any(len(value) > 2048 for value in cells):
            raise FileProblem("В файле слишком длинная ячейка. Разделите текст на строки расписания.")
        chars += sum(map(len, cells)) + len(cells) + len(sheet)
        if len(rows) >= MAX_ROWS or chars > MAX_TEXT:
            raise FileProblem("Разделите расписание на файлы меньшего размера.")
        if number == 0 or any(cells):
            rows.append((sheet, number, cells))
    if not any(cells for _, _, cells in rows):
        raise FileProblem("В файле нет читаемого текста. Для скана приложите более чёткое изображение.")
    return rows


def _run_reader(data: bytes, kind: str) -> dict:
    worker_env = {key: os.environ[key] for key in ("SystemRoot", "WINDIR", "TMPDIR", "TMP", "TEMP") if key in os.environ}
    worker_env["OMP_THREAD_LIMIT"] = "1"
    try:
        result = subprocess.run([sys.executable, "-I", str(Path(__file__).resolve()), kind],
                                input=data, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=35, env=worker_env)
    except subprocess.TimeoutExpired:
        raise ValueError("Файл не удалось разобрать за отведённое время. Разделите его на части.") from None
    if result.returncode or not result.stdout:
        raise ValueError("Не удалось прочитать файл. Пришлите нужные страницы отдельно или вставьте текст в чат.")
    value = json.loads(result.stdout)
    if "error" in value:
        raise ValueError(value["error"])
    return value


def read_rows(data: bytes, kind: str) -> list:
    return _run_reader(data, kind)["rows"]


def read_pdf_text(data: bytes) -> str:
    return _run_reader(data, "pdf-text")["text"]


if __name__ == "__main__":
    if sys.platform.startswith("linux"):
        import resource
        resource.setrlimit(resource.RLIMIT_AS, (384 * MAX_BYTES, 384 * MAX_BYTES))
        resource.setrlimit(resource.RLIMIT_CPU, (25, 26))
    try:
        content, kind = sys.stdin.buffer.read(MAX_BYTES + 1), sys.argv[1]
        output = {"text": _pdf_text(content)} if kind == "pdf-text" else {"rows": _read(content, kind)}
    except FileProblem as error:
        output = {"error": str(error)}
    except Exception:
        output = {"error": "Не удалось прочитать файл. Проверьте формат и попробуйте сохранить копию."}
    sys.stdout.buffer.write(json.dumps(output, ensure_ascii=False).encode("utf-8"))
