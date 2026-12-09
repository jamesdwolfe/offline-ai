"""Local PDF text extraction and scan rendering in a separate process."""
import base64
from contextlib import closing
import json
import math
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import zlib

from local_jobs import FeatureError
from platform_support import child_environment, process_options, stop_process_tree


def bitmap_png(bitmap):
    if bitmap.mode != "RGB":
        raise ValueError("Unexpected PDF bitmap format.")
    raw = bytes(bitmap.buffer)
    pixels = b"".join(b"\0" + raw[y * bitmap.stride:y * bitmap.stride + bitmap.width * 3]
                      for y in range(bitmap.height))

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xffffffff)

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", bitmap.width, bitmap.height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(pixels)) + chunk(b"IEND", b""))


def extract_pdf(raw, start=1, end=None):
    try:
        import pypdfium2 as pdfium
        import pypdfium2.raw as pdfium_raw
    except ImportError:
        raise FeatureError("PDF support is unavailable. Install requirements.txt in this app's Python environment.")
    if type(start) is not int or start < 1 or end is not None and (type(end) is not int or end < start):
        raise FeatureError("Choose a valid PDF page range.")
    try:
        with pdfium.PdfDocument(raw) as document:
            count = len(document)
            end = count if end is None else end
            if not count or end > count or end - start + 1 > 20:
                raise FeatureError("Choose up to 20 existing PDF pages. Split larger PDFs or specify a page range.")
            texts, scans, info = [], [], []
            for index in range(start - 1, end):
                with closing(document[index]) as page:
                    with closing(page.get_textpage()) as textpage:
                        text = textpage.get_text_range().strip()
                    method = "text"
                    if len(text) < 40:
                        if len(scans) >= 8:
                            raise FeatureError("Choose at most eight scanned pages at once.")
                        width, height = page.get_size()
                        if not all(math.isfinite(v) and v > 0 for v in (width, height)):
                            raise FeatureError("This PDF has invalid page dimensions.")
                        with closing(page.render(scale=min(2, 1568 / max(width, height)), rev_byteorder=True,
                                                 force_bitmap_format=pdfium_raw.FPDFBitmap_BGR)) as bitmap:
                            image = bitmap_png(bitmap)
                        scans.append({"page": index + 1, "content": "data:image/png;base64," + base64.b64encode(image).decode()})
                        method = "vision"
                    texts.append(f"[Page {index + 1}]\n{text or '(Scanned page: inspect the attached page image.)'}")
                    info.append({"page": index + 1, "method": method})
            return {"kind": "pdf", "mime": "application/pdf", "encoding": "PDF", "content": "\n\n".join(texts),
                    "page_count": count, "page_info": info, "scans": scans, "needs_vision": bool(scans),
                    "selected_pages": [start, end]}
    except FeatureError:
        raise
    except Exception:
        raise FeatureError("Cannot read this PDF. It may be encrypted, damaged, or unsupported.")


def scan_pdf(raw, start=1, end=None):
    with tempfile.TemporaryDirectory(prefix="offline-ai-pdf-") as directory:
        source = Path(directory) / "input.pdf"
        output = Path(directory) / "result.json"
        source.write_bytes(raw)
        command = ([sys.executable, "--scan-pdf"] if getattr(sys, "frozen", False)
                   else [sys.executable, str(Path(__file__).resolve())])
        with output.open("wb") as log:
            process = subprocess.Popen(command + [str(source), str(start), str(end or 0)], stdout=log,
                                       stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
                                       env=child_environment(), **process_options())
        try:
            process.wait(timeout=45)
            if process.returncode:
                raise FeatureError("PDF scanning failed. Check that the PDF is readable.")
            result = json.loads(output.read_text())
            if result.get("error"):
                raise FeatureError(result["error"])
            return result
        except subprocess.TimeoutExpired:
            raise FeatureError("PDF scanning exceeded 45 seconds. Choose fewer pages.")
        finally:
            stop_process_tree(process)


def worker(arguments):
    try:
        if sys.platform != "win32":
            import resource
            resource.setrlimit(resource.RLIMIT_CPU, (40, 40))
        result = extract_pdf(Path(arguments[0]).read_bytes(), int(arguments[1]), int(arguments[2]) or None)
    except Exception as error:
        result = {"error": str(error)}
    print(json.dumps(result))


if __name__ == "__main__":
    worker(sys.argv[1:])
