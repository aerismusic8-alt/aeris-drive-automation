#!/usr/bin/env python3
"""Push a sketch directory to PC1 over the job channel, in chunks.

A Windows command line tops out near 32k characters and `ctl.py run` carries the
whole script as one argument, so a base64 blob bigger than ~20 KB silently fails
(the worker returns rc 1 having written no bytes). Every file is therefore sent
as a sequence of append chunks, and the size + SHA-256 are checked on PC1 at the
end so a half-written sketch can never reach the compiler.

    python3 ops/pc1_agent/push_sketch.py SmartRelayPro
    python3 ops/pc1_agent/push_sketch.py SmartRelayPro --dest "C:/Users/User/Documents/Arduino"
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SKETCHES = HERE / "sketches"
CHUNK = 12000  # base64 chars per job; keeps every command well under the cap
# The Arduino IDE compiles the first five; `.ps1` is the flash helper that has
# to travel with the sketch, or the board is flashed with a stale route.
SOURCES = {".ino", ".h", ".hpp", ".cpp", ".c", ".ps1"}


def run(ps: str, timeout: float = 180) -> tuple[int, str]:
    out = subprocess.run(
        [sys.executable, str(HERE / "ctl.py"), "run", ps, "--timeout", str(timeout)],
        capture_output=True, text=True, timeout=timeout + 120,
    )
    text = out.stdout + out.stderr
    rc = 0 if " rc=0 " in text or "rc=0" in text.split("\n")[0] else 1
    return rc, text.strip()


def push_file(src: Path, dest: str) -> bool:
    data = src.read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    b64 = base64.b64encode(data).decode()
    parts = [b64[i:i + CHUNK] for i in range(0, len(b64), CHUNK)] or [""]
    quoted = dest.replace("'", "''")
    for i, part in enumerate(parts):
        mode = "[IO.FileMode]::Create" if i == 0 else "[IO.FileMode]::Append"
        ps = (
            f"$p='{quoted}'; $d=Split-Path $p; if(!(Test-Path $d)){{New-Item -ItemType Directory -Force -Path $d | Out-Null}}; "
            f"$b=[Convert]::FromBase64String('{part}'); "
            f"$fs=[IO.File]::Open($p,{mode}); $fs.Write($b,0,$b.Length); $fs.Close(); "
            f"(Get-Item $p).Length"
        )
        rc, text = run(ps)
        if rc != 0:
            print(f"  FAIL {src.name} chunk {i + 1}/{len(parts)}: {text.splitlines()[-1][:120]}")
            return False
    rc, text = run(f"(Get-FileHash -Algorithm SHA256 -Path '{quoted}').Hash")
    ok = digest.upper() in text.upper()
    print(f"  {'ok  ' if ok else 'BAD '} {src.name:16} {len(data):>7} B  sha256 {digest[:12]}")
    return ok


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("sketch")
    ap.add_argument("--dest", default="C:/Users/User/Documents/Arduino")
    args = ap.parse_args(argv)
    src = SKETCHES / args.sketch
    if not src.is_dir():
        raise SystemExit(f"no such sketch: {src}")
    target = f"{args.dest.rstrip('/')}/{args.sketch}"
    bad = [f.name for f in sorted(src.iterdir())
           if f.is_file() and f.suffix.lower() in SOURCES
           and not push_file(f, f"{target}/{f.name}")]
    if bad:
        print(f"failed: {', '.join(bad)}")
        return 1
    print(f"pushed {args.sketch} -> {target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
