RAW_KEYWORDS = [
  "REBAR","REINFORCING","REINFORCEMENT","REINF","R/F","STEEL","BAR","DEFORMED BAR",
  "EPOXY COATED","GALVANIZED","ASTM A615","ASTM A706","GRADE 60","GRADE 75",
  "#3","#4","#5","#6","#7","#8","#9","#10","#11",
  "NO.3","NO.4","NO.5","NO.6","NO.7","NO.8","NO.9","NO.10","NO.11",
  "FOOTING","FTG","STRIP FOOTING","SPREAD FOOTING","CONTINUOUS FOOTING","PILE CAP","MAT FOUNDATION","GRADE BEAM",
  "WALL","RETAINING WALL","STEM WALL","SHEAR WALL","HEADWALL","PARAPET","BARRIER WALL","BOX CULVERT",
  "COLUMN","COL.","COL","PIER","PEDESTAL",
  "SLAB","SLAB ON GRADE","SOG","SUSPENDED SLAB",
  "BEAM","GIRDER",
  "T&B","EACH WAY","EW","E.W.","CONTINUOUS","CONT.","@","O.C.","ON CENTER",
  "LAP","LAP SPLICE","SPLICE","LD","DEVELOPMENT LENGTH","HOOK","STANDARD HOOK",
  "DOWEL","STARTER BAR","TOP MAT","BOTTOM MAT",
  "BAR SCHEDULE","REBAR SCHEDULE","BENDING SCHEDULE","BAR LIST"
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
    keyset = set("".join(ch for ch in k.upper() if ch.isalnum() or ch in ["#",".","/","@"," "]).strip() for k in RAW_KEYWORDS)
    return cleaned in keyset
