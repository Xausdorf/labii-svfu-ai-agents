"""Extract bounded rows in a short-lived process. Uploaded files never reach disk."""

import csv
import io
import json
import os
import re
import subprocess
import sys
import zipfile
from datetime import date, datetime, time
from pathlib import Path


MAX_BYTES = 1024 * 1024
MAX_ROWS = 3000
MAX_COLS = 80
MAX_TEXT = 360_000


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


def _table_rows(data, kind):
    if kind == "csv":
        if data.startswith((b"\xff\xfe", b"\xfe\xff")):
            text = data.decode("utf-16")
        else:
            try:
                text = data.decode("utf-8-sig")
            except UnicodeDecodeError:
                text = data.decode("cp1251")
        if "\x00" in text:
            raise FileProblem("Проверьте кодировку CSV. Поддерживаются UTF-8, UTF-16 и Windows-1251.")
        delimiters = ";\t,|"
        try:
            delimiter = csv.Sniffer().sniff(text[:8192], delimiters=delimiters).delimiter
        except csv.Error:
            delimiter = max(delimiters, key=text[:8192].count)
        reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter, strict=True)
        for cells in reader:
            yield "CSV", reader.line_num, cells
        return

    if kind == "pdf":
        from pypdf import PdfReader

        if not data.startswith(b"%PDF-"):
            raise FileProblem("Файл не удалось прочитать как PDF.")
        document = PdfReader(io.BytesIO(data))
        if document.is_encrypted:
            raise FileProblem("Сохраните копию PDF без защиты паролем.")
        if len(document.pages) > 40:
            raise FileProblem("Разделите PDF на части до 40 страниц.")
        for number, page in enumerate(document.pages, 1):
            text = page.extract_text(extraction_mode="layout", layout_mode_space_vertically=False)
            if not text.strip():
                text = page.extract_text()
            if not text.strip():
                # Preserve the missing page even in mixed image/text PDFs.
                yield f"Стр. {number}", 0, []
            for line_no, line in enumerate(text.splitlines(), 1):
                line = line.strip()
                if line:
                    yield f"Стр. {number}", line_no, re.split(r"\s*[;|]\s*|\t+| {2,}", line)
        return

    from openpyxl import load_workbook

    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        entries = archive.infolist()
        if (len(entries) > 300 or sum(info.file_size for info in entries) > 12 * MAX_BYTES
                or any(info.flag_bits & 1 for info in entries)):
            raise FileProblem("Книга слишком велика после распаковки или защищена паролем.")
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
        raise FileProblem("В файле нет читаемого текста. Для скана сохраните PDF с текстовым слоем или таблицу.")
    return rows


def read_rows(data: bytes, kind: str) -> list:
    worker_env = {key: os.environ[key] for key in ("SystemRoot", "WINDIR", "TMPDIR", "TMP", "TEMP") if key in os.environ}
    try:
        result = subprocess.run([sys.executable, "-I", str(Path(__file__).resolve()), kind],
                                input=data, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=12, env=worker_env)
    except subprocess.TimeoutExpired:
        raise ValueError("Файл не удалось разобрать за отведённое время. Разделите его на части.") from None
    if result.returncode or not result.stdout:
        raise ValueError("Файл слишком сложный или повреждён. Сохраните расписание как CSV или XLSX.")
    value = json.loads(result.stdout)
    if "error" in value:
        raise ValueError(value["error"])
    return value["rows"]


if __name__ == "__main__":
    if sys.platform.startswith("linux"):
        import resource
        resource.setrlimit(resource.RLIMIT_AS, (224 * MAX_BYTES, 224 * MAX_BYTES))
        resource.setrlimit(resource.RLIMIT_CPU, (8, 9))
    try:
        output = {"rows": _read(sys.stdin.buffer.read(MAX_BYTES + 1), sys.argv[1])}
    except FileProblem as error:
        output = {"error": str(error)}
    except Exception:
        output = {"error": "Не удалось прочитать файл. Проверьте формат и попробуйте сохранить копию."}
    sys.stdout.buffer.write(json.dumps(output, ensure_ascii=False).encode("utf-8"))
