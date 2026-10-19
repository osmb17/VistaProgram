import json, random, subprocess, sys
CHILD = r'''
import sys, json
sys.path.insert(0, sys.argv[1])
from vistadetail.engine.templates import TEMPLATE_REGISTRY as R
from vistadetail.engine.calculator import generate_barlist, barlist_total_weight_lb
class Cap:
    def __init__(s): s.lines=[]
    def __getattr__(s, name):
        def f(*a, **k):
            s.lines.append([name] + [str(x) for x in a[:2]])
        return f
out=[]
for case in json.loads(sys.stdin.read()):
    t=R[case["template"]]; log=Cap()
    try:
        bars=generate_barlist(t, dict(case["inputs"]), log, call_ai=False)
        out.append({"bars":[{k:(round(v,6) if isinstance(v,float) else v) for k,v in vars(b).items()} for b in bars],
                    "w":round(barlist_total_weight_lb(bars),6), "log":log.lines,
                    "schema":[(f.name, str(f.dtype), f.default, getattr(f,'min',None), getattr(f,'max',None), list(getattr(f,'choices',None) or [])) for f in t.inputs]})
    except Exception as e:
        out.append({"error": type(e).__name__ + ": " + str(e)})
print(json.dumps(out, default=str))
'''
random.seed(20261007)
cases=[]
for i in range(400):
    tt=random.choice(["T3 Rings","T13 Rings","Spiral"])
    sched=random.choice(["", "", "12", "3@3, bal@12", "#3 ties @2in oc in the top 6in, #3 ties @9oc", "4 #4 ties in the top 8in, #4 ties @12in oc", "2 extra rings top and bottom, rings @12oc", "3 #3 ties in the top 5in, #3 ties @6in oc"])
    cases.append({"template":"Circular Cage","inputs":{
        "cage_depth_ft":round(random.uniform(2,60),2),"hole_diameter_ft":round(random.uniform(1,8),2),
        "vert_bar_size":random.choice(["#4","#5","#6","#8"]),"vert_count":random.randint(4,30),
        "top_clear_in":random.choice([0,2,3,4]),"bot_clear_in":random.choice([0,3,4]),"cover_in":random.choice([1.5,2,2.5,3,4]),
        "transverse_type":tt,"ring_bar_size":random.choice(["#3","#4","#5"]),"ring_schedule":sched,
        "ring_spacing_in":random.choice([3,4,6,9,12,16]),"spiral_end_turns":random.choice([1,1.5,2]),
        "top_zone_len_in":random.choice([0,0,6,12]),"top_zone_spacing_in":random.choice([2,3,4]),
        "brace_count":random.randint(0,4),"brace_leg_in":random.choice([12,24]),"brace_type":random.choice(["U-bar","Z-bar"]),
        "brace_step_factor":random.choice([0.25,0.33])}})
    cases.append({"template":"Rectangular Cage","inputs":{
        "section_width_in":random.choice([10,18,24,30,36]),"section_depth_in":random.choice([10,18,24,30,36]),
        "cage_length_ft":round(random.uniform(2,40),2),"long_bar_size":random.choice(["#4","#5","#6","#8"]),
        "long_count":random.randint(4,24),"long_hook_in":random.choice([0,0,8,12]),"tie_bar_size":random.choice(["#3","#4","#5"]),
        "tie_spacing_in":random.choice([3,6,9,12,16]),"cover_in":random.choice([1.5,2,3]),"tie_ear_in":random.choice([0,3,4,6]),
        "tie_bend_type":random.choice(["T1","T2"]),"brace_count":random.randint(0,4),"brace_type":random.choice(["U-bar","Z-bar"]),
        "has_confinement_zone":random.choice([0,1])}})
cases.append({"template":"Circular Cage","inputs":{}}); cases.append({"template":"Rectangular Cage","inputs":{}})
res={}
for k in ("orig","san"):
    r=subprocess.run([sys.executable,"-c",CHILD,k],input=json.dumps(cases),capture_output=True,text=True,cwd=sys.argv[1])
    if r.returncode: print(k, r.stderr[-2000:]); sys.exit(2)
    res[k]=json.loads(r.stdout.strip().splitlines()[-1])
same=sum(a==b for a,b in zip(res["orig"],res["san"])); errs=sum('error' in a for a in res["orig"])
print(f"cases {len(cases)}  identical {same}  (orig errors {errs})")
for i,(a,b) in enumerate(zip(res["orig"],res["san"])):
    if a!=b: print("DIFF", i, cases[i]["template"], json.dumps(a)[:300], "|||", json.dumps(b)[:300]); break
sys.exit(0 if same==len(cases) else 1)
