from __future__ import annotations
from dataclasses import dataclass
from pathlib import Path
from typing import List, Dict, Any
import fitz  # PyMuPDF

@dataclass
class PageArtifact:
    page_number: int
    image_path: Path
    width: int
    height: int
    words: List[Dict[str, Any]]
    is_scanned: bool = False

def render_pdf_to_pages(pdf_path: Path, out_dir: Path, dpi: int = 300) -> List[PageArtifact]:
    pages_dir = out_dir / "pages"
    pages_dir.mkdir(parents=True, exist_ok=True)

    doc = fitz.open(pdf_path)
    artifacts: List[PageArtifact] = []

    for i in range(len(doc)):
        page = doc[i]
        pix = page.get_pixmap(dpi=dpi)
        img_path = pages_dir / f"page_{i+1:03d}.png"
        pix.save(str(img_path))

        raw_words = page.get_text("words") or []
        words = []
        for w in raw_words:
            x0,y0,x1,y1,txt,*_ = w
            words.append({"text": txt, "bbox": [float(x0),float(y0),float(x1),float(y1)], "source":"pdf", "conf":1.0})

        artifacts.append(PageArtifact(
            page_number=i+1,
            image_path=img_path,
            width=pix.width,
            height=pix.height,
            words=words,
            is_scanned=False
        ))
    return artifacts

def ocr_words_for_page(image_path: Path) -> List[Dict[str, Any]]:
    import pytesseract
    import cv2

    img = cv2.imread(str(image_path))
    if img is None:
        raise RuntimeError(f"Could not read image: {image_path}")

    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    gray = cv2.bilateralFilter(gray, 5, 50, 50)
    _, th = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)

    data = pytesseract.image_to_data(th, output_type=pytesseract.Output.DICT)
    words = []
    n = len(data.get("text", []))
    for i in range(n):
        txt = (data["text"][i] or "").strip()
        if not txt:
            continue
        conf = float(data["conf"][i]) if str(data["conf"][i]).strip() != "-1" else 0.0
        x = float(data["left"][i]); y = float(data["top"][i])
        w = float(data["width"][i]); h = float(data["height"][i])
        words.append({"text": txt, "bbox": [x, y, x+w, y+h], "source":"ocr", "conf": max(0.0, min(1.0, conf/100.0))})
    return words
