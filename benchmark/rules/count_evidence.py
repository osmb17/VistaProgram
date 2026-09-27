"""Count-rule evidence table built only from dimensions + quantities printed on the
estimator sheets (no model calls). Each row: bars counted across `D` inches at `S`,
`q` bars per mat.  Run: python3 rules/count_evidence.py"""
import math, json
ROWS = [
 # example, family, bar row (length), D (counted across), S, per-mat qty, mats, source note
 ("sog_20x31","slab_on_grade","20-4",379.5,18,22,1,"plan dims"),
 ("sog_20x31","slab_on_grade","31-2",250,18,14,1,"plan dims"),
 ("sog_25x22","slab_on_grade","25-4",273.5,18,16,1,"plan dims (sheet rounds to 274)"),
 ("sog_25x22","slab_on_grade","22-4",309.75,18,18,1,"plan dims (sheet rounds to 310)"),
 ("flatslab.10.2x3.6","flat_slab","9-8",42,12,3,1,"answer sheet dims"),
 ("flatslab.10.2x3.6","flat_slab","3-0",122,12,10,1,""),
 ("flatslab.10.2x4.4","flat_slab","9-8",52,10,5,1,""),
 ("flatslab.10.2x4.4","flat_slab","3-10",122,10,12,1,""),
 ("flatslab.10.6x3.6","flat_slab","10-0",42,12,3,1,""),
 ("flatslab.10.6x3.6","flat_slab","3-0",126,12,10,1,""),
 ("flatslab.5.2x4.4","flat_slab","4-8",52,10,5,1,""),
 ("flatslab.5.2x4.4","flat_slab","3-10",62,10,6,1,""),
 ("flatslab.6.2x4.4","flat_slab","3-10",74,10,8,1,""),
 ("flatslab.7.2x4.4","flat_slab","3-10",86,10,9,1,""),
 ("flatslab.7.6x3.6","flat_slab","3-0",90,12,7,1,""),
 ("flatslab.8.2x3.6","flat_slab","3-0",98,12,8,1,""),
 ("flatslab.8.2x4.4","flat_slab","3-10",98,10,10,1,""),
 ("flatslab.8.6x3.6","flat_slab","3-0",102,12,8,1,""),
 ("flatslab.9.2x4.4","flat_slab","3-10",110,10,11,1,""),
 ("flatslab.9.6x3.6","flat_slab","3-0",114,12,9,1,""),
 ("swbd.pg1","swbd_double_mat","9-6",72,12,6,2,"12 total"),
 ("swbd.pg1","swbd_double_mat","5-6",120,12,10,2,"20 total"),
 ("swbd2a","swbd_double_mat","7-2",88,12,7,2,"14 total"),
 ("swbd2a","swbd_double_mat","6-10",92,12,8,2,"16 total"),
 ("swbd3a","swbd_double_mat","9-2",88,12,7,2,""),
 ("swbd3a","swbd_double_mat","6-10",116,12,10,2,""),
 ("swbd4a","swbd_double_mat","11-6",72,12,6,2,""),
 ("swbd4a","swbd_double_mat","5-6",144,12,12,2,""),
 ("swbd5a","swbd_double_mat","11-6",84,12,7,2,""),
 ("swbd5a","swbd_double_mat","6-6",144,12,12,2,""),
 ("swbd6a","swbd_double_mat","11-6",96,12,8,2,""),
 ("swbd6a","swbd_double_mat","7-6",144,12,12,2,""),
 ("2slab_a","pad_hooked_mat","8-0",78,12,7,1,"8'6 x 6'6"),
 ("2slab_a","pad_hooked_mat","6-0",102,12,9,1,""),
 ("2slab_b","pad_hooked_mat","8-0",48,12,5,1,"8'6 x 4'0"),
 ("2slab_b","pad_hooked_mat","3-6",102,12,9,1,""),
 ("pad_1s3","pad_thickened_edge","8-0",49,12,6,1,"8'6 x 4'1"),
 ("pad_1s3","pad_thickened_edge","3-7",102,12,10,1,""),
]
F = {"floor+1": lambda D,S: math.floor(D/S)+1, "ceil": lambda D,S: math.ceil(D/S),
     "floor": lambda D,S: math.floor(D/S), "ceil((D-6)/S)": lambda D,S: math.ceil((D-6)/S)}
out = []
for ex, fam, bar, D, S, q, mats, note in ROWS:
    r = D / S
    out.append({"example": ex, "family": fam, "bar": bar, "D_in": D, "S_in": S, "ratio": round(r, 3),
                "exact_multiple": abs(r - round(r)) < 1e-9, "estimator_per_mat": q,
                **{k: f(D, S) for k, f in F.items()}, "note": note})
if __name__ == "__main__":
    fams = {}
    for o in out:
        fams.setdefault(o["family"], []).append(o)
    for fam, rows in fams.items():
        fit = {k: sum(o[k] == o["estimator_per_mat"] for o in rows) for k in F}
        print(f"{fam:20s} n={len(rows):2d} fits " + "  ".join(f"{k}:{v}" for k, v in fit.items()))
    print("\nexact multiples:")
    for o in out:
        if o["exact_multiple"]:
            print(f"  {o['example']:18s} {o['family']:18s} {o['bar']:5s} D={o['D_in']} S={o['S_in']} est={o['estimator_per_mat']} ceil={o['ceil']} floor+1={o['floor+1']}")
    json.dump(out, open(__file__.replace(".py", ".json"), "w"), indent=1)
