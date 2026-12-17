# 本地部署与模型复测

[回到项目首页](../README.md) · [实验方法和结果](evaluation.md)

在解压后的项目根目录执行下列命令。示例用 Python 3.12.10。若系统使用 `python3` 启动 Python，请相应替换命令名。网页只监听本机回环地址。

## 无模型运行

```bash
python -B -X utf8 src/launch.py --external --no-browser
```

在浏览器打开 [http://127.0.0.1:18790/](http://127.0.0.1:18790/)，使用「直接填参数」即可。只需查看单组解时也可以在命令行执行以下算例。

```bash
python -B -X utf8 src/engine.py --source A --target H --bandwidth 1000 --latency 10 --strategy edge_disjoint
python -B -X utf8 src/engine.py --source A --target H --bandwidth 1000 --latency 10 --strategy srlg_disjoint
```

第一组的 `audit.shared_srlgs` 包含 R1，第二组为空。应用的每路时延取沿路各段的单程时延之和，两路都要能独立满足请求带宽。

## 本地模型配置

录制演示时使用 Windows x64、Qwen2.5-Coder-3B-Instruct Q4_K_M 和 llama.cpp b12938。首次下载前请阅读 [Qwen 模型卡与许可](https://huggingface.co/Qwen/Qwen2.5-Coder-3B-Instruct-GGUF)及 [llama.cpp 发行说明](https://github.com/ggml-org/llama.cpp/releases/tag/b12938)。

1. 下载 [GGUF 文件](https://huggingface.co/Qwen/Qwen2.5-Coder-3B-Instruct-GGUF/resolve/main/qwen2.5-coder-3b-instruct-q4_k_m.gguf)，大小为 2,104,932,800 字节。
2. 将 [Windows x64 Vulkan 包](https://github.com/ggml-org/llama.cpp/releases/download/b12938/llama-b12938-bin-win-vulkan-x64.zip)解压至下列位置，保留同目录 DLL 与许可文件。
3. 用 PowerShell 的 `Get-FileHash -Algorithm SHA256 .\runtime\*.gguf` 核对权重。实验文件的 SHA-256 为 `724fb256bec1ff062b2f65e4569e871ad2e95ab2a3989723d1769c54294730b7`。若指纹不同，先核对版本。

```text
runtime/
├── llama/
│   ├── llama-server.exe
│   └── 运行库与许可文件
└── qwen2.5-coder-3b-instruct-q4_k_m.gguf
```

```bash
python -B -X utf8 src/launch.py --no-browser
```

启动器为内置模型服务生成临时访问口令，先尝试 GPU，可追加 `--cpu` 强制 CPU 推理。默认应用端口为 18790，模型端口为 18791。可通过 `--port` 和 `--model-port` 改动。打开 [服务状态](http://127.0.0.1:18790/api/health) 查看 `model_ready`。关闭服务请在启动窗口按 Ctrl+C。

已有模型文件时，可把环境变量 `FIBER_RUNTIME` 指向实际运行环境根目录。Linux 与 macOS 可使用下方的独立服务方式，将命令中的 Windows 可执行文件路径换为本机的 `llama-server`。

## 重新推理

先关闭上述一体启动器，确保 18791 端口空闲。以下示例在同一台机器上用两个终端，推理服务只接收回环连接。请勿把服务暴露到公网。需要时为两个终端设置相同的本地 `FIBER_API_KEY`，同时给服务命令加上与之匹配的 `--api-key` 参数，避免在仓库中保存凭据。

**终端一**保留模型进程，直至所有评测结束。

```bash
runtime/llama/llama-server.exe -m runtime/qwen2.5-coder-3b-instruct-q4_k_m.gguf --host 127.0.0.1 --port 18791 --alias fiber-qwen -c 4096 -np 1 -t 8 -ngl 99 --no-webui
```

**终端二**先运行独立留出集，再运行开发集回归。结果写到 `_work/rerun`。多次试验请更换输出目录以保存每次记录。

```bash
python -B -X utf8 src/bench_agent.py --set holdout --out _work/rerun/holdout
python -B -X utf8 src/score_holdout.py _work/rerun/holdout
python -B -X utf8 src/bench_agent.py --set intents --out _work/rerun/regression
```

若要在该独立模型上体验网页，另开终端运行 `python -B -X utf8 src/launch.py --external --no-browser`。默认服务地址为 `http://127.0.0.1:18791`，可用 `FIBER_MODEL_URL` 指向兼容的本机服务，要求支持健康检查和带 JSON Schema 的对话请求。

每条工单仅发起一次推理，温度 0，种子 42，生成上限 110 个词元。量化、模型版本、后端、硬件和缓存状态可能影响输出及速度。当前源码用于修订后回归和留出集，首版保存在 [snapshot](../experiments/agent/snapshot)。

## 数据位置

- 运行日志默认为 `src/logs/agent.jsonl`，含用户原文与模型预测。自定义日志目录可设置 `FIBER_LOG_DIR`。
- 运行缓存默认为 `src/runtime/`，可设置 `FIBER_WORK`。上述目录和权重由版本控制忽略。
- 所有实验使用合成站点和工单。不要向演示系统输入敏感网络资料。

