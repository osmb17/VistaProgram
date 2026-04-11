"""
Keywords for rebar/reinforced-concrete detection.

This list drives region-proposal (keyword hit on OCR word boxes) and is used
by the noise filter to confirm a page is relevant before running LLM extraction.

Organized by category so additions are easy to audit.
"""

RAW_KEYWORDS = [
    # ── Reinforcement material labels ─────────────────────────────────────────
    "REBAR","REINFORCING","REINFORCEMENT","REINF","REINF.","R/F","RF",
    "STEEL","BAR","DEFORMED BAR","REINFORCING BAR","REINFORCING STEEL",
    "EPOXY COATED","GALVANIZED","ASTM A615","ASTM A706","GRADE 60","GRADE 75",

    # ── Bar sizes ─────────────────────────────────────────────────────────────
    "#3","#4","#5","#6","#7","#8","#9","#10","#11",
    "NO.3","NO.4","NO.5","NO.6","NO.7","NO.8","NO.9","NO.10","NO.11",
    "NO. 3","NO. 4","NO. 5","NO. 6","NO. 7","NO. 8","NO. 9","NO. 10","NO. 11",

    # ── Footings / foundations ────────────────────────────────────────────────
    "FOOTING","FTG","FTNG",
    "STRIP FOOTING","SPREAD FOOTING","CONTINUOUS FOOTING","ISOLATED FOOTING",
    "PILE CAP","MAT FOUNDATION","GRADE BEAM","GRADEBEAM",
    "MAT SLAB","MAT REINF","FOUNDATION",
    "PILE FOOTING","PILE FOUNDATION","FLOATING SLAB","FLOATING FOUNDATION",

    # ── Walls ─────────────────────────────────────────────────────────────────
    "WALL","RETAINING WALL","STEM WALL","SHEAR WALL",
    "HEADWALL","HEAD WALL",
    "CUTOFF WALL","CUT-OFF WALL","CUT OFF WALL",
    "WINGWALL","WING WALL","WARPED WINGWALL","WARPED WING WALL","FLARED WINGWALL",
    "BARRIER WALL","CONCRETE BARRIER","MEDIAN BARRIER",
    "PARAPET","PARAPET WALL",
    "ABUTMENT","PIER WALL",

    # ── Slabs ─────────────────────────────────────────────────────────────────
    "SLAB","SLAB ON GRADE","SOG","SUSPENDED SLAB","SLAB ON GRADE","FLAT SLAB",
    "TOP SLAB","BOTTOM SLAB","DECK SLAB","APPROACH SLAB","CONCRETE SLAB",
    "CONCRETE PAD","EQUIPMENT PAD","EQUIPMENT SLAB","SLAB FOR EQUIPMENT",
    "NEW CONCRETE","MATERIAL CONCRETE","STRUCTURAL CONCRETE",
    "STEPS IN SLAB","SLAB STEP","EDGE OF SLAB","EDGE OF SOG",
    "THICKENED EDGE","THICKENED SLAB",

    # ── Beams / girders ───────────────────────────────────────────────────────
    "BEAM","GIRDER","GRADE BEAM","SPANDREL","SPANDREL BEAM",
    "TRANSFER BEAM","TRANSFER GIRDER","HEADER","LINTEL",

    # ── Columns / piers / pedestals ───────────────────────────────────────────
    "COLUMN","COL.","COL","PIER","PEDESTAL","PILE","DRILLED SHAFT",
    "PIER CAP","COLUMN CAP","COLUMN BASE","BASE PLATE",
    "CAISSON","CAISSONS","AUGER CAST","ACIP","DRIVEN PILE","DRILLED PILE",

    # ── Culverts / box structures ─────────────────────────────────────────────
    "BOX CULVERT","RCB","REINFORCED CONCRETE BOX","RCB CULVERT","RCB BARREL",
    "BOX SECTION","CONCRETE BOX","CONCRETE CULVERT","MULTI-CELL BOX",
    "HEADWALL","ENDWALL","END WALL","WINGWALL",

    # ── Drainage inlets / junction structures ─────────────────────────────────
    "INLET","DRAINAGE INLET","CURB INLET","GRATE INLET","COMBINATION INLET",
    "JUNCTION BOX","JUNCTION STRUCTURE","J-BOX","MANHOLE","MH",
    "CATCH BASIN","CB","DROP INLET","AREA DRAIN","YARD INLET",
    "VALVE VAULT","VAULT","METER VAULT","UTILITY VAULT","WET WELL",

    # ── Curbs ─────────────────────────────────────────────────────────────────
    "CURB","CURB AND GUTTER","C&G","CONCRETE CURB","VERTICAL CURB","BARRIER CURB",
    "ROLLOVER CURB","MOUNTABLE CURB","EXTRUDED CURB","CURB TRANSITION",

    # ── Stairs / steps ───────────────────────────────────────────────────────
    "STAIR","STAIRS","STEPS","CONCRETE STEPS","REINFORCED STAIRS","STAIRWAY",

    # ── Miscellaneous RC items ────────────────────────────────────────────────
    "CAGE","REBAR CAGE","REINFORCING CAGE","CAST IN PLACE","CIP",
    "EMBED","EMBEDMENT","EMBEDDED PLATE","ANCHOR DOWEL",
    "CONCRETE BASE","CONCRETE PEDESTAL","CONCRETE SEAT",
    "EQUIPMENT PAD","EQUIPMENT BASE",
    "THRUST BLOCK","THRUST BLOCKS","PIPE ENCASEMENT","PIPE COLLAR",
    "BREAKAWAY WALL","CANTILEVER WALL","CANTILEVER RETAINING",
    "HAUNCH","HAUNCHES","FILLET","CHAMFER",
    "SPILLWAY","WEIR","FLUME","STILLING BASIN",
    "BRIDGE DECK","BRIDGE ABUTMENT","APPROACH SLAB",
    "TRAFFIC BARRIER","JERSEY BARRIER","CONCRETE BARRIER",

    # ── Bar configuration / layout callouts ───────────────────────────────────
    "T&B","TOP & BOT","TOP & BOTTOM","TOP AND BOTTOM",
    "EACH WAY","EW","E.W.","EA WAY","EA. WAY",
    "CONTINUOUS","CONT.","CONT","@","O.C.","ON CENTER",
    "SINGLE CURTAIN","DOUBLE CURTAIN","SINGLE MAT","DOUBLE MAT",
    "TOP MAT","BOTTOM MAT","TOP OF WALL","BOTTOM OF WALL","BOW","TOW",
    "TRANSVERSE","TRANSV","TRANS.","LONGITUDINAL","LONG.","HORIZ.","VERT.",
    "HORIZONTAL","VERTICAL","BF","FF","BF/FF","NEAR FACE","FAR FACE",
    "WELDED WIRE","WWF","WIRE FABRIC","WELDED WIRE FABRIC","WWR",
    "WIRE MESH","WIRE REINFORCEMENT","WELDED WIRE REINFORCEMENT",
    "DISTRIBUTED REBAR","DIST. REBAR","DISTRIB REBAR",

    # ── Splices / development / hooks ─────────────────────────────────────────
    "LAP","LAP SPLICE","SPLICE","DEVELOPMENT LENGTH","LD","DEV. LENGTH",
    "HOOK","STANDARD HOOK","STD HOOK","90 DEG HOOK","180 DEG HOOK",
    "DOWEL","STARTER BAR","STARTER DOWEL",

    # ── Bar shapes ────────────────────────────────────────────────────────────
    "U BAR","U-BAR","Z BAR","Z-BAR","L BAR","L-BAR","BENT BAR",
    "HAIRPIN","STANDEE","SUPPORT BAR","SUPPORT PIN","CHAIR",
    # Hoops / closed ties / rings inside cages (T13 SCS bend chart)
    "HOOP","HOOPS","TIE","TIES","CLOSED TIE","CLOSED TIES","CLOSED HOOP",
    "COLUMN TIE","CAGE TIE","RING TIE","SPIRAL TIE","LATERAL TIE",

    # ── Joints / construction lines ───────────────────────────────────────────
    "CONSTRUCTION JOINT","CONTROL JOINT","EXPANSION JOINT","CJ","EJ",

    # ── Bar schedules / barlists (page-level detection) ───────────────────────
    "BAR SCHEDULE","REBAR SCHEDULE","BENDING SCHEDULE","BAR LIST",
    "BAR MARK","MARK","MK","BEND SCHEDULE",

    # ── Construction work callouts (new work vs existing) ─────────────────────
    # "(E)" means existing — ignore. These tokens flag NEW construction items.
    "CONSTRUCT","CONSTRUCTION NOTES","NEW CONC","NEW CONCRETE",
    "NEW WALL","PROVIDE","INSTALL REBAR","PLACE CONC",

    # ── Drainage / concrete structure callout letters ──────────────────────────
    # Circled letters in plan views referencing structures requiring detailing
    "DRAIN INLET","STORM DRAIN","JUNCTION STRUCTURE","SD","DI",
    "HEADWALL","WINGWALL","CONCRETE STRUCTURE","CONCRETE WORK",

    # ── Clear cover / spacing notes ───────────────────────────────────────────
    "CLEAR COVER","CLR COVER","CLR","COVER","CLEAR",
    "MINIMUM REINFORCEMENT","MIN REINF","MIN. REINF",
]

# ── Non-rebar pages: tokens that indicate a sheet is irrelevant ───────────────
# Used by pipeline Step 2 to skip pages before running LLM extraction.
IGNORE_PAGE_TOKENS = [
    # Demolition / earthwork
    "DEMOLITION","DEMO PLAN","REMOVE EXISTING",
    # Signage / striping / traffic
    "SIGN","STRIPING","MARKING","PAVEMENT MARKING","TRAFFIC SIGNAL",
    # Dust / erosion
    "DUST CONTROL","EROSION CONTROL","BMP",
    # Fire protection / alarm
    "FIRE PROTECTION","FIRE ALARM","FIRE SPRINKLER","SUPPRESSION",
    # Mechanical / plumbing / HVAC
    "MECHANICAL","PLUMBING","HVAC","DUCTWORK","DIFFUSER","PIPING SCHEDULE",
    # Electrical
    "ELECTRICAL","CONDUIT SCHEDULE","LIGHTING FIXTURE","PANEL SCHEDULE","WIRING DIAGRAM",
    # Architectural finishes
    "FLOORING","TILE","STUCCO","DRYWALL","GYPSUM BOARD","PAINT","FINISH SCHEDULE",
    # Roofing / waterproofing
    "ROOFING","WATERPROOFING","FLASHING","INSULATION","VAPOR BARRIER","MEMBRANE",
    # Doors / windows / glazing
    "DOOR SCHEDULE","WINDOW SCHEDULE","STOREFRONT","GLAZING",
    # Landscaping / irrigation / utilities
    "LANDSCAPING","IRRIGATION","UTILITIES","WATER SEWER","GAS PLAN",
    # Structural steel (non-RC)
    "STRUCTURAL STEEL","STEEL FRAMING","HSS","WIDE FLANGE","W-SHAPE",
    # Admin / title
    "SHEET INDEX","VICINITY MAP","LEGEND","REVISION BLOCK","TITLE BLOCK",
    "SPECIFICATION INDEX","GENERAL NOTES ONLY",
]


def normalize_token(t: str) -> str:
    return t.strip().upper()


def is_bar_size_token(t: str) -> bool:
    import re
    t = normalize_token(t).replace(" ", "")
    return bool(re.fullmatch(r"(#|NO\.)\d{1,2}", t))


def token_is_keyword(t: str) -> bool:
    t = normalize_token(t)
    if is_bar_size_token(t):
        return True
    cleaned = "".join(ch for ch in t if ch.isalnum() or ch in ["#",".","/","@"," "]).strip()
    keyset = set(
        "".join(ch for ch in k.upper() if ch.isalnum() or ch in ["#",".","/","@"," "]).strip()
        for k in RAW_KEYWORDS
    )
    return cleaned in keyset


def page_is_rebar_relevant(words: list) -> bool:
    """
    Quick pre-filter: return True if a page has at least one RAW_KEYWORDS hit.
    Used by pipeline Step 2 to skip non-RC sheets before running LLM.
    """
    for w in words:
        text = normalize_token(w.get("text", ""))
        if token_is_keyword(text):
            return True
    return False



def route_page_for_rebar(words: list, sparse_word_threshold: int = 40, min_ignore_hits: int = 2) -> dict:
    """
    Route a page for full-plan automation with explicit, auditable decisions.

    Returns a dict:
    - action: "process" | "skip_noise" | "skip_low_signal"
    - reason: short deterministic reason string
    - word_count: total extracted words
    - rebar_hits_count: count of rebar keyword hits
    - ignore_hits_count: count of ignore keyword hits
    - rebar_hits_sample: first rebar hits for debug visibility
    - ignore_hits_sample: first ignore hits for debug visibility

    Why this exists:
    - Multi-page plan files need deterministic page triage before expensive LLM calls.
    - We want visibility into *why* a page was processed or skipped.
    - Sparse-text pages should usually be processed (not skipped) because keyword
      matching is unreliable there.
    """
    word_count = len(words or [])
    token_texts = [normalize_token(w.get("text", "")) for w in (words or []) if w.get("text")]
    token_set = set(token_texts)
    page_text = " ".join(token_texts)

    # Rebar hits: exact token-level keyword checks (includes bar-size logic).
    rebar_hits = []
    for t in token_texts:
        if token_is_keyword(t):
            rebar_hits.append(t)
    rebar_hits = sorted(set(rebar_hits))

    # Ignore hits: support both phrase-level and token-level matches.
    ignore_hits = set()
    for raw in IGNORE_PAGE_TOKENS:
        tok = normalize_token(raw)
        if " " in tok:
            # Phrase token (e.g. "TITLE BLOCK") should match page text.
            if tok in page_text:
                ignore_hits.add(tok)
        else:
            if tok in token_set:
                ignore_hits.add(tok)
    ignore_hits = sorted(ignore_hits)

    rebar_hits_count = len(rebar_hits)
    ignore_hits_count = len(ignore_hits)

    # Decision tree:
    # 1) Strong ignore signal (non-rebar page type) => skip_noise — checked FIRST
    #    so that a sparse electrical/mechanical page is never accidentally processed.
    #    Rationale: a page titled "ELECTRICAL PLAN" with 20 words is still irrelevant
    #    even though it's sparse; checking ignore before sparse prevents wasted LLM calls.
    # 2) Any rebar signal => process
    # 3) No rebar + sparse text => process (allow fallback extraction to recover)
    # 4) No rebar + enough text but no focus signal => skip_low_signal
    if ignore_hits_count >= max(1, int(min_ignore_hits)) and rebar_hits_count == 0:
        return {
            "action": "skip_noise",
            "reason": "ignore_keyword_hits",
            "word_count": word_count,
            "rebar_hits_count": rebar_hits_count,
            "ignore_hits_count": ignore_hits_count,
            "rebar_hits_sample": rebar_hits[:12],
            "ignore_hits_sample": ignore_hits[:12],
        }

    if rebar_hits_count > 0:
        return {
            "action": "process",
            "reason": "rebar_keyword_hits",
            "word_count": word_count,
            "rebar_hits_count": rebar_hits_count,
            "ignore_hits_count": ignore_hits_count,
            "rebar_hits_sample": rebar_hits[:12],
            "ignore_hits_sample": ignore_hits[:12],
        }

    if word_count < max(1, int(sparse_word_threshold)):
        return {
            "action": "process",
            "reason": "sparse_text_bypass",
            "word_count": word_count,
            "rebar_hits_count": rebar_hits_count,
            "ignore_hits_count": ignore_hits_count,
            "rebar_hits_sample": rebar_hits[:12],
            "ignore_hits_sample": ignore_hits[:12],
        }

    return {
        "action": "skip_low_signal",
        "reason": "no_rebar_keywords",
        "word_count": word_count,
        "rebar_hits_count": rebar_hits_count,
        "ignore_hits_count": ignore_hits_count,
        "rebar_hits_sample": rebar_hits[:12],
        "ignore_hits_sample": ignore_hits[:12],
    }
