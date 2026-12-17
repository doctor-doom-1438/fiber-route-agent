<div align="center">

# 纤路 · Fiber Route Agent

**校园光纤专线双路由保护规划与故障回放**

Local inference · SRLG-disjoint routing · Single-duct failure replay

[下载演示视频](https://github.com/doctor-doom-1438/fiber-route-agent/raw/refs/heads/main/docs/media/demo.mp4)　·　[本地部署](docs/setup.md)　·　[实验复核](docs/evaluation.md)　·　[逐条数据](experiments/network/per_request.csv)　·　[下载源码](https://github.com/doctor-doom-1438/fiber-route-agent/archive/refs/tags/v1.0.0.zip)

</div>

## 两条路由，一处故障

在这张教学拓扑中，主路的 A–B 和备路的 A–C 都穿过管道 R1。对一条 1 Gbps、单程上限 10 ms 的专线，备路绕行西区后多用 1.2 ms，换来了 R1 中断时仍可用的一条路径。

![左侧两条路径都经过 R1，右侧备路改经 R6 和 R7](docs/media/routes.png)

纤路用本地语言模型理解中文工单，调用路径计算、约束复核和故障回放工具。每一步都能查看输入、候选路径对数和执行记录。系统使用合成数据，仅读取本地拓扑，不连接实际网络设备。

## 快速体验

[查看 63 秒实机演示](docs/media/demo.mp4) · [下载中文字幕](docs/media/demo.srt) · [查看时延收紧至 7 ms 后的结果](docs/media/infeasible.png)

下载并解压源码，在项目根目录用 **Python 3.12** 执行以下命令。参数模式和实验复核只用标准库，无需安装模型或 GPU。

```bash
python -B -X utf8 src/launch.py --external --no-browser
```

打开 [本机工作台](http://127.0.0.1:18790/)，选择 **直接填参数**。若未启动外部推理服务，模型状态会显示未连接。使用完毕，在启动窗口按 Ctrl+C 停止。

1. 将起终点设为 **A → H**，带宽设为 **1000 Mbps**，单程上限填 **10 ms**。
2. 切换到 **仅链路分离**，再点 **R1**，观察两路同时中断。
3. 切换到 **共享风险分离**。备路经过 A–G–E–H，仍有 1 500 Mbps 可用。
4. 把时延上限收紧到 **7 ms**，查看不可行原因和最低可行上限 **7.4 ms**。

![纤路工作台。左侧为工单，右侧为选定路径、管道回放和三个策略的对照](docs/media/workspace.png)

### 启用中文指令

按[本地模型配置](docs/setup.md)准备 Qwen2.5-Coder-3B-Instruct Q4_K_M 和 llama.cpp。在 Windows 上运行 `python -B -X utf8 src/launch.py`，也可以接入单独启动的本机模型服务。上图为中文模式实机截图。

> 从 A 到 H，带宽 1000 Mbps，每条时延不超过 10 ms，推演 R1 中心共享管道失效后的双路由保护情况。

[原始运行记录](experiments/demo_runs.json)保留模型预测、参数校验、工具耗时和逐组回放结果。[基线回放](docs/media/baseline.png)和[改线后回放](docs/media/protected.png)使用相同故障条件。

## 结果与验证

在 8 个站点、16 条链路和 12 个共享风险链路组（SRLG）上，按 28 对端点、5 档带宽与 5 档时延上限生成 700 条独立请求。每种策略各运行 700 次。**保护覆盖率**按能抵御全部单管道故障的请求数除以 700 计算。

| 策略 | 返回双路由 | 至少一次双路中断 | 全部回放通过 | 保护覆盖率 |
|:---|---:|---:|---:|---:|
| 两条最快路径 | 423 | 179 | 244 | 34.86% |
| 链路分离 | 406 | 107 | 299 | 42.71% |
| 管道分离 | 375 | 0 | 375 | 53.57% |

链路分离的 107 个脆弱方案中，76 个可通过改线获得保护，另 31 个在原约束下无解。对两种策略共同可行的 375 条请求，慢路时延平均增加 0.325 ms。上述比例衡量这组工单的覆盖情况，不能据此估算长期网络可用率。

![各策略的交付与中断数量，以及逐请求慢路时延增量分布](docs/media/tradeoff.png)

**中文工单单独计分。** 24 条留出工单中，21 条的动作和参数匹配，20 条还满足优化目标和工具结果要求。查看[四个失误及判定方式](docs/evaluation.md)或[逐条严格评分](experiments/holdout/strict.json)。

```bash
python -B -X utf8 src/verify.py
```

该命令核对历史源码与题集指纹，重算网络实验，并用已保存的模型回答重新评分。要让模型重新生成回答，参见[重新推理](docs/setup.md#重新推理)。

## 从工单到故障回放

```mermaid
flowchart LR
    Q["中文工单"] --> M["本地模型<br/>选择任务并提取参数"]
    M --> C{"核对端点、单位<br/>与风险组"}
    C -->|缺失或冲突| R["补充需求"]
    C -->|通过| A["三种策略求解"]
    P["直接填参数"] --> A
    D[("链路与管道台账")] --> A
    A -->|有解| B["重算路径属性<br/>逐组回放故障"]
    A -->|无解| E["诊断瓶颈<br/>求时延下界"]
    B --> F["拓扑展示与 JSON 导出"]
    E --> F
```

## 源码导航

| 入口 | 职责 |
|---|---|
| [understand.py](src/understand.py) · [agent.py](src/agent.py) | 选择任务、核对端点和单位、分派工具、生成可追溯的回答 |
| [engine.py](src/engine.py) · [total_cost.py](src/total_cost.py) | 枚举简单路径、筛选保护对、比较两种时延目标 |
| [topology.json](src/topology.json) · [web](src/web) | 合成链路台账、拓扑绘制、故障回放与方案导出 |
| [bench_network.py](src/bench_network.py) · [test_engine.py](src/test_engine.py) | 对照实验、独立路径枚举与删除链路复核 |
| [bench_agent.py](src/bench_agent.py) · [evaluation](src/evaluation) | 固定中文指令、单次模型评测与诊断 |
| [experiments](experiments) · [plots.py](scripts/plots.py) | 可审查的原始结果、首版快照、数据图重绘 |

模型假设一次失效一个管道组，各业务独立求解，不预留跨业务容量。路径枚举适用于本教学网。节点失效、多处同时中断和实际倒换耗时未纳入实验。

**技术依据**见 [RFC 4202 §2.3](https://www.rfc-editor.org/rfc/rfc4202.html#section-2.3) 与 [RFC 4428 §7.4](https://www.rfc-editor.org/rfc/rfc4428.html#section-7.4)。仓库未打包第三方权重及二进制运行环境。模型和推理程序分别适用各自的许可，项目代码和数据未另行授予开源许可。

