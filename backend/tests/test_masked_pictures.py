"""A picture with a transparency mask is read as the page shows it, not as the black
rectangle its own pixels are (live 2026-12-02)."""
import io

import pytest
from PIL import Image, ImageDraw

from services.workspace.pdf_elements import extract_pdf

fitz = pytest.importorskip("fitz")
# Some test modules replace `fitz` with a MagicMock in sys.modules; PDFs can't be built then.
real_fitz = pytest.mark.skipif(type(fitz).__name__ == "MagicMock" or not hasattr(fitz, "Document"),
                               reason="fitz is mocked in this process")


def _pdf(tmp_path, images):
    doc = fitz.open()
    page = doc.new_page(width=400, height=300)
    page.insert_text((30, 30), "A slide with pictures on it, and some words.")
    for k, im in enumerate(images):
        buf = io.BytesIO()
        im.save(buf, "PNG")
        page.insert_image(fitz.Rect(40 + 160 * k, 60, 180 + 160 * k, 200), stream=buf.getvalue())
    path = tmp_path / "deck.pdf"
    doc.save(path)
    return str(path)


@real_fitz
def test_a_masked_picture_keeps_its_shape_and_a_plain_fill_is_left_out(tmp_path):
    # Black pixels everywhere; only the mask draws the ring.
    ring = Image.new("RGBA", (200, 200), (0, 0, 0, 0))
    ImageDraw.Draw(ring).ellipse((30, 30, 170, 170), outline=(0, 0, 0, 255), width=12)
    fill = Image.new("RGB", (200, 200), (0, 0, 0))
    data = extract_pdf(_pdf(tmp_path, [ring, fill]))
    pics = [e for e in data["elements"] if e["element_type"] == "image" and e["image_bytes"]]
    assert pics and all(_white_share(e["image_bytes"]) > 0.3 for e in pics)


def _white_share(png: bytes) -> float:
    im = Image.open(io.BytesIO(png)).convert("L")
    data = list(im.getdata())
    return sum(v > 200 for v in data) / len(data)
