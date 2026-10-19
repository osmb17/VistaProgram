import json, sys, logging
logging.disable(logging.CRITICAL)
sys.path.insert(0, ".")
from benchmark.gauntlet import template_ceiling as T
m = json.load(open(sys.argv[1])); cases = m["cases"] if isinstance(m, dict) else m
c = [c for c in cases if c["case_id"].startswith("G06")][0]
r = T.run_case(c)
fin = r["routed"]["final"]
json.dump(r, open(sys.argv[2], "w"), indent=1, default=str)
print("family", fin["dims"]["family"], fin["status"])
for f in fin["families"]:
    print(f["family_id"], f["correct"], "length:", f["vista"]["length"], "fields:", {k: v for k, v in f["fields"].items() if k in ("length", "qty", "shape", "size")})
