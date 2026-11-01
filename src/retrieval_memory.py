"""
Retrieval-style memory for bar takeoff.

This is intentionally NOT online learning inside the calculator. It builds a
reviewed corpus from accepted corrections and gold CSVs, then retrieves a few
similar structure archetypes as prompt guidance.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple
import csv
import json
import re
import sqlite3

from .rebar_calculator import parse_dimension

CORPUS_VERSION = "structure_archetype_v1"
DEFAULT_CORPUS_PATH = Path("out/retrieval/structure_archetype_corpus.jsonl")
_CORPUS_CACHE: Dict[str, List[Dict[str, Any]]] = {}

_STOPWORDS = {
    "and", "the", "for", "with", "from", "that", "this", "into", "over", "under",
    "per", "typ", "uno", "detail", "section", "sheet", "plan", "view", "bars",
    "bar", "concrete", "rebar", "new", "typical", "std", "standard",
}

_QTY_SIZE_PATTERN = re.compile(r"(\d+)[ \t]*[Ff]?[ \t]*#[ \t]*(\d{1,2})\b")
_MARK_PATTERN = re.compile(r"\b(?:MK|MARK)\s*([A-Z]?\d{3,4})\b", re.IGNORECASE)


@dataclass(frozen=True)
class RetrievalMatch:
    score: float
    entry: Dict[str, Any]


def _norm_text(*parts: Any) -> str:
    return " ".join(str(p or "") for p in parts).strip()


def tokenize_text(*parts: Any) -> List[str]:
    text = _norm_text(*parts).lower()
    tokens = re.findall(r"[a-z0-9#]+", text)
    out: List[str] = []
    for tok in tokens:
        if len(tok) <= 1:
            continue
        if tok in _STOPWORDS:
            continue
        out.append(tok)
    return out


_ROUND_PIER_RE = re.compile(
    r"\b(?:round|circular|cylindrical)\b[^.;]{0,40}\b(?:pier|pile|shaft|footing|foundation)s?\b"
    r"|\b(?:pier|pile|shaft)s?\b[^.;]{0,40}\b(?:round|circular|cylindrical)\b")


def guess_archetype(*parts: Any, element_type: Optional[str] = None) -> str:
    text = _norm_text(element_type, *parts).lower()
    if any(tok in text for tok in ("bar list", "barlist", "bar schedule", "rebar schedule", "bending schedule", "rfq")):
        return "schedule_page"
    if any(tok in text for tok in ("headwall", "wingwall", "endwall")):
        return "headwall"
    if "collar" in text:
        return "collar"
    if any(tok in text for tok in ("cage", "spiral", "pier cage", "drilled pier", "rack brace", "stirrup", "hoop", "column cage",
                                   "drilled shaft", "caisson")):
        return "cage"
    # A round/circular pier is a circular cage even when the sheet calls it a
    # "concrete base" (e.g. a light-pole base): checked before the pad tokens.
    if _ROUND_PIER_RE.search(text):
        return "cage"
    if any(tok in text for tok in ("pad", "slab", "equipment base", "equipment pad", "concrete base", "foundation pad")):
        return "pad"
    return "general"


def _normalize_location_family(location: Any) -> str:
    text = re.sub(r"[^a-z0-9]+", " ", str(location or "").lower()).strip()
    if not text:
        return ""
    family_rules = (
        ("top of wall", "top_of_wall"),
        ("bottom mat", "bottom_mat"),
        ("top mat", "top_mat"),
        ("wall spreader", "wall_spreaders"),
        ("standee", "standees"),
        ("pipe opening", "pipe_opening_bars"),
        ("wall horizontal", "wall_horizontal"),
        ("footing trans", "footing_transverse"),
        ("footing long", "footing_longitudinal"),
        ("wall vertical", "wall_vertical"),
        ("vert", "wall_vertical"),
        ("double mat", "double_mat"),
        ("hoop", "hoops"),
        ("spiral", "spiral"),
        ("rack brace", "rack_brace"),
    )
    for token, family in family_rules:
        if token in text:
            return family
    return text


def _parse_structure_dims_text(structure_dims: Any) -> Dict[str, Optional[float]]:
    text = str(structure_dims or "").strip()
    if not text:
        return {"length_in": None, "width_in": None, "thickness_in": None}

    dims: List[float] = []
    pieces = re.split(r"\s*[xX]\s*", text)
    for piece in pieces[:3]:
        value = parse_dimension(piece)
        if value > 0:
            dims.append(float(value))
    result = {"length_in": None, "width_in": None, "thickness_in": None}
    if dims:
        result["length_in"] = dims[0]
    if len(dims) >= 2:
        result["width_in"] = dims[1]
    if len(dims) >= 3:
        result["thickness_in"] = dims[2]
    return result


def _parse_dimensions_from_mapping(raw: Dict[str, Any]) -> Dict[str, Optional[float]]:
    return {
        "length_in": float(parse_dimension(raw.get("length") or "")) or None,
        "width_in": float(parse_dimension(raw.get("width") or "")) or None,
        "thickness_in": float(parse_dimension(raw.get("thickness") or "")) or None,
    }


def _dimension_ratios(length_in: Optional[float], width_in: Optional[float], thickness_in: Optional[float]) -> Dict[str, Optional[float]]:
    def _safe_ratio(a: Optional[float], b: Optional[float]) -> Optional[float]:
        if not a or not b or a <= 0 or b <= 0:
            return None
        return round(max(a, b) / min(a, b), 4)

    return {
        "ratio_lw": _safe_ratio(length_in, width_in),
        "ratio_lt": _safe_ratio(length_in, thickness_in),
        "ratio_wt": _safe_ratio(width_in, thickness_in),
    }


def _bar_family_signature(row: Dict[str, Any]) -> str:
    size = str(row.get("BarSize") or row.get("bar_size") or "").strip().upper()
    spacing = str(row.get("Spacing") or row.get("spacing") or "").strip().lower()
    family = _normalize_location_family(row.get("Location") or row.get("location"))
    if not size and not family:
        return ""
    return "|".join((size, family, spacing))


def _required_dimensions(length_in: Optional[float], width_in: Optional[float], thickness_in: Optional[float]) -> List[str]:
    required: List[str] = []
    if length_in:
        required.append("length")
    if width_in:
        required.append("width")
    if thickness_in:
        required.append("thickness")
    return required


def _entry_from_rows(
    *,
    rows: List[Dict[str, Any]],
    source_kind: str,
    source_id: str,
    job_id: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    if not rows:
        return None

    first = rows[0]
    structure_ref = str(first.get("StructureRef") or "").strip()
    structure_label = str(first.get("StructureLabel") or "").strip()
    element_type = str(first.get("ElementType") or first.get("element_type") or "").strip()
    archetype = guess_archetype(structure_label, structure_ref, source_id, element_type=element_type)

    dims = _parse_structure_dims_text(first.get("StructureDimensions"))
    length_in = dims["length_in"]
    width_in = dims["width_in"]
    thickness_in = dims["thickness_in"]
    if not any((length_in, width_in, thickness_in)):
        # Gold/import rows may not always carry StructureDimensions. Try direct columns if present.
        direct_dims = _parse_dimensions_from_mapping(first)
        length_in = direct_dims["length_in"]
        width_in = direct_dims["width_in"]
        thickness_in = direct_dims["thickness_in"]

    ratios = _dimension_ratios(length_in, width_in, thickness_in)
    tokens = tokenize_text(
        source_id,
        structure_ref,
        structure_label,
        element_type,
        " ".join(str(row.get("Location") or "") for row in rows[:12]),
        " ".join(str(row.get("EvidenceText") or "") for row in rows[:8]),
    )
    family_signatures = sorted({
        sig for sig in (_bar_family_signature(row) for row in rows) if sig
    })[:16]
    common_marks = sorted({
        str(row.get("BarMark") or "").strip().upper()
        for row in rows
        if str(row.get("BarMark") or "").strip().upper() not in {"", "AUTO", "NAN"}
    })[:12]
    conflict_patterns = sorted({
        tok.strip()
        for row in rows
        for tok in str(row.get("NeedsReviewReason") or row.get("ConflictSummary") or "").split()
        if tok.strip()
    })[:10]

    return {
        "corpus_version": CORPUS_VERSION,
        "source_kind": source_kind,
        "source_id": source_id,
        "job_id": job_id,
        "archetype": archetype,
        "structure_ref": structure_ref or None,
        "structure_label": structure_label or None,
        "element_type": element_type or None,
        "tokens": sorted(set(tokens))[:40],
        "length_in": length_in,
        "width_in": width_in,
        "thickness_in": thickness_in,
        "ratio_lw": ratios["ratio_lw"],
        "ratio_lt": ratios["ratio_lt"],
        "ratio_wt": ratios["ratio_wt"],
        "bar_family_signatures": family_signatures,
        "common_marks": common_marks,
        "required_dimensions": _required_dimensions(length_in, width_in, thickness_in),
        "conflict_patterns": conflict_patterns,
        "row_count": len(rows),
    }


def _load_csv_rows(csv_path: Path) -> List[Dict[str, Any]]:
    with open(csv_path, newline="", encoding="utf-8") as handle:
        return [dict(row) for row in csv.DictReader(handle)]


def _safe_relative(path: Path, root: Path) -> str:
    try:
        return str(path.resolve().relative_to(root.resolve()))
    except Exception:
        return str(path)


def _load_manifest_rows(manifest_path: Path) -> List[Dict[str, str]]:
    with open(manifest_path, newline="", encoding="utf-8") as handle:
        return [dict(row) for row in csv.DictReader(handle)]


def _load_pdf_texts(pdf_path: Path) -> List[str]:
    try:
        import fitz  # type: ignore
    except Exception:
        return []

    try:
        doc = fitz.open(pdf_path)
    except Exception:
        return []

    texts: List[str] = []
    for page_idx in range(len(doc)):
        try:
            texts.append(str(doc[page_idx].get_text("text") or ""))
        except Exception:
            continue
    return texts


def _entry_from_expected_pdf(
    *,
    input_pdf: Path,
    expected_pdf: Path,
    gold_root: Path,
) -> Optional[Dict[str, Any]]:
    texts = _load_pdf_texts(expected_pdf)
    if not texts:
        return None

    nonempty_lines: List[str] = []
    for text in texts:
        for line in str(text or "").splitlines():
            cleaned = line.strip()
            if cleaned:
                nonempty_lines.append(cleaned)
            if len(nonempty_lines) >= 120:
                break
        if len(nonempty_lines) >= 120:
            break

    combined_text = "\n".join(nonempty_lines[:120])
    dims = _extract_dims_from_texts([input_pdf.stem, expected_pdf.stem, combined_text])
    ratios = _dimension_ratios(dims["length_in"], dims["width_in"], dims["thickness_in"])
    marks = sorted(set(_MARK_PATTERN.findall("\n".join(texts))))[:12]
    family_signatures = _extract_bar_family_signatures_from_texts(
        [input_pdf.stem, expected_pdf.stem, *nonempty_lines[:80]]
    )

    # Gold barlists often do not expose explicit locations in machine-readable form.
    # When that happens, we still keep a lightweight PDF-derived memory entry based
    # on tokens, marks, and dimension ratios so retrieval can anchor on similar jobs.
    qty_hits = _QTY_SIZE_PATTERN.findall("\n".join(texts))
    archetype = guess_archetype(input_pdf.stem, expected_pdf.stem, combined_text)
    return {
        "corpus_version": CORPUS_VERSION,
        "source_kind": "manifest_gold_pdf",
        "source_id": _safe_relative(input_pdf, gold_root),
        "job_id": None,
        "archetype": archetype,
        "structure_ref": None,
        "structure_label": input_pdf.stem,
        "element_type": None,
        "tokens": sorted(set(tokenize_text(input_pdf.stem, expected_pdf.stem, combined_text)))[:40],
        "length_in": dims["length_in"],
        "width_in": dims["width_in"],
        "thickness_in": dims["thickness_in"],
        "ratio_lw": ratios["ratio_lw"],
        "ratio_lt": ratios["ratio_lt"],
        "ratio_wt": ratios["ratio_wt"],
        "bar_family_signatures": family_signatures,
        "common_marks": marks,
        "required_dimensions": _required_dimensions(dims["length_in"], dims["width_in"], dims["thickness_in"]),
        "conflict_patterns": [],
        "row_count": len(qty_hits),
    }


def _entry_from_manifest_case(
    *,
    input_pdf: Path,
    expected_artifact: Path,
    gold_root: Path,
) -> List[Dict[str, Any]]:
    source_id = _safe_relative(input_pdf, gold_root)
    gold_csv = (
        expected_artifact
        if expected_artifact.suffix.lower() == ".csv"
        else expected_artifact.with_suffix(".gold.csv")
    )
    if gold_csv.exists():
        rows = _load_csv_rows(gold_csv)
        grouped = _group_rows_by_structure(rows)
        entries: List[Dict[str, Any]] = []
        for _, struct_rows in grouped.items():
            entry = _entry_from_rows(
                rows=struct_rows,
                source_kind="manifest_gold_csv",
                source_id=source_id,
            )
            if entry:
                if not entry.get("structure_label"):
                    entry["structure_label"] = input_pdf.stem
                entries.append(entry)
        if entries:
            return entries

    if expected_artifact.suffix.lower() == ".pdf" and expected_artifact.exists():
        entry = _entry_from_expected_pdf(
            input_pdf=input_pdf,
            expected_pdf=expected_artifact,
            gold_root=gold_root,
        )
        return [entry] if entry else []

    return []


def _group_rows_by_structure(rows: Iterable[Dict[str, Any]]) -> Dict[Tuple[str, str], List[Dict[str, Any]]]:
    grouped: Dict[Tuple[str, str], List[Dict[str, Any]]] = defaultdict(list)
    for row in rows:
        key = (
            str(row.get("StructureRef") or "").strip(),
            str(row.get("StructureLabel") or "").strip(),
        )
        grouped[key].append(dict(row))
    return grouped


def build_gold_corpus_entries(gold_dir: Path) -> List[Dict[str, Any]]:
    entries: List[Dict[str, Any]] = []
    if not gold_dir.exists():
        return entries

    gold_csv_paths = sorted({*gold_dir.rglob("*.gold.csv"), *gold_dir.rglob("*gold.csv")})
    for csv_path in gold_csv_paths:
        rows = _load_csv_rows(csv_path)
        grouped = _group_rows_by_structure(rows)
        for key, struct_rows in grouped.items():
            entry = _entry_from_rows(
                rows=struct_rows,
                source_kind="gold_csv",
                source_id=str(csv_path.relative_to(gold_dir)),
            )
            if entry:
                if not entry.get("structure_label") and not entry.get("structure_ref"):
                    entry["structure_label"] = csv_path.stem.replace(".gold", "")
                entries.append(entry)

    seen_manifest_cases: set[str] = set()
    manifest_paths = sorted(gold_dir.rglob("pair_manifest*.csv"))
    for manifest_path in manifest_paths:
        for row in _load_manifest_rows(manifest_path):
            input_rel = str(row.get("input_pdf") or "").strip()
            expected_rel = str(row.get("expected_pdf") or "").strip()
            if not input_rel or not expected_rel:
                continue

            input_pdf = (manifest_path.parent / input_rel).resolve()
            expected_artifact = (manifest_path.parent / expected_rel).resolve()
            case_id = _safe_relative(input_pdf, gold_dir)
            if case_id in seen_manifest_cases:
                continue
            seen_manifest_cases.add(case_id)
            entries.extend(
                _entry_from_manifest_case(
                    input_pdf=input_pdf,
                    expected_artifact=expected_artifact,
                    gold_root=gold_dir,
                )
            )
    return entries


def build_reviewed_override_entries(db_path: Path) -> List[Dict[str, Any]]:
    entries: List[Dict[str, Any]] = []
    if not db_path.exists():
        return entries

    with sqlite3.connect(str(db_path)) as conn:
        conn.row_factory = sqlite3.Row
        jobs = {
            str(row["job_id"]): dict(row)
            for row in conn.execute("SELECT job_id, out_dir FROM jobs")
        }
        # `note`/`curation_status` were added later; this may be a read-only
        # copy of a DB that the store's ALTER TABLE migration never touched,
        # so probe before selecting/filtering on them.
        override_cols = {
            str(row[1]) for row in conn.execute("PRAGMA table_info(barlist_overrides)")
        }
        note_expr = "note" if "note" in override_cols else "NULL AS note"
        # Teach gate: only edits triaged 'gold' in the weekly review teach the
        # memory — nothing learns without an explicit human decision. Legacy
        # DBs predating the triage column fall back to the customer's
        # feed_to_gold hint so old data still works.
        if "curation_status" in override_cols:
            teach_filter = "curation_status = 'gold'"
        else:
            teach_filter = "feed_to_gold = 1"
        override_rows = [
            dict(row)
            for row in conn.execute(
                f"""
                SELECT job_id, row_idx, field, new_value, feed_to_gold, {note_expr}
                FROM barlist_overrides
                WHERE {teach_filter}
                ORDER BY job_id, row_idx, field
                """
            )
        ]
        all_overrides = defaultdict(list)
        # Same gate when applying corrected values onto row content: a non-gold
        # edit's value must not leak into a gold entry via a sibling field.
        for row in conn.execute(
            f"""
            SELECT job_id, row_idx, field, new_value
            FROM barlist_overrides
            WHERE {teach_filter}
            ORDER BY job_id, row_idx, field
            """
        ):
            all_overrides[str(row["job_id"])].append(dict(row))

    flagged_by_job: Dict[str, set[int]] = defaultdict(set)
    notes_by_row: Dict[str, Dict[int, List[str]]] = defaultdict(lambda: defaultdict(list))
    for row in override_rows:
        job_key = str(row["job_id"])
        idx = int(row["row_idx"])
        flagged_by_job[job_key].add(idx)
        note = str(row.get("note") or "").strip()
        if note and note not in notes_by_row[job_key][idx]:
            notes_by_row[job_key][idx].append(note)

    for job_id, flagged_rows in flagged_by_job.items():
        job = jobs.get(job_id)
        if not job:
            continue
        barlist_path = Path(str(job.get("out_dir") or "")) / "barlist.csv"
        if not barlist_path.exists():
            continue
        rows = _load_csv_rows(barlist_path)
        for override in all_overrides.get(job_id, []):
            idx = int(override["row_idx"])
            if 0 <= idx < len(rows):
                rows[idx][str(override["field"])] = str(override["new_value"])
        filtered_rows = []
        for idx, row in enumerate(rows):
            if idx not in flagged_rows:
                continue
            tagged = dict(row)
            row_notes = notes_by_row.get(job_id, {}).get(idx) or []
            if row_notes:
                tagged["_correction_notes"] = row_notes
            filtered_rows.append(tagged)
        grouped = _group_rows_by_structure(filtered_rows)
        for _key, struct_rows in grouped.items():
            entry = _entry_from_rows(
                rows=struct_rows,
                source_kind="reviewed_override",
                source_id=f"{job_id}:{barlist_path.name}",
                job_id=job_id,
            )
            if entry:
                correction_notes = sorted({
                    note
                    for row in struct_rows
                    for note in (row.get("_correction_notes") or [])
                })[:8]
                if correction_notes:
                    entry["correction_notes"] = correction_notes
                entries.append(entry)
    return entries


def build_structure_archetype_corpus(
    *,
    db_path: Optional[Path] = None,
    gold_dir: Optional[Path] = None,
) -> List[Dict[str, Any]]:
    entries: List[Dict[str, Any]] = []
    if db_path:
        entries.extend(build_reviewed_override_entries(Path(db_path)))
    if gold_dir:
        entries.extend(build_gold_corpus_entries(Path(gold_dir)))

    deduped: Dict[Tuple[Any, ...], Dict[str, Any]] = {}
    for entry in entries:
        key = (
            str(entry.get("source_kind") or ""),
            str(entry.get("source_id") or ""),
            str(entry.get("structure_ref") or ""),
            str(entry.get("structure_label") or ""),
            str(entry.get("archetype") or ""),
        )
        deduped[key] = entry
    return list(deduped.values())


def write_structure_archetype_corpus(entries: List[Dict[str, Any]], out_path: Path) -> None:
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as handle:
        for entry in entries:
            handle.write(json.dumps(entry, sort_keys=True) + "\n")
    # Drop any cached copy so a rebuild in a long-lived process (e.g. the API
    # server's curation endpoint) is visible to the next load.
    _CORPUS_CACHE.pop(str(out_path.resolve()), None)


def load_structure_archetype_corpus(corpus_path: Optional[Path] = None) -> List[Dict[str, Any]]:
    path = Path(corpus_path or DEFAULT_CORPUS_PATH)
    if not path.exists():
        return []
    cache_key = str(path.resolve())
    if cache_key in _CORPUS_CACHE:
        return [dict(item) for item in _CORPUS_CACHE[cache_key]]

    entries: List[Dict[str, Any]] = []
    with open(path, "r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            try:
                data = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(data, dict):
                entries.append(data)
    _CORPUS_CACHE[cache_key] = [dict(item) for item in entries]
    return entries


def _extract_dims_from_texts(texts: Iterable[str]) -> Dict[str, Optional[float]]:
    found: List[float] = []
    pattern = re.compile(r"\b\d+\s*-\s*\d+(?:\.\d+)?\b|\b\d+(?:\.\d+)?\s*(?:ft|in|')\b", re.IGNORECASE)
    for text in texts:
        for match in pattern.findall(str(text or "")):
            parsed = parse_dimension(match)
            if parsed > 0:
                found.append(float(parsed))
                if len(found) >= 3:
                    break
        if len(found) >= 3:
            break
    return {
        "length_in": found[0] if len(found) >= 1 else None,
        "width_in": found[1] if len(found) >= 2 else None,
        "thickness_in": found[2] if len(found) >= 3 else None,
    }


def _extract_bar_family_signatures_from_texts(texts: Iterable[str]) -> List[str]:
    signatures: set[str] = set()
    size_spacing = re.compile(r"(#\d{1,2})\s*@\s*(\d+(?:\.\d+)?)", re.IGNORECASE)
    for text in texts:
        normalized_text = str(text or "").lower()
        family = _normalize_location_family(normalized_text)
        for size, spacing in size_spacing.findall(normalized_text):
            signatures.add(f"{size.upper()}|{family}|{spacing}in")
    return sorted(signatures)[:12]


def build_query_fingerprint(
    *,
    page_map: Optional[Dict[str, Any]] = None,
    ocr_lines: Optional[List[str]] = None,
    structure_focus: Optional[Dict[str, Any]] = None,
    archetypes: Optional[List[str]] = None,
) -> Dict[str, Any]:
    texts: List[str] = []
    if page_map:
        texts.append(str(page_map.get("page_type") or ""))
        texts.append(str(page_map.get("notes") or ""))
        texts.extend(str(item or "") for item in (page_map.get("cross_refs") or []))
        texts.extend(str(item or "") for item in (page_map.get("special_notations") or []))
        for struct in (page_map.get("structures") or []):
            texts.append(str(struct.get("name") or ""))
            texts.append(str(struct.get("governing_detail") or ""))
    if structure_focus:
        texts.append(str(structure_focus.get("name") or ""))
        texts.append(str(structure_focus.get("governing_detail") or ""))
    if ocr_lines:
        texts.extend(str(line or "") for line in ocr_lines[:12])

    dims = _extract_dims_from_texts(texts)
    ratios = _dimension_ratios(dims["length_in"], dims["width_in"], dims["thickness_in"])
    return {
        "tokens": sorted(set(tokenize_text(*texts)))[:40],
        "archetypes": list(archetypes or []),
        "length_in": dims["length_in"],
        "width_in": dims["width_in"],
        "thickness_in": dims["thickness_in"],
        "ratio_lw": ratios["ratio_lw"],
        "ratio_lt": ratios["ratio_lt"],
        "ratio_wt": ratios["ratio_wt"],
        "bar_family_signatures": _extract_bar_family_signatures_from_texts(texts),
    }


def _overlap_score(query_items: List[str], entry_items: List[str], weight: float) -> float:
    if not query_items or not entry_items:
        return 0.0
    q = set(query_items)
    e = set(entry_items)
    overlap = len(q & e)
    if overlap == 0:
        return 0.0
    denom = max(len(q), len(e), 1)
    return weight * (overlap / denom)


def _ratio_score(query_value: Optional[float], entry_value: Optional[float], weight: float) -> float:
    if query_value is None or entry_value is None:
        return 0.0
    delta = abs(float(query_value) - float(entry_value))
    if delta >= 1.5:
        return 0.0
    return weight * (1.0 - (delta / 1.5))


def query_structure_memory(
    *,
    corpus: List[Dict[str, Any]],
    query: Dict[str, Any],
    limit: int = 3,
) -> List[RetrievalMatch]:
    matches: List[RetrievalMatch] = []
    query_archetypes = {str(item or "") for item in (query.get("archetypes") or []) if str(item or "")}

    for entry in corpus:
        score = 0.0
        entry_archetype = str(entry.get("archetype") or "")
        if query_archetypes and entry_archetype in query_archetypes:
            score += 35.0

        score += _overlap_score(list(query.get("tokens") or []), list(entry.get("tokens") or []), weight=35.0)
        score += _overlap_score(
            list(query.get("bar_family_signatures") or []),
            list(entry.get("bar_family_signatures") or []),
            weight=20.0,
        )
        score += _ratio_score(query.get("ratio_lw"), entry.get("ratio_lw"), weight=6.0)
        score += _ratio_score(query.get("ratio_lt"), entry.get("ratio_lt"), weight=4.0)

        required_q = set(str(item) for item in (query.get("required_dimensions") or []))
        required_e = set(str(item) for item in (entry.get("required_dimensions") or []))
        if required_q and required_e:
            score += 5.0 * (len(required_q & required_e) / max(len(required_q), len(required_e), 1))

        if score > 0:
            matches.append(RetrievalMatch(score=round(score, 4), entry=entry))

    matches.sort(
        key=lambda match: (
            -match.score,
            str(match.entry.get("source_kind") or ""),
            str(match.entry.get("source_id") or ""),
            str(match.entry.get("structure_label") or ""),
        )
    )
    return matches[:limit]


def render_retrieval_prior_block(matches: List[RetrievalMatch], limit: int = 3) -> str:
    if not matches:
        return ""

    lines = [
        "=== REVIEWED SIMILAR STRUCTURES (guidance only) ===",
        "Use this as disambiguation help only. Never copy quantities or cut lengths blindly.",
    ]
    for match in matches[:limit]:
        entry = match.entry
        label = str(entry.get("structure_label") or entry.get("structure_ref") or entry.get("source_id") or "similar_case")
        lines.append(
            f"- score={match.score:.1f} archetype={entry.get('archetype') or 'general'} source={entry.get('source_kind') or 'unknown'} label={label}"
        )
        families = ", ".join(str(item) for item in (entry.get("bar_family_signatures") or [])[:5])
        if families:
            lines.append(f"  expected families: {families}")
        marks = ", ".join(str(item) for item in (entry.get("common_marks") or [])[:6])
        if marks:
            lines.append(f"  common marks: {marks}")
        req_dims = ", ".join(str(item) for item in (entry.get("required_dimensions") or []))
        if req_dims:
            lines.append(f"  required dimensions: {req_dims}")
        conflicts = ", ".join(str(item) for item in (entry.get("conflict_patterns") or [])[:5])
        if conflicts:
            lines.append(f"  known conflict patterns: {conflicts}")
        notes = "; ".join(str(item) for item in (entry.get("correction_notes") or [])[:3])
        if notes:
            lines.append(f"  reviewer notes: {notes}")
    lines.append("=== END REVIEWED SIMILAR STRUCTURES ===")
    return "\n".join(lines)
