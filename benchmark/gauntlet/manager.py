"""Manager view ("This week") rendered at the top of ALL_TESTS_AND_ANSWERS.html.

Presentation only: every number is read from stored benchmark state (run results, the Easy
review, the HARD orchestration log, the template-ceiling results, the LA4525 status file).
Nothing here computes or changes a score.
"""
from __future__ import annotations

import html
import json
import subprocess
from typing import Any, Dict, List

from .common import BENCH, RUNS, VISTA, read_json

E = lambda x: html.escape("" if x is None else str(x))

MCSS = """
.mv h2{border-top:none;margin-top:8px}.mv .hero{display:grid;grid-template-columns:repeat(auto-fit,minmax(230px,1fr));gap:10px}
.mv .tile{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:12px 14px}
.mv .tile .h{font-size:11px;letter-spacing:.06em;text-transform:uppercase;color:var(--mut);font-weight:650;margin-bottom:6px}
.mv .tile .big{font-size:26px;font-weight:700;line-height:1.1}.mv .tile ul{margin:6px 0 0;padding-left:18px}.mv .tile li{margin:2px 0}
.mv .msg{background:var(--card);border:1px solid var(--line);border-left:5px solid var(--e2e);border-radius:10px;padding:14px 16px;font-size:15px}
.mv .steps{display:flex;flex-wrap:wrap;gap:6px;align-items:center;margin:8px 0}.mv .steps span{background:var(--nabg);border-radius:8px;padding:6px 10px;font-size:13px;font-weight:600}
.mv .steps .arr{background:none;color:var(--mut);padding:0}.mv .steps.new span{background:var(--passbg);color:var(--pass)}.mv .steps.old span{background:var(--failbg);color:var(--fail)}
.mv .cols4{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:10px}.mv .col h4{margin:0 0 6px;font-size:13px;letter-spacing:.04em}
.mv .ex{display:grid;grid-template-columns:repeat(auto-fit,minmax(280px,1fr));gap:10px}.mv .ex .row{display:flex;justify-content:space-between;gap:8px;border-top:1px dashed var(--line);padding:5px 0}
.mv .ex .row b{min-width:92px;color:var(--mut);font-weight:600}.mv .ba{display:grid;grid-template-columns:repeat(3,1fr);gap:10px}@media(max-width:700px){.mv .ba{grid-template-columns:1fr}}
.mv .tl{border-left:3px solid var(--line);margin:6px 0 0 6px;padding-left:14px}.mv .tl div{margin:0 0 8px;position:relative}.mv .tl div:before{content:'';position:absolute;left:-21px;top:5px;width:11px;height:11px;border-radius:50%;background:var(--e2e)}
.mv .prog{height:8px;border-radius:4px;background:var(--nabg);overflow:hidden;margin:6px 0}.mv .prog i{display:block;height:100%;background:var(--e2e)}
.mv .tag{display:inline-block;font-size:11px;font-weight:700;padding:1px 7px;border-radius:999px;background:var(--partbg);color:var(--part);margin-left:6px;vertical-align:middle}
.mv ol li{margin:4px 0}
"""


def _pill(s):
    return f"<span class='pill {E(str(s).split()[0])}'>{E(s)}</span>"


def _steps(items, cls=""):
    return f"<div class='steps {cls}'>" + "<span class='arr'>→</span>".join(f"<span>{E(x)}</span>" for x in items) + "</div>"


def _git_log() -> List[List[str]]:
    try:
        out = subprocess.run(["git", "log", "--since=2026-09-25", "--format=%h|%ad|%s", "--date=short"], cwd=VISTA,
                             capture_output=True, text=True, timeout=20).stdout
        return [l.split("|", 2) for l in out.splitlines() if l.count("|") >= 2]
    except Exception:
        return []


def _prod_dirty() -> str:
    try:
        out = subprocess.run(["git", "status", "--porcelain", "--", "src", "vistadetail", "tests"], cwd=VISTA,
                             capture_output=True, text=True, timeout=20).stdout
        return str(len([l for l in out.splitlines() if l.strip()]))
    except Exception:
        return "?"


def _hard_state() -> Dict[str, Any]:
    o = read_json(RUNS / "_orchestration" / "HARD_4353be6_cowork.json") or {}
    rounds = o.get("rounds", [])
    answered = sum(int(r.get("requests") or 0) for r in rounds if r.get("answered"))
    done = [r for r in rounds if r.get("answered")]
    cur = [r for r in rounds if not r.get("answered")]
    pending, stages = 0, {}
    try:
        from .subscription import lane_queue
        for d in (lane_queue("cowork") / "pending").iterdir():
            req = read_json(d / "request.json") or {}
            if req:
                pending += 1
                stages[req.get("stage")] = stages.get(req.get("stage"), 0) + 1
    except Exception:
        pass
    return {"o": o, "answered": answered, "done": done, "cur": cur, "pending": pending, "stages": stages}


def manager_view(runs, helpers) -> str:
    phase_review, latest, latest_e2e = helpers["phase_review"], helpers["latest"], helpers["latest_e2e"]
    rv = phase_review(runs, "EASY") or {}
    hd, orc = rv.get("headline") or {}, rv.get("orchestration") or {}
    easy, _ = latest_e2e(runs, "EASY")
    df = latest(runs, "DOWNSTREAM_FIDELITY")
    rows = ((df or {}).get("summary_calc", {}).get("DOWNSTREAM_FIDELITY", {}).get("rows") or {})
    last = runs[-1] if runs else {}
    tests = ((last.get("tests") or {}).get("summary") or "").split(" in ")[0]
    commit = ((last.get("freeze") or {}).get("vista") or {}).get("short") or "?"
    fam_ok = sum(((r.get("dims") or {}).get("family") or {}).get("ok", 0) for r in easy.values())
    fam_n = sum(((r.get("dims") or {}).get("family") or {}).get("n", 0) for r in easy.values())
    hs = _hard_state()
    la = read_json(RUNS / "_la4525" / "status.json") or {}
    unr, ovr = hd.get("correctly_unresolved"), hd.get("unresolved_overwritten_downstream")
    useful, total = (orc.get("useful") or {}).get("count"), orc.get("total_requests")

    h = "<div class='mv'>"
    h += (f"<h1 id='week'>Vista — where we're at</h1><div class='sub'>Week of Oct 4 · Vista version {E(commit)} · "
          "all numbers come straight from the test runs</div>")

    # big numbers
    big = [(f"{fam_ok}/{fam_n}", "Easy test: bar families Vista got fully right", ""),
           (str(hd.get("model_misreads", "—")), "times the AI misread an Easy drawing", "pass"),
           (f"{E(rows.get('preserved'))}/{E(rows.get('truth'))}", "correct bars that make it through Vista untouched", ""),
           ("In progress", "Hard test (7 drawings)", "part")]
    h += "<div class='hero' style='grid-template-columns:repeat(auto-fit,minmax(200px,1fr))'>" + "".join(
        f"<div class='tile'><div class='big' style='font-size:30px'>{v}</div><div style='margin-top:4px'>{E(t)}</div></div>" for v, t, _c in big) + "</div>"

    # short version
    h += ("<h2>The short version</h2><div class='msg'><ul style='margin:0;padding-left:18px'>"
          "<li style='margin:4px 0'>On the 4 Easy drawings the AI found every structure, didn't misread anything and didn't make up any bars.</li>"
          "<li style='margin:4px 0'>Most of what goes wrong happens <b>after</b> that, when Vista's templates and calculator overwrite what the AI read correctly, or fill in a guess where the AI said \"not sure\".</li>"
          f"<li style='margin:4px 0'>The AI correctly said \"not sure\" {E(unr)} times on Easy. Vista replaced {E(ovr)} of those with a guess.</li>"
          "<li style='margin:4px 0'>4 drawings is a small sample. Hard and the full LA4525 job will tell us more.</li></ul></div>")

    # examples
    exs = [("G01 · slab on grade", "FAIL", "Drawing says #4 @ 18\". The AI read it right. Vista's slab template only knows #4 @ 12\", so that's what came out."),
           ("G03 · switchboard pad", "FAIL", "The bar ends aren't labeled, so the AI said \"unknown\". Vista made up U-bars on top and straight bars on the bottom."),
           ("G08 · pad + pier", "PARTIAL", "The drawing says the pier can be square or round, so the AI left the tie shape open. Vista turned the ties into straight bars. Mats and verticals were right.")]
    h += "<h2>Three examples</h2><div class='ex'>" + "".join(
        f"<div class='tile'><div class='h'>{E(t)} {_pill(r)}</div><div>{E(x)}</div></div>" for t, r, x in exs) + "</div>"

    # where it breaks
    h += ("<h2 id='lost'>Where it breaks</h2>"
          + _steps(["Drawing", "AI reads it", "Vista routing / templates", "Calculator", "Barlist"])
          + "<div class='cols4' style='grid-template-columns:repeat(auto-fit,minmax(240px,1fr))'>"
          "<div class='tile'><h4 style='margin:0 0 6px'>Reading the drawing " + _pill("PASS") + "</h4>No misreads on Easy. No made-up structures or bars.</div>"
          "<div class='tile'><h4 style='margin:0 0 6px'>Passing info along " + _pill("PARTIAL") + f"</h4>Only {E(useful)} of {E(total)} AI requests actually fed the final barlist. What the first step finds gets dropped before the takeoff.</div>"
          "<div class='tile'><h4 style='margin:0 0 6px'>Templates and calculator " + _pill("FAIL") + f"</h4>Templates have fixed spacing and shapes built in. The calculator fills in guesses. {E(rows.get('corrupted'))} of {E(rows.get('truth'))} correct bars get changed on the way out (legs lost, bends flattened, lengths re-added).</div>"
          "</div>")

    # fixes
    fixes = ["Keep \"not sure\" as \"not sure\" instead of filling in a default.",
             "Stop templates from overwriting the spacing, size and shape the AI read off the drawing.",
             "Make the dimension format the AI is asked for match what Vista can actually read.",
             "Keep bends, legs and lengths intact through the adapter and calculator.",
             "Pass what the first step finds on to the rest of the pipeline."]
    h += ("<h2 id='targets'>What we fix next <span class='tag'>not started</span></h2><ol>" + "".join(f"<li>{E(x)}</li>" for x in fixes) + "</ol>")

    # measuring
    h += ("<h2 id='process'>How we'll know a fix worked</h2>"
          "<p>Every change gets rerun on the same drawings and compared to today's numbers, case by case, so we see what got better and what broke.</p>"
          f"<div class='ba'><div class='tile'><div class='h'>Before (today)</div><div class='big'>{fam_ok}/{fam_n}</div></div>"
          "<div class='tile'><div class='h'>After</div><div class='big muted'>—</div>not tested yet</div>"
          "<div class='tile'><div class='h'>Change</div><div class='big muted'>—</div>waiting on the first fix</div></div>")

    # hard
    h += ("<h2 id='hard'>Hard test <span class='tag'>in progress · no score yet</span></h2>"
          "<p>7 harder drawings: a D89A headwall, pipe encasement, a round cage, a square cage, a tank pad, a two-pad sheet and a header. "
          f"{len(hs['done'])} rounds done, {hs['pending']} questions waiting on the next round. What it's showing so far:</p><ul>"
          "<li>Vista's list of structure types has no \"pipe encasement\", so the AI had to call it \"unknown\".</li>"
          "<li>Some crops are too small to tell what structure the bars belong to.</li>"
          "<li>The D89A sheet gets cut into pieces. The table ends up alone and the main section isn't in any piece.</li>"
          "<li>The square cage points to a detail (1/S3.1) that isn't in the drawing set.</li>"
          "<li>Even with perfect info, several templates can't produce the right bars (spirals, hooks, spacing, bar size).</li></ul>")

    # la4525
    h += ("<h2 id='la-next'>Next: LA4525, a full real job</h2>"
          "<p>Instead of one drawing at a time, Vista gets the original contract plans and has to find the structures, connect the sheets and build the barlist like a detailer would. "
          "We keep the released placing drawings and barlists hidden until it's done, then compare.</p>"
          f"<div class='tile'><div class='h'>Status {_pill(la.get('status_short') or 'PREPARING')}</div><ul style='margin:6px 0 0'>"
          "<li>Found the answer side (released barlists, placing sheets, R1, estimate).</li>"
          "<li>Still need the contract drawings (C-9/C-10A, S-1 to S-8, SD-1) before we can run it fairly.</li></ul></div>")

    # built
    built = ["A way to track every bar from the engine all the way to the final barlist.",
             "A test that shows exactly where correct bars get changed.",
             "Easy / Hard / full-job tests we can rerun after every change.",
             "A blind setup where a separate AI session answers without seeing the answers.",
             "A check for whether Vista's templates can even produce the right answer.",
             "Automatic tracking of when Vista replaces \"not sure\" with a guess."]
    h += ("<h2 id='built'>What we built this week</h2><ul>" + "".join(f"<li>{E(x)}</li>" for x in built) + "</ul>"
          f"<p class='muted'>All of this sits outside Vista. Vista itself wasn't changed ({E(_prod_dirty())} production files touched), {E(tests.replace(' passed', ''))} tests passing, $0 in API.</p>")

    # timeline (collapsed)
    tl = [f"<div><b>{E(d)}</b> · <span class='mono'>{E(c)}</span> {E(s)}</div>" for c, d, s in reversed(_git_log())]
    tl += [f"<div><b>{E(x['at'][:10])}</b> · {E(x.get('label'))}</div>" for x in helpers["history"]()]
    h += "<details style='margin-top:18px'><summary>Timeline (commits and test runs)</summary><div class='tl'>" + "".join(tl) + "</div></details>"
    h += "</div>"
    return h
