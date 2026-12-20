#!/usr/bin/env bash
# Run from anywhere, including a shell that has not loaded ~/.cargo/env.
set -euo pipefail
cd "$(dirname "$0")"
root=$PWD
export PATH="${CARGO_HOME:-$HOME/.cargo}/bin:/opt/homebrew/opt/rustup/bin:/usr/local/opt/rustup/bin:/opt/homebrew/bin:$PATH"
export PYTHONDONTWRITEBYTECODE=1

usage() {
    cat <<'EOF'
用法  ./reproduce.sh [命令] [选项]
  setup [--system]              准备工具链、绘图环境和 Cargo 依赖
                                加 --system 时先使用 Homebrew 或 apt 安装系统依赖
  quick                         默认操作，运行当前版本一轮快速测试并绘图
  test [run.py 选项]            当前版本，默认完整测试三轮
  compare 版本对 [选项]         单项对照，版本对可选 v0-v1、v1-v2 或 v0-v2
  direct [--quick]              直接对照 V0 和 V2，生成综合图和数据表
  redraw                        用已归档的 V0/V2 数据重画综合图，无需 QEMU
  report [--quick]              复测三组对照、256 附近档位和宿主机分配次数

compare 可选 --suite all|t3|scan|overlap、--icount、--runs N、--quick
--icount 只用于 scan 或 overlap。--quick 默认每组一次，每组 T1 用 32 个请求。
输出放在 test/results/，不会覆盖 docs/results/。系统依赖见 test/README.md。
EOF
}

die() { echo "$*" >&2; exit 1; }

action=${1:-quick}
pair=
if (( $# )); then shift; fi
case "$action" in
    -h|--help|help) usage; exit 0 ;;
    setup) [[ $# == 0 || ( $# == 1 && $1 == --system ) ]] || die "用法  ./reproduce.sh setup [--system]" ;;
    quick) [[ $# == 0 ]] || die "请用 ./reproduce.sh test --quick 传入单版本测试参数。" ;;
    redraw) [[ $# == 0 ]] || die "用法  ./reproduce.sh redraw" ;;
    test) ;;
    compare)
        pair=${1:-}
        [[ $pair == v0-v1 || $pair == v1-v2 || $pair == v0-v2 ]] || die "请选择 v0-v1、v1-v2 或 v0-v2。"
        shift
        ;;
    direct|report) [[ $# == 0 || ( $# == 1 && $1 == --quick ) ]] || die "用法  ./reproduce.sh $action [--quick]" ;;
    *) usage >&2; exit 1 ;;
esac

prepare_plotting() {
    command -v python3 >/dev/null || die "绘图需要 Python 3。"
    python="$root/test/.venv/bin/python"
    if [[ ! -x $python ]]; then
        python3 -m venv test/.venv
    fi
    if ! "$python" -c 'import matplotlib as m, numpy; assert (3, 7) <= m.__version_info__[:2] < (4, 0)' 2>/dev/null; then
        "$python" -m pip install -r test/requirements.txt
    fi
}

if [[ $action == redraw ]]; then
    prepare_plotting
    mkdir -p test/results
    out=$(mktemp -d "$root/test/results/redraw-XXXXXXXX")
    exec "$python" test/scripts/overview.py docs/results/v0-v2 --from-tables --out "$out"
fi

# System-wide changes require an explicit opt-in.
if [[ $action == setup && ${1:-} == --system ]]; then
    if [[ $(uname -s) == Darwin ]]; then
        command -v brew >/dev/null || die "请先安装 Xcode 命令行工具和 Homebrew。"
        for spec in gmake:make qemu-system-riscv64:qemu rustup:rustup python3:python; do
            command -v "${spec%:*}" >/dev/null || brew install "${spec#*:}"
        done
    elif command -v apt-get >/dev/null; then
        apt_install() {
            if (( EUID == 0 )); then apt-get "$@"; else sudo apt-get "$@"; fi
        }
        apt_install update
        apt_install install -y build-essential git curl ca-certificates pkg-config libssl-dev \
            python3 python3-venv qemu-system-misc opensbi ipxe-qemu fonts-noto-cjk
        if ! command -v rustup >/dev/null; then
            curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs |
                sh -s -- -y --no-modify-path --default-toolchain none
        fi
    else
        die "请按 test/README.md 手动安装系统依赖。"
    fi
fi

for tool in git python3 rustup cc qemu-system-riscv64; do
    command -v "$tool" >/dev/null || die "缺少 $tool。可用 ./reproduce.sh setup --system 或参照 test/README.md 安装。"
done
make_bin=$(command -v gmake || command -v make || true)
[[ -n $make_bin && $("$make_bin" --version) == *"GNU Make"* ]] || die "需要 GNU Make，见 test/README.md。"
[[ $root != *[[:space:]]* ]] || die "ArceOS Makefile 要求仓库路径不含空白字符。"

channel=$(sed -n 's/^channel = "\(.*\)"/\1/p' arceos/rust-toolchain.toml)
target=riscv64gc-unknown-none-elf
export RUSTUP_TOOLCHAIN=$channel
components=$(rustup component list --installed --toolchain "$channel" 2>/dev/null || true)
if [[ $components != *rust-src* || $components != *llvm-tools* || $components != *rust-std-$target* ]]; then
    rustup toolchain install "$channel" --profile minimal --no-self-update \
        --component rust-src --component llvm-tools --target "$target"
fi

# Match the CI versions. Keep any different host installations intact.
tools=(cargo-axplat@0.4.10 axconfig-gen@0.2.1 cargo-binutils@0.4.0)
tools_ready() {
    local installed spec
    installed=$(cargo install --list) || return 1
    for spec in "${tools[@]}"; do
        [[ $installed == *"${spec%@*} v${spec#*@}:"* ]] || return 1
    done
}
if ! tools_ready; then
    export CARGO_INSTALL_ROOT="$root/test/target/host-tools"
    export PATH="$CARGO_INSTALL_ROOT/bin:$PATH"
    if ! tools_ready; then
        rustup toolchain install stable --profile minimal --no-self-update
        cargo +stable install --locked "${tools[@]}"
    fi
fi
rustc --version
qemu-system-riscv64 --version | sed -n '1p'

python=python3
if [[ $action != test || " $* " != *" --no-plot "* ]]; then
    prepare_plotting
fi

case "$action" in
    setup)
        cargo fetch --locked --manifest-path test/Cargo.toml --target "$target"
        echo "环境已准备好。运行 ./reproduce.sh 即可快速验证。"
        exit 0 ;;
    quick) exec "$python" test/scripts/run.py --quick ;;
    test) exec "$python" test/scripts/run.py "$@" ;;
esac

# Never check out an older commit over the user's working tree.
v0=5a13f5ad58720c1464b0f035a49ba641b507462d
v1=3673d6356ca00ef85a826ee93701e5ddf3bea252
tmp=$(mktemp -d "${TMPDIR:-/tmp}/timer-lab.XXXXXXXX")
trap 'rm -rf "$tmp"' EXIT
extract_version() {
    local ref=$1 dest=$2
    git cat-file -e "$ref^{commit}" 2>/dev/null ||
        die "对照测试需要包含 ${ref:0:7} 的 Git 历史，请用完整仓库运行。"
    mkdir -p "$dest/test"
    git archive "$ref" arceos | tar -xf - -C "$dest"
    cp -R test/Cargo.toml test/Cargo.lock test/src test/scripts "$dest/test/"
}
if [[ $action != direct && ${pair:-} != v0-v2 ]]; then
    extract_version "$v1" "$tmp/V1"
fi
if [[ ${pair:-} != v1-v2 ]]; then
    extract_version "$v0" "$tmp/V0"
    # V0 predates the latency probes. Keep its original wait and timer paths.
    cp arceos/modules/axruntime/src/lib.rs "$tmp/V0/arceos/modules/axruntime/src/"
    cp arceos/modules/axtask/src/timer_probe.rs "$tmp/V0/arceos/modules/axtask/src/"
fi

mkdir -p test/results/reproduce
batch=$(mktemp -d "$root/test/results/reproduce/$(date +%Y%m%d-%H%M%S)-XXXXXXXX")
echo "本次输出  $batch"
run_pair() {
    local versions=$1 name=$2 candidate=$3
    local out="$batch/$versions/$name" scripts="$candidate/test/scripts"
    shift 3
    local original before after
    case "$versions" in
        v0-v1) original="$tmp/V0"; before=lazy; after=eager ;;
        v1-v2) original="$tmp/V1"; before=V1; after=V2 ;;
        v0-v2) original="$tmp/V0"; before=V0; after=V2 ;;
    esac
    "$python" "$scripts/pair.py" "$original" "$@" --pair "$versions" --out "$out"
    "$python" "$scripts/plot.py" "$out/$before" "$out/$after" --out "$out/charts"
}

if [[ $action == compare ]]; then
    case "$pair" in
        v0-v1) run_pair "$pair" comparison "$tmp/V1" --suite all "$@" ;;
        v1-v2|v0-v2) run_pair "$pair" comparison "$root" --suite all "$@" ;;
    esac
    exit 0
fi

pairs=(v0-v2)
if [[ $action == report ]]; then pairs=(v0-v1 v1-v2 v0-v2); fi
for pair in "${pairs[@]}"; do
    candidate=$root
    if [[ $pair == v0-v1 ]]; then candidate="$tmp/V1"; fi
    run_pair "$pair" all "$candidate" --suite all "$@"
    run_pair "$pair" scan-icount "$candidate" --suite scan --icount "$@"
    run_pair "$pair" overlap-icount "$candidate" --suite overlap --icount "$@"
    run_pair "$pair" t3 "$candidate" --suite t3 "$@"
    run_pair "$pair" overlap "$candidate" --suite overlap "$@"
done
"$python" test/scripts/overview.py "$batch/v0-v2"
if [[ $action == direct ]]; then exit 0; fi
"$python" test/scripts/plot.py "$batch/v0-v1/all/lazy" --out "$batch/baseline"

# The adjacent-size check uses isolated copies of both workloads and the decoder.
extract_version "$v1" "$tmp/V2"
cp arceos/modules/axtask/src/timers.rs "$tmp/V2/arceos/modules/axtask/src/"
"$python" - "$tmp/V1" "$tmp/V2" <<'PY'
import sys
from pathlib import Path

for tree in sys.argv[1:]:
    for name in ("src/scan.rs", "scripts/records.py"):
        path = Path(tree) / "test" / name
        text = path.read_text()
        old = "[0, 64, 256, 1024]"
        if text.count(old) != 1:
            sys.exit(f"请核对扫描档位 {path}")
        path.write_text(text.replace(old, "[255, 256, 257]"))
PY
run_pair v1-v2 adjacent "$tmp/V2" --suite scan --icount "$@"
rustc --edition 2024 -O test/scripts/btree_alloc.rs -o "$tmp/btree_alloc"
"$tmp/btree_alloc" > "$batch/btree_alloc.csv"
echo "对照测试完成  $batch"
