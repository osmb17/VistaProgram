from __future__ import annotations
from dataclasses import dataclass
from pathlib import Path
from typing import List, Dict, Any, Optional, Tuple
import logging
import fitz  # PyMuPDF

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Low-DPI embedded image enhancement
# ---------------------------------------------------------------------------
# Construction drawings sometimes embed a raster image at only 40–100 DPI
# (the full page is e.g. 2400 × 3300 pt / A1 sheet, but the embedded image is
# only 379 × 647 px → ~46 DPI effective).  Rendering the PDF at 300 DPI just
# upscales the blurry pixels — PyMuPDF adds no new information.
#
# Fix: detect the dominant embedded raster, check its effective DPI, and if
# it is below the threshold, extract it directly, apply LANCZOS upscale +
# unsharp mask (sharpens fine lines), and save it as the page image.
#
# Threshold: 150 DPI.  At 150+ the PyMuPDF render is already usable by Vision.
# Scale target: 300 DPI equivalent, capped at 8× to limit memory.
# ---------------------------------------------------------------------------

_ENHANCE_DPI_THRESHOLD = 150   # below this → enhance
_ENHANCE_TARGET_DPI    = 300   # upscale to reach this effective DPI
_ENHANCE_MAX_SCALE     = 8.0   # never upscale more than 8×
# Minimum fraction of the page area the embedded image's PLACEMENT rect must
# cover before we replace the whole page render with the extracted raster.
# Why: on mixed pages (vector plan view + one embedded raster section view)
# replacing the full render with the raster silently deletes every vector
# element — plan views, dimension strings, mark callouts. Replacement is only
# safe for true scan pages where the raster effectively IS the page.
_ENHANCE_MIN_PAGE_COVERAGE = 0.85


def _enhance_low_dpi_page(
    doc: fitz.Document,
    page: fitz.Page,
    img_path: Path,
) -> Tuple[bool, int, int]:
    """
    Detect a dominant low-resolution embedded raster image on *page*.  If the
    effective DPI is below ``_ENHANCE_DPI_THRESHOLD``, extract the image
    directly from the PDF, upscale it with LANCZOS resampling, apply an
    unsharp-mask pass to recover line crispness, and overwrite *img_path*.

    Returns:
        (enhanced, width_px, height_px)
        enhanced  — True if the image was replaced with the enhanced version
        width_px, height_px — final image dimensions (enhanced or original)
    """
    try:
        from PIL import Image, ImageFilter
        import io
    except ImportError:
        logger.debug("_enhance_low_dpi_page: Pillow not available — skipping.")
        return False, 0, 0

    page_rect = page.rect  # points (1 pt = 1/72 in)
    page_w_in = page_rect.width  / 72.0
    page_h_in = page_rect.height / 72.0
    if page_w_in <= 0 or page_h_in <= 0:
        return False, 0, 0

    images = page.get_images(full=True)
    if not images:
        return False, 0, 0

    # Find the dominant image (largest pixel area that actually spans most of
    # the page — skip tiny logos / watermarks < 10 % of page area).
    page_pts2 = page_rect.width * page_rect.height   # pts²

    best_xref = None
    best_w_px = 0
    best_h_px = 0
    best_score = 0.0

    for img_info in images:
        xref  = img_info[0]
        w_px  = img_info[2]   # pixel width
        h_px  = img_info[3]   # pixel height
        if w_px <= 0 or h_px <= 0:
            continue

        # Estimate how much of the page this image fills (heuristic)
        eff_dpi_w = w_px / page_w_in
        eff_dpi_h = h_px / page_h_in
        # "coverage score" — prefer images whose native DPI is consistent with
        # covering the whole page at low resolution
        coverage = min(eff_dpi_w / 72.0, 1.0) * min(eff_dpi_h / 72.0, 1.0)
        score = w_px * h_px * coverage
        if score > best_score:
            best_score = score
            best_xref = xref
            best_w_px = w_px
            best_h_px = h_px

    if best_xref is None:
        return False, 0, 0

    # Guard: the image must actually be PLACED over (almost) the whole page.
    # The score above is a DPI-consistency proxy computed from pixel counts —
    # it says nothing about where the image is drawn. Use the real placement
    # rect(s); if the largest placement covers < _ENHANCE_MIN_PAGE_COVERAGE of
    # the page, this is a mixed vector+raster sheet and overwriting the render
    # would destroy the vector content (plan views, dims, mark callouts).
    try:
        placement_rects = page.get_image_rects(best_xref) or []
    except Exception as exc:
        logger.debug("_enhance_low_dpi_page: get_image_rects failed for xref %d: %s", best_xref, exc)
        placement_rects = []
    covered_pts2 = max((abs(r.width * r.height) for r in placement_rects), default=0.0)
    if page_pts2 <= 0 or (covered_pts2 / page_pts2) < _ENHANCE_MIN_PAGE_COVERAGE:
        logger.debug(
            "_enhance_low_dpi_page: dominant image covers %.0f%% of page (< %.0f%%) — "
            "keeping full PyMuPDF render to preserve vector content.",
            100.0 * covered_pts2 / page_pts2 if page_pts2 > 0 else 0.0,
            100.0 * _ENHANCE_MIN_PAGE_COVERAGE,
        )
        return False, 0, 0

    # Compute effective DPI of the dominant image
    eff_dpi = min(best_w_px / page_w_in, best_h_px / page_h_in)
    if eff_dpi >= _ENHANCE_DPI_THRESHOLD:
        return False, 0, 0   # Already sharp enough

    # Extract raw image data from the PDF
    img_data = doc.extract_image(best_xref)
    if not img_data or not img_data.get("image"):
        logger.debug("_enhance_low_dpi_page: extract_image failed for xref %d", best_xref)
        return False, 0, 0

    try:
        pil_img = Image.open(io.BytesIO(img_data["image"])).convert("RGB")
    except Exception as exc:
        logger.debug("_enhance_low_dpi_page: PIL could not open extracted image: %s", exc)
        return False, 0, 0

    # Scale factor to reach target DPI
    scale = min(_ENHANCE_MAX_SCALE, max(2.0, _ENHANCE_TARGET_DPI / max(eff_dpi, 1.0)))
    new_w = int(pil_img.width  * scale)
    new_h = int(pil_img.height * scale)

    upscaled  = pil_img.resize((new_w, new_h), Image.LANCZOS)
    sharpened = upscaled.filter(
        ImageFilter.UnsharpMask(radius=1.5, percent=150, threshold=3)
    )
    sharpened.save(str(img_path), "PNG", optimize=False)

    logger.info(
        "_enhance_low_dpi_page: embedded image %dpx×%dpx (eff_dpi=%.0f) "
        "→ upscaled %.1f× to %dpx×%dpx — saved %s",
        best_w_px, best_h_px, eff_dpi, scale, new_w, new_h, img_path.name,
    )
    return True, new_w, new_h

@dataclass
class PageArtifact:
    page_number: int
    image_path: Path
    width: int
    height: int
    words: List[Dict[str, Any]]
    is_scanned: bool = False
    # Source page size in PDF POINTS (1 pt = 1/72 in), captured at render time.
    #
    # Why this is stored rather than recomputed from a DPI constant: the render
    # DPI is not fixed. render_pdf_to_pages() raises it per page for small
    # sheets (min_longest_px / min_shortest_px), and _enhance_low_dpi_page()
    # can replace the render entirely with an extracted embedded raster whose
    # dimensions have no relation to any DPI setting. The only reliable scale
    # factor is (rendered pixels / page points), measured from the actual
    # artifacts, so both halves of that ratio are recorded here.
    #
    # 0.0 means "unknown" — callers must then leave coordinates untouched.
    page_width_pt: float = 0.0
    page_height_pt: float = 0.0
    pdf_frame_aligned: bool = True  # false for unproven embedded-image/rotated placement

def render_pdf_to_pages(
    pdf_path: Path,
    out_dir: Path,
    dpi: int = 300,
    min_longest_px: int = 1800,
    min_shortest_px: int = 1200,
) -> List[PageArtifact]:
    """Render each page of a PDF to a PNG image.

    For small-format PDFs (e.g. parametric plan elements that are only a few
    inches), the default 300 DPI can produce images that are too small for the
    vision model to read barlist callouts reliably.

    Two minimum-pixel guards are applied independently and the highest required
    DPI wins:

    - ``min_longest_px``: ensures the longest pixel dimension is at least this
      value.  Handles square-ish small pages (e.g. 2"×3" flatslab drawings).
    - ``min_shortest_px``: ensures the *shortest* pixel dimension meets a floor.
      Handles narrow panoramic/landscape drawings where the long side already
      exceeds ``min_longest_px`` but the short side is still too small to read
      text (e.g. a 6"×3" landscape shopdrawing).

    Letter-size and larger pages are unaffected — 300 DPI already exceeds both
    minimums for any dimension ≥ 4 inches.
    """
    pages_dir = out_dir / "pages"
    pages_dir.mkdir(parents=True, exist_ok=True)

    doc = fitz.open(pdf_path)
    artifacts: List[PageArtifact] = []

    for i in range(len(doc)):
        page = doc[i]
        # Compute effective DPI: bump up for small pages so the LLM can read
        # fine text (barlist callouts, rebar annotations).
        r = page.rect  # in points (1 pt = 1/72 inch)
        max_dim_pts = max(r.width, r.height)
        min_dim_pts = min(r.width, r.height)
        min_dpi_long = (int(min_longest_px * 72 / max_dim_pts) + 1) if max_dim_pts > 0 else dpi
        min_dpi_short = (int(min_shortest_px * 72 / min_dim_pts) + 1) if min_dim_pts > 0 else dpi
        effective_dpi = max(dpi, min_dpi_long, min_dpi_short)
        if effective_dpi != dpi:
            logger.debug(
                "render_pdf_to_pages: page %d of %s is small (%.1fpt × %.1fpt) "
                "— raising DPI from %d to %d (min_longest=%d, min_shortest=%d)",
                i + 1, pdf_path.name, max_dim_pts, min_dim_pts,
                dpi, effective_dpi, min_longest_px, min_shortest_px,
            )
        pix = page.get_pixmap(dpi=effective_dpi)
        img_path = pages_dir / f"page_{i+1:03d}.png"
        pix.save(str(img_path))

        # Detect low-DPI embedded raster images (e.g. cage detail drawings
        # embedded at ~46 DPI).  If found, extract + upscale with LANCZOS and
        # overwrite the PyMuPDF render so Vision sees a sharper image.
        enhanced, enh_w, enh_h = _enhance_low_dpi_page(doc, page, img_path)
        final_w = enh_w if enhanced else pix.width
        final_h = enh_h if enhanced else pix.height

        raw_words = page.get_text("words") or []
        words = []
        for w in raw_words:
            x0,y0,x1,y1,txt,*_ = w
            words.append({"text": txt, "bbox": [float(x0),float(y0),float(x1),float(y1)], "source":"pdf", "conf":1.0})

        artifacts.append(PageArtifact(
            page_number=i+1,
            image_path=img_path,
            width=final_w,
            height=final_h,
            words=words,
            is_scanned=False,
            page_width_pt=float(r.width),
            page_height_pt=float(r.height),
            pdf_frame_aligned=not enhanced and page.rotation == 0,
        ))
    return artifacts

# ---------------------------------------------------------------------------
# Word coordinate spaces
# ---------------------------------------------------------------------------
# This module emits word bboxes in TWO different coordinate spaces, and mixing
# them silently produces crops of the wrong part of the page:
#
#   POINT-space (PDF user units, 1 pt = 1/72 in) — bboxes come straight from
#     the PDF text layer and are bounded by page.rect:
#       render_pdf_to_pages()            source="pdf"
#       extract_words_from_page_pdfplumber()  source="pdfplumber"
#
#   PIXEL-space (rendered page image) — bboxes are measured on the PNG that
#     render_pdf_to_pages() wrote, so they are already bounded by the image:
#       ocr_words_for_page()             source="ocr"
#       ocr_words_for_page_surya()       source="surya"
#
# Anything that crops the rendered page image needs PIXEL-space boxes.
# ---------------------------------------------------------------------------

# Word sources whose bboxes are in PDF points and therefore need scaling.
POINT_SPACE_WORD_SOURCES = frozenset({"pdf", "pdfplumber"})

# Word sources already measured on the rendered image — never rescale these.
PIXEL_SPACE_WORD_SOURCES = frozenset({"ocr", "surya"})


def words_to_pixel_space(
    words: List[Dict[str, Any]],
    page_width_pt: float,
    page_height_pt: float,
    image_width_px: int,
    image_height_px: int,
) -> List[Dict[str, Any]]:
    """
    Return *words* with every POINT-space bbox scaled into the rendered page's
    PIXEL space. Words already in pixel space are passed through unchanged.

    The scale factors are derived from the measured artifacts:

        scale_x = image_width_px  / page_width_pt
        scale_y = image_height_px / page_height_pt

    and NOT from a DPI constant. The render DPI varies per page (small sheets
    are rendered higher so callouts stay legible) and _enhance_low_dpi_page()
    may substitute an embedded raster of unrelated size, so a hard-coded
    300/72 would be wrong on exactly the pages that matter most. x and y are
    scaled independently because an enhanced raster need not preserve the
    page's aspect ratio.

    Pass-through (returns the input unchanged) when the transform cannot be
    trusted: missing page dimensions, non-positive image dimensions, or a word
    whose source is not a known point space. Unknown sources are left alone
    deliberately — silently scaling coordinates that were already pixels is
    the more damaging failure.

    Idempotent: a word already converted by this function is left alone on a
    second call. Input is never mutated; converted words are shallow copies.
    """
    if page_width_pt <= 0 or page_height_pt <= 0:
        logger.debug(
            "words_to_pixel_space: page size unknown (%.3f x %.3f pt) — "
            "returning words unchanged.", page_width_pt, page_height_pt,
        )
        return words
    if image_width_px <= 0 or image_height_px <= 0:
        logger.debug(
            "words_to_pixel_space: image size invalid (%s x %s px) — "
            "returning words unchanged.", image_width_px, image_height_px,
        )
        return words

    scale_x = float(image_width_px) / float(page_width_pt)
    scale_y = float(image_height_px) / float(page_height_pt)

    out: List[Dict[str, Any]] = []
    converted = 0
    for w in words:
        source = str(w.get("source") or "")
        bbox = w.get("bbox")
        if source not in POINT_SPACE_WORD_SOURCES or not bbox or len(bbox) != 4:
            out.append(w)
            continue
        # Idempotent: a word this function already converted carries
        # bbox_space="pixel" while keeping its original source, so a second
        # call must not scale it again.
        if w.get("bbox_space") == "pixel":
            out.append(w)
            continue
        x0, y0, x1, y1 = (float(v) for v in bbox)
        scaled = dict(w)
        scaled["bbox"] = [x0 * scale_x, y0 * scale_y, x1 * scale_x, y1 * scale_y]
        # Record the space so a later consumer cannot double-convert.
        scaled["bbox_space"] = "pixel"
        scaled["bbox_source_space"] = source
        out.append(scaled)
        converted += 1

    if converted:
        logger.debug(
            "words_to_pixel_space: scaled %d/%d word bbox(es) by "
            "(%.4f, %.4f) [page %.1fx%.1f pt -> image %dx%d px]",
            converted, len(words), scale_x, scale_y,
            page_width_pt, page_height_pt, image_width_px, image_height_px,
        )
    return out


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


# ---------------------------------------------------------------------------
# pdfplumber — vector-layer table extraction (MIT license)
# ---------------------------------------------------------------------------
# Reads tables directly from the PDF's text/path layer without rasterizing.
# Much faster and more accurate than OCR for digital (non-scanned) PDFs.
# Falls back gracefully if pdfplumber is not installed.
# ---------------------------------------------------------------------------

def extract_tables_from_page_pdfplumber(
    pdf_path: Path,
    page_number: int,          # 1-based
    table_settings: Optional[Dict[str, Any]] = None,
) -> List[List[List[Optional[str]]]]:
    """
    Extract tables from a single PDF page using pdfplumber's vector-layer parser.

    Returns a list of tables; each table is a list of rows; each row is a list
    of cell strings (or None for empty cells).  Returns [] if no tables found
    or if pdfplumber is unavailable.

    Args:
        pdf_path:       Path to the source PDF.
        page_number:    1-based page index.
        table_settings: Optional pdfplumber table-extraction settings dict.
                        Pass None to use pdfplumber's smart defaults.
    """
    try:
        import pdfplumber
    except ImportError:
        logger.debug("pdfplumber not installed — skipping vector table extraction.")
        return []

    try:
        with pdfplumber.open(str(pdf_path)) as pdf:
            if page_number < 1 or page_number > len(pdf.pages):
                logger.warning(
                    "pdfplumber: page_number %d out of range (PDF has %d pages).",
                    page_number, len(pdf.pages),
                )
                return []

            page = pdf.pages[page_number - 1]  # pdfplumber uses 0-based index
            kwargs = {"table_settings": table_settings} if table_settings else {}
            tables = page.extract_tables(**kwargs)
            logger.info(
                "pdfplumber: page %d — extracted %d table(s).",
                page_number, len(tables),
            )
            return tables or []
    except Exception as exc:
        logger.warning("pdfplumber: error on page %d: %s", page_number, exc)
        return []


def extract_words_from_page_pdfplumber(
    pdf_path: Path,
    page_number: int,  # 1-based
) -> List[Dict[str, Any]]:
    """
    Extract words with bounding boxes from a single PDF page using pdfplumber.

    Returns the same [{text, bbox, source, conf}] schema used by
    render_pdf_to_pages() / ocr_words_for_page() for easy interchange.
    """
    try:
        import pdfplumber
    except ImportError:
        logger.debug("pdfplumber not installed — skipping word extraction.")
        return []

    try:
        with pdfplumber.open(str(pdf_path)) as pdf:
            if page_number < 1 or page_number > len(pdf.pages):
                return []

            page = pdf.pages[page_number - 1]
            raw = page.extract_words() or []
            words = []
            for w in raw:
                words.append({
                    "text": w.get("text", ""),
                    "bbox": [
                        float(w.get("x0", 0)),
                        float(w.get("top", 0)),
                        float(w.get("x1", 0)),
                        float(w.get("bottom", 0)),
                    ],
                    "source": "pdfplumber",
                    "conf": 1.0,
                })
            return words
    except Exception as exc:
        logger.warning("pdfplumber words: error on page %d: %s", page_number, exc)
        return []


# ---------------------------------------------------------------------------
# camelot — lattice + stream table extraction (MIT license)
# ---------------------------------------------------------------------------
# Offers two algorithms:
#   "lattice" — uses visible grid lines (ideal for bar schedules with borders)
#   "stream"  — uses whitespace gaps (better for borderless tables)
# Returns pandas DataFrames via camelot.core.TableList.
# ---------------------------------------------------------------------------

def extract_tables_camelot(
    pdf_path: Path,
    page_number: int,          # 1-based
    flavor: str = "lattice",   # "lattice" or "stream"
) -> List[Any]:
    """
    Extract tables from a single PDF page using camelot.

    Returns a list of pandas DataFrames (one per detected table).
    Returns [] if camelot is unavailable or no tables are found.

    Args:
        pdf_path:    Path to the source PDF.
        page_number: 1-based page index.
        flavor:      "lattice" for grid-bordered tables (bar schedules),
                     "stream" for whitespace-delimited tables.
    """
    try:
        import camelot
    except ImportError:
        logger.debug("camelot not installed — skipping camelot table extraction.")
        return []

    try:
        tables = camelot.read_pdf(  # type: ignore[attr-defined]
            str(pdf_path),
            pages=str(page_number),
            flavor=flavor,
        )
        logger.info(
            "camelot (%s): page %d — found %d table(s).",
            flavor, page_number, len(tables),
        )
        return [t.df for t in tables]
    except Exception as exc:
        logger.warning("camelot (%s): error on page %d: %s", flavor, page_number, exc)
        return []


# ---------------------------------------------------------------------------
# surya-ocr — neural OCR engine (GPL-3.0, opt-in via env var)
# ---------------------------------------------------------------------------
# Better than pytesseract on construction drawings with dense annotations,
# hand-written marks, or low-contrast text.
#
# Opt-in: set VISTA_OCR_ENGINE=surya in the environment.
# Models are cached at module level after the first load to avoid reloading
# them on every page (models are ~200 MB each and take ~3 s to load).
# ---------------------------------------------------------------------------

# Module-level cache — populated on first call, reused for all subsequent pages.
_surya_det_model: Any = None
_surya_det_processor: Any = None
_surya_rec_model: Any = None
_surya_rec_processor: Any = None
_surya_models_loaded: bool = False


def _load_surya_models() -> bool:
    """
    Load surya OCR models into module-level cache.
    Returns True on success, False if surya is unavailable.
    """
    global _surya_det_model, _surya_det_processor
    global _surya_rec_model, _surya_rec_processor, _surya_models_loaded

    if _surya_models_loaded:
        return True

    try:
        from surya.model.detection.model import load_model as load_det_model
        from surya.model.detection.processor import load_processor as load_det_processor  # type: ignore[attr-defined]
        from surya.model.recognition.model import load_model as load_rec_model  # type: ignore[import-untyped]
        from surya.model.recognition.processor import load_processor as load_rec_processor  # type: ignore[attr-defined]

        logger.info("Loading surya OCR models (first use — may take a few seconds)...")
        _surya_det_model = load_det_model()
        _surya_det_processor = load_det_processor()
        _surya_rec_model = load_rec_model()
        _surya_rec_processor = load_rec_processor()
        _surya_models_loaded = True
        logger.info("surya OCR models loaded and cached.")
        return True
    except ImportError:
        logger.debug("surya-ocr not installed — neural OCR unavailable.")
        return False
    except Exception as exc:
        logger.warning("surya model load failed: %s", exc)
        return False


def ocr_words_for_page_surya(image_path: Path) -> List[Dict[str, Any]]:
    """
    Run surya neural OCR on a page image and return words with bounding boxes.

    Returns the same [{text, bbox, source, conf}] schema used by the rest of
    the pipeline.  Falls back silently to [] if surya is unavailable.

    Intended usage — in pipeline code:
        import os
        from .ingest import ocr_words_for_page, ocr_words_for_page_surya

        if os.environ.get("VISTA_OCR_ENGINE") == "surya":
            words = ocr_words_for_page_surya(artifact.image_path)
        else:
            words = ocr_words_for_page(artifact.image_path)
    """
    if not _load_surya_models():
        return []

    try:
        from PIL import Image as PILImage
        from surya.ocr import run_ocr

        img = PILImage.open(str(image_path)).convert("RGB")
        # surya expects a list of images and a list of language lists
        results = run_ocr(
            [img],
            [["en"]],
            _surya_det_model,
            _surya_det_processor,
            _surya_rec_model,
            _surya_rec_processor,
        )

        words: List[Dict[str, Any]] = []
        if not results:
            return words

        page_result = results[0]
        for line in getattr(page_result, "text_lines", []):
            text = getattr(line, "text", "").strip()
            if not text:
                continue
            conf = float(getattr(line, "confidence", 0.9))
            bbox_obj = getattr(line, "bbox", None)
            if bbox_obj is not None:
                # surya bbox is [x0, y0, x1, y1]
                bbox = [float(v) for v in bbox_obj]
            else:
                bbox = [0.0, 0.0, 0.0, 0.0]

            words.append({
                "text": text,
                "bbox": bbox,
                "source": "surya",
                "conf": max(0.0, min(1.0, conf)),
            })

        logger.info(
            "surya OCR: %s — extracted %d text lines.",
            image_path.name, len(words),
        )
        return words

    except Exception as exc:
        logger.warning("surya OCR error on %s: %s", image_path, exc)
        return []
