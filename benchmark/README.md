# Vista benchmark (isolated)
Run (zero paid API, enforced):
    cd VistaProgram/benchmark
    MPLBACKEND=Agg <python with RebarGenerator deps> -m vbench.run --mode engine_ceiling --examples sog_20x31
    python -m http.server -d runs/<run> 8765     # open http://localhost:8765
Tests: `python -m pytest tests -q`. See BENCHMARK_PLAN.md.
