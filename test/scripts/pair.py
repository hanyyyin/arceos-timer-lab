"""Build lazy/eager images once, then alternate which version boots first."""

import argparse
import datetime
import json
import subprocess
from pathlib import Path

from records import collect, parse, require
from run import APP, build


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("original", type=Path, help="isolated tree with original timer and same probes")
    parser.add_argument("--suite", choices=["t3", "overlap"], default="t3")
    parser.add_argument("--runs", type=int, default=20)
    parser.add_argument("--icount", action="store_true", help="virtual-time control for overlap only")
    opt = parser.parse_args()
    if opt.runs < 1 or (opt.icount and opt.suite != "overlap"):
        parser.error("positive runs needed, --icount requires overlap")
    name = opt.suite + ("-icount" if opt.icount else "")
    root = APP / "results" / name / datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    print("Pair:", root, flush=True)
    versions = []
    for label, app in [("lazy", opt.original.resolve() / "test"), ("eager", APP)]:
        out = root / label
        out.mkdir(parents=True)
        cmd, meta = build(out, opt.suite, False, opt.icount, app)
        meta.update(label=label, runs=opt.runs, order="lazy first on odd boots")
        if opt.icount:
            meta["clock"] = "icount"
        (out / "manifest.json").write_text(json.dumps(meta, indent=2) + "\n")
        versions.append((out, cmd, meta))

    before, after = (v[2]["sources"] for v in versions)
    changes = {k for k in before.keys() | after.keys() if before.get(k) != after.get(k)}
    allowed = {f"arceos/modules/axtask/src/{n}.rs" for n in ["task", "timers", "wait_queue"]}
    require(changes <= allowed and "arceos/modules/axtask/src/timers.rs" in changes,
            f"unexpected source differences: {changes}")
    require((root / "lazy/config.toml").read_bytes() == (root / "eager/config.toml").read_bytes(),
            "platform configurations differ")
    for i in range(1, opt.runs + 1):
        for out, cmd, meta in (versions if i % 2 else reversed(versions)):
            print(f"Pair {i}/{opt.runs}  {out.name}", flush=True)
            raw = out / f"boot-{i}.log"
            with raw.open("xb") as log:
                subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                               check=True, timeout=60)
            parse(raw, meta)
    for out, _, _ in versions:
        collect(out)
    print("Verified:", root, flush=True)


if __name__ == "__main__":
    main()
