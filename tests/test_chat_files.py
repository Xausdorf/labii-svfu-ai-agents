import base64
import io
import unittest
import zipfile

from PIL import Image, ImageDraw, ImageFont

from teaching_assistant.schedule_import import read_attachment


def upload(name, data):
    return {"filename": name, "content": base64.b64encode(data).decode("ascii")}


class ChatFileTests(unittest.TestCase):
    def test_text_formats_and_word_table_keep_order(self):
        body = "Предмет\tГруппа\nОптика\tФ-11"
        for suffix, encoding in (("md", "utf-8"), ("txt", "utf-16"), ("tsv", "cp1251")):
            with self.subTest(suffix=suffix):
                rows = read_attachment(upload("файл." + suffix, body.encode(encoding)))
                self.assertEqual([row[2] for row in rows], [["Предмет", "Группа"], ["Оптика", "Ф-11"]])
        docx = io.BytesIO()
        with zipfile.ZipFile(docx, "w") as archive:
            archive.writestr("word/document.xml", b'<w:document xmlns:w="urn:word"><w:body>'
                             b'<w:p><w:r><w:t>Week 1</w:t></w:r></w:p><w:tbl><w:tr>'
                             b'<w:tc><w:p><w:r><w:t>Optics</w:t></w:r></w:p></w:tc>'
                             b'<w:tc><w:p><w:r><w:t>10:00</w:t></w:r></w:p></w:tc>'
                             b'</w:tr></w:tbl></w:body></w:document>')
        self.assertEqual([r[2] for r in read_attachment(upload("study.docx", docx.getvalue()))],
                         [["Week 1"], ["Optics", "10:00"]])

    def test_actual_ocr_on_image_and_scanned_pdf_without_system_tools(self):
        image = Image.new("RGB", (850, 130), "white")
        ImageDraw.Draw(image).text((25, 30), "Optics   10:30", fill="black", font=ImageFont.load_default(size=48))
        for kind in ("PNG", "PDF"):
            with self.subTest(kind=kind):
                buffer = io.BytesIO()
                image.save(buffer, format=kind)
                rows = read_attachment(upload("scan." + kind, buffer.getvalue()))
                text = " ".join(" ".join(row[2]) for row in rows)
                self.assertIn("Optics", text)
                self.assertIn("10:30", text)

    def test_invalid_images_and_xml_are_rejected(self):
        with self.assertRaises(ValueError):
            read_attachment(upload("scan.png", b"no image"))
        with self.assertRaises(ValueError):
            read_attachment(upload("text.txt", b"\x00\x80"))
