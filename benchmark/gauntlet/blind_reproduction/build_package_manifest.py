"""Hashes every file in VistaSteel/blind_tests/G06 and G07 (excluding outputs/) into BLIND_PACKAGE_MANIFEST.json."""
import hashlib, json, os, subprocess, pathlib, datetime as dt
HERE = pathlib.Path(__file__).resolve().parent
VS = HERE.parents[3]
RG = VS / 'RebarGenerator'
H = lambda p: hashlib.sha256(pathlib.Path(p).read_bytes()).hexdigest()
def tree(root):
    root = pathlib.Path(root)
    return {p.relative_to(root).as_posix(): H(p) for p in sorted(root.rglob('*')) if p.is_file() and not p.relative_to(root).as_posix().startswith('outputs/')}
def snap_hash(snap):
    h = hashlib.sha256()
    for p in sorted(pathlib.Path(snap).rglob('*.py')):
        h.update(p.relative_to(snap).as_posix().encode()); h.update(p.read_bytes())
    return h.hexdigest()
git = lambda *a: subprocess.run(['git', '-C', str(RG), *a], capture_output=True, text=True).stdout.strip()
arch = hashlib.sha256(subprocess.run(['git', '-C', str(RG), 'archive', 'HEAD', 'vistadetail/engine'], capture_output=True).stdout).hexdigest()
src = {"G06": "VistaProgram/data/gold/clean_examples/pacifictide.const.arrellanes.es.cagedetail.layout.pdf",
       "G07": "VistaProgram/data/gold/clean_examples/cage.pretraining.square.w.ears.layout.pdf"}
m = {"schema": "blind_reproduction.package_manifest.v1", "created_utc": dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds'),
     "purpose": "Tests whether a fresh Claude session can reproduce the drawing -> structured inputs -> deterministic cage-engine workflow without access to the answer.",
     "prepared_by": "Cowork session contaminated with G06/G07 grading material; prepared inputs only, did not solve",
     "engine": {"repo": "RebarGenerator", "commit": git('rev-parse', 'HEAD'),
                "engine_tree_dirty_files": git('status', '--porcelain', '--', 'vistadetail/engine').splitlines(),
                "git_archive_vistadetail_engine_sha256": arch,
                "snapshot": "sanitized copy of `git archive HEAD vistadetail/engine`: docstrings, comments, InputField hints, template descriptions and log detail= explanation text removed (sanitize_engine_snapshot.py). Logic unchanged.",
                "behaviour_equivalence": (HERE / 'difftest_result.txt').read_text().strip() + " — Circular + Rectangular Cage, randomized inputs; bars, weights, log lines and input schema compared (difftest_engine_snapshot.py)",
                "templates_most_relevant": {"Circular Cage": "3.0", "Rectangular Cage": "1.1"},
                "call": "generate_barlist(template, params, ReasoningLogger(None), call_ai=False) (same as Classic api/main.py::_generate_bars)"},
     "runner_interface_exposes": ["template names + versions", "field names, types, labels, min/max, choices", "neutral field notes (FIELD_NOTES in run_engine.py)"],
     "runner_interface_hides": ["field defaults (revealed only after a run, as engine_defaults_used)", "engine source comments/docstrings/hints"],
     "packages": {}}
for g in ("G06", "G07"):
    d = VS / 'blind_tests' / g
    m["packages"][g] = {"folder": f"VistaSteel/blind_tests/{g}",
        "drawing": {"file": "drawing.pdf", "sha256": H(d / 'drawing.pdf'), "derived_from": src[g], "source_sha256": H(VS / src[g]),
                    "transformation": "pikepdf: removed document info (Title = descriptive filename), XMP metadata, Illustrator round-trip private data (/PieceInfo), page thumbnail, /LastModified. Page content, fonts, images untouched; 100 dpi renders of source and blind PDF are pixel-identical."},
        "instructions_sha256": H(d / 'WORKFLOW_INSTRUCTIONS.md'), "runner_sha256": H(d / 'run_engine.py'),
        "engine_snapshot_sha256_py_tree": snap_hash(d / 'engine_snapshot'), "file_manifest": tree(d), "n_files": len(tree(d))}
strip = lambda fm: {k: v for k, v in fm.items() if k != 'drawing.pdf'}
m["identical_except_drawing"] = strip(m["packages"]["G06"]["file_manifest"]) == strip(m["packages"]["G07"]["file_manifest"])
(HERE / 'BLIND_PACKAGE_MANIFEST.json').write_text(json.dumps(m, indent=1))
print(json.dumps({g: {k: v for k, v in p.items() if k not in ('file_manifest',)} for g, p in m['packages'].items()}, indent=1))
print("identical_except_drawing", m["identical_except_drawing"])
