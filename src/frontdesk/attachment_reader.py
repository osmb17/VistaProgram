"""Read what an RFQ attachment actually says.

Two layers, both reusing PRO's document infrastructure and neither doing any
engineering takeoff:

* OCR (free, automatic at intake): a PDF with no text layer is rendered and
  read with the same Tesseract path PRO uses for weak-text pages
  (``src.ingest.ocr_words_for_page``). OCR text is shown to the reviewer as
  OCR text; it is never parsed into order fields or items, because a misread
  digit would look like a real quantity.

* Page reading (a model call, only when enabled or asked for): each page image
  goes through PRO's Claude client (``ClaudeExtractor``: same model, retry and
  request settings) with a document-reading prompt. The answer is a
  description of the page: who it is for, what is asked for and how many,
  what each assembly is made of, and what could not be read.

Every result is an unapproved suggestion with the page it came from. The
number of assemblies and the quantity per assembly are separate fields and are
never multiplied here; no bar total, cut length or weight is computed. PRO
takeoff and its deterministic calculations are not called.
"""
from __future__ import annotations

import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

OCR_DPI = 200
OCR_MAX_PAGES = 6
OCR_MIN_CONF = 0.5
READ_DPI = 150
READ_MAX_PAGES = 3            # per attachment
READ_MAX_TOKENS = 3000
EXCERPT_CHARS = 1500
_KINDS = ("rfq_form", "quote_or_invoice", "shop_detail", "engineering_drawing", "photo_or_sketch",
          "letter", "other")
_ROLES = ("customer", "contractor", "engineer", "owner", "supplier", "detailer", "contact", "other")

PROMPT = """You are reading one page of a document attached to an email sent to a rebar fabricator \
(Vista Steel). Describe ONLY what this page shows. You are not doing a takeoff.

Rules:
- Copy names, numbers and callouts exactly as written. If something is not legible, do not guess: \
put it in "unreadable" with where it is on the page.
- "count" is how many assemblies (cages, bollards, pedestals ...) are requested. "qty" is a quantity \
PER ONE assembly as drawn. Keep them separate. Never multiply them and never report a total you \
computed. If the page itself prints a total, copy it into "printed_totals" with its text.
- If you cannot tell whether a number is per assembly or for the whole job, set "per" to "unclear".
- Vista Steel (and its staff, e.g. a detailer named on a shop detail) is the fabricator, never the customer.
- Use null for anything the page does not state.

Return one JSON object and nothing else:
{
 "kind": "rfq_form|quote_or_invoice|shop_detail|engineering_drawing|photo_or_sketch|letter|other",
 "summary": "one or two plain sentences on what this page is and asks for",
 "parties": [{"role": "customer|contractor|engineer|owner|supplier|detailer|contact|other", "name": "", "phone": null, "evidence": "text as written"}],
 "project": {"name": null, "number": null, "site": null, "evidence": null},
 "request": {"type": "rfq|order|quote_issued|null", "evidence": null},
 "assemblies": [{"name": "", "count": null, "count_evidence": null,
                 "reinforcement": [{"text": "callout as written", "qty": null, "per": "assembly|job|unclear", "bar_size": null, "note": null}],
                 "dimensions": [{"label": "", "value": "as written"}]}],
 "printed_totals": [{"text": ""}],
 "delivery": {"method": null, "address": null, "date": null, "evidence": null},
 "unreadable": [{"what": "", "where": ""}],
 "conflicts": [{"text": ""}]
}

File name: __FILENAME__ (page __PAGE__ of __PAGES__).
Text found on this page by software (may be incomplete or misread; the image is the authority):
<<<
__PAGE_TEXT__
>>>
"""


@dataclass
class PageRead:
    """One page as software sees it before any model call."""
    number: int                      # 1-based
    text: str = ""
    method: str = "none"             # "text" | "ocr" | "none"
    ocr_confidence: Optional[float] = None


@dataclass
class Usage:
    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    failed: int = 0
    notes: List[str] = field(default_factory=list)


def _open(data: bytes):
    import fitz  # PyMuPDF (already a PRO dependency)
    doc = fitz.open(stream=data, filetype="pdf")
    if doc.needs_pass:
        doc.close()
        raise ValueError("password-protected")
    return doc


def _lines_from_words(words: List[Dict[str, Any]]) -> Tuple[str, Optional[float]]:
    """OCR words -> reading-order lines; mean confidence of the kept words."""
    keep = [w for w in words if float(w.get("conf") or 0.0) >= OCR_MIN_CONF and str(w.get("text") or "").strip()]
    if not keep:
        return "", None
    heights = sorted(w["bbox"][3] - w["bbox"][1] for w in keep)
    row_h = max(8.0, heights[len(heights) // 2] * 0.7)
    rows: List[List[Dict[str, Any]]] = []
    for w in sorted(keep, key=lambda w: (w["bbox"][1], w["bbox"][0])):
        if rows and abs(rows[-1][0]["bbox"][1] - w["bbox"][1]) <= row_h:
            rows[-1].append(w)
        else:
            rows.append([w])
    text = "\n".join(" ".join(str(w["text"]) for w in sorted(r, key=lambda w: w["bbox"][0])) for r in rows)
    return text, sum(float(w["conf"]) for w in keep) / len(keep)


def ocr_pdf(data: bytes, max_pages: int = OCR_MAX_PAGES) -> Tuple[Optional[str], Optional[float], Optional[str]]:
    """(text, mean confidence, note) for a PDF with no text layer, using PRO's
    OCR. ``(None, None, reason)`` when OCR is unavailable or finds nothing."""
    try:
        from ..ingest import ocr_words_for_page
        doc = _open(data)
    except Exception:
        return None, None, "OCR is not available on this server"
    parts: List[str] = []
    confs: List[float] = []
    try:
        n = doc.page_count
        with tempfile.TemporaryDirectory() as tmp:
            for i in range(min(n, max_pages)):
                png = Path(tmp) / f"p{i}.png"
                doc[i].get_pixmap(dpi=OCR_DPI).save(str(png))
                try:
                    text, conf = _lines_from_words(ocr_words_for_page(png))
                except Exception:
                    return None, None, "OCR is not available on this server"
                if text.strip():
                    parts.append(text if n == 1 else f"[page {i + 1}]\n{text}")
                    if conf is not None:
                        confs.append(conf)
    finally:
        doc.close()
    if not parts:
        return None, None, None
    return "\n".join(parts), (sum(confs) / len(confs) if confs else None), None


def page_reads(data: bytes, max_pages: int = READ_MAX_PAGES, *, ocr: bool = True) -> Tuple[List[PageRead], int]:
    """Per-page text (text layer, else OCR) for the first pages, and the page count."""
    doc = _open(data)
    out: List[PageRead] = []
    try:
        n = doc.page_count
        for i in range(min(n, max_pages)):
            t = str(doc[i].get_text("text") or "").strip()
            out.append(PageRead(number=i + 1, text=t, method="text" if t else "none"))
    finally:
        doc.close()
    if ocr and any(p.method == "none" for p in out):
        try:
            from ..ingest import ocr_words_for_page
            doc = _open(data)
            try:
                with tempfile.TemporaryDirectory() as tmp:
                    for p in out:
                        if p.method != "none":
                            continue
                        png = Path(tmp) / f"p{p.number}.png"
                        doc[p.number - 1].get_pixmap(dpi=OCR_DPI).save(str(png))
                        text, conf = _lines_from_words(ocr_words_for_page(png))
                        if text.strip():
                            p.text, p.method, p.ocr_confidence = text, "ocr", conf
            finally:
                doc.close()
        except Exception:
            pass                                   # OCR is a hint here; the image is still read
    return out, n


def _s(v: Any, cap: int = 300) -> Optional[str]:
    if v is None or isinstance(v, (dict, list, bool)):
        return None
    s = " ".join(str(v).split())
    return s[:cap] if s and s.lower() not in ("null", "none", "n/a") else None


def _int(v: Any) -> Optional[int]:
    if isinstance(v, bool):
        return None
    if isinstance(v, int):
        return v if 0 < v < 100000 else None
    if isinstance(v, float) and v.is_integer():
        return int(v) if 0 < v < 100000 else None
    if isinstance(v, str) and v.strip().isdigit():
        return _int(int(v.strip()))
    return None


def _list(v: Any, cap: int) -> List[Dict[str, Any]]:
    return [x for x in v if isinstance(x, dict)][:cap] if isinstance(v, list) else []


def normalize(raw: Any, filename: str, page: int, pages: int, method: str,
              model: Optional[str]) -> Dict[str, Any]:
    """A model answer -> the stored reading. Only known fields survive, text
    is clipped, and a quantity keeps its "per" (assembly / job / unclear)."""
    def obj(v: Any) -> Dict[str, Any]:
        return v if isinstance(v, dict) else {}

    d = obj(raw)
    kind = _s(d.get("kind"), 40)
    proj, req, dlv = obj(d.get("project")), obj(d.get("request")), obj(d.get("delivery"))
    rtype = _s(req.get("type"), 20)
    assemblies = []
    for a in _list(d.get("assemblies"), 12):
        reinf = []
        for r in _list(a.get("reinforcement"), 40):
            per = _s(r.get("per"), 12)
            reinf.append({"text": _s(r.get("text"), 200), "qty": _int(r.get("qty")),
                          "per": per if per in ("assembly", "job") else "unclear",
                          "bar_size": _s(r.get("bar_size"), 8), "note": _s(r.get("note"), 200)})
        assemblies.append({
            "name": _s(a.get("name"), 80), "count": _int(a.get("count")),
            "count_evidence": _s(a.get("count_evidence"), 200),
            "reinforcement": [r for r in reinf if r["text"]],
            "dimensions": [{"label": _s(x.get("label"), 60), "value": _s(x.get("value"), 60)}
                           for x in _list(a.get("dimensions"), 40) if _s(x.get("value"), 60)]})
    return {
        "attachment": filename, "page": page, "pages": pages, "method": method, "model": model,
        "kind": kind if kind in _KINDS else "other",
        "summary": _s(d.get("summary"), 400),
        "parties": [{"role": (_s(p.get("role"), 20) if _s(p.get("role"), 20) in _ROLES else "other"),
                     "name": _s(p.get("name"), 120), "phone": _s(p.get("phone"), 40),
                     "evidence": _s(p.get("evidence"), 200)}
                    for p in _list(d.get("parties"), 10) if _s(p.get("name"), 120)],
        "project": {"name": _s(proj.get("name"), 160), "number": _s(proj.get("number"), 60),
                    "site": _s(proj.get("site"), 200), "evidence": _s(proj.get("evidence"), 200)},
        "request": {"type": rtype if rtype in ("rfq", "order", "quote_issued") else None,
                    "evidence": _s(req.get("evidence"), 200)},
        "assemblies": assemblies,
        "printed_totals": [{"text": _s(x.get("text"), 160)} for x in _list(d.get("printed_totals"), 20)
                           if _s(x.get("text"), 160)],
        "delivery": {"method": _s(dlv.get("method"), 30), "address": _s(dlv.get("address"), 200),
                     "date": _s(dlv.get("date"), 60), "evidence": _s(dlv.get("evidence"), 200)},
        "unreadable": [{"what": _s(x.get("what"), 160), "where": _s(x.get("where"), 120)}
                       for x in _list(d.get("unreadable"), 20) if _s(x.get("what"), 160)],
        "conflicts": [{"text": _s(x.get("text"), 240)} for x in _list(d.get("conflicts"), 10)
                      if _s(x.get("text"), 240)],
    }


# A page reader: (prompt, PIL image) -> {"text", "input_tokens", "output_tokens"} or None.
PageCall = Callable[[str, Any], Optional[Dict[str, Any]]]


def pro_page_call(model: Optional[str] = None) -> Tuple[PageCall, str]:
    """The page reader backed by PRO's Claude client (same model default,
    retry/backoff and request settings as PRO; no takeoff code involved)."""
    from ..llm_claude import DEFAULT_PRO_MODEL, ClaudeExtractor, _encode_image_for_api
    name = model or DEFAULT_PRO_MODEL
    ext = ClaudeExtractor(model=name)

    def call(prompt: str, image: Any) -> Optional[Dict[str, Any]]:
        media_type, b64, _size = _encode_image_for_api(image)
        return ext._invoke_model(prompt=prompt, image_b64=b64, media_type=media_type,
                                 max_tokens=READ_MAX_TOKENS, context="frontdesk_page_read",
                                 slug="frontdesk_page_read")
    return call, name


LARGE_SHEET_IN = 24.0         # longer side; a D-size drawing is 36-42 in
PROMPT_VERSION = "v1"
SCAN_MAX_PAGES = 40


def page_info(data: bytes, max_scan: int = SCAN_MAX_PAGES) -> Tuple[int, List[Dict[str, Any]]]:
    """(page count, per-page facts for the first ``max_scan`` pages): text
    layer (no OCR, so this is cheap), sheet size in inches, whether the page
    carries an image. Used to choose which pages are worth reading."""
    doc = _open(data)
    out: List[Dict[str, Any]] = []
    try:
        n = doc.page_count
        for i in range(min(n, max_scan)):
            pg = doc[i]
            out.append({"number": i + 1, "text": str(pg.get_text("text") or "").strip(),
                        "width_in": round(pg.rect.width / 72.0, 1), "height_in": round(pg.rect.height / 72.0, 1),
                        "has_images": bool(pg.get_images())})
    finally:
        doc.close()
    return n, out


def read_page(filename: str, data: bytes, number: int, call: PageCall, model: Optional[str],
              usage: Usage) -> Optional[Dict[str, Any]]:
    """Read ONE page (1-based) of a PDF with the page reader. Returns the
    normalized reading, or None when the call failed or the answer was not
    usable (counted in ``usage``; nothing is guessed).

    A large drawing sheet is still read, but the model sees it scaled down to
    one image, so small text can be lost: the reading is marked
    ``reduced_resolution`` and the reviewer is told to check the sheet."""
    from PIL import Image
    from ..llm_claude import _try_extract_first_json_object
    doc = _open(data)
    try:
        n = doc.page_count
        if not 1 <= number <= n:
            usage.failed += 1
            usage.notes.append(f"{filename} p{number}: no such page")
            return None
        pg = doc[number - 1]
        text = str(pg.get_text("text") or "").strip()
        method = "text" if text else "image"
        w_in, h_in = pg.rect.width / 72.0, pg.rect.height / 72.0
        large = max(w_in, h_in) > LARGE_SHEET_IN
        dpi = READ_DPI if not large else max(60, int(4000 / max(w_in, h_in)))
        pm = pg.get_pixmap(dpi=dpi)
        img = Image.frombytes("RGB", (pm.width, pm.height), pm.samples)
        if not text and not large:
            try:                                           # OCR is only a hint for the model
                from ..ingest import ocr_words_for_page
                with tempfile.TemporaryDirectory() as tmp:
                    png = Path(tmp) / "p.png"
                    pg.get_pixmap(dpi=OCR_DPI).save(str(png))
                    text, _conf = _lines_from_words(ocr_words_for_page(png))
                    method = "ocr" if text.strip() else "image"
            except Exception:
                text = ""
    finally:
        doc.close()
    prompt = (PROMPT.replace("__FILENAME__", filename).replace("__PAGE__", str(number))
              .replace("__PAGES__", str(n)).replace("__PAGE_TEXT__", (text or "(none)")[:6000]))
    try:
        res = call(prompt, img)
    except Exception as exc:
        usage.failed += 1
        usage.notes.append(f"{filename} p{number}: {type(exc).__name__}")
        return None
    usage.calls += 1
    if not res:
        usage.failed += 1
        usage.notes.append(f"{filename} p{number}: no answer")
        return None
    usage.input_tokens += int(res.get("input_tokens") or 0)
    usage.output_tokens += int(res.get("output_tokens") or 0)
    parsed = _try_extract_first_json_object(str(res.get("text") or ""))
    if not isinstance(parsed, dict):
        usage.failed += 1
        usage.notes.append(f"{filename} p{number}: answer was not JSON")
        return None
    out = normalize(parsed, filename, number, n, "vision+" + method, model)
    out["sheet_in"] = [round(w_in, 1), round(h_in, 1)]
    out["reduced_resolution"] = bool(large)
    out["tokens"] = [int(res.get("input_tokens") or 0), int(res.get("output_tokens") or 0)]
    return out


def read_pdf(filename: str, data: bytes, call: PageCall, model: Optional[str], usage: Usage,
             max_pages: int = READ_MAX_PAGES) -> List[Dict[str, Any]]:
    """Read the first ``max_pages`` pages of one PDF (see ``read_page``)."""
    n, _info = page_info(data, max_pages)
    out = [r for r in (read_page(filename, data, k, call, model, usage)
                       for k in range(1, min(n, max_pages) + 1)) if r is not None]
    if n > max_pages:
        usage.notes.append(f"{filename}: first {max_pages} of {n} pages read")
    return out
