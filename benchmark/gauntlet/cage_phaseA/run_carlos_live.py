"""Phase A step 4(B): the real PRO pipeline on the Carlos PDF (bills the Anthropic API)."""
import sys, logging
from pathlib import Path
sys.path.insert(0, ".")
from dotenv import load_dotenv
load_dotenv(".env")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
from src.pipeline import run
run(Path("../tests/carlos.m.m.13cages.pdf"), Path(sys.argv[1]), "carlos_live_phaseA")
print("DONE")
