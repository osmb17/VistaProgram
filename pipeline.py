from __future__ import annotations
from pathlib import Path
from typing import List, Optional
from PIL import Image
from tqdm import tqdm

from .ingest import render_pdf_to_pages, ocr_words_for_page
from .region_propose import propose_regions
from .llm_claude import ClaudeExtractor
from .validate import attach
from .fallback import decide
from .merge import merge_region_and_page
from .export import export_all

def crop(img: Image.Image, bbox_xywh):
    x,y,w,h = bbox_xywh
    return img.crop((x, y, x+w, y+h))

def run(pdf: Path, out_dir: Path, job_id: str,
        pages: Optional[List[int]] = None,
        dpi: int = 300,
        model: str = "claude-3-5-sonnet-latest",
        ocr: bool = False) -> None:

    out_dir.mkdir(parents=True, exist_ok=True)
    page_artifacts = render_pdf_to_pages(pdf, out_dir, dpi=dpi)

    extractor = ClaudeExtractor(model=model)
    all_records = []

    for p in tqdm(page_artifacts, desc="Pages"):
        if pages and p.page_number not in pages:
            continue

        page_img = Image.open(p.image_path).convert("RGB")

        if ocr:
            try:
                p.words = ocr_words_for_page(p.image_path)
                p.is_scanned = True
            except Exception:
                p.is_scanned = True  # proceed with empty words

        regions = propose_regions(p.words, p.width, p.height, page_number=p.page_number)

        region_records=[]
        for reg in regions:
            crop_img = crop(page_img, reg.bbox_xywh)
            data = extractor.extract_region(crop_img)
            for raw in data.get("structures", []):
                region_records.append(
                    attach(job_id, None, p.page_number, reg.region_id, reg.bbox_xywh, raw, extraction_source="region")
                )

        fb = decide(p.is_scanned, p.words, len(regions), region_records)
        page_records=[]
        if fb.run_whole_page:
            data = extractor.extract_page(page_img)
            for raw in data.get("structures", []):
                page_records.append(
                    attach(job_id, None, p.page_number, None, None, raw, extraction_source="whole_page")
                )

        all_records.extend(merge_region_and_page(region_records, page_records))

    export_all(all_records, out_dir)
