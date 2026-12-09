"""Extract readable content from local office and ebook files, without executing macros."""
import io
import posixpath
import re
import xml.etree.ElementTree as ET
import zipfile


class FormatError(ValueError):
    pass


MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PKG = "http://schemas.openxmlformats.org/package/2006/relationships"
WORD = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
DRAW = "http://schemas.openxmlformats.org/drawingml/2006/main"
ODT = "urn:oasis:names:tc:opendocument:xmlns:text:1.0"
TABLE = "urn:oasis:names:tc:opendocument:xmlns:table:1.0"
OFFICE = "urn:oasis:names:tc:opendocument:xmlns:office:1.0"


def xml(archive, path):
    try:
        info = archive.getinfo(path)
        if info.flag_bits & 1:
            raise FormatError("Encrypted documents are not supported.")
        # Reject extreme expansion without imposing an absolute upload-byte limit.
        if info.file_size > max(64 * 1024 * 1024, info.compress_size * 1000):
            raise FormatError("Document part expands excessively.")
        raw = archive.read(path)
        if b"<!DOCTYPE" in raw.upper() or b"<!ENTITY" in raw.upper():
            raise FormatError("XML document declarations are not supported.")
        return ET.fromstring(raw)
    except (KeyError, ET.ParseError, RuntimeError, EOFError, zipfile.BadZipFile) as error:
        raise FormatError(f"Damaged document part: {path}.") from error


def lines(root, paragraph):
    return [value for node in root.iter(paragraph)
            if (value := "".join(node.itertext()).strip())]


def spreadsheet(archive):
    workbook = xml(archive, "xl/workbook.xml")
    relationships = xml(archive, "xl/_rels/workbook.xml.rels")
    targets = {}
    for link in relationships.findall(f"{{{PKG}}}Relationship"):
        target = link.get("Target", "")
        if link.get("TargetMode") == "External":
            continue
        path = posixpath.normpath(posixpath.join("xl", target.lstrip("/"))) if not target.startswith("/") else target.lstrip("/")
        if path.startswith("xl/"):
            targets[link.get("Id")] = path
    shared = []
    if "xl/sharedStrings.xml" in archive.namelist():
        strings = xml(archive, "xl/sharedStrings.xml")
        shared = ["".join(node.itertext()) for node in strings.findall(f"{{{MAIN}}}si")]
    output = []
    populated = False
    for sheet in workbook.findall(f".//{{{MAIN}}}sheet"):
        name = sheet.get("name", "Sheet")
        path = targets.get(sheet.get(f"{{{REL}}}id"))
        if not path or path not in archive.namelist():
            raise FormatError(f"Missing worksheet: {name}.")
        root = xml(archive, path)
        output.append(f"Sheet: {name}")
        for row in root.findall(f".//{{{MAIN}}}sheetData/{{{MAIN}}}row"):
            cells = []
            for cell in row.findall(f"{{{MAIN}}}c"):
                kind = cell.get("t")
                value = cell.find(f"{{{MAIN}}}v")
                inline = cell.find(f"{{{MAIN}}}is")
                formula = cell.find(f"{{{MAIN}}}f")
                text = value.text if value is not None and value.text is not None else ""
                if kind == "s" and text:
                    try:
                        text = shared[int(text)]
                    except (IndexError, ValueError) as error:
                        raise FormatError("Invalid shared-string reference.") from error
                elif kind == "inlineStr" and inline is not None:
                    text = "".join(inline.itertext())
                elif kind == "b":
                    text = "TRUE" if text == "1" else "FALSE"
                if formula is not None:
                    text = f"={formula.text or ''}" + (f" [cached: {text}]" if text else " [no cached value]")
                if text:
                    cells.append(f"{cell.get('r', '?')}: {text}")
            if cells:
                populated = True
                output.append(" | ".join(cells))
    if not populated:
        raise FormatError("No readable cells found in XLSX workbook.")
    return "\n".join(output)


def document(archive):
    root = xml(archive, "word/document.xml")
    output = []
    for paragraph in root.iter(f"{{{WORD}}}p"):
        value = "".join((node.text or "") if node.tag == f"{{{WORD}}}t"
                        else "\t" if node.tag == f"{{{WORD}}}tab"
                        else "\n" if node.tag == f"{{{WORD}}}br" else ""
                        for node in paragraph.iter()).strip()
        if value:
            output.append(value)
    return "\n".join(output)


def presentation(archive):
    paths = sorted((path for path in archive.namelist()
                    if re.fullmatch(r"ppt/slides/slide[0-9]+\.xml", path)),
                   key=lambda path: int(re.search(r"slide([0-9]+)", path).group(1)))
    if not paths:
        raise FormatError("No slides found.")
    output = []
    for path in paths:
        root = xml(archive, path)
        output.append(f"Slide {re.search(r'slide([0-9]+)', path).group(1)}")
        output.extend(lines(root, f"{{{DRAW}}}p"))
    return "\n".join(output)


def open_document(archive, kind):
    root = xml(archive, "content.xml")
    if kind == "odt":
        return "\n".join(value for node in root.iter()
                         if node.tag in (f"{{{ODT}}}p", f"{{{ODT}}}h")
                         if (value := "".join(node.itertext()).strip()))
    output = []
    for sheet in root.iter(f"{{{TABLE}}}table"):
        output.append(f"Sheet: {sheet.get(f'{{{TABLE}}}name', 'Sheet')}")
        for row in sheet.iter(f"{{{TABLE}}}table-row"):
            cells = []
            for cell in row:
                if cell.tag not in (f"{{{TABLE}}}table-cell", f"{{{TABLE}}}covered-table-cell"):
                    continue
                value = " ".join(lines(cell, f"{{{ODT}}}p"))
                if not value:
                    value = cell.get(f"{{{OFFICE}}}value", "")
                if value:
                    try:
                        repeat = int(cell.get(f"{{{TABLE}}}number-columns-repeated", "1"))
                    except ValueError as error:
                        raise FormatError("Invalid spreadsheet cell repetition.") from error
                    if not 1 <= repeat <= 10000:
                        raise FormatError("Spreadsheet cell repetition is excessive.")
                    cells.extend([value] * repeat)
            if cells:
                try:
                    repeat = int(row.get(f"{{{TABLE}}}number-rows-repeated", "1"))
                except ValueError as error:
                    raise FormatError("Invalid spreadsheet row repetition.") from error
                if not 1 <= repeat <= 10000:
                    raise FormatError("Spreadsheet row repetition is excessive.")
                output.extend([" | ".join(cells)] * repeat)
    return "\n".join(output)


def ebook(archive):
    container = xml(archive, "META-INF/container.xml")
    entry = next((node.get("full-path") for node in container.iter()
                  if node.tag.endswith("rootfile") and node.get("full-path")), None)
    if not entry or entry.startswith("/") or ".." in entry.split("/"):
        raise FormatError("Invalid EPUB package path.")
    package = xml(archive, entry)
    root_dir = posixpath.dirname(entry)
    manifest = {node.get("id"): node for node in package.iter() if node.tag.endswith("item")}
    output = []
    for node in package.iter():
        if not node.tag.endswith("itemref"):
            continue
        item = manifest.get(node.get("idref"))
        if item is None or item.get("media-type") not in ("application/xhtml+xml", "text/html"):
            continue
        href = item.get("href", "")
        path = posixpath.normpath(posixpath.join(root_dir, href.split("#")[0]))
        if path.startswith("../") or path.startswith("/"):
            raise FormatError("Invalid EPUB chapter path.")
        chapter = xml(archive, path)
        body = next((part for part in chapter.iter() if part.tag.split("}")[-1] == "body"), None)
        if body is not None:
            for part in body.iter():
                if part.tag.split("}")[-1] in ("p", "h1", "h2", "h3", "li"):
                    value = "".join(part.itertext()).strip()
                    if value:
                        output.append(value)
    return "\n".join(output)


def extract_zip(raw):
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            names = set(archive.namelist())
            if any(name.startswith("/") or "\\" in name or ".." in name.split("/")
                   for name in names):
                raise FormatError("Unsafe document entry path.")
            if "xl/workbook.xml" in names:
                kind, content = "XLSX", spreadsheet(archive)
            elif "word/document.xml" in names:
                kind, content = "DOCX", document(archive)
            elif "ppt/presentation.xml" in names:
                kind, content = "PPTX", presentation(archive)
            elif "content.xml" in names and "mimetype" in names:
                mime = archive.read("mimetype").decode("ascii", errors="replace")
                if mime == "application/vnd.oasis.opendocument.text":
                    kind, content = "ODT", open_document(archive, "odt")
                elif mime == "application/vnd.oasis.opendocument.spreadsheet":
                    kind, content = "ODS", open_document(archive, "ods")
                else:
                    raise FormatError("Unsupported OpenDocument format.")
            elif "META-INF/container.xml" in names:
                kind, content = "EPUB", ebook(archive)
            else:
                raise FormatError("Unsupported ZIP document. Upload an XLSX, DOCX, PPTX, ODT, ODS, or EPUB file.")
            if not content.strip():
                raise FormatError(f"No readable text found in {kind} file.")
            return content, kind
    except (zipfile.BadZipFile, EOFError, OSError) as error:
        raise FormatError("Damaged ZIP document.") from error


def extract_xls(raw):
    try:
        import xlrd
    except ImportError as error:
        raise FormatError("XLS support is unavailable; install requirements.txt.") from error
    try:
        book = xlrd.open_workbook(file_contents=raw, on_demand=True)
        output = []
        for sheet in book.sheets():
            output.append(f"Sheet: {sheet.name}")
            for row in range(sheet.nrows):
                cells = []
                for col in range(sheet.ncols):
                    cell = sheet.cell(row, col)
                    if cell.ctype in (xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_BLANK):
                        continue
                    value = cell.value
                    if cell.ctype == xlrd.XL_CELL_BOOLEAN:
                        value = "TRUE" if value else "FALSE"
                    elif cell.ctype == xlrd.XL_CELL_NUMBER and value == int(value):
                        value = int(value)
                    elif cell.ctype == xlrd.XL_CELL_DATE:
                        value = xlrd.xldate_as_datetime(value, book.datemode).isoformat(sep=" ")
                    elif cell.ctype == xlrd.XL_CELL_ERROR:
                        value = f"Error code {value}"
                    cells.append(f"{xlrd.formula.colname(col)}{row + 1}: {value}")
                if cells:
                    output.append(" | ".join(cells))
        book.release_resources()
        if len(output) == book.nsheets:
            raise FormatError("No readable cells found in XLS file.")
        return "\n".join(output), "XLS"
    except (xlrd.XLRDError, ValueError, IndexError, OSError, TypeError, OverflowError) as error:
        raise FormatError("Damaged or encrypted XLS workbook.") from error
