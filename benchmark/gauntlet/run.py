"""Gauntlet runner — one command before and after every Vista change.

  cd VistaProgram/benchmark
  PY=../.venv/bin/python          # any env with Vista + RebarGenerator deps

  # zero-cost baseline (engine ceiling + downstream fidelity + golden/topology tests)
  $PY -m gauntlet.run --label "after fix X"

  # add model runs (probe first; E2E is skipped if the probe is not clean)
  $PY -m gauntlet.run --probe --e2e G01_sog_20x31,G09_sb3153_p1_tank_pad --config fable51_high

  # dashboard only / compare two runs
  $PY -m gauntlet.run --dashboard-only
  $PY -m gauntlet.run --compare RUN_A RUN_B

Every run is appended to benchmark/gauntlet_runs/ (never overwritten) and regenerates
benchmark/ALL_TESTS_AND_ANSWERS.html.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
import traceback
from pathlib import Path

from . import GAUNTLET_VERSION
from .common import BENCH, DASHBOARD, GAUNTLET_DIR, HISTORY, RUNS, VISTA, manifest_path, new_run_id, now_utc, read_json, write_json

if os.path.exists("/etc/ssl/certs/ca-certificates.crt") and not os.environ.get("SSL_CERT_FILE") and sys.platform.startswith("linux"):
    # sandboxed Linux hosts that re-sign TLS: trust the system store (never disables verification)
    os.environ["SSL_CERT_FILE"] = "/etc/ssl/certs/ca-certificates.crt"

TEST_FILES = ["tests/test_topology_refs_passthrough.py", "tests/test_topology_engine_tap.py",
              "tests/test_topology_bar_row_capture.py", "tests/test_topology_la4525_slice.py",
              "tests/test_topology_calculator_passthrough_audit.py", "tests/test_parametric_golden_rows.py",
              "tests/test_wingwall_abc_golden.py", "tests/test_catch_basin_wiring.py"]


def manifest():
    return json.loads(manifest_path().read_text())


def backup_dashboard_once():
    legacy = BENCH / "ALL_TESTS_AND_ANSWERS.pre-gauntlet.html"
    if DASHBOARD.exists() and not legacy.exists():
        shutil.copy2(DASHBOARD, legacy)
    return legacy


def run_tests(out: Path):
    t0 = time.time()
    p = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", *TEST_FILES],
                       cwd=VISTA, capture_output=True, text=True, env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"))
    tail = p.stdout.strip().splitlines()[-3:]
    res = {"returncode": p.returncode, "summary": tail[-1] if tail else "", "files": TEST_FILES,
           "seconds": round(time.time() - t0, 1), "stdout_tail": p.stdout[-3000:], "stderr_tail": p.stderr[-2000:]}
    write_json(out, res)
    return res


def main(argv=None):
    ap = argparse.ArgumentParser(description="Vista Gauntlet")
    ap.add_argument("--label", default="")
    ap.add_argument("--skip-zero-cost", action="store_true", help="skip engine ceiling / downstream / tests")
    ap.add_argument("--e2e", default="", help="comma-separated Gauntlet case ids to run end-to-end")
    ap.add_argument("--config", default="subscription", choices=["subscription", "deployed", "fable51_high", "opus55_high"],
                    help="subscription (default, $0: answers come from a Claude subscription session via the queue); "
                         "deployed / fable51_high / opus55_high use the PAID Anthropic API and are opt-in only")
    ap.add_argument("--lane", default="cowork", help="subscription answer lane (one lane per answering setup/model)")
    ap.add_argument("--phase", default="", choices=["", "EASY", "HARD"], help="run all E2E cases of a phase")
    ap.add_argument("--import-answers", default="", metavar="LANE", help="import answer.txt files from the subscription queue")
    ap.add_argument("--lane-status", default="", metavar="LANE")
    ap.add_argument("--validate-queue", default="", metavar="LANE")
    ap.add_argument("--no-record", action="store_true", help="advance the subscription queue without recording a run")
    ap.add_argument("--allow-paid-api", action="store_true", help="required for any config that calls the paid API")
    ap.add_argument("--probe", action="store_true", help="probe the model config first; E2E only if clean")
    ap.add_argument("--usd-cap", type=float, default=25.0)
    ap.add_argument("--baseline", default="", help="run id to compare against (default: previous run)")
    ap.add_argument("--dashboard-only", action="store_true")
    ap.add_argument("--compare", nargs=2, metavar=("BEFORE", "AFTER"))
    ap.add_argument("--init-blind", default="")
    ap.add_argument("--register-blind", default="")
    ap.add_argument("--attach-probe", default="", help="attach an existing probe run's results to this run")
    a = ap.parse_args(argv)
    if a.no_record:
        a.skip_zero_cost = True

    from . import compare as C
    from . import dashboard as DB

    if a.compare:
        d = C.delta(C.load_run(a.compare[0]), C.load_run(a.compare[1]))
        print(C.format_delta(d))
        return 0
    if a.init_blind:
        from .blind import init
        print(json.dumps(init(a.init_blind), indent=1))
        return 0
    if a.register_blind:
        from .blind import preflight, register
        register(a.register_blind, "blind")
        register(a.register_blind, "grading")
        print(json.dumps(preflight(a.register_blind), indent=1))
        return 0
    if a.validate_queue:
        from .subscription import validate_queue
        v = validate_queue(a.validate_queue)
        print(json.dumps({k: v[k] for k in ("lane", "session_json_valid", "n", "n_ok")}, indent=1))
        for p in v["problems"]:
            print("PROBLEM", json.dumps(p))
        return 0 if not v["problems"] and v["session_json_valid"] else 1
    if a.import_answers:
        from .subscription import import_answers, lane_status, validate_queue
        v = validate_queue(a.import_answers)
        if v["problems"] or not v["session_json_valid"]:
            print("Refusing to import: queue validation failed")
            for p in v["problems"]:
                print("PROBLEM", json.dumps(p))
            return 1
        write_json(RUNS / "_subscription_imports" / f"{now_utc().strftime('%Y%m%dT%H%M%SZ')}_{a.import_answers}_validation.json", v)
        print(json.dumps(import_answers(a.import_answers), indent=1))
        print(json.dumps(lane_status(a.import_answers), indent=1))
        return 0
    if a.lane_status:
        from .subscription import lane_status
        print(json.dumps(lane_status(a.lane_status), indent=1))
        return 0
    if a.dashboard_only:
        print(DB.write())
        return 0

    from .freeze import freeze
    from .models import CONFIGS
    m = manifest()
    cases = {c["case_id"]: c for c in m["cases"]}
    modes_run = []
    e2e_ids = [x for x in a.e2e.split(",") if x]
    if a.phase:
        e2e_ids += [c["case_id"] for c in m["cases"] if c.get("phase") == a.phase and c.get("input")
                    and c["case_id"] not in e2e_ids]
    paid = a.config in ("deployed", "fable51_high", "opus55_high")
    if e2e_ids and paid and not a.allow_paid_api:
        print("Refusing: --config %s calls the PAID Anthropic API. Use --config subscription ($0) or pass --allow-paid-api." % a.config)
        return 2
    if a.probe and not a.allow_paid_api:
        print("Refusing: --probe calls the PAID Anthropic API. Pass --allow-paid-api to run it.")
        return 2
    e2e_mode = {"deployed": "VISTA_E2E", "subscription": "SUBSCRIPTION_ASSISTED"}.get(a.config, "EXPERIMENTAL_VISTA")
    run_id = new_run_id(a.label or ("zero-cost" if not e2e_ids else f"{a.config}"))
    rd = RUNS / run_id
    legacy = backup_dashboard_once()
    model_cfg = {"VISTA_E2E": CONFIGS["deployed"]}
    if e2e_ids and a.config == "subscription":
        from .subscription import model_id, lane_cache
        model_cfg[e2e_mode] = {"label": "subscription", "model": model_id(a.lane), "lane": a.lane, "effort": None,
                               "answer_cache": str(lane_cache(a.lane).relative_to(BENCH)),
                               "note": "answering model is SELF_REPORTED per answer (see answer cache); not API-reproducible"}
    elif e2e_ids:
        model_cfg[e2e_mode] = CONFIGS[a.config]
    run = {"run_id": run_id, "label": a.label, "gauntlet_version": GAUNTLET_VERSION, "started_utc": now_utc().isoformat(),
           "freeze": freeze(model_config=model_cfg,
                            cache_config={"e2e_exact_cache_dir": "benchmark/gauntlet_cache/<model>__<effort>",
                                          "retrieval_corpus": "leave-case-out copy per case",
                                          "correction_capture": "run-private"}),
           "legacy_dashboard_backup": str(legacy.relative_to(BENCH)) if legacy.exists() else None}
    if run["freeze"]["vista"].get("production_code_dirty"):
        run["warning"] = "production code (src/, vistadetail/, tests/) has uncommitted changes — results describe the working tree, not the commit"
    write_json(rd / "run.json", run)
    t_start = time.time()

    if not a.skip_zero_cost:
        print("[tests] golden/topology suite ...", flush=True)
        run["tests"] = run_tests(rd / "tests.json")
        # DOWNSTREAM FIDELITY
        from . import downstream as DF
        df_cases = [c for c in m["cases"] if "DOWNSTREAM_FIDELITY" in c.get("modes", [])] + m.get("downstream_suite", [])
        for c in df_cases:
            print(f"[downstream] {c['case_id']}", flush=True)
            try:
                r = DF.run_case(c)
            except Exception as e:
                r = {"case_id": c["case_id"], "mode": "DOWNSTREAM_FIDELITY", "status": "ERROR",
                     "error": "".join(traceback.format_exception(type(e), e, e.__traceback__))[-3000:]}
            r.update({k: c.get(k) for k in ("title", "role", "family", "tier", "gold_quality", "note") if c.get(k)})
            r["gauntlet_case"] = c in m["cases"]
            write_json(rd / "results" / "DOWNSTREAM_FIDELITY" / f"{c['case_id']}.json", r)
        modes_run.append("DOWNSTREAM_FIDELITY")
        # ENGINE CEILING
        from . import engine_ceiling as EC
        for c in [c for c in m["cases"] if c.get("engine_ceiling_example")]:
            print(f"[engine ceiling] {c['case_id']}", flush=True)
            try:
                r = EC.run_case(c, rd / "artifacts" / "engine_ceiling")
            except ImportError as e:
                r = {"case_id": c["case_id"], "mode": "ENGINE_CEILING", "status": "SKIPPED_ENV",
                     "error": f"RebarGenerator dependencies missing: {e}"}
            except Exception as e:
                r = {"case_id": c["case_id"], "mode": "ENGINE_CEILING", "status": "ERROR",
                     "error": "".join(traceback.format_exception(type(e), e, e.__traceback__))[-3000:]}
            r.update({k: c.get(k) for k in ("title", "role", "family", "tier", "gold_quality") if c.get(k)})
            write_json(rd / "results" / "ENGINE_CEILING" / f"{c['case_id']}.json", r)
        modes_run.append("ENGINE_CEILING")
        # VISTA TEMPLATE CEILING (the vistadetail templates Vista production actually calls)
        from . import template_ceiling as VTC
        for c in [c for c in m["cases"] if "VISTA_TEMPLATE_CEILING" in c.get("modes", [])]:
            print(f"[template ceiling] {c['case_id']}", flush=True)
            try:
                r = VTC.run_case(c)
            except Exception as e:
                r = {"case_id": c["case_id"], "mode": "VISTA_TEMPLATE_CEILING", "status": "ERROR",
                     "error": "".join(traceback.format_exception(type(e), e, e.__traceback__))[-3000:]}
            r.update({k: c.get(k) for k in ("title", "role", "family", "tier", "gold_quality") if c.get(k)})
            write_json(rd / "results" / "VISTA_TEMPLATE_CEILING" / f"{c['case_id']}.json", r)
        modes_run.append("VISTA_TEMPLATE_CEILING")
        # Legacy vbench Engine Ceiling suite (all 9 examples), its own store under benchmark/runs/
        try:
            ex9 = ["sog_20x31", "sog_25x22", "sog_lapc", "equipment_floor", "pad_1s3", "att_2slab", "swbd2a", "swbd_pg1", "aghs_cage"]
            p = subprocess.run([sys.executable, "-m", "vbench.run", "--mode", "engine_ceiling", "--examples", *ex9],
                               cwd=BENCH, capture_output=True, text=True, env=dict(os.environ, MPLBACKEND="Agg"))
            txt = p.stdout[p.stdout.rfind("\n{\n"):] if "\n{\n" in p.stdout else p.stdout[p.stdout.find("{"):]
            run["legacy_engine_ceiling"] = json.loads(txt)
        except Exception as e:
            run["legacy_engine_ceiling"] = {"error": repr(e)}

    probe_clean, temperature_ok, probe_res = True, False, None
    if a.attach_probe:
        probe_res = read_json(RUNS / a.attach_probe / "probe.json")
        write_json(rd / "probe.json", probe_res)
    if e2e_ids and a.config not in ("deployed", "subscription") and (a.probe or a.attach_probe):
        if a.probe:
            from .probe import probe
            print(f"[probe] {CONFIGS[a.config]['model']} effort={CONFIGS[a.config]['effort']}", flush=True)
            probe_res = {CONFIGS[a.config]["model"]: probe(CONFIGS[a.config]["model"], CONFIGS[a.config]["effort"])}
            write_json(rd / "probe.json", probe_res)
        s = (probe_res or {}).get(CONFIGS[a.config]["model"], {}).get("summary", {})
        probe_clean = bool(s.get("clean"))
        temperature_ok = bool(s.get("temperature0_accepted"))
    elif e2e_ids and a.config not in ("deployed", "subscription"):
        probe_clean = False
        probe_res = {"note": "no probe requested; experimental E2E requires --probe"}

    if e2e_ids:
        from . import e2e as E2E
        from .score import score_case
        spent = 0.0
        for cid in e2e_ids:
            c = cases[cid]
            cdir = rd / "cases" / e2e_mode / cid
            base = {k: c.get(k) for k in ("title", "role", "family", "tier", "gold_quality", "input", "expected_source", "caveats")}
            if not probe_clean:
                r = {"case_id": cid, "mode": e2e_mode, "status": "BLOCKED", **base,
                     "reason": "model probe not clean — E2E not run (see probe.json)", "cost": {"usd": 0}}
            else:
                print(f"[e2e:{a.config}] {cid}", flush=True)
                info = E2E.run_case(c, config_name=a.config, case_dir=cdir, usd_cap=max(0.0, a.usd_cap - spent),
                                    temperature_ok=temperature_ok, lane=a.lane)
                spent += info["cost"]["usd"]
                if info.get("pending"):
                    r = {"case_id": cid, "mode": e2e_mode, "status": "PENDING_ANSWERS", **base, "run": info,
                         "reason": f"{len(info['queued_requests'])} model request(s) waiting in GauntletQueue/{a.lane}/pending "
                                   f"for a subscription session ({info['pending']})", "cost": {"usd": 0}, "seconds": info["seconds"]}
                    print(f"   -> PENDING: {len(info['queued_requests'])} request(s) queued", flush=True)
                else:
                    sc = score_case(c, cdir, VISTA)
                    r = {**sc, **base, "mode": e2e_mode, "run": info, "cost": info["cost"], "seconds": info["seconds"],
                         "error": info.get("error")}
                    if info.get("error") and r.get("status") in ("PASS", "PARTIAL"):
                        r["status"] = "PARTIAL"
                    if a.config == "subscription":
                        from .subscription import answering_models
                        r["answering_models_self_reported"] = answering_models(a.lane)
            write_json(rd / "results" / e2e_mode / f"{cid}.json", r)
        modes_run.append(e2e_mode)

    run.update({"modes": modes_run, "finished_utc": now_utc().isoformat(), "seconds": round(time.time() - t_start, 1)})
    write_json(rd / "run.json", run)
    full = C.load_run(run_id)
    summ = C.summarize(full)
    run["summary"] = summ
    write_json(rd / "run.json", run)
    base_id = a.baseline or C.previous_run_id(run_id, modes_run)
    delta_txt = "(no previous comparable run — this run is the first baseline)"
    if base_id and (RUNS / base_id / "run.json").exists():
        d = C.delta(C.load_run(base_id), full)
        write_json(rd / "delta.json", d)
        delta_txt = C.format_delta(d)
    if a.no_record:
        import shutil as _sh
        (RUNS / "_unrecorded").mkdir(parents=True, exist_ok=True)
        _sh.move(str(rd), str(RUNS / "_unrecorded" / run_id))
        from .subscription import lane_status
        print(json.dumps(lane_status(a.lane), indent=1))
        print("(not recorded: --no-record)")
        return 0
    HISTORY.parent.mkdir(parents=True, exist_ok=True)
    with HISTORY.open("a") as fh:
        fh.write(json.dumps({"run_id": run_id, "at": run["finished_utc"], "label": a.label,
                             "commit": run["freeze"]["vista"].get("short"), "modes": modes_run,
                             "config": (a.config + (":" + a.lane if a.config == "subscription" else "")) if e2e_ids else None,
                             "baseline": base_id}) + "\n")
    html = DB.write()
    cost = sum(v.get("cost_usd", 0) for v in summ.values()) + sum(
        ((p or {}).get("summary") or {}).get("total_usd", 0) for p in (probe_res or {}).values() if isinstance(p, dict))
    print("\n" + "=" * 72)
    print(f"HTML      : {html}")
    print(f"run id    : {run_id}")
    print(f"commit    : {run['freeze']['vista'].get('short')}  ({run['freeze']['vista'].get('subject')})")
    for mode, s in summ.items():
        fam = s.get("families") or {}
        extra = f"  families {fam['ok']}/{fam['n']}" if fam.get("n") else ""
        if mode == "DOWNSTREAM_FIDELITY":
            extra = f"  engine rows preserved {s['rows']['preserved']}/{s['rows']['truth']}"
        print(f"{mode:20}: {s['cases']} case(s) {s['status']}{extra}")
    if run.get("tests"):
        print(f"tests     : {run['tests']['summary']}")
    print(f"API cost  : ${cost:.4f}")
    print("delta     :\n" + delta_txt)
    return 0


if __name__ == "__main__":
    sys.exit(main())
