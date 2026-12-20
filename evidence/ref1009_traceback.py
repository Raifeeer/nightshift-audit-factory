"""Reproduce the seed 1009 reference WorldError with full traceback. Usage: ref1009_traceback.py"""
import sys, traceback
sys.path.insert(0, "/workspace/dark-factory-work/harness/challenges/exposure/test")
sys.path.insert(0, "/workspace/dark-factory-work/exposure-submission/evidence/reference")
import world_3 as sim
from policy2_service import Policy2
prof = "shared"; s = 1009
q = sim.make_quarter(s, profile=prof, **sim.largest(prof))
w = sim.World(q, Policy2(), 3)
try:
    w.play(); sim.audit(w); print("NO ERROR", w.result.loss)
except Exception:
    traceback.print_exc()
    print("opened ids:", sorted(getattr(w, "opened", []) if not isinstance(getattr(w, "opened", None), dict) else list(w.opened.keys()))[:5])
