"""Build the timer app, boot a fresh VM for each repetition and retain raw logs."""

import argparse
import datetime
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

from records import collect, parse

APP = Path(__file__).resolve().parents[1]
IMAGE = "test_riscv64-qemu-virt.bin"


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def build(out, suite, quick, icount=False, app=APP):
    os_root = app.parent / "arceos"
    target = app / "target"
    binary = app / IMAGE
    env = os.environ.copy()
    # GUI terminals on macOS often lack the rustup path and cargo-installed tools.
    cargo_root = env.get("CARGO_INSTALL_ROOT") or env.get("CARGO_HOME") or Path.home() / ".cargo"
    env["PATH"] = os.pathsep.join(
        [
            str(Path(cargo_root) / "bin"),
            env["PATH"],
            "/opt/homebrew/opt/rustup/bin",
            "/opt/homebrew/bin",
        ]
    )
    channel = re.search(r'channel = "([^"]+)"', (os_root / "rust-toolchain.toml").read_text())[1]
    env.update(RUSTUP_TOOLCHAIN=channel, TIMER_SUITE=suite, TIMER_QUICK=str(int(quick)))
    make = shutil.which("gmake", path=env["PATH"]) or "make"
    config = target / ".axconfig.toml"
    target.mkdir(exist_ok=True)
    cmd = [
        make,
        "-C",
        str(os_root),
        f"A={app}",
        "ARCH=riscv64",
        "SMP=1",
        "MEM=128M",
        "ACCEL=n",
        "MODE=release",
        "LOG=warn",
        f"TARGET_DIR={target}",
        f"OUT_CONFIG={config}",
        "build",
    ]
    with (out / "build.log").open("wb") as log:
        subprocess.run(cmd, env=env, stdout=log, stderr=subprocess.STDOUT, check=True)
    shutil.copyfile(config, out / "config.toml")
    image = out / IMAGE
    shutil.copyfile(binary, image)
    qemu = shutil.which("qemu-system-riscv64", path=env["PATH"])
    if not qemu:
        raise RuntimeError("Missing qemu-system-riscv64")
    args = [
        qemu,
        "-m",
        "128M",
        "-smp",
        "1",
        "-machine",
        "virt",
        "-bios",
        "default",
        "-kernel",
        str(image),
        "-nographic",
        "-no-reboot",
    ]
    if icount:
        args.extend(["-icount", "shift=0,sleep=off"])
    files = [app / "Cargo.lock", app / "Cargo.toml", *sorted((app / "src").glob("*.rs"))]
    for module in ["axtask", "axruntime"]:
        root = os_root / "modules" / module
        files += [root / "Cargo.toml", *sorted((root / "src").glob("*.rs"))]
    return args, {
        "format": 4,
        "suite": suite,
        "quick": quick,
        "build": cmd,
        "qemu": args,
        "rustc": subprocess.check_output(["rustc", "--version"], env=env, text=True).strip(),
        "emulator": subprocess.check_output([qemu, "--version"], text=True).splitlines()[0],
        "image_sha256": digest(image),
        "sources": {str(p.relative_to(app.parent)): digest(p) for p in files},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--suite", choices=["all", "t0", "t1", "t3", "t4", "scan", "overlap"], default="all")
    parser.add_argument("--label", default="current", help="output label, e.g. lazy or eager")
    parser.add_argument("--runs", type=int, help="independent boots (default 3, quick 1)")
    parser.add_argument("--quick", action="store_true", help="32 rather than 256 T1 requests")
    parser.add_argument("--no-plot", action="store_true", help="standard library only")
    parser.add_argument("--icount", action="store_true", help="use QEMU instruction time for scan or overlap")
    parser.add_argument("--timeout", type=int, default=240, help="seconds per boot")
    opt = parser.parse_args()
    if opt.icount and opt.suite not in ("scan", "overlap"):
        parser.error("--icount requires --suite scan or overlap")
    runs = opt.runs if opt.runs is not None else (1 if opt.quick else 3)
    if runs < 1 or opt.timeout < 1 or not re.fullmatch(r"[\w-]+", opt.label):
        parser.error("positive --runs/--timeout and a simple --label required")
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    out = APP / "results" / opt.label / (stamp + ("-quick" if opt.quick else ""))
    out.mkdir(parents=True)
    print("Output:", out, flush=True)
    command, meta = build(out, opt.suite, opt.quick, opt.icount)
    if opt.icount:
        meta["clock"] = "icount"
    meta.update(label=opt.label, runs=runs)
    (out / "manifest.json").write_text(json.dumps(meta, indent=2) + "\n")
    for run in range(1, runs + 1):
        print(f"Boot {run}/{runs} ({opt.suite})", flush=True)
        raw = out / f"boot-{run}.log"
        with raw.open("wb") as log:
            subprocess.run(
                command,
                stdout=log,
                stdin=subprocess.DEVNULL,
                stderr=subprocess.STDOUT,
                timeout=opt.timeout,
                check=True,
            )
        parse(raw, meta)  # fail before launching another boot if T0 or trace checks failed
    collect(out)
    if not opt.no_plot and opt.suite != "t0":
        python = APP / ".venv/bin/python"
        subprocess.run(
            [
                str(python) if python.exists() else sys.executable,
                str(APP / "scripts/plot.py"),
                str(out),
            ],
            check=True,
        )
    print("Verified:", out, flush=True)


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
        sys.exit(f"Run failed. Inspect build.log and boot-*.log in the output directory.\n{exc}")
