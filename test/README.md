# ArceOS 定时器测试

测试程序是独立的 ArceOS 应用。原理、实验设计和结论见[实验报告](../docs/实验报告.md)，报告配图和数据保存在 [docs/results](../docs/results/)。以下命令在仓库根目录执行。

## 快速开始

已有系统依赖时直接运行 `./reproduce.sh`。默认启动当前版本一次，运行 T0、T1、T3、T4、扫描和自然到期测试，检查断言并生成 CSV 和图表。快速模式每组 T1 发出 32 个请求，仅用于核对功能和数据完整性。

```sh
./reproduce.sh setup           # 只准备环境并预取 Cargo 依赖，不启动 QEMU
./reproduce.sh                 # 快速验证当前版本
./reproduce.sh direct --quick  # 只验证 V0 与 V2 的完整对照流程
./reproduce.sh direct          # 正式采集 V0 与 V2，生成综合图及配对数据
./reproduce.sh redraw          # 仅从已归档的 V0 与 V2 数据重画综合图
./reproduce.sh report --quick  # 快速走完报告的全部对照，每组一对
./reproduce.sh report          # 正式复测，耗时较长
```

所有新输出都在 `test/results/`，不会改动报告数据。`direct` 快速模式启动 10 次 QEMU，正式模式启动 98 次。包含三组版本对照的 `report` 分别启动 32 次和 300 次。采集期间请避免休眠和并行测试。macOS 可运行 `caffeinate -i ./reproduce.sh direct`。

### 首次准备

请使用路径不含空格的目录。需要 Git、C 编译器、GNU Make、Python 3、rustup 和 `qemu-system-riscv64`。在新机器上可用一条命令安装系统依赖并准备项目环境。

```sh
./reproduce.sh setup --system
```

只有显式传入 `--system` 才会调用系统包管理器。macOS 通过 Homebrew 补装缺少的工具，需要预先安装 Xcode 命令行工具和 Homebrew。Ubuntu 通过 apt 安装软件包，普通用户会收到 sudo 提示，缺少 rustup 时会下载并执行其安装脚本。已有系统依赖可直接运行 `./reproduce.sh setup`。也可手动安装以下依赖。

**macOS**

```sh
brew install make qemu rustup python
```

**Ubuntu 24.04** 可用以下命令。已有 rustup 时跳过最后一行。

```sh
sudo apt-get update
sudo apt-get install -y build-essential git curl ca-certificates pkg-config libssl-dev \
    python3 python3-venv qemu-system-misc opensbi ipxe-qemu fonts-noto-cjk
curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs | sh -s -- -y --profile minimal
```

脚本读取 [rust-toolchain.toml](../arceos/rust-toolchain.toml)，检查 `nightly-2025-05-20`、`riscv64gc-unknown-none-elf`、`rust-src` 和 `llvm-tools`。缺少匹配的 [CI 构建工具](../.github/actions/arceos-tools/action.yml) 时，用 stable 在 `test/target/host-tools/` 安装指定版本。绘图依赖按 [requirements.txt](requirements.txt) 安装到 `test/.venv/`。首次安装需要网络。报告采集时使用 QEMU 11.1.2，脚本记录本机版本，跨机器的时间读数可能不同。

## 选择测试

```sh
./reproduce.sh test --label V2                        # 当前版本，默认完整三轮
./reproduce.sh test --suite t3 --runs 1 --no-plot     # 单次集中到期，不安装绘图依赖
./reproduce.sh compare v0-v1 --suite all              # 惰性删除与主动扫描
./reproduce.sh compare v0-v2 --suite t3               # 惰性删除与有序映射，复测唤醒延迟
./reproduce.sh compare v0-v2 --suite scan --icount    # 提前返回及自然到期的指令计数对照
./reproduce.sh compare v1-v2 --suite scan --icount    # 主动扫描与有序映射
./reproduce.sh compare v1-v2 --suite overlap --runs 2 # 指定两对启动
```

`test` 将参数传给 [run.py](scripts/run.py)。`--suite` 支持 `all`、`t0`、`t1`、`t3`、`t4`、`scan`、`overlap`，每次启动都先执行 T0。`all` 包含除 overlap 外的测试。`--label` 仅命名结果目录，`--timeout` 可调整单次启动超时，默认 240 秒。

`compare`、`direct` 和 `report` 需要包含对应旧版本的 Git 历史，单版本测试可在解压后的源码目录中运行。脚本用 `git archive` 展开临时副本，共用当前测试程序，退出时清理临时目录。

| 版本 | 实现 | 来源 |
| --- | --- | --- |
| V0（lazy） | 惰性删除 | `5a13f5a`，仅补齐 `axruntime/src/lib.rs` 和 `axtask/src/timer_probe.rs` 的公共观测接口 |
| V1（eager） | 主动删除，扫描全堆 | `3673d63` |
| V2 | 按截止时间和 ticket 在 BTreeMap 中删除 | 当前工作区 |

[配对脚本](scripts/pair.py)校验平台配置、工具链、QEMU 版本和记录的源码差异。V0 与 V1、V0 与 V2 允许 `timers.rs`、`task.rs`、`wait_queue.rs` 不同，V1 与 V2 仅允许 `timers.rs` 不同。奇数轮先跑前一版，偶数轮先跑后一版。单轮 `all` 每版限时 240 秒，专项测试每版限时 60 秒。

| `report` 对照项目 | 正式轮数 | 观测重点 |
| --- | ---: | --- |
| `all` | 3 对 | T0、T1 每组 256 个请求、T3、T4、扫描和自然到期 |
| `t3`、`overlap` | 各 20 对 | 唤醒延迟分段、取消与时钟中断重叠 |
| `scan --icount`、`overlap --icount` | 各 3 对 | 使用相同虚拟时钟比较工作量 |
| `adjacent`，仅 V1 与 V2 | 3 对 | 在临时副本中将扫描档位改为 255、256、257，复核异常点 |

前面三行的五项测试对 V0 与 V1、V1 与 V2、V0 与 V2 分别执行。`direct` 只执行 V0 与 V2 的五项测试。`report` 还运行[宿主机分配计数](scripts/btree_alloc.rs)，输出 `btree_alloc.csv`。`--icount` 仅适用于 scan 和 overlap，使用 QEMU `-icount shift=0,sleep=off`。虚拟时间只在相同时钟模式下比较，不能与普通时钟读数混算。

### V0 与 V2 直接对照

`direct` 和 `report` 在 `test/results/reproduce/<批次>/v0-v2/` 生成[综合图](../docs/results/v0-v2/overview.png)和[汇总表](../docs/results/v0-v2/overview.csv)。V0 与工作区 V2 在同一批次交替运行，两个阶段的旧测量数据不参与计算。`compare v0-v2` 只重跑指定项目并生成该项目的图表。

- A、B 使用 `all` 的 T1 连续请求和 T4 提前通知组。曲线分别按请求完成序号和距离全批退出的时间取中位数。
- C、D 使用独立的 `t3` 配对。C 取实际唤醒探测任务的那次时钟回调，D 取截止至恢复的总延迟。`all` 中的 T3 单独保留。重叠测试先取每轮 8 次的中位数，再跨轮取中位数。
- E、F 使用 `scan-icount`。E 包含注册、条件检查和提前取消，V0 返回后的延迟清理不计入其中。F 用集中到期时的 `check_events()` 总耗时除以到期事件数。到期前的单次检查见 `idle_ns`。

在 T3 表中，`wake_stale_pops`、`wake_check_us` 和 `callback_us` 来自使探测任务就绪的同一次中断，`max_irq_us` 则取整个观测窗口的最大值。Overlap 的 V0 没有主动删除路径，因此 `scan_hits` 为零。比较唤醒影响时应查看 `response_us` 和 `total_us`，并参考 `yield` 组。

[overview.py](scripts/overview.py) 校验两版的配置、工作负载和镜像后生成 `overview.csv`、`pairs.csv`、`curves.csv` 和 `manifest.json`。`group` 区分五项测试，`delta` 是 V2 与 V0 的中位数之差，`median_pair_delta` 是逐对相减后的中位数。`V2_lower`、`equal`、`V2_higher` 分别统计 V2 读数更低、相同和更高的对数。V0 中位数为零时，百分比留空。

```sh
# 从本机的整批原始日志重新汇总，DIRECT_DIR 指向该批次的 v0-v2 目录
test/.venv/bin/python test/scripts/overview.py "$DIRECT_DIR"

# 只用仓库中归档的表格重画综合图，不需要 QEMU 或历史提交
./reproduce.sh redraw
```

## 查看结果

单版本目录为 `test/results/<标签>/<时间戳>/`。配对复测目录为 `test/results/reproduce/<批次>/<版本对>/<项目>/`，其中 `charts/` 存放图表和 `comparison.csv`。差值为后一版中位数减前一版中位数，基线为零时百分比留空。`report` 的 `baseline/` 单独展示本次 V0 的默认测试图表。

每次采集保留 `build.log`、`boot-*.log`、配置、内核镜像和记录源文件校验值的 `manifest.json`。若构建、断言或数据校验失败，脚本以非零状态退出。可根据终端路径检查日志，用 `compare` 重跑对应项目。无需重新启动 QEMU 即可从已有的标准档位日志重建图表。

```sh
# 将目录换成终端打印的实际路径
test/.venv/bin/python test/scripts/plot.py "$SINGLE_DIR"
test/.venv/bin/python test/scripts/plot.py "$PAIR_DIR/V1" "$PAIR_DIR/V2" --out "$PAIR_DIR/charts"
```

| 输出 | 内容 |
| --- | --- |
| `summary.csv` | 每项指标的逐轮数值和中位数。列名标明时间和容量单位 |
| `t0.csv` | 自然超时、提前通知、跨轮等待、条件等待和同截止时间独立取消的断言结果及成功唤醒次数 |
| `t1.csv`、`request.csv`、`t1.png` | 每组峰值、实际提前返回数、每次返回后的堆状态。`pace_500` 同时作为单任务并发对照。连续组整批耗时包含创建工作任务的时间 |
| `t3.csv`、`tick.csv`、`t3*.png` | 相对共同截止时间的探测与逐 tick 记录。`probe=1` 表示探测任务成功进入就绪队列。`irq_ns` 只覆盖时钟回调主体，包含观测成本 |
| `latency.csv`、`latency_samples.csv`、`latency.png` | T3 的六个时刻、实际唤醒回调的失效弹出数及分段耗时。带 `_samples` 的表由画图脚本导出 |
| `overlap.csv`、`overlap_samples.csv`、`overlap.png` | 让出和取消各 8 次。取消覆盖预定中断时刻才有 `scan_us` 和 `scan_tail_us`，后者为从预定时刻到取消结束的间隔。V1 计时覆盖堆扫描，V2 覆盖按键删除 |
| `t4.csv`、`task.csv`、`task_samples.csv`、`t4.png` | 相对全批退出的辅助任务退出、任务析构和栈归还时间。绘图时将两版逐任务读数合并为 `task_samples.csv`。尚未观察到的时间戳留空。普通等待没有截止时间 |
| `scan.csv`、`scan.png` | 每档有效背景事件下 512 次条件已满足的超时等待的总耗时、前台残留数和每次平均耗时 |
| `expiry.csv`、`expiry.png` | Scan 结束后独立测量自然到期。记录到期前 8 次无移除检查的总耗时、集中到期时的移除数、检查和回调耗时 |

## 报告数据的复测范围

[原始报告数据](../docs/results/)按实验阶段归档。初期的 V0 和 V1 尚未加入全部 T0 断言和分段观测，当前脚本统一使用最终版测试，适合复核机制和趋势。快速模式、早期日志和正式复测应分开统计。

采集原报告时，V1 有四次启动因主机休眠错过 T1 的 50 ms 时隙，另有一次 V1 在普通时钟重叠测试第 6 对中错过准备窗口。这些启动均整次排除并用原镜像重跑，失败日志以 `excluded-` 开头。以下目录相对于原采集机的 `test/results/`，未随仓库提交。

| 数据 | 原始批次 |
| --- | --- |
| V0 基线 | `baseline/20261218-163723` |
| V0 与 V1 默认测试 | `lazy/20261219-161932`、`eager/20261219-162545` |
| V0 与 V1 扫描复核 | `lazy-icount/20261219-170122`、`eager-icount/20261219-170128` |
| V0 与 V1 唤醒延迟 | `t3/20261219-225023`、`overlap/20261219-225534`、`overlap-icount/20261219-225827` |
| V1 与 V2 默认测试和扫描复核 | `v2-all/20261219-231940`、`v2-scan-icount/20261219-231547`、`v2-adjacent/v2-scan-icount/20261219-233219` |
| V1 与 V2 唤醒延迟 | `v2-t3/20261219-233304`、`v2-overlap/20261219-231706`、`v2-overlap-icount/20261219-231609` |
| V0 与 V2 直接对照（报告第 5.8 节） | `reproduce/20261220-191040-8sBk0DLA/v0-v2`，共 49 对，单独统计 |

## 观测边界

测试应用在 [Cargo.toml](Cargo.toml) 显式启用 `axruntime/timer-probe`，普通构建默认关闭。内核仅向[观测器](src/observe.rs)传递数值，不延长任务引用的生命周期。主动删除命中时先报告一次 `Remove`，再由清票逻辑报告 `Invalidate`。观测器识别到当前有效 ticket 后同时扣减堆总数和有效数，避免把主动删除计为中断里的失效弹出。比较以相同请求为准，允许优化版到期时没有旧事件可弹出。

## 持续集成

每次 push 和 PR 都会运行两组检查。

- [Timer lab CI](../.github/workflows/timer.yml) 检查两个 Rust 工作区的格式，编译 RISC-V HelloWorld，再用 `python3 test/scripts/run.py --quick --no-plot` 在 QEMU 中验证 T0、T1、T3、T4 和补充扫描测试。快速测试只检查断言和数据完整性，正式性能对照仍需单独采集。
- [Test CI](../.github/workflows/test.yml) 在 Linux 上运行 ArceOS 单元测试。测试使用仓库内的 `arceos/modules/axfs/resources/fat16.img`。

在 GitHub Actions 中手动运行 Test CI 可追加五架构应用测试。多架构构建和文档发布分别从 Build CI 和 Build & Deploy docs 手动启动。默认分支的文档任务会更新 `gh-pages`。
