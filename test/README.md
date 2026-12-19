# ArceOS 定时器测试

本目录是独立的 ArceOS 应用。场景和对照见[测试设计](../docs/测试设计.md)。下列命令在仓库根目录执行。

## 持续集成

每次 push 和 PR 都会运行两组检查。

- [Timer lab CI](../.github/workflows/timer.yml) 检查两个 Rust 工作区的格式，编译 RISC-V HelloWorld，再用 `python3 test/scripts/run.py --quick --no-plot` 在 QEMU 中验证 T0、T1、T3、T4 和补充扫描测试。快速测试只检查断言和数据完整性，正式性能对照仍需单独采集。
- [Test CI](../.github/workflows/test.yml) 在 Linux 上运行 ArceOS 单元测试。测试使用仓库内的 `arceos/modules/axfs/resources/fat16.img`。

在 GitHub Actions 中手动运行 Test CI 可追加五架构应用测试。多架构构建和文档发布分别从 Build CI 和 Build & Deploy docs 手动启动。默认分支的文档任务会更新 `gh-pages`。

## 运行

需要仓库指定的 Rust nightly、RISC-V 裸机目标、GNU Make、ArceOS 构建工具和 `qemu-system-riscv64`。采集与生成 CSV 只用 Python 标准库。绘图环境首次安装可执行

```sh
python3 -m venv test/.venv
test/.venv/bin/python -m pip install -r test/requirements.txt
```

```sh
# 快速核对默认测试，启动一次，每组 T1 跑 32 个请求
python3 test/scripts/run.py --quick

# 用当前主动删除版独立启动三次，每组 T1 跑 256 个请求
python3 test/scripts/run.py --label eager

# 单独检查集中到期，保留 T0，省略绘图
python3 test/scripts/run.py --suite t3 --runs 1 --no-plot

# 单独测有效事件增多时的提前返回开销
python3 test/scripts/run.py --suite scan --label eager-scan

# 同一负载用 QEMU 指令计数复核，输出为虚拟时间
python3 test/scripts/run.py --suite scan --icount --label eager-icount

# 单独测正在取消时另一任务的唤醒
python3 test/scripts/run.py --suite overlap --runs 1 --label eager-overlap
```

`--suite` 可选 `all`、`t0`、`t1`、`t3`、`t4`、`scan`、`overlap`。每次启动先执行 T0。`all` 包含 T0、T1、T3、T4 和 scan，重叠测试需单独选择。默认每次启动超时为 240 秒，可用 `--timeout` 调整。测试以单核 FIFO 为前提。不要同时运行多个采集进程，以免共享构建目录或干扰计时。

每次运行新建 `test/results/<label>/<时间戳>/`，路径在终端输出。启动失败、断言失败或记录不完整时脚本以非零状态退出。查看该目录的 `build.log` 和对应 `boot-*.log`，排除问题后重新运行。目录中保留配置、内核镜像和记录工具链与源文件校验值的 `manifest.json`。构建缓存、虚拟环境和生成结果默认不提交。

## 读数与复测

| 输出 | 内容 |
| --- | --- |
| `summary.csv` | 每项指标的逐轮数值和中位数。列名标明时间和容量单位 |
| `t0.csv` | 自然超时、提前通知、跨轮等待和条件等待的断言结果及成功唤醒次数 |
| `t1.csv`、`request.csv`、`t1.png` | 每组峰值、实际提前返回数、每次返回后的堆状态。`pace_500` 同时作为单任务并发对照。连续组整批耗时包含创建工作任务的时间 |
| `t3.csv`、`tick.csv`、`t3*.png` | 相对共同截止时间的探测与逐 tick 记录。`probe=1` 表示探测任务成功进入就绪队列。`irq_ns` 只覆盖时钟回调主体，包含观测成本 |
| `latency.csv`、`latency_samples.csv`、`latency.png` | T3 的六个时刻、实际唤醒回调的失效弹出数及分段耗时。带 `_samples` 的表由画图脚本导出 |
| `overlap.csv`、`overlap_samples.csv`、`overlap.png` | 让出和取消各 8 次。扫描覆盖预定中断时刻才有 `scan_us` 和 `scan_tail_us`，后者为从预定时刻到扫描结束的间隔 |
| `t4.csv`、`task.csv`、`t4.png` | 相对全批退出的辅助任务退出、任务析构和栈归还时间。尚未观察到的时间戳留空。普通等待没有截止时间 |
| `scan.csv`、`scan.png` | 每档有效背景事件下 512 次条件已满足的超时等待的总耗时、前台残留数和每次平均耗时 |

### 从原始内核复现对照

`--label` 只命名输出。复测惰性版时，在临时目录展开原内核，再复制当前测试代码和两版共有的观测接口。保留原内核的 `timers.rs`、`wait_queue.rs` 和 `task.rs`。下面从项目根目录执行。

```sh
original=$(mktemp -d)
git archive 5a13f5a arceos | tar -x -C "$original"
cp arceos/modules/axruntime/src/lib.rs "$original/arceos/modules/axruntime/src/"
cp arceos/modules/axtask/src/timer_probe.rs "$original/arceos/modules/axtask/src/"
mkdir "$original/test"
cp -R test/Cargo.toml test/Cargo.lock test/src test/scripts "$original/test/"
```

对默认负载进行三轮对照时，继续执行

```sh
python3 "$original/test/scripts/run.py" --label lazy --no-plot
python3 test/scripts/run.py --label eager --no-plot
BASELINE_DIR=$(ls -dt "$original"/test/results/lazy/* | head -1)
OPTIMIZED_DIR=$(ls -dt test/results/eager/* | head -1)
```

也可直接使用已采集的两次输出目录。只传一个目录可由串口日志重建 CSV 和图表。

```sh
test/.venv/bin/python test/scripts/plot.py "$BASELINE_DIR"
test/.venv/bin/python test/scripts/plot.py "$BASELINE_DIR" "$OPTIMIZED_DIR"
```

双版本结果在后一个目录的 `comparison/` 中。差值为后者中位数减前者中位数，基线为零时百分比留空。比较会检查场景、快速模式、工具链、QEMU 版本、时钟模式、配置及测试源码。扩展前的日志仍能单独绘图，不能直接与扩展后的负载比较。

复核扫描成本时，给两条采集命令都添加 `--suite scan --icount`，使用新的标签和输出目录。`--icount` 支持 scan 和 overlap，设置 QEMU `-icount shift=0,sleep=off`，使用指令计数推进虚拟时钟。CSV 中的时间单位仍是 ns、µs 或 ms，数值只适合同模式下比较执行工作量，不能当作实机耗时或与普通时钟数据混算。

### 复现 T3 延迟拆分和取消重叠测试

准备好上面的 `$original` 后，可直接运行下列命令。每组只构建一次两版镜像，核对平台配置和参与校验的源码差异。奇数轮先跑惰性版，偶数轮先跑主动版。每次启动限时 60 秒。

```sh
python3 test/scripts/pair.py "$original" --suite t3 --runs 20
python3 test/scripts/pair.py "$original" --suite overlap --runs 20
python3 test/scripts/pair.py "$original" --suite overlap --icount --runs 3
for suite in t3 overlap overlap-icount; do
    pair=$(ls -dt "test/results/$suite"/* | head -1)
    test/.venv/bin/python test/scripts/plot.py "$pair/lazy" "$pair/eager" --out "$pair/charts"
done
```

各次运行的 `Verified` 行给出数据目录。上面的循环读取每组最新一次采集。如需核对特定批次，请使用对应的目录。分段含义和本次结果见 [T3 唤醒延迟复测](../docs/T3唤醒延迟复测.md)。

## 观测边界

测试应用在 [Cargo.toml](Cargo.toml) 显式启用 `axruntime/timer-probe`，普通构建默认关闭。内核仅向[观测器](src/observe.rs)传递数值，不延长任务引用的生命周期。主动删除命中时先报告一次 `Remove`，再由清票逻辑报告 `Invalidate`。观测器识别到当前有效 ticket 后同时扣减堆总数和有效数，避免把主动删除计为中断里的失效弹出。比较以相同请求为准，允许优化版到期时没有旧事件可弹出。

QEMU 的时钟相位、宿主机调度和逐事件观测都会影响耗时。先检查逐次结果和实际弹出数量，再看中位数。三次启动用于课程对照，不能据此估计 P99。
