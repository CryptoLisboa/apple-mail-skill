#!/usr/bin/env python3
"""Run every tests/test_*.py, each in its own process. Exit 0 only if all pass.

  python3 -I tests/run.py              # all
  python3 -I tests/run.py test_move    # files whose name starts with an argument

Synthetic data only: a fake Mail index under a temporary HOME and a fake `osascript` (tests/fake.py).
Needs no Mail, no Full Disk Access and no network. node is optional (one test is skipped without it).
"""
import subprocess
import sys
import time
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent


def main():
    files = sorted(HERE.glob("test_*.py"))
    if sys.argv[1:]:
        files = [f for f in files if any(f.stem.startswith(a) for a in sys.argv[1:])]
    if not files:
        sys.exit("no test files matched")
    bad = []
    t0 = time.time()
    for f in files:
        print(f"{f.name}", flush=True)
        p = subprocess.run([sys.executable, "-I", "-B", str(f)], cwd=HERE, text=True, capture_output=True, timeout=1800)
        print(p.stdout, end="", flush=True)
        if p.returncode != 0:
            bad.append(f.name)
            if p.stderr:
                print(p.stderr, end="")
    print(f"\n{len(files) - len(bad)}/{len(files)} test files passed in {time.time() - t0:.0f}s"
          + (f"; FAILED: {', '.join(bad)}" if bad else ""))
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
