<div align="center">

# Nexus Brain

**让项目资料成为有据可查的答案，再连接到可追踪的行动。**

本地优先的 AI 知识与行动工作台 · Windows 桌面应用

[![CI](https://github.com/ljc5432/nexus-brain/actions/workflows/ci.yml/badge.svg)](https://github.com/ljc5432/nexus-brain/actions/workflows/ci.yml)
![Tauri 2](https://img.shields.io/badge/Tauri-2-24a8af)
![Vue 3](https://img.shields.io/badge/Vue-3-42b883)
![Python 3.12](https://img.shields.io/badge/Python-3.12-3776ab)

[界面预览](#界面预览) · [工程能力](#工程能力) · [快速开始](#快速开始) · [演示资料](demo/aurora/README.md) · [托管与打包](docs/GITHUB_DEPLOYMENT.md)

</div>

## 为什么做这个项目

项目资料往往散落在 Markdown、PDF、Word 和表格中。找到一段相关文字之后，还需要核对来源、连接上下文，并把结论转成后续任务。

Nexus Brain 将文档解析、混合检索、带引用的问答、研究与受控行动放进同一个工作区。SQLite 保存业务状态，Qdrant 保存向量索引，桌面端统一管理本机服务的生命周期。

## 界面预览

浅色工作台以侧边导航组织知识、问答、研究、行动与管理页面。概览和文档统计均读取实际工作区数据。

![工作区概览](docs/images/overview.png)

| 整理项目资料 | 回到答案依据 |
| --- | --- |
| ![知识库](docs/images/knowledge.png) | ![引用回看](docs/images/citation.png) |
| 搜索、状态筛选、排序与解析状态 | 从回答中的引用打开文档片段 |

![基于资料的问答](docs/images/assistant.png)

> 截图来自实际运行的桌面应用，使用仓库内 **Aurora 虚构资料**。文档解析、512 维 BGE 向量与检索链路实际运行；回答使用明确标注的**本地摘录适配器，未调用生成模型**。截图用于展示流程和交互，不代表大模型回答质量或生产环境效果。[复现条件与验收记录](docs/SHOWCASE.md)

## 工程能力

| 环节 | 实现 | 对应源码 |
| --- | --- | --- |
| 多格式知识导入 | TXT / MD / PDF / DOCX / XLSX → Document IR → 分块；持久任务、失败重试、质量信息 | [knowledge](packages/core/src/nexus_core/knowledge) |
| 混合检索 | Dense + SQLite FTS5，RRF 融合，通道分数归一化后确定性重排 | [retrieval](packages/core/src/nexus_core/retrieval) |
| 连续问答 | 多查询混合检索、跨查询 RRF、同段邻块补全、流式回答与原文引用回看 | [assistant](packages/core/src/nexus_core/assistant) |
| 深度研究 | 研究目标与子任务映射、证据台账、成果验收、有限补查、报告复核与检查点恢复 | [research_graph](packages/agent_runtime/src/nexus_agent_runtime/research_graph) |
| 受控行动 | 计划 → 策略判断 → 人工审批 → 执行 → 验证；工具允许清单、幂等与执行记录 | [action](packages/core/src/nexus_core/action) |
| 记忆与评估 | 人工确认记忆建议；版本化评估、Recall / NDCG / MRR、引用与可靠性检查、发布门禁 | [memory](packages/core/src/nexus_core/memory) · [evaluation](packages/core/src/nexus_core/evaluation) |
| 桌面运行时 | Tauri 管理 API / Worker / Qdrant，Rust 桥接本机请求与流式输出 | [desktop](apps/desktop/src-tauri/src) |

这些模块均有实现；真实模型效果、研究报告质量和行动可用性仍取决于配置、数据及相应验收。当前演示没有用摘录适配器模拟研究或行动成功。

问答工作台默认启用加强 RAG；Research 工作台默认创建 v2 任务，展示执行状态与成果状态、证据版本、检索及模型用量，并支持导出 Markdown。Research 在验收发现可补充的证据缺口时最多补查一轮，新证据会触发台账及报告重建。Research 目前处于实验验收阶段，完整研究方案的答案质量尚未达标；自动复核结果仍需结合原文审查。[功能边界与预算说明](docs/RESEARCH_V2.md) · [开发集质量、耗时和费用结果](docs/RESEARCH_V2_BENCHMARK.md)

## 并发与可靠性验证

针对多会话问答与批量导入同时运行，增加 API/Worker 共享模型额度、有界等待与积压保护、
同会话发送互斥、取消清理和进程恢复保护。三轮固定负载测试结果如下。

| 场景 | 改造前 | 改造后 |
| --- | --- | --- |
| 32 请求模型突发 | 4 个完成，28 次上游限流 | 24 个完成，8 次本地拒绝，0 次上游限流 |
| 8 路独立问答 + 12 个导入 | 3 路问答、12 个导入完成 | 8 路问答、12 个导入全部完成 |
| 导入成功任务吞吐，中位数 | 3.63 个/s | 7.06 个/s |
| 导入期间健康检查 p95，中位数 | 87.19 ms | 13.59 ms |

> 以上是 **本机受控模拟依赖测试**：模型容量 4、延迟 200 ms，解析额外延迟 50 ms，向量索引在内存中。
> 不能据此推断真实大模型、Qdrant 或多人云服务容量。受理、拒绝与最终完成分别统计，
> 完整条件、每轮 JSON 与限制见 [量化报告](docs/benchmarks/concurrency-results.md) 和 [并发契约](docs/CONCURRENCY.md)。

## 架构

```mermaid
flowchart TB
  UI[Vue 3 / TypeScript 工作台] --> Bridge[Tauri 2 / Rust 桥接]
  Bridge --> API[FastAPI 本机 API]
  Bridge -. 生命周期管理 .-> Worker[Python Worker]
  Bridge -. 生命周期管理 .-> Qdrant[(Qdrant)]
  API --> SQLite[(SQLite WAL / Alembic)]
  Worker --> IR[解析 / Document IR / 分块]
  IR --> Gateway[Model Gateway]
  IR --> Qdrant
  API --> Retrieval[Dense + FTS5 / RRF / 重排]
  Retrieval --> SQLite
  Retrieval --> Qdrant
  API --> Graph[Assistant / Research / Action]
  Graph --> Gateway
  Graph --> Policy[策略 / 审批 / 执行 / 验证]
  Gateway --> Models[按配置连接的本地或远程模型]
```

**数据与凭据：**文档和业务状态默认在本机。模型 API Key 由操作系统凭据库保存，不作为 SQLite 字段，也不返回给 Vue；Rust 注入临时运行令牌。使用远程模型时，问题及相关文档片段会发送至所配置的提供方，本地优先并不等于全程离线。

## 快速开始

当前源码版本为 `1.0.0-rc.4`。以下为 Windows 源码开发入口，完整打包流程见 [packaging](packaging/README.md)。

### 1. 准备环境

- Python 3.12、Node.js 24 / Corepack、项目锁定的 pnpm 10.32.0。
- Rust stable MSVC、Visual Studio C++ Build Tools、WebView2。
- Qdrant 1.19.0 开发运行时。

在仓库根目录执行：

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements\dev.txt
corepack prepare pnpm@10.32.0 --activate
corepack pnpm install --frozen-lockfile
.\scripts\bootstrap-runtime.ps1
New-Item -ItemType Directory -Force build/s11/runtime | Out-Null
```

首次安装会下载依赖与 Qdrant；部分文档解析器还需要提前准备模型缓存。请先确认网络或离线缓存条件。

### 2. 启动与配置

```powershell
corepack pnpm --dir apps/desktop run dev
```

1. 创建工作区，在「模型设置」添加服务商与模型，按模型实际能力设置默认生成模型和向量模型。
2. 需要 API Key 时仅在应用内录入，不写入源码或 `.env`。
3. 在「知识库」依次导入 [Aurora 六份演示资料](demo/aurora/README.md)，等待状态变为「已就绪」。
4. 在「智能问答」提问，点击引用检查原始片段。

仓库不附带真实模型凭据、模型权重或用户知识库。截图使用的本机摘录适配器属于独立验收环境，普通启动不会自动创建该演示服务或预置模型。

### 3. 验证

```powershell
.\scripts\check.ps1
```

统一检查包含 Python 依赖、Ruff、mypy、pytest、仓库与密钥检查、Web 类型检查和构建、Rust 检查与测试。当前 CI 由上方徽章链接查看；界面改版的实际验收范围见 [SHOWCASE](docs/SHOWCASE.md)。

## 边界与后续方向

- Research / Action 需要支持相应结构化输出的真实模型，并遵循人工审批和阶段验收要求。
- 检索结果受文档质量、分块与向量模型影响；确定性重排不是独立训练的交叉编码模型。
- 当前以 Windows 为主要验证平台；安装包分发还需代码签名和干净机器验证。
- GitHub Pages 不能直接运行完整系统。此仓库用于源码托管与 CI，安装包、服务部署需另外执行。
- [KNOWN_LIMITATIONS](docs/KNOWN_LIMITATIONS.md) 记录的是历史 RC1 验收边界，不能作为当前 RC4 的效果指标。

## 文档导航

- [演示资料与推荐问题](demo/aurora/README.md)
- [界面展示与验收记录](docs/SHOWCASE.md)
- [GitHub 托管、打包与隐私](docs/GITHUB_DEPLOYMENT.md)
- [Windows 打包流程](packaging/README.md)
- [RC 验收说明](docs/S11_RC_ACCEPTANCE.md)
- [研究验收](docs/S8_BATCH7_ACCEPTANCE.md) · [行动验收](docs/S9_G9_ACCEPTANCE.md) · [评估验收](docs/S10_FINAL_G10_ACCEPTANCE.md)
