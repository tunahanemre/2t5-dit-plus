"""speed-8 benchmark: python tests/bench_speed8.py <scratch dir> [files size_mb]  (temp folders, no disk images).
Runs copy_all + verify_all of the real Offload for per_file and batched, alternating, 3 rounds each, and prints MB/s of the whole copy+verify."""
import os, shutil, sys, time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pytest
from flush_harness import patch_guard, fresh_db, make_source, make_offload


def run(base, mode, src):
    shutil.rmtree(os.path.join(base, "w"), ignore_errors=True)
    w = os.path.join(base, "w"); os.makedirs(w)
    fresh_db(w)
    eng = make_offload(w, src, {"copy_flush": mode})
    t0 = time.monotonic(); eng.copy_all(); t1 = time.monotonic(); eng.verify_all(); t2 = time.monotonic()
    ok = eng.dest_summary("A")["complete"]
    return t1 - t0, t2 - t1, eng.flusher.fulls, ok


def main():
    base = sys.argv[1]
    n = int(sys.argv[2]) if len(sys.argv) > 2 else 2000
    mb = float(sys.argv[3]) if len(sys.argv) > 3 else 2
    mp = pytest.MonkeyPatch(); patch_guard(mp)
    src = os.path.join(base, "card")
    if not os.path.isdir(src):
        make_source(src, n, int(mb * 1e6), nsub=20)
    total = n * mb
    for rnd in range(3):
        for mode in (("per_file", "batched") if rnd % 2 == 0 else ("batched", "per_file")):
            c, v, fulls, ok = run(base, mode, src)
            print("%-9s files=%d x %.1f MB  copy %6.1fs  verify %5.1fs  total %6.1fs  %6.0f MB/s  drive_flushes=%d  complete=%s" % (mode, n, mb, c, v, c + v, total / (c + v), fulls, ok), flush=True)
    shutil.rmtree(os.path.join(base, "w"), ignore_errors=True)


main()
