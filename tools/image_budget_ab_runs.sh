#!/bin/zsh
# A/B: same code (dfc841d), same model/prompts; only the image budget differs.
#   old = 7900 px edge, no area cap (pre-fix encoder; the API then rescales large images)
#   new = defaults (2560 px / 3.6 MP)
set -a; . /Users/osmb/VistaSteel/VistaProgram/.env; set +a
export VISTA_LLM_EXACT_CACHE=0
D=/Users/osmb/VistaSteel/VistaProgram/data/gold/clean_examples
P=/Users/osmb/VistaSteel/VistaProgram/.venv/bin/python
cd /Users/osmb/VistaSteel/VistaProgram-hw
for spec in "G06|pacifictide.const.arrellanes.es.cagedetail.layout.pdf" "G07|cage.pretraining.square.w.ears.layout.pdf" \
            "G09|Transverse.sectionP1rebar.clean.pdf" "1S3|1.s3.concrete.pad.plans.pdf"; do
  name=${spec%%|*}; pdf=${spec#*|}
  for mode in old new; do
    out=/tmp/ab/${name}_${mode}
    rm -rf $out; mkdir -p $out
    if [ $mode = old ]; then E=7900; X=1000000000; else E=2560; X=3600000; fi
    start=$(date +%s)
    VISTA_MODEL_IMAGE_MAX_EDGE=$E VISTA_MODEL_IMAGE_MAX_PIXELS=$X $P -m src.cli run --pdf "$D/$pdf" --out $out/vista_out \
       --job-id ${name}_${mode} --dpi 300 --model claude-opus-5-5 --trial-tag ab-$mode > $out/run.log 2>&1
    echo "$name $mode exit=$? secs=$(( $(date +%s) - start ))" >> /tmp/ab/progress.log
  done
done
echo ALLDONE >> /tmp/ab/progress.log
