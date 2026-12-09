import base64
import io
import json
import unittest
import zipfile
import zlib

import app


def upload(name, raw):
    return app.parse_upload({"name": name, "data": base64.b64encode(raw).decode()})


def archive(parts):
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as target:
        for name, content in parts.items():
            target.writestr(name, content)
    return output.getvalue()


XLS = (
    "eNrtWE1IVFEU/u5zxvlBxzc2ChrIIGRlbqJNG3sqmBAo5qaIoMZ8UGhvYpgJalGmzjIIXBltBDe1sNr0Qy1qEy0CoxZBEMzk0lVQ4ELnec6Z92IsFw6UWNzvcb973rnn3Hvm3b+59/1SvDD/uLWIX3AMNSi5EdRW6BSliP9igspdl0U/D1NyNf4pRMLUkbVBvKh/F+I+5P4uwsCjwGti4Culs7iCobRjJ3cQfRJDSnEM3cQK90gTQ4tE1Sh8QXiP8EOxfCncI5rbwt1kW1BnsGQNdR71RvFpo13KYuB6n4rPZ9EcRhPe8ii+eUeVbYPozVxKTezOgrZAHRZA/TZgO3YmNVFAgjpwAT/cJPDdn6mvklq/s3oF0q9u1oe20M8aAWAS7nkZ4Hk04E0Nl4QwYl+1nZy9Rg6s4RQEBtNO9iLN0N7L6ZyTJd8TOceO8qoss9jcNIvrZXTXEY9RxSzHZYybtE6v3f/2YXB02DonmklZucvr+z4OCS5usQc5x6TE+MmdwoeEp6TWvSK3CicoSso7hps84fi02MxIaQe1c0Tw0dpfIR8gOb9y8llbftk6SPLiQPF6YvGTNY922m/GyJ+faXSpLnV3jvHc8nPlrQVfhFt+WxfChunF7nqbWAPWERUxLlx+46+jPHu1hb0Se67xhhGVeOJ4wPuk0Ygn8nl6KnbKKDQ0NDQ0NDQ0NDR2I5T3v55PGIHyKUNODyHvXmedUklfk/y3GEGaniydM/vhUJ7BtarGTzOCyq9LbdPHvy9knKLWMxjHqMQxXvX4pdOfqvw923Y0/9wUqrb9UjVx/uX2NwCsWMMF"
)


class FormatUploadTests(unittest.TestCase):
    def test_json_csv_tsv_and_text_remain_unmodified(self):
        for name, raw in (("data.json", b'{"key": [1, 2]}'),
                          ("data.csv", b"a,b\none,two\n"),
                          ("data.tsv", b"a\tb\none\ttwo\n"),
                          ("notes.md", b"# Title\nBody")):
            with self.subTest(name=name):
                self.assertEqual(upload(name, raw)["content"], raw.decode())

    def test_xlsx_sheets_shared_strings_and_formulas(self):
        raw = archive({
            "xl/workbook.xml": f'<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets><sheet name="Sales" sheetId="1" r:id="rId1"/></sheets></workbook>',
            "xl/_rels/workbook.xml.rels": '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Target="worksheets/sheet1.xml" Type="worksheet"/></Relationships>',
            "xl/sharedStrings.xml": '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><si><t>Product</t></si><si><t>Tea</t></si></sst>',
            "xl/worksheets/sheet1.xml": '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData><row r="1"><c r="A1" t="s"><v>0</v></c><c r="C1" t="inlineStr"><is><t>Price</t></is></c></row><row r="2"><c r="A2" t="s"><v>1</v></c><c r="C2"><f>21*2</f><v>42</v></c></row></sheetData></worksheet>',
        })
        result = upload("renamed.bin", raw)
        self.assertEqual(result["encoding"], "XLSX")
        self.assertIn("Sheet: Sales", result["content"])
        self.assertIn("A2: Tea", result["content"])
        self.assertIn("C2: =21*2 [cached: 42]", result["content"])

    def test_xls_real_workbook(self):
        raw = zlib.decompress(base64.b64decode(XLS))
        result = upload("budget.xls", raw)
        self.assertEqual(result["encoding"], "XLS")
        self.assertIn("Sheet: Revenue", result["content"])
        self.assertIn("A2: June | B2: 42", result["content"])

    def test_docx_and_pptx(self):
        docx = archive({"word/document.xml": '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>Hello</w:t></w:r><w:r><w:t> world</w:t></w:r></w:p></w:body></w:document>'})
        pptx = archive({"ppt/presentation.xml": "<presentation/>",
                        "ppt/slides/slide1.xml": '<p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"><a:p><a:r><a:t>Quarterly update</a:t></a:r></a:p></p:sld>'})
        self.assertEqual(upload("notes.docx", docx)["content"], "Hello world")
        self.assertIn("Slide 1\nQuarterly update", upload("slides.pptx", pptx)["content"])

    def test_odt_ods_and_epub(self):
        odt = archive({"mimetype": "application/vnd.oasis.opendocument.text",
                       "content.xml": '<office:document xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0"><text:p>Local report</text:p></office:document>'})
        ods = archive({"mimetype": "application/vnd.oasis.opendocument.spreadsheet",
                       "content.xml": '<office:document xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" xmlns:table="urn:oasis:names:tc:opendocument:xmlns:table:1.0" xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0"><table:table table:name="Data"><table:table-row><table:table-cell><text:p>Alpha</text:p></table:table-cell><table:table-cell office:value="5"/></table:table-row></table:table></office:document>'})
        epub = archive({"META-INF/container.xml": '<container><rootfile full-path="OPS/package.opf"/></container>',
                        "OPS/package.opf": '<package><manifest><item id="a" href="chapter.xhtml" media-type="application/xhtml+xml"/></manifest><spine><itemref idref="a"/></spine></package>',
                        "OPS/chapter.xhtml": '<html xmlns="http://www.w3.org/1999/xhtml"><body><h1>Chapter One</h1><p>Story text</p></body></html>'})
        self.assertEqual(upload("report.odt", odt)["content"], "Local report")
        self.assertIn("Sheet: Data\nAlpha | 5", upload("data.ods", ods)["content"])
        self.assertEqual(upload("book.epub", epub)["content"], "Chapter One\nStory text")

    def test_reject_bad_archive_and_unsafe_xml(self):
        for raw in (b"PK\x03\x04abcd", b"\xd0\xcf\x11\xe0garbage",
                    archive({"notes.txt": "hi"}),
                    archive({"word/document.xml": '<!DOCTYPE x [<!ENTITY a "boom">]><x>&a;</x>'}),
                    archive({"../word/document.xml": "<x/>"})):
            with self.subTest(raw=raw[:10]), self.assertRaises(app.AppError):
                upload("file.docx", raw)

    def test_uploaded_document_content_reaches_model(self):
        from pathlib import Path
        import tempfile
        with tempfile.TemporaryDirectory() as directory:
            store = app.Store(Path(directory))
            chat = store.create_chat()["id"]
            result = upload("budget.xls", zlib.decompress(base64.b64decode(XLS)))
            store.add_upload(chat, result)
            store.save_message(chat, {"id": app.identifier(), "role": "user", "content": "Summarize",
                                      "created": 1, "state": "complete", "attachment_ids": [result["id"]]})
            self.assertIn("Sheet: Revenue", json.dumps(app.model_messages(store, chat, app.DEFAULTS)))


if __name__ == "__main__":
    unittest.main()
