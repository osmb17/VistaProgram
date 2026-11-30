from __future__ import annotations
import argparse
import csv
import os
import socket
import sys
from pathlib import Path
from typing import List, Optional

# Same as src.llm_claude.DEFAULT_PRO_MODEL (tests/test_retired_models.py keeps them
# equal); a literal here so the CLI does not import the API client at load time.
DEFAULT_MODEL = "claude-opus-5-5"


MIN_PYTHON = (3, 11)


def _require_supported_python() -> None:
    """
    Fail fast with a clear message when the active interpreter is too old.

    Why this exists:
    - The repo's editor/type-check config targets Python 3.11.
    - Several dependencies and annotations behave poorly on older interpreters,
      which shows up as noisy IDE diagnostics and import-time failures.
    """
    if sys.version_info >= MIN_PYTHON:
        return

    detected = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
    required = ".".join(str(x) for x in MIN_PYTHON)
    msg = (
        f"Cnstruct requires Python {required}+.\n"
        f"Detected interpreter: {detected}\n\n"
        "Recreate the virtual environment with Python 3.11, then reinstall deps:\n"
        "  brew install python@3.11\n"
        "  rm -rf .venv\n"
        "  /opt/homebrew/bin/python3.11 -m venv .venv\n"
        "  source .venv/bin/activate\n"
        "  python -m pip install -U pip\n"
        "  pip install -r requirements.txt\n"
    )
    raise SystemExit(msg)

def parse_pages(s: str) -> Optional[List[int]]:
    if not s:
        return None
    out=[]
    for part in s.split(","):
        part=part.strip()
        if "-" in part:
            a,b = part.split("-",1)
            out.extend(range(int(a), int(b)+1))
        else:
            out.append(int(part))
    return sorted(set(out))

def _run_preflight(model: str) -> None:
    """
    Preflight check: verify API key, DNS, and model reachability.

    Designed to run before a long regression or batch job so failures are caught
    immediately rather than after dozens of wasted API calls.

    Exit codes:
    - 0: all checks passed
    - 1: one or more checks failed
    """
    from dotenv import load_dotenv

    ok = True

    # --- Check 1: API key present ---
    load_dotenv()
    api_key = os.getenv("ANTHROPIC_API_KEY", "")
    if api_key and api_key.startswith("sk-ant-"):
        print("  [PASS] ANTHROPIC_API_KEY present and looks valid")
    elif api_key:
        print("  [WARN] ANTHROPIC_API_KEY is set but does not start with 'sk-ant-' — check key format")
    else:
        print("  [FAIL] ANTHROPIC_API_KEY is not set (check .env or environment)")
        ok = False

    # --- Check 2: DNS resolution for api.anthropic.com ---
    host = "api.anthropic.com"
    try:
        socket.getaddrinfo(host, 443, proto=socket.IPPROTO_TCP)
        print(f"  [PASS] DNS resolution OK for {host}")
    except socket.gaierror as e:
        print(f"  [FAIL] DNS resolution failed for {host}: {e}")
        ok = False

    # --- Check 3: Model reachability (minimal API call) ---
    if ok:  # Only try if key + DNS are fine
        try:
            import anthropic as _anthropic
            client = _anthropic.Anthropic(api_key=api_key)
            resp = client.messages.create(
                model=model,
                max_tokens=8,
                messages=[{"role": "user", "content": "Reply with: ok"}],
            )
            reply = ""
            for block in resp.content:
                text = getattr(block, "text", None)
                if isinstance(text, str) and text.strip():
                    reply = text.strip().lower()
                    break
            print(f"  [PASS] Model '{model}' reachable — response: '{reply}'")
        except Exception as e:
            print(f"  [FAIL] Model call failed: {type(e).__name__}: {e}")
            ok = False
    else:
        print(f"  [SKIP] Model reachability check skipped (fix key/DNS first)")

    print()
    if ok:
        print("Preflight PASSED. Ready to run.")
        sys.exit(0)
    else:
        print("Preflight FAILED. Fix the issues above before running.")
        sys.exit(1)


def _stitch_jobs(job_dirs: list, out_dir: Path, job_id: str = "") -> None:
    """
    Combine multiple pipeline output directories into one combined barlist HTML.

    Each job directory must contain:
      - barlist.csv      (bar records)
      - pages/           (rendered page PNGs)

    Page numbers are re-indexed so they don't collide across jobs.
    The combined HTML is written to <out_dir>/barlist_interactive.html.
    """
    import shutil
    from .export_html_barlist import export_html_barlist

    out_dir.mkdir(parents=True, exist_ok=True)
    combined_pages = out_dir / "pages"
    combined_pages.mkdir(exist_ok=True)

    all_bars = []
    page_offset = 0  # shift page numbers to avoid collisions across jobs

    for jdir in job_dirs:
        jdir = Path(jdir)
        csv_path = jdir / "barlist.csv"
        pages_dir = jdir / "pages"

        if not csv_path.exists():
            print(f"  [WARN] No barlist.csv in {jdir} — skipping")
            continue

        # Find max page number used in this job's pages dir
        job_page_nums = []
        if pages_dir.exists():
            for img in sorted(pages_dir.glob("page_*.png")):
                try:
                    pnum = int(img.stem.split("_")[1])
                    job_page_nums.append(pnum)
                except Exception:
                    pass

        # Copy page images with offset applied
        for img in sorted(pages_dir.glob("page_*.png")) if pages_dir.exists() else []:
            try:
                pnum = int(img.stem.split("_")[1])
                new_name = f"page_{page_offset + pnum:03d}.png"
                shutil.copy2(img, combined_pages / new_name)
            except Exception:
                pass

        # Read CSV rows and adjust page numbers
        with open(csv_path, newline="", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            for row in reader:
                try:
                    row["PageNumber"] = str(int(row.get("PageNumber") or 1) + page_offset)
                except Exception:
                    pass
                all_bars.append(row)

        max_page = max(job_page_nums) if job_page_nums else 1
        page_offset += max_page
        print(f"  ✓  {jdir.name}  ({len([r for r in all_bars])} bars total so far)")

    if not all_bars:
        print("  [ERROR] No bar records found across all job directories.")
        return

    # Build FakeBar objects (same as generate_barlists.py uses)
    class FakeBar:
        def __init__(self, row):
            def g(k, d=None):
                v = row.get(k, "").strip(); return v if v else d
            self.job_id = g("JobID", "")
            self.page_number = int(g("PageNumber") or 1)
            self.structure_key = g("StructureKey")
            self.structure_ref = g("StructureRef")
            self.structure_label = g("StructureLabel")
            self.structure_dimensions = g("StructureDimensions")
            self.plan_view_ref = g("PlanViewRef")
            self.governing_detail_ref = g("GoverningDetailRef")
            self.section_ref = g("SectionRef")
            self.source_details = g("SourceDetails")
            self.bar_mark = g("BarMark", "")
            self.bar_size = g("BarSize")
            try: self.quantity = int(float(g("Quantity") or 0))
            except: self.quantity = None
            self.bar_shape = g("BarShape")
            self.bend_type = g("BendType")
            self.bend_chart_type = g("BendChartType")
            self.dim_a = g("DimA"); self.dim_b = g("DimB")
            self.dim_c = g("DimC"); self.dim_d = g("DimD"); self.dim_g = g("DimG")
            self.hook_left = g("HookLeft"); self.hook_right = g("HookRight")
            self.spacing = g("Spacing")
            self.location = g("Location"); self.description = g("Description")
            self.length = g("Length")
            self.estimated_cut_length = g("EstimatedCutLength") or g("CutLengthRaw")
            self.fabricator_cut_length = g("FabricatorCutLength") or g("CutLengthFinal")
            self.cut_length = g("CutLength"); self.cut_length_raw = g("CutLengthRaw")
            self.cut_length_final = g("CutLengthFinal"); self.jip_deduction = g("JipDeduction")
            self.evidence_text = g("EvidenceText")
            try: self.confidence = float(g("Confidence") or 1.0)
            except: self.confidence = 1.0
            self.needs_review = g("NeedsReview", "").lower() in ("true", "1", "yes")
            self.needs_review_reason = g("NeedsReviewReason")
            bbox_str = g("BBox")
            if bbox_str:
                try:
                    parts = [float(x) for x in bbox_str.split(",")]
                    self.bbox_xywh = parts if len(parts) == 4 else None
                except: self.bbox_xywh = None
            else:
                self.bbox_xywh = None

    bars = [FakeBar(r) for r in all_bars]
    label = job_id or " + ".join(d.name for d in job_dirs[:3])
    out_path = export_html_barlist(
        bar_records=bars,
        out_dir=out_dir,
        job_id=label,
        pdf_name=label,
    )
    if out_path:
        print(f"\n  Combined barlist → {out_path}  ({out_path.stat().st_size // 1024} KB)")
    else:
        print("  [ERROR] export_html_barlist returned None — check logs")


def main():
    _require_supported_python()

    from dotenv import load_dotenv

    # Load .env as the very first thing so all subcommands see the key.
    # This is defensive: llm_claude.py also calls load_dotenv() at import time,
    # but that relies on CWD being the project root. Calling it here is explicit
    # and guaranteed to run before any subprocess or pipeline import.
    load_dotenv()

    ap = argparse.ArgumentParser(description="Cnstruct Milestone 1 – Dual-mode structure extraction")
    sub = ap.add_subparsers(dest="cmd", required=True)

    rp = sub.add_parser("run", help="Run pipeline on a PDF")
    rp.add_argument("--pdf", required=True)
    rp.add_argument("--out", required=True)
    rp.add_argument("--job-id", required=True)
    rp.add_argument("--pages", default="")
    rp.add_argument("--dpi", type=int, default=300)
    rp.add_argument("--model", default=DEFAULT_MODEL)
    rp.add_argument("--ocr", action="store_true")
    rp.add_argument("--trial-tag", default=None, help="Optional tag for tracking trial runs in audit.json")

    rg = sub.add_parser("regress", help="Run regression benchmark against gold PDFs")
    rg.add_argument("--gold-dir", required=True, help="Folder containing gold PDFs + pair_manifest.csv")
    rg.add_argument("--out", required=True, help="Output folder for regression reports")
    rg.add_argument("--manifest", default="", help="Optional manifest CSV path; defaults to <gold-dir>/pair_manifest.csv")
    rg.add_argument("--model", default=DEFAULT_MODEL)
    rg.add_argument(
        "--pair-status",
        default="confirmed",
        help="Comma-separated pair_status values to include from manifest (e.g. confirmed,candidate)",
    )
    rg.add_argument("--ocr", action="store_true")
    rg.add_argument("--max-cases", type=int, default=0, help="Optional cap for quick smoke runs")
    rg.add_argument("--case-retries", type=int, default=2, help="Retries per case for transient failures")
    rg.add_argument("--retry-backoff-seconds", type=float, default=3.0, help="Backoff between case retries")

    api = sub.add_parser("api", help="Run Cnstruct FastAPI backend (queue + DB)")
    api.add_argument("--host", default="127.0.0.1")
    api.add_argument("--port", type=int, default=8081)
    api.add_argument("--out-root", default="out/cnstruct_jobs")
    api.add_argument("--db", default="out/cnstruct/cnstruct.db")
    api.add_argument("--redis-url", default="local://inproc")
    api.add_argument("--queue-name", default="cnstruct")

    wk = sub.add_parser("worker", help="Run Cnstruct background worker (RQ)")
    wk.add_argument("--redis-url", default="redis://127.0.0.1:6379/0")
    wk.add_argument("--queue-name", default="cnstruct")

    pf = sub.add_parser("preflight", help="Check API key, DNS, and model reachability before a run")
    pf.add_argument("--model", default=DEFAULT_MODEL, help="Model to test reachability for")

    st = sub.add_parser("stitch", help="Combine multiple job output folders into one barlist HTML")
    st.add_argument("--jobs", nargs="+", required=True, help="Two or more job output directories to combine")
    st.add_argument("--out", required=True, help="Output directory for the combined barlist HTML")
    st.add_argument("--job-id", default="", help="Label for the combined job (e.g. job name or plan set name)")

    bm = sub.add_parser("benchmark", help="Compare vision models (Claude / OpenAI / Gemini / ...) on the same cases")
    bm.add_argument("--models", nargs="*", default=[],
                    help="Model specs: anthropic:claude-sonnet-4-6 openai:gpt-5.1 gemini:gemini-2.5-pro glm:glm-4.6v")
    bm.add_argument("--gold-dir", default="", help="Gold suite folder (input PDFs + expected PDFs/.gold.csv)")
    bm.add_argument("--manifest", default="", help="Manifest CSV; defaults to <gold-dir>/pair_manifest.csv")
    bm.add_argument("--pair-status", default="confirmed")
    bm.add_argument("--job", action="append", default=[],
                    help="Saved job folder (its PDF + debug/calls), optionally PATH@1,2 for pages. Repeatable.")
    bm.add_argument("--gauntlet", default="",
                    help="Comma-separated gauntlet case ids (benchmark/gauntlet manifest), scored field by field "
                         "against their gold with its quality grade, e.g. G06_round_cage_arrellanes,G07_square_cage_ears")
    bm.add_argument("--gold-root", default="",
                    help="Checkout holding the gitignored gauntlet inputs / gold (default: this checkout)")
    bm.add_argument("--max-cases", type=int, default=0)
    bm.add_argument("--repeats", type=int, default=3, help="Runs per model x case (reads vary between runs)")
    bm.add_argument("--out", required=True)
    bm.add_argument("--dpi", type=int, default=300)
    bm.add_argument("--ocr", action="store_true")
    bm.add_argument("--prices", default="", help='JSON {"model": [usd_per_Mtok_in, usd_per_Mtok_out]}')
    bm.add_argument("--offline", action="store_true",
                    help="Re-score recorded responses only (--replay-from and/or --job recordings); no model calls")
    bm.add_argument("--replay-from", default="", help="A previous benchmark --out folder to replay")
    bm.add_argument("--yes-spend", action="store_true",
                    help="Actually call paid APIs. Without it, live mode prints the plan and cost estimate only.")
    bm.add_argument("--max-spend", type=float, default=0.0,
                    help="Hard cap in USD for this benchmark (required with --yes-spend). Each request is reserved "
                         "at its worst case first and refused if that could exceed what is left.")
    bm.add_argument("--spend-ledger", default="",
                    help="JSONL ledger the cap is read from and written to (default <out>/spend_ledger.jsonl); "
                         "reuse it to keep one budget across restarts")

    args = ap.parse_args()
    if args.cmd == "preflight":
        print(f"Running preflight checks (model: {args.model}) …\n")
        _run_preflight(args.model)
        return  # sys.exit() is called inside _run_preflight
    if args.cmd == "run":
        from .pipeline import run

        run(Path(args.pdf), Path(args.out), args.job_id, parse_pages(args.pages),
            dpi=args.dpi, model=args.model, ocr=args.ocr, trial_tag=args.trial_tag)
    elif args.cmd == "regress":
        from .regression import run_regression

        manifest = Path(args.manifest) if args.manifest else None
        pair_statuses = {s.strip().lower() for s in str(args.pair_status).split(",") if s.strip()}
        run_regression(
            gold_dir=Path(args.gold_dir),
            out_dir=Path(args.out),
            model=args.model,
            manifest_csv=manifest,
            pair_statuses=pair_statuses,
            ocr=args.ocr,
            max_cases=(args.max_cases if args.max_cases > 0 else None),
            case_retries=args.case_retries,
            retry_backoff_seconds=args.retry_backoff_seconds,
        )
        _print_regression_noise_summary(Path(args.out))
    elif args.cmd == "api":
        from .cnstruct_api import run_api_server

        run_api_server(
            host=args.host,
            port=args.port,
            out_root=Path(args.out_root),
            db_path=Path(args.db),
            redis_url=args.redis_url,
            queue_name=args.queue_name,
        )
    elif args.cmd == "worker":
        from .cnstruct_worker import run_worker

        run_worker(
            redis_url=args.redis_url,
            queue_name=args.queue_name,
        )
    elif args.cmd == "stitch":
        _stitch_jobs([Path(j) for j in args.jobs], Path(args.out), args.job_id)
    elif args.cmd == "benchmark":
        _run_benchmark_cmd(args)


def _run_benchmark_cmd(args) -> None:
    import json as _json
    from . import model_benchmark as MB

    prices = MB.load_prices(args.prices or None)
    gold_root = Path(args.gold_root) if args.gold_root else Path(__file__).resolve().parents[1]
    jobs = [MB.job_case(j) for j in args.job]
    if args.offline:
        entries = MB.offline_plan(Path(args.replay_from) if args.replay_from else None, jobs)
        if not entries:
            sys.exit("benchmark --offline: nothing recorded to replay (give --replay-from and/or --job)")
        res = MB.run_offline(entries, Path(args.out), prices=prices, dpi=args.dpi, ocr=args.ocr, gold_root=gold_root)
    else:
        cases = []
        if args.gold_dir:
            statuses = {s.strip().lower() for s in str(args.pair_status).split(",") if s.strip()}
            cases += MB.gold_cases(Path(args.gold_dir), Path(args.manifest) if args.manifest else None, statuses)
        if args.max_cases > 0:
            cases = cases[: args.max_cases]
        if args.gauntlet:
            cases += MB.gauntlet_cases([c.strip() for c in args.gauntlet.split(",") if c.strip()], gold_root)
        cases += jobs
        if not cases or not args.models:
            sys.exit("benchmark: give --models and at least one of --gold-dir / --gauntlet / --job")
        plan = MB.BenchmarkPlan(specs=list(args.models), cases=cases, repeats=max(1, args.repeats))
        est = MB.estimate(plan, prices)
        print(f"Plan: {len(plan.specs)} model(s) x {len(cases)} case(s) x {plan.repeats} repeat(s)")
        for e in est:
            usd = "unknown price" if e["est_usd"] is None else f"~${e['est_usd']} (worst ${e['worst_usd']})"
            print(f"  {e['spec']:<40} ~{e['est_calls']} calls  {usd}" + ("" if e["paid"] else "  (not billed)"))
        paid = [e for e in est if e["paid"]]
        total = sum(e["est_usd"] or 0 for e in paid)
        if paid:
            print(f"  expected total ~${total:.2f}; worst case ${sum(e['worst_usd'] or 0 for e in paid):.2f}"
                  + (f"; cap ${args.max_spend:.2f}" if args.max_spend else ""))
        if paid and not args.yes_spend:
            print("\nNo model was called. Re-run with --yes-spend --max-spend USD to make these paid calls.")
            return
        guard = None
        if paid:
            if args.max_spend <= 0:
                sys.exit("benchmark: --yes-spend needs --max-spend USD (hard cap)")
            if any(e["est_usd"] is None for e in paid):
                sys.exit("benchmark: a paid model has no price; give --prices (the cap cannot be enforced)")
            if total > args.max_spend:
                sys.exit(f"benchmark: expected ~${total:.2f} exceeds --max-spend ${args.max_spend:.2f}; "
                         "reduce cases/repeats/models")
            from .spend_guard import SpendGuard
            ledger = Path(args.spend_ledger) if args.spend_ledger else Path(args.out) / "spend_ledger.jsonl"
            guard = SpendGuard(args.max_spend, prices, ledger)
            print(f"Spend guard: cap ${guard.cap:.2f}, already spent ${guard.spent:.4f} (ledger {ledger}); "
                  "no retries")
        res = MB.run_benchmark(plan, Path(args.out), allow_live=args.yes_spend, prices=prices,
                               guard=guard, dpi=args.dpi, ocr=args.ocr, gold_root=gold_root)
    print((Path(args.out) / "comparison.md").read_text())
    print(f"Tables: {Path(args.out) / 'comparison.csv'}  {Path(args.out) / 'per_case.csv'}  "
          f"{Path(args.out) / 'per_run.csv'}")


def _print_regression_noise_summary(out_dir: Path) -> None:
    """
    Print a compact dropped-noise summary after regression completes.

    Why this helper exists:
    - Users should not need to open CSV files to see if prefilters are active.
    - A short console summary makes iteration loops faster during tuning.
    """
    summary_path = out_dir / "summary.csv"
    if not summary_path.exists():
        return

    try:
        with open(summary_path, newline="", encoding="utf-8") as f:
            rows = list(csv.DictReader(f))
        if not rows:
            return
        s = rows[0]
    except Exception:
        # Non-fatal: never fail CLI due to summary-print formatting.
        return

    def _val(key: str, default: str = "0") -> str:
        v = s.get(key, default)
        return str(v if v is not None else default)

    print("\nDropped-Noise Summary")
    print("---------------------")
    print(f"Total dropped structures:         {_val('dropped_structures_total')}")
    print(f"Schedule/table drops:             {_val('dropped_noise_schedule_table')}")
    print(f"Pipe penetration drops:           {_val('dropped_noise_pipe_penetration_detail')}")
    print(f"Wall corner detail drops:         {_val('dropped_noise_wall_corner_detail')}")
    print(f"Unknown non-estimating drops:     {_val('dropped_noise_unknown_non_estimating')}")
    print(f"Other drops:                      {_val('dropped_other')}")
    print(f"Avg dropped per case:             {_val('avg_dropped_structures_per_case')}")

if __name__ == "__main__":
    main()
