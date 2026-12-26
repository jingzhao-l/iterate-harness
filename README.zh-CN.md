<h1 align="center">
  <code>iterate-harness</code>
</h1>

<p align="center">
  <a href="README.md"><strong>English</strong></a> ·
  <a href="README.zh-CN.md"><strong>简体中文</strong></a>
</p>

<p align="center">
  <a href="https://www.npmjs.com/package/iterate-harness"><img src="https://img.shields.io/npm/dt/iterate-harness?label=Downloads&style=for-the-badge&color=2ea44f&logo=npm&logoColor=white" alt="npm downloads"></a>
</p>

<p align="center">
  <a href="#-快速开始"><img src="https://img.shields.io/badge/快速开始-5_分钟-blue?logo=github&logoColor=white" alt="Quick Start"></a>
  <a href="#-iterate-特性"><img src="https://img.shields.io/badge/Iterate-7_工具-ff69b4" alt="Iterate Tools"></a>
  <a href="#-iterate-特性"><img src="https://img.shields.io/badge/模式-dry--run_|_normal-61DAFB" alt="Modes"></a>
  <a href="#-双模式架构"><img src="https://img.shields.io/badge/任务模式-code_%7C_iterate-7c3aed" alt="Task Modes"></a>
  <img src="https://img.shields.io/badge/python-%E2%89%A53.10-blue?logo=python&logoColor=white" alt="Python">
  <img src="https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fregistry.npmjs.org%2Fiterate-harness%2Flatest&query=version&label=version&color=brightgreen" alt="Version">
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-yellow" alt="License"></a>
  <a href="https://github.com/jingzhao-l/iterate-harness"><img src="https://img.shields.io/github/stars/jingzhao-l/iterate-harness?style=social&label=Star" alt="Stars"></a>
</p>

---

**iterate** 是一个让 AI 编程助手具备多轮自主代码审查与修复能力的开源项目。它解决很具体的痛点：

> AI 助手往往"说得多、做得浅"：一次对话只改几行、看过一个文件就不再管全局，也很少回头复核自己改坏的东西。iterate 把这些收尾工作——逐项审查、分维度排查、修复、验证、再迭代——自动化，让 AI 真正像资深工程师一样把改动做完、做对。

在该生态内，**iterate-harness** 是面向 iterate 评审/修复闭环的专用 agent harness：
多维度代码评审反复执行直到发现**收敛**，确定性聚合，每轮验证的原子修复，
以及全程可审计的 append-only 决策日志。它是**三个可互换组件**之一，三者共用同一套
`iterate.config.yaml` 与维度体系：

- [**Core Skill + CLI**](https://github.com/jingzhao-l/iterate-skill) — 可移植 AI 技能 `/iterate` + `iterate` CLI。在 Trae / Claude Code / Cursor / Copilot / Codex 等 25+ 助手的对话式界面里迭代。
- **iterate-harness** — 独立无头引擎（`ih`，npm: `iterate-harness`）。**本仓库** —— 在终端 / CI / Git 钩子里运行同一闭环，无需对话式助手。
- [**iterate-plugin**](https://github.com/jingzhao-l/iterate-plugin) — dsh 桌面客户端插件。把 iterate 的收敛仪表盘 / review 进度带进 dsh 界面。

**相关项目：[GlassPane](https://github.com/jingzhao-l/GlassPane)。** 本 harness 证明"代码做得对不对"，
GlassPane 证明"跑起来的应用到底变没变"——它是一个 macOS 运行时验证引擎，用 `gp_*` 工具测量无障碍树、
像素变化与崩溃信号，并回一份证据包。两边交换的是可核验的记录，走同一份发布出去的契约层，
所以这里的一轮可以把量到的界面结果当成已验证——见
[与 GlassPane 的双向集成](#-与-glasspane-的双向集成)。

它是一款**独立的专属 agent harness**，围绕 iterate review/fix 闭环打造：
内核 agent loop、React TUI、工具/技能/插件体系与权限层全部为 iterate 原生，
核心是移植自 iterate skill TypeScript 实现的语义层，以及引擎级的收敛控制策略。

harness 已走过两条大版本主线：

- **2.0 双模式架构**：`task_mode` 在 `iterate`（1.x 审查/修复闭环）与 `code`（通用编程 agent 模式，叠加防御式内核保证）之间切换——见 [#双模式架构](#-双模式架构)。
- **2.1 无头化扩展**：新增一系列面向无人值守的 CLI 命令——`validate`（CI 一次性白名单验证）、`sessions` / `resume --session`（随时接续任意历史运行）、`--template` 审查模板（`standard` / `strict` / `quick`）、`batch`（多仓库排行）、`schedule` + `cron`（定时审查）、`hook install`（pre-commit 门禁）、`report --pr` / `--html`（CI 友好报告）。

> ⭐ 如果这个项目对你有帮助，欢迎点亮 GitHub Star，这是对开源维护最大的支持！

---

## 📑 目录

- [🚀 快速开始](#-快速开始)
- [🔌 模型提供商](#-模型提供商)
- [🧭 双模式架构](#-双模式架构)
- [📖 日常使用](#-日常使用)
- [✨ Iterate 特性](#-iterate-特性)
- [🔧 七个 iterate 工具](#-七个-iterate-工具)
- [🔬 与 GlassPane 的双向集成](#-与-glasspane-的双向集成)
- [🧭 架构](#-架构)
- [📦 安装与测试](#-安装与测试)
- [🚑 故障排查](#-故障排查)
- [📄 许可与免责声明](#-许可与免责声明)

---

## 🚀 快速开始

```bash
# 安装（npm 包装器；需要 Node + Python >= 3.10）
npm install -g iterate-harness
# ……或无 Node 一键安装（macOS / Linux / WSL，仅需 Python）
# curl -fsSL https://raw.githubusercontent.com/jingzhao-l/iterate-harness/main/scripts/install.sh | bash
```

先设置 API Key：

```bash
export ANTHROPIC_API_KEY=your_key   # 或用 OpenAI 兼容供应商，见下文
```

启动 TUI 交互式迭代：

```bash
ih
```

REPL 内：

```
/iterate review        # dry-run：只读多轮评审，直到收敛
/iterate personalize   # 方向键 9 类个性化向导（选择弹窗 + 输入弹窗，无需切终端）
/iterate run           # normal 模式：评审 → 修复 → 验证 → 循环
/iterate status        # 配置 + onboarding 状态 + 漂移检查
/iterate log           # 查看决策日志尾部
```

也可以纯 CLI 跑一个最小无头闭环：

```bash
ih iterate onboard     # 模型驱动项目扫描 → ITERATE.md + 配置 + manifest 指纹
ih iterate review      # dry-run：反复评审直到收敛
ih iterate run         # 自治修复闭环
```

> 任何一个项目的第一条命令都是 `ih iterate onboard`（不想要模型调用时可用
> 纯检测路径 `ih iterate onboard --no-ai`）。它生成项目知识库——与 skill 生态
> 完全一致的 `ITERATE.md` + `iterate.config.yaml`。下面所有内容都假设这步已完成。

---

## 🔌 模型提供商

### 🐳 OrcaRouter（内置网关——含免费模型）

[OrcaRouter](https://www.orcarouter.ai/ref/ref_5eca75a9c809c95ab152) 是内置的
OpenAI 兼容网关供应商，**内置免费模型**——如 `deepseek/deepseek-v4-flash-free`
或 `orcarouter/free` 路由——**$0 计费、无 token 成本**，只需一个 API Key。

**还没有 Key？** 在 Key 提示处直接按回车，终端会唤起浏览器打开注册页
（通过上方链接注册，即支持本项目）：

```bash
ih setup orcarouter     # 粘贴已有 Key，或按回车打开注册页
```

已有 Key？激活内置 profile——**只需一个环境变量**（`ORCA_KEY`）；base URL
（`https://api.orcarouter.ai/v1`）与默认模型（`orcarouter/auto`）都已内置：

```bash
ih provider use orcarouter
export ORCA_KEY=sk-orca-...
```

> 免费档说明：免费模型仍需 API Key；长上下文提示可能超出免费档的 prompt
> 上限（HTTP 429 且无 `Retry-After`），最适合 CI / 轻量评审。

### 其他供应商

任意 OpenAI 兼容供应商都可用。管理入口：

```bash
ih provider list        # 查看可用供应商及其默认模型
ih provider use <name>  # 激活 profile（交互式重新输入 Key）
ih provider edit <name> # 修正 base_url / api_format / default_model / auth_source
ih provider status      # 当前 profile、生效配置、凭证来源/状态与问题
ih provider validate --strict  # CI 门禁：有错误退出 1（--strict 下警告也失败）
ih provider export --format markdown --output providers.md
```

---

## 🧭 双模式架构

自 v2.0 起，`task_mode` 决定 **agent 做什么**（与决定 **能碰什么** 的
`permission_mode` 正交）：

- **`iterate`**（默认）— 经典 1.x 闭环：确定性多维度评审、逐维度分诊、每轮验证的原子修复、append-only 决策日志。
- **`code`** — 通用编程 agent 模式：全套工具照常可用，叠加**防御式内核**，让每一次编辑天然安全。

CLI 用 `--task-mode` 切换，TUI 内对空输入按 **Tab** 在 `code` ↔ `iterate`
之间循环（输入框左侧竖向模式色条与底部模式文字随模式变色——code=primary、
iterate=amber）。code 模式 leader 派生的子代理继承同一防御式内核，子代理写
代码时享有同等保证（CLI → AppState → `agent_tool` → subprocess backend，
设计 §20.5）。

### 防御式内核（`code` 模式）

三项机械保证（设计 §20.3.2）——由代码强制，而非靠提示词：

1. **原子事务**——每个变更类文件工具执行前快照；失败自动回滚（fail-fast +
   原子事务）。
2. **不变量守护**——每次编辑成功后重跑项目不变量，违规回滚并作为工具错误
   上抛，模型必须回应。不变量来自 `iterate.config.yaml` 的 `invariants` 段
   （`ensure` 文件断言 + `commands` 逐模块命令表），无 `invariants` 段时回退
   `validation.commands`。命令仅在精确匹配时执行，且拒绝含 shell 串联
   元字符的命令。
3. **假设审计**——agent 经 `record_assumption` 声明的假设写入决策日志，
   假设被证伪即为 fail-fast 信号。

```yaml
# iterate.config.yaml —— 为 code 模式声明项目不变量
invariants:
  ensure:
    - pyproject.toml
    - src/main.py
  commands:
    syntax:
      - python -m py_compile src/main.py
    tests:
      - pytest -x
```

---

## 📖 日常使用

### Onboarding 与项目知识

```bash
ih iterate onboard            # 模型驱动扫描 → ITERATE.md + 配置 + manifest 指纹
ih iterate onboard --no-ai    # 纯检测降级路径（不调模型，channel=cli）
ih iterate status             # 配置 + onboarding 状态 + 漂移检查
ih iterate refresh            # 重新采集指纹、报告漂移、刷新元信息（不调模型）
ih iterate reonboard          # 备份后完整重扫，用户手写区逐字保留
ih iterate personalize        # 9 类个性化向导：约束写入 config + ITERATE.md 用户区
ih iterate init               # 检测项目，生成 iterate.config.yaml（仅配置）
```

Onboarding 说明：`ih iterate onboard` 先做模型凭证门禁，然后让模型用自己的
只读工具扫描项目（manifest、2-3 层目录树、specs/tests/CI、README——绝不碰
`.env`/密钥），按字节精确的「AI 维护区 / 用户维护区」标记写出 `ITERATE.md`；
harness 代码负责校验标记、采集 manifest SHA-256 指纹并写 `iterate.config.yaml`——
不可信的模型输出永远进不了受信配置结构。两个产物与 skill 侧 onboarding
字节兼容（同标记、同 `onboarding.fingerprints` schema），两个生态互相可读。
之后每次循环 kickoff 都会把 `ITERATE.md` 知识库注入系统提示，manifest 漂移
（升依赖、换技术栈）会在评审前给出非阻塞警告。

### 评审与修复

```bash
ih iterate review                    # 无头 dry-run（支持 stream-json 输出）
ih iterate review --changed          # 快审：只审相对 --ref（默认 HEAD）改动的文件
ih iterate review --template strict  # 评审模板：standard（默认）/ strict / quick
ih iterate run                       # 无头自治修复闭环
ih iterate run --template quick      # 以不同评审模板跑修复闭环
ih iterate validate --list           # 列出 validation.commands 可信命令（--json 供脚本）
ih iterate validate "pytest -x"      # 运行预配置校验命令；输出 allowed / reject_reason / exit_code
ih iterate validate "pytest -x" --timeout-ms 300000   # 带超时运行；超时会杀掉整个进程组
ih iterate resume                    # 在 REPL 中恢复上次会话
ih iterate resume --run              # 无头续跑：从上次 checkpoint 继续未完成的运行
ih iterate sessions                  # 列出已存会话（--limit N / --json），再 `ih iterate resume --session <id>` 续接
# 无头运行进行中，在另一个终端：
ih iterate control status            # 谁在跑、跑到哪、排队了什么
ih iterate control nudge "下一轮重点看鉴权"   # 在下一个轮次边界注入一条指令
ih iterate control pause --reason "先看下计划"  # 优雅停止，checkpoint 保留
ih iterate control stop              # 不再需要这次运行：优雅停止
ih iterate control clear             # 在生效前撤掉排队命令
```

### 报告、日志与审计

```bash
ih iterate log            # 查看决策日志尾部
ih iterate log --trend    # 趋势库薄摘要
ih iterate trend          # 逐次运行的新增/修复/回归历史 + 未解决/顽固问题
ih iterate trend --json   # 机器可读趋势报告（供看板/CI 使用）
ih iterate trend --fail-on-regression        # CI 门禁：已修复问题回归即失败
ih iterate trend --fail-on-new high          # CI 门禁：出现新高/严重问题即失败
ih iterate diff           # 对比两次运行：新增 / 修复 / 回归 / 未变 的 finding
ih iterate triage list    # 当前 findings + 分诊状态（open/approved/rejected/ignored），带稳定编号
ih iterate triage ignore 1,4-6 --reason "generated code"   # 永久有意：引擎下一轮起不再报告
ih iterate triage restore 1         # 撤销永久忽略（只移除机器写入的条目）
ih iterate diff --json    # 机器可读对比（供脚本/CI 使用）
ih iterate diff --from 2 --to 5   # 任选两次已完成运行
ih iterate log --replay   # 按时间序回放整次运行（相对时间戳）
ih iterate report         # 渲染最终报告（CI 模式，见下）
ih iterate report --pr    # 把报告发布/更新为 PR 评论（gh CLI，幂等）
ih iterate report --github-summary   # 把 Markdown 报告追加到 $GITHUB_STEP_SUMMARY
ih iterate report --html  # 单文件 HTML 报告（收敛曲线、内嵌 diff、可直接分享）
ih iterate doctor         # skill↔harness 维度体系一致性检查
```

### 能力清单与就绪度

```bash
ih capabilities                    # 工具 / 命令 / 技能 / 插件 / MCP 配置 + 问题
ih capabilities --json             # 机器可读清单（脚本 / 看板）
ih capabilities --strict           # CI 门禁：任一加载或 MCP 配置问题即退出 1
ih capabilities --project-root /path/to/repo
ih doctor                          # 机器就绪度（凭证、数据目录、沙箱、钩子）
ih provider status --json          # 当前 profile、生效的环境变量覆盖、凭证来源/状态（绝不回显密钥）
ih provider validate --json        # CI 门禁：配置/凭证错误退出 1；--strict 下警告也失败
ih provider validate --strict --json
ih provider export --format markdown --output providers.md
ih audit                           # 完整的 WebUI 审计台账（谁改了什么、何时）
ih audit --action schedule         # 按操作前缀筛选；另有 --target/--since
ih audit --format csv --out audit.csv  # 导出给表格 / 合规检查
ih memory list                     # 引擎注入提示词的项目记忆库
ih memory search "fix pytest"      # 按相关度排名（引擎自己的评分器）
ih memory preview "why is CI flaky"  # 该任务会被注入哪些记忆（与提示词同一条代码路径）
ih memory add "pytest quirks" --content "fixtures are slow; use -x"
ih memory remove pytest_quirks --yes
ih skills                         # 生效技能 + 被覆盖定义、名称冲突与文件问题
ih skills list --query review     # 按名称/命令/别名/描述/正文筛选
ih skills show review --raw       # 模型实际会读到的 SKILL.md
ih skills validate --strict       # CI 门禁：文件损坏或被覆盖技能即退出 1
ih plugins                         # 已发现插件、启用原因、贡献项与被覆盖技能
ih plugins list --source user      # 按来源筛选：user / project / extra / invalid
ih plugins show demo               # 单个插件：贡献、加载错误与修复方法
ih plugins validate --strict       # CI 门禁：manifest 损坏或有警告即退出 1
ih plugins install ./my-plugin     # 先校验，再原子复制到用户插件目录
ih plugins remove demo --yes       # 只删除用户安装的插件目录
ih hooks list                     # 已注册的生命周期钩子（事件/类型/匹配器/是否拦截）
ih hooks list --strict            # CI 门禁：任一未知事件名即退出 1
ih hooks log                      # 钩子执行台账：我的钩子是否触发、为什么失败
ih hooks log --event pre_tool_use --success false
ih hooks test session_start       # 立刻试跑该事件的钩子，不用等一整轮运行
ih hooks test pre_tool_use --tool-name bash --dry-run
ih hooks test stop --require-match --json   # CI 门禁：没有登记钩子也判失败
ih permissions                     # 引擎实际执行的合并策略
ih permissions show --json --strict  # CI 门禁：存在永远不会生效的规则即退出 1
ih permissions check read_file --path .env  # 这条调用会执行 / 停下问 / 被拒绝？
ih permissions check bash --command 'rm -rf build' --mode full_auto
ih defense show                    # code 模式实际会跑的守卫（来源、检查数、问题）
ih defense show --json --strict    # CI 门禁：存在永远跑不起来的检查即退出 1
ih defense journal                 # 守卫检查了什么、回滚了什么（最新在前）
ih defense journal --kind rollback --limit 20
ih defense journal --format csv --out defense.csv  # 导出台账
ih defense check                   # 现在就跑一遍不变式（记录一条手动检查判定）
ih defense check --dry-run --json  # 只解析与计数，不执行也不记录
ih personalization                 # 自动学习的本机环境事实（注入每次提示词）
ih personalization list --rules     # 额外打印实际注入系统提示词的精确文本
ih personalization list --json      # 机器可读清单（脚本 / 看板）
ih personalization show ip_address:10.0.0.1
ih personalization remove ip_address:10.0.0.1 --yes   # 按剩余事实重建 rules.md
ih personalization clear --yes      # 清空全部事实（facts.json 损坏时的恢复路径）
ih personalization export --format markdown --output rules.md
ih appearance                     # 主题 / 输出样式 / 按键 / 语音 + 问题
ih appearance list --json          # 与 WebUI 页面相同的只读模型
ih appearance set theme solarized # 持久化主题（未知名称会被拒绝）
ih appearance set output-style concise
ih appearance set voice on        # 记录开关；缺少 STT 时界面仍会说明不可用
ih appearance bind ctrl+shift+p quit   # 校验按键与动作后原子写入
ih appearance unbind ctrl+shift+p
ih appearance validate --json     # CI 门禁：主题/样式/按键损坏即退出 1
ih appearance export --format markdown --output appearance.md
ih sandbox                         # 后端 / 网络 / 文件系统策略 / Docker 配置 + 问题
ih sandbox status --json           # 与 WebUI 页面相同的只读模型（--no-probe 跳过 docker info）
ih sandbox check src/main.py --mode write   # 路径边界预演：退出 0 允许，1 拒绝
ih sandbox check .env --mode read  # 拒绝规则优先于允许规则
ih sandbox validate --json         # CI 门禁：有错误退出 1；--strict 下警告也算失败
ih sandbox export --format markdown --output sandbox.md
ih sessions                        # 会话快照 + checkpoint + 精确恢复命令 + 问题
ih sessions list --json            # 与 WebUI 页面相同的只读模型
ih sessions show <会话ID>          # 角色、工具、iterate_state、消息预览与恢复命令
ih sessions validate --json        # CI 门禁：快照/checkpoint 损坏退出 1；--strict 下警告也失败
ih sessions export --format markdown --output sessions.md
ih sessions remove <会话ID> --yes  # 只删除该快照（以及指向它的 latest.json）
ih teams                           # 已持久化团队、权限请求、收件箱、成员与问题
ih teams list --json               # 与 WebUI 页面相同的只读模型（--limit 1..100）
ih teams show <团队名>             # lead、成员、允许路径、权限请求与收件箱预览
ih teams validate --json           # CI 门禁：团队数据有问题退出 1；--strict 下警告也失败
ih teams export --format markdown --output teams.md
ih teams remove <团队名> --yes      # 删除一个团队目录（拒绝运行中任务与符号链接）
ih mcp status                      # 启动每个已配置 MCP 服务器一次：状态、工具、资源
ih mcp status --offline            # 只做静态校验（绝不启动进程）
ih mcp status --server filesystem --timeout-ms 60000 --json
ih mcp tools                       # 探测并只列出发现的工具契约
ih mcp call filesystem read_file --args '{"path": "README.md"}'
ih mcp read filesystem file:///repo/README.md
```

### 团队与运行中子代理

```bash
ih iterate agents           # 列出 harness 正在跟踪的所有子代理，在跑的排前面
ih iterate agents --json    # 机器可读名单（id/team/kind/status/时长/输出）
ih iterate agents --tail 0  # 只取体积不要输出内容（轮询时很便宜）
ih iterate agents --status running --limit 50
ih iterate agents --stop reviewer@team1 --confirm   # 按任务 id 或 name@team 停掉一个
```

### 批量与定时

```bash
ih iterate batch a/ b/                  # 顺序评审多个仓库，按严重度加权排出最差榜
ih iterate schedule add "0 9 * * 1-5"   # 每日 changed-only 快审（cron，UTC）
ih iterate cron start|stop|status|history  # 管理执行定时任务的后台 cron 调度守护进程
```

### Git 钩子集成

```bash
ih iterate hook install   # 托管 pre-commit 钩子：1 轮 changed-only 提交门禁
```

> TUI 等价入口：`/iterate` 斜杠命令以不同入口提供同样的闭环；不带参数执行 `/iterate`
> 打印的是这个项目的当前状态，而一个不存在的子命令会打印当前的子命令清单。

---

## ✨ Iterate 特性

### 评审引擎与闭环

- **确定性评审引擎** — `iterate_review` plan / aggregate / meta-review：跨轮去重、`known_intentional` 过滤、severity 排序、收敛统计、6 项报告一致性审计——全部纯计算，零 LLM 判断。
- **两种模式** — `dry-run`（纯评审，绝不改文件）与 `normal`（评审 → 原子修复 → 验证 → 循环，验证失败经 git 隔离自动回滚）。
- **引擎级收敛强制** — `IterateLoopPolicy` 位于内核查询循环：轮次上限、收敛自停、下一轮引导不受 prompt 注入影响。
- **跨终端干预通道** — 无头 `ih iterate run` / `review` 过去是个黑盒：一旦开跑，唯一能影响它的手段是 `Ctrl-C`，而那是把进程连同当前轮次一起砍掉。现在运行会发布 `.iterate/run-control.json`，在另一个终端执行 `ih iterate control status|nudge|pause|stop|clear` 即可在下一个轮次边界生效：`nudge` 把一条指令插到下一轮指令之前（与 WebUI 的督促注入同一条路径）；`pause`/`stop` 优雅收尾，保留可续跑的 checkpoint，并把这次干预写进决策日志；`status` 只读，且能区分「可控的无头运行」与「TUI/WebUI 持有运行租约、有自己的控制入口」两种情况。没有活跃运行时发送命令会被拒绝并给出补救方法，而不是写进一个没人读的日志。WebUI 的**仪表盘**接入了同一条通道（见下文控制台一节），不离开浏览器也能督促或停止这次运行。
- **findings 分诊** — `iterate_triage`：逐条 `y` 修复 / `n` 跳过 / `a` 永久忽略；`a` 持久化到 `known_intentional`，后续轮次自动过滤。同一个决定不必开模型会话：`ih iterate triage list|ignore|restore`（编号/区间/`all` 选择器，severity/维度/文件过滤，`--dry-run`，`--json`）直接写引擎真正读取的存储；Runs 页的**永久忽略**按钮做同一件事。journal 写失败时会回滚已写的过滤条目并退出 1——绝不会出现「finding 被隐藏却没有记录」。
- **逐修复 diff 审批** — `require_fix_approval` 让 normal 模式闭环中的每次文件写入都走带 diff 预览的交互确认——即便处于全自动模式；硬拒绝（保护路径/禁止模式）绝不降级为可确认。
- **Esc 中途干预** — 闭环运行中按 Esc：在下一轮边界暂停并弹出方向键菜单（跳过当前 finding / 收窄维度 / 直接停 / 继续）；再按一次 Esc 强制打断当前 turn。
- **断点续跑** — TUI 启动画面汇总上一次收尾（结论、轮数、严重度分布、最后一次干预），`/iterate resume` 基于决策日志续跑并复核仍然复现的 finding。同一份 checkpoint 也能不开 REPL 直接续跑：`ih iterate resume --run` 从上次成功收敛点继续被中断/暂停的无头运行（与 `ih iterate control pause|stop` 对应）；当 checkpoint 比最后一份报告更新时，摘要会如实显示这次未完成的运行，而不是更早的已完成运行。
- **finding 指纹趋势库** — 每次收尾用 `文件\|行号\|维度` 指纹把 finding 记入 `.iterate/trend-library.json`；`ih iterate log --trend` / `/iterate trend` 跨运行统计新增 / 已修复 / 回归 / 顽固（连续 3+ 轮）finding。
- **逐次运行趋势历史** — `ih iterate trend` 从决策日志还原每一次已完成的运行，展示该轮**新增 / 修复 / 回归**以及未解决/顽固问题；`--fail-on-regression` / `--fail-on-new <severity>` 可直接作为 CI 门禁。同一视图也出现在 WebUI 的「趋势」页（见下），并可导出 Markdown / CSV / JSON。
- **运行对比** — `ih iterate diff [--from N] [--to M] [--json]` 回答“这两次运行之间到底变了什么”：把每个 finding 按指纹对照较早一次运行，归为新增 / 已修复 / 回归 / 未变。它把决策日志接到引擎已有的指纹 diff 上；回归判定使用趋势库里已修复的记录，因此“以前修过、这次又出现”不会被算成普通新增。同一对比也是 WebUI 的一个页面（见下）。
- **团队名单与停止通道** — `ih iterate agents` 是「到底是哪个子代理卡住了、卡在哪」唯一能回答的地方：子进程 teammate、进程内 teammate 和普通 Shell 任务全部登记在同一个 task manager store 里，名单就是那个 store 的投影——在跑的排前面，带类型/后端、运行时长、输出体积和有上限的输出尾部。`--stop <id> --confirm` 是配套的干预通道（任务 id 或 `name@team`，服务端审计）。WebUI 里同一视图是一个实时页面。

### 报告与集成

- **收敛仪表盘** — React TUI 实时面板：逐轮 findings 趋势、带分维度 USD 估算的维度分布、主循环累计成本、收敛徽标。
- **CI / PR 模式** — `ih iterate report --github --fail-on high` 将最终报告转为 GitHub Actions 批注，并按严重度门禁决定退出码；`--pr` 经 gh CLI 把报告以 Markdown 评论发布（marker 查找全量翻页，巨型 PR 同样幂等更新同一条评论）；`--github-summary` 把同一份 Markdown 报告追加到 `$GITHUB_STEP_SUMMARY`（GitHub 设置该变量时自动启用，`--no-github-summary` 可关闭），没有 PR 也能在运行摘要里看到结果；所有失败形态优雅降级、绝不破坏退出码策略。WebUI 的**报告**页可直接下载任意产物（包括大到无法内嵌预览的多 MB HTML 报告），也能从当前决策日志按需生成 `report.html` / `replay.html` / `report.csv`。
- **HTML 单文件报告** — `ih iterate report --html` 把整次运行渲染成一个可离线打开的 `.html`：SVG 收敛曲线、severity/维度分布条、含失败场景的 findings 表、按修复着色的 diff——可直接作为 CI 产物分享。
- **评审回放** — `ih iterate log --replay` 按时间序回放整次运行（`[+90s] r1 review_result newFindings=3`），像看录像一样还原闭环展开过程。
- **changed-only 快审** — `--changed [--ref <ref>]`（CLI 与 `/iterate review --changed`）把整个闭环钉在 git 增量上：kickoff、评审计划与每个维度 reviewer prompt 都携带明确的改动文件清单。
- **批量排行** — `ih iterate batch repoA repoB …` 顺序评审多个仓库，按严重度加权排出最差榜；单个仓库失败不会中断整批。
- **定时评审** — `ih iterate schedule add "0 9 * * 1-5"` 注册 cron 任务，每日（UTC）自动跑 changed-only 快审（`--clean-ok`）；新增 vs 顽固 finding 经趋势库呈现。WebUI 的**定时任务**页（`g s`）显示注册表、下次运行与最近执行结果，也能直接在页面上登记、暂停或删除计划，“昨晚那一跑过没过”不再需要开终端（见下方控制台段落）。
- **cron 调度守护进程** — `ih iterate cron start|stop|status|history` 管理执行定时任务的后台守护进程——启动一次后，定时评审无人值守持续运行，可查历史（`--limit` / `--json`）。
- **环境自检** — `ih doctor` 一趟无网络自检诊断本机就绪度：解释器下限、包导入、配置解析、活动 profile 凭证是否存在（绝不泄露密钥本身）、数据目录可写性、项目/git 状态、iterate 配置与受信校验命令、运行锁状态、Docker 沙箱可用性与 pre-commit 钩子——每项都给出可执行的 remedy。退出码面向 CI（有硬性失败即 1，加 `--strict` 则任何告警也算 1）；`--json` 供脚本消费。WebUI **自检**页（`g k`）渲染同一份报告，“这台机器能不能跑 iterate”不再需要开终端。
- **能力清单** — `ih capabilities` 一次无网络读取回答「这个项目的 agent 实际能用什么、为什么某个能力不见了」：已注册工具（含 schema 必填/可选参数）、斜杠命令（只读/会改状态）、内置/用户/插件技能、已启用插件与 MCP 服务器配置，并对 MCP 做静态检查——可执行文件缺失、URL 畸形、`cwd` 不存在——每条问题都带可复制的修复方法。`--json` 供脚本使用，`--strict` 在任一问题存在时退出 1，让坏掉的 MCP 配置在 CI 里先于一次运行失败。WebUI **能力清单**页（`g n`）是同一份清单：类别筛选、跨名称/描述/路径/参数的搜索，以及问题优先的表格；它绝不启动服务器、模型或工具。
- **MCP 服务工作台** — 静态能力清单只能回答「命令存在、URL 能解析」，回答不了「服务器真的连上了吗、它暴露了哪些工具、上次为什么失败」。`ih mcp status|list|tools|call|read` 与 WebUI **MCP 服务**页（`g q`）用一次显式、有上限的**探测**补上这条链路：每个已配置服务器只启动一次、列出工具与资源、随即关闭；不点就不启动，`--offline` / `probe=false` 只做静态校验，每次探测都受 `--timeout-ms` 约束（默认 15 秒，上限 300 秒），挂起的服务器不会卡住终端或页面。失败给可复制 remedy 而不是堆栈；静态就无效的服务器标为 `invalid config` 且不启动；名称来自与真实运行相同的合并（settings + 已启用插件，插件服务器带命名空间前缀）并显示来源；URL 与错误详情会脱敏（userinfo 密码、敏感查询参数、header/env 密钥），托管端点的 token 不会进入日志或页面。`ih mcp call` / `ih mcp read` 不花模型轮次就能单独跑一个工具或读一个资源，页面也为每个工具/资源给出等价命令。对项目与设置只读；WebUI 只有操作者点击「探测」时才会启动服务器。
- **审计台账** — `ih audit` 读取控制台完整的审计日志（`.iterate/web-audit.jsonl`）：每一次写操作的时间、操作、目标与参数摘要，可按操作前缀 / 目标子串 / 起始时间筛选，最新在前分页，并可导出 Markdown / CSV / JSON 给表格或事故报告。WebUI **审计**页（`g u`）是同一份读取器，筛选在浏览器里完成——「谁改了什么、何时」不再需要开终端。
- **项目记忆库** — 引擎把持久化项目记忆（`MEMORY.md` 索引 + 若干主题文件，位于 harness 数据目录）注入每次运行提示词，但此前操作者只能从 REPL 的 `/memory` 命令看到它。`ih memory list|search|show|preview|add|remove` 与 WebUI **记忆**页（`g m`）以只读方式暴露同一份记忆库，运行引擎自己的相关度搜索，并预览——**与提示词同一条代码路径**——该任务会被注入的精确记忆，包括哪些记忆被每文件预算截断。`ih memory add` 与控制台新增表单默认拒绝覆盖已存在文件，一次误保存不会悄悄替换已记住的上下文。
- **技能工作台** — 技能是主要的扩展面，但此前只有扁平的能力清单与 REPL 的 `/skills` 命令能看见它们，二者都回答不了「哪一份定义生效」「为什么我自定义的 `review` 没有替换内置的」「模型读到的文件里到底是什么」「这个 SKILL.md 是不是坏了」。`ih skills` / `ih skills list|show|validate` 与 WebUI **技能**页（`g y`）按加载器完全相同的层序（内置 → 用户 → 扩展目录 → 插件）回放解析结果，列出**生效**定义、每一份被完全**覆盖**的定义、每个查找键的**冲突**，以及 frontmatter/编码**问题**与可复制 remedy。`show` 打印解析后的元数据与全文（有上限）；未知名称给出近似建议；`validate --strict` 是 CI 门禁（0 健康，1 有问题或警告）。全程只读：不执行技能，也不创建目录。同一检查也进入 `ih doctor`（`skills`）。
- **插件工作台** — 一个插件可以同时带来技能、命令、agent、工具、钩子和 MCP 服务器，但此前它存在的唯一痕迹只是 `ih capabilities` 里的一个计数（`plugins: 0 (0 enabled)`）或运行中的一行日志。manifest 解析失败、插件躺在项目目录却因 `allow_project_plugins=false` 从未被加载、插件技能悄悄覆盖内置技能——这些都完全不可见。`ih plugins` / `ih plugins list|show|validate|install|remove` 与 WebUI **插件**页（`g e`）使用与运行时相同的 manifest、发现根目录与加载器，逐个显示：来源、安装目录、启用/停用的**原因**、它贡献的每个技能/命令/agent/工具/钩子/MCP 服务器、覆盖内置或用户定义的插件技能，以及每个问题（manifest 无效、项目插件被禁用、缺少 `plugin.json`、`SKILL.md` 不可读、钩子/MCP JSON 损坏、重名）与可复制修复方法。`validate --strict` 是 CI 门禁（0 健康，1 有问题，`--strict` 下警告也算失败）；未知名称给近似建议。`install` 先校验 manifest，再暂存并原子替换复制结果，中断的安装绝不会留下半个插件；`remove` 只删除用户插件目录下真正含 manifest 的直接子目录，并拒绝有歧义的名字。发现过程只读：仅仅列出插件不会创建 `~/.iterate-harness/plugins`。同一份清单也进入 `ih doctor` 新增的 `plugins` 检查。
- **外观与输入工作台** — 主题、输出样式、按键与语音模式都需要读设置，但此前唯一的界面是斜杠命令：损坏的自定义主题会静默消失、与内置同名的自定义输出样式会被无声忽略、`keybindings.json` 解析后从未真正应用、自定义配色到不了默认 React 终端，语音模式还能在缺少 STT 的构建里被打开而原因只藏在 REPL 里。`ih appearance` / `list|show|set|bind|unbind|validate|export` 与 WebUI **外观与输入**页（`g i`）共用同一份只读清单：每个主题（内置/自定义，带真实配色预览）、每个输出样式、解析后的按键映射及每个动作在哪个终端生效、语音是否可用及原因，以及每个问题的可复制修复方法。`set`/`bind` 先校验再原子写入；`validate --json` 是 CI 门禁。这些设置现在真正生效：自定义主题通过 `theme_config` 送达 React 终端，解析后的按键同时由 Textual keymap 与 React 按键匹配器执行（默认 `ctrl+l` 清屏、`ctrl+k` Vim、`ctrl+v` 语音、`ctrl+t` 任务）。只读操作绝不创建主题/样式目录，坏文件会被报告而不是悄悄跳过。
- **Provider 与认证工作台** — profile 与凭证是最敏感的配置面，但此前只能零散地看：`ih provider list` 只显示默认值，`ih doctor` 只看到当前活动凭证，而一个带 `credential_slot` 的 profile 会被 provider 级密钥掩盖成「已配置」，直到真实运行才失败。`ih provider` / `status|validate|export` 与 WebUI **Provider 与认证**页（`g ;`）共用同一份只读清单：应用环境变量覆盖后的当前 profile（只显示生效的变量名，绝不显示值）、按优先级合并的内置/自定义/覆盖/旧版 profile、生效的模型/provider/API 格式/base URL、每个 profile 的凭证来源与状态（`env` / `file` / `keyring` / `local` / `settings` / `missing` / `unreadable`）、凭证文件损坏、权限过宽、旧版明文与无法解密的条目，以及每条带可复制修复方法的校验问题（非法 `auth_source` / `api_format` / `base_url` / `allowed_models` / 上下文窗口或自动压缩阈值、重复 credential_slot、当前 profile 缺失或无效）。`ih provider validate --strict --json` 可作 CI 门禁（错误即退出 1，`--strict` 下警告也失败）。绝不输出任何密钥值，仅读取清单也绝不创建配置目录、写文件或迁移明文凭证。同版还让全部 `AUTH_SOURCE_ENV_VARS` 都能在 auth 状态中被读到、修正 `ih doctor` 对 `orcarouter_api_key` 的环境变量提示（`ORCA_KEY`），并让带凭证槽的 profile 真正按自己的槽解析，不再被 provider 级密钥或 settings 继承掩盖。
- **会话与恢复工作台** — 恢复中断工作有两条路径：按 ID 保存的 REPL 会话快照（`~/.iterate-harness/data/sessions/<project>-<hash>/`）与 iterate checkpoint（`.iterate/checkpoint.json`）。此前没有一个地方能同时回答：这个项目有哪些快照、哪一份是 `latest`、各有多少消息/工具调用、哪些真的可恢复、哪个文件损坏或字段不一致，以及上次 iterate 是否中断、该用 `ih iterate resume --run` 还是 `--session <id>`。`ih sessions` / `list|show|validate|export|remove` 与 WebUI **会话与恢复**页（`g ,`）共用同一份只读清单（`sessions/inventory.py`）：逐个快照给出来源、模型、消息/工具计数、`iterate_state` 摘要、大小、创建时间与问题；问题优先列表（坏 JSON、错误形状、`messages` 非列表、畸形消息项、`message_count` 不一致、超大快照、仅有 `latest.json` 单份副本、文件名非法、ID 不一致、非普通文件/符号链接、坏 checkpoint、不可读会话目录）每条附可复制修复方法；给出实际生效的恢复入口（`checkpoint` / `session` / `none`）与精确命令；单会话详情显示角色计数、工具、消息预览与 iterate 状态。`validate --strict --json` 可作 CI 门禁（错误退出 1，`--strict` 下警告也失败）。`remove <id> --yes` / `DELETE /api/v1/sessions`（需 `confirm=true`，写 `sessions.remove` 审计）校验 ID、拒绝符号链接或非普通文件，并且仅当 `latest.json` 是普通文件且其 `session_id` 与目标一致时才一并删除。只读操作绝不创建会话目录、数据目录或 `.iterate/`；同一清单也进入 `ih doctor` 新增的 `sessions` 检查。
- **Teams & Swarm 团队协作工作台** — 持久化团队位于 `~/.iterate-harness/teams/<name>/`（`team.json`、`permissions/pending|resolved`、`agents/<id>/inbox` 与成员 worktree），此前只有引擎读取它们：无法一处看清哪些团队有效、谁是 lead、声明了哪些成员与允许路径、哪些权限请求待审批或已处理、谁有未读消息，以及哪些文件损坏。`ih teams` / `list|show|validate|export|remove` 与 WebUI **团队协作**页（`g .`）共用同一份只读清单（`swarm/teams_inventory.py`）：团队身份/lead/成员/元数据/允许路径/worktree，权限请求文件名/状态/字段类型/大小，agents 与收件箱消息（孤儿或非法 agent、坏 JSON、错误形状/类型、超大文件；未读预览按新到旧最多 5 条，超过 1 MiB 的文件跳过），以及按 `error` / `warning` / `info` 排序、每条带可复制修复方法的问题与最坏严重度汇总计数。`validate --strict --json` 可作 CI 门禁（错误退出 1，`--strict` 下警告也失败）。安全删除（`swarm/teams_store.py`，`remove <name> --yes` / `DELETE /api/v1/teams?confirm=true`，写 `teams.remove` 审计）校验团队名，拒绝符号链接的根/团队目录、非目录与越界路径，并在仍有后台任务属于该团队（`metadata.team` 或 `agent_id` 以 `@<team>` 结尾）时阻止删除；成功删除只触碰 `~/.iterate-harness/teams/<name>`，返回有上限的 `removed_files` 与完整计数。只读操作绝不创建团队/数据目录，空状态不会伪造目录；同一清单也进入 `ih doctor` 新增的 `teams` 检查（第 18 项）。
- **沙箱工作台** — 沙箱配置在 `settings.sandbox` 下，但此前唯一界面是 `ih doctor` 对 Docker 的一次探测：启用 `srt` 会被误报成「未启用」、Docker 后端静默忽略域名规则、允许/拒绝路径冲突与非法 Docker 限制无声失效、想知道「这个路径会不会越界」只能等真实工具调用失败。`ih sandbox` / `status|check|validate|export` 与 WebUI **沙箱**页（`g z`）共用同一份只读清单（`sandbox/inventory.py`）：分别探测 `srt` 与 Docker（`--no-probe` / `probe=false` 跳过 `docker info`，如实报 `unknown` 而非健康）、可用性原因与可复制 remedy、生效的网络/文件系统策略、脱敏后的 Docker 配置（`extra_env` 只输出键名，值永不回显），以及配置问题——无效后端、后端不可用（按 `fail_if_unavailable` 区分 error/warning）、Docker 忽略域名规则、allow/deny 冲突、未知 `enabled_platforms`、非法 cpu/memory/mount/env 键——每条都带修复方法。`ih sandbox check <路径> --mode read|write` 与页面路径边界预演按运行时语义回答允许/拒绝：相对路径与相对规则按项目根解析、显式拒绝优先、`allow_write` 留空即失败关闭、Docker 附执行说明；退出码 0 允许 / 1 拒绝 / 2 参数错误。`validate --json` 可作 CI 门禁（错误即失败，`--strict` 下警告也失败）。工作台绝不创建配置目录或改写 `settings.json`，直接读取 `sandbox` 段（其它段损坏也不会导致文件被隔离），应用四个 `ITERATE_SANDBOX_*` 覆盖但只暴露变量名、绝不暴露值；同一清单也驱动 `ih doctor` 升级后的 `sandbox` 检查。
- **本机环境规则工作台** — 引擎会从历史会话里抽取环境事实（SSH 主机、IP、数据路径、conda/Python 环境、API 端点……）并把渲染后的规则注入**每一次**系统提示词，但这份存储此前只是 `~/.iterate-harness/local_rules` 下一个没有文档的目录：一条错误事实（把版本号误认成 IP、来自另一个项目的路径）会悄悄影响此后每一次会话，而没有任何 CLI 或控制台能看见、导出、删除或清空它。`ih personalization list|show|remove|clear|export` 与 WebUI **本地规则**页（`g o`）共用同一份只读清单（`personalization/inventory.py`），回答「模型到底被告知了什么、来自哪里、怎么去掉」。`list` 显示事实、类型计数、注入字符数与存储问题（附可复制 remedy）；`--rules` 打印实际注入文本；`export` 导出与页面下载相同的 JSON/Markdown。删除与清空需要 `--yes` / `confirm=true`，会按剩余事实重建 `rules.md` 并写审计；损坏的 `facts.json` 作为问题报告（附恢复路径），不会中断会话收尾；只读操作绝不创建存储目录。
- **生命周期钩子可观测与试跑** — 引擎从 `settings.hooks` 与已启用插件加载生命周期钩子并在工具调用/回合边界内联执行，但此前每次执行的结果都被丢弃：一个拒绝工具调用的钩子只表现为运行内的一次神秘拒绝，注册在拼错事件名下的钩子被加载器静默丢弃。`ih hooks list|log|test` 与 WebUI **生命周期钩子**页（`g h`）补上这条链路：清单列出每个已注册钩子（事件、类型、来源、匹配器、命令/提示/URL、超时、失败拦截），并静态标出**永远跑不起来**的配置（可执行文件缺失、URL 畸形、空提示）附可复制 remedy；台账分页读取 `.iterate/hook-journal.jsonl`——引擎为每个真正运行的钩子写下的精确记录——按事件/类型/结果筛选并导出 Markdown / CSV / JSON；`ih hooks test <事件>` 用引擎自己的执行器与合成载荷（`--tool-name` / `--prompt` / `--notification-type` / `--payload`）**当场**跑该事件的钩子，一个坏掉的 `block_on_failure` 门禁在运行前就被抓住，而不是在运行中。prompt/agent 钩子只有传 `--with-model` 才真正调用模型，否则明确标记 skipped；`--dry-run` 只报告会跑哪些、绝不执行；`--require-match` 把「这个事件没有任何钩子」变成 CI 失败。同一段也进入 `ih capabilities`，一个断链钩子配置在 CI（`--strict`）里就在运行前失败。
- **权限策略与预演** — 分层策略（模式、显式工具允许/拒绝列表、路径与命令规则、内置敏感路径边界、iterate `protected_paths` / `risk_areas` / `forbidden_fix_patterns`）此前只能作为一次真实工具调用的**结果**被观察到：「这条会不会被允许」意味着真的跑 agent 然后看一次调用停下来。`ih permissions show` 与 WebUI **权限**页（`g x`）投影引擎**实际执行**的合并策略（边界合并在内），`ih permissions check` / 页面预演表单用引擎**自己**的检查器跑一次假想调用——同一套路径/命令/内容归一化，因此判定与真实运行一致。`--json` 供脚本使用；退出码面向 CI（0 允许 / 2 需确认 / 1 拒绝或非法输入）；`--strict` / `--mode` 让 CI 在运行前就能断言「这条命令在这个模式下被拦截」。永远不会生效的规则（空模式、允许/拒绝冲突、非法正则、iterate 边界停用）会带可复制 remedy 报告，而不是一行无声的日志——同一检查现在也进入 `ih doctor`（`permission_policy`）。页面只读：不写设置、不执行工具、不联系提供商。
- **防御守卫可观测与手动验证** — code 模式会在每次改动前快照、改动后重跑项目不变式，不通过就静默回滚；但此前这个判定只作为运行内的一条工具错误存在，运行滚过去就消失，操作者无法回答「守卫到底会不会检查、检查什么、为什么那次编辑被回滚」。`ih defense show|journal|check` 与 WebUI **防御守卫**页（`g f`）补上这条链路。`show` 用内核**自己的**解析规则算出实际生效的守卫——`invariants`、pre-v3.0 的 `validation.commands` 回退、显式 `invariants: {}` 停用、空模块列表剔除——把永远跑不起来的条目（配置命令含 shell 元字符、空 `ensure`）连同可复制 remedy 报出来，并从 decision log 重建 `record_assumption` 的声明/成立/证伪结果；`--json` 与 `GET /api/v1/defense` 同形，`--strict` 在守卫实际上保护不了任何东西时让 CI 失败。`journal` 读取 `.iterate/defense-journal.jsonl`——内核在每次不变量判定、回滚（包括工具自身失败）与零检查 `unmeasured` 时写下的精确台账——按 kind/outcome/tool 筛选、最新在前分页，并可导出 table / Markdown / CSV / JSON。`check` 不用开一轮 agent 就能跑同一套检查，真实运行会追加一条 `manual-check` 判定（包括 `unmeasured`，因为「一个检查都没跑」正是要暴露的问题），退出码 0 全通过 / 1 有失败或被拒绝项 / 2 没有可运行的检查；`--dry-run` 绝不执行也绝不记录。页面只读地镜像全部信息：不跑检查命令、不调用模型、不写配置。同一份清单也进入 `ih doctor` 新增的 `defense_guard` 检查。

### WebUI 管理台

`ih web serve` 启动仅监听回环地址的管理台（`--project <root>` 固定项目，服务器上用 `--no-browser`）。页面：仪表盘、迭代详情、趋势、**运行对比**、**判定闸**、**定时任务**、**能力清单**、**技能**、**插件**、**外观与输入**、**Provider 与认证**、**会话与恢复**、**团队协作**、**沙箱**、**MCP 服务**、**本地规则**、**验证**、**自检**、**审计**、**记忆**、**生命周期钩子**、**权限**、**防御守卫**、工作区、**团队**、检查点、预算与限流、配置、报告。**趋势**页（快捷键 `g t`）渲染与 `ih iterate trend` 相同的逐轮新增/修复/回归历史与顽固/未解决 finding，并随新决策条目实时更新——不盯终端也能判断这一轮到底有没有收敛；它还能把当前窗口导出成可直接贴进 PR / 周报的 Markdown、每次运行一行的 CSV，或与页面完全一致的 JSON。**运行对比**页（快捷键 `g v`）用两个下拉框任选两次已完成运行，按严重度排序列出真正新增、消失、回归或保持不变的 finding——与 `ih iterate diff` 同一套分类，不必再把运行序号抄回终端。**团队**页（`g a`）显示服务进程此刻正在跑的每一个子代理——子进程 teammate、进程内 teammate 与 Shell 任务并排，带运行时长、输出体积和各自最后说的内容——也是唯一能在浏览器里停掉单个卡住子代理的入口（二次确认 + 服务端审计）；有子代理在跑时轮询刷新，名单安静下来就自动停止轮询。**判定闸**页（快捷键 `g j`）是 GlassPane 闸门的控制台一侧：最近一次配方闸回答、拒绝码与可执行的补救步骤、以及每一次发布过答案的轮次——点一行即可查看那一轮的判定、步骤与修复证据，也能一键复制与 `ih iterate gate` 逐字一致的原文。没有记录时页面明确显示「尚未记录」，并写明没有记录不等于通过，因此没问过的项目不会被看成通过的项目。**定时任务**页（快捷键 `g s`）是本机 cron 注册表的控制台视图：每个已登记计划的 cron 表达式、时区、每次读取时重算的下次运行时间与上次结果，调度器是否在跑（没在跑就明确写“不会自动执行”），以及最近执行历史（退出码、耗时、带上限的 stdout/stderr 尾部）。它也是不离开浏览器就能管理计划的地方：一个表单登记（或更新）针对某个项目目录的 quick-review 计划——cron 表达式、时区、模式、轮数上限、git ref 与超时；每一行计划带**启用/停用**（只暂停那一条，不动调度器与其它计划）与**删除**，都走本控制台统一的二次确认。把已有计划迁移到另一个目录前会先确认，一次误保存不会悄悄改写别人的计划。本页仍属于本机而不跟随项目根目录切换，但表单会显式记录计划针对的项目目录。**能力清单**页（快捷键 `g n`）是 `ih capabilities` 的控制台一侧：本项目实际加载的每个工具、斜杠命令、技能、插件与 MCP 服务器配置，支持类别筛选，以及跨名称、描述、路径与 schema 参数的自由搜索。问题优先的表格会列出每个加载失败或 MCP 配置错误，并给出可复制的修复方法——可执行文件缺失或 URL 畸形在页面就能看见，不必等一次真实运行把它变成失败调用。本页只读且无网络：不启动 MCP 服务器，也不调用模型或工具。

**MCP 服务**页（快捷键 `g q`）是上述静态清单的实时对照，也是 `ih mcp status` 的控制台一侧：服务器来自与真实运行相同的 settings + 插件合并，显示来源、传输方式、脱敏后的目标、是否配置认证以及状态徽标。打开页面不会启动任何进程——先展示静态检查，再由「探测全部」/「探测此服务」显式启动：服务器只启动一次、列出工具（必填/可选参数）与资源、随即关闭，全程受所选预算（5 / 15 / 60 秒）约束。失败与无效配置以最坏状态领起，给出精确问题与可复制 remedy；每个工具与资源也带等价的 `ih mcp call` / `ih mcp read` 命令。搜索覆盖名称、目标、工具、资源与错误，状态徽标可筛选已连接 / 连接失败 / 配置无效 / 未探测；单卡探测只合并该服务器的结果，列表其余部分保持可见。页面不写设置，也不调用模型。**验证**页（快捷键 `g l`）是 `ih iterate validate` 的控制台一侧：按配置分组列出精确匹配的可信命令，支持筛选与逐次超时；运行前二次确认，运行后在页面显示 stdout/stderr（带上限的尾部），输出被截断时明确标注而不是假装完整；未被信任的命令显示为「已拒绝」并给出补救，而不是伪装成测试失败，每次尝试都写入审计日志。服务端同一时间只允许一个验证运行，第二个请求会返回正在跑的命令，两个标签页无法对同一工作区并发构建。页面不会变成远程 shell：只有 `validation.commands` 中已列出的命令可以运行。

**技能**页（快捷键 `g y`）是 `ih skills` 的控制台一侧，也是本项目技能解析的唯一直观视图：按加载器层序列出每份技能的命令、来源、调用方式（`/命令`、仅模型、仅手动）、描述与字符数，并可切换是否显示被完全覆盖的定义。顶部卡片先给结论——有损坏文件、名称冲突、被覆盖或不可达技能时以警告色调领起，干净时显示「就绪」。页面同时列出每个查找键的冲突（谁赢了、谁被覆盖、各自路径）、frontmatter/编码问题与不可达技能，每条都带可复制的修复方法；点「内容」在同页查看解析后的元数据与 SKILL.md 全文（有上限）。本页只读：不执行技能、不调用模型，也不在项目里创建任何目录。

**插件**页（快捷键 `g e`）是 `ih plugins` 的控制台一侧：列出每个已发现插件的来源（用户 / 项目 / 额外目录）、安装目录、版本，以及它被启用或停用的**原因**——包括运行时因 `allow_project_plugins=false` 而忽略的项目插件，这是其它任何界面都解释不了的。每行展开它贡献的技能、命令、agent、工具、钩子与 MCP 服务器，并单独标出覆盖内置或用户定义的插件技能（这是合法的覆盖，但会悄悄改变评审行为）。无效的 `plugin.json`、看起来像插件却没有 manifest 的目录、不可读的 `SKILL.md`、损坏的钩子/MCP JSON 与重复的 manifest 名称都会给出可复制修复方法，顶部以最坏状态领起。页面可为本地插件复制精确的 `ih plugins install <路径>` 命令；删除按钮只删除用户安装的插件（走控制台统一的二次确认与审计），项目插件在该页显示为不可删除。只读界面绝不会创建 `~/.iterate-harness/plugins`。

**外观与输入**页（快捷键 `g i`）是 `ih appearance` 的控制台一侧，也是把主题、输出样式、按键与语音开关放在一起查看和修改的唯一位置。主题卡片直接渲染真实配色（自定义主题在选择前就能认出来），输出样式显示来源与字符数，按键表列出每个动作、对应按键以及哪个终端会执行它——只在 Textual 生效的动作会被明确标注，而不是在 React 里静默无效。问题优先展示：主题 JSON 损坏、文件名与主题名不一致、样式为空、按键动作未知、按键被界面保留、当前主题已不存在、缺少 STT 却开启了语音，每条都带可复制修复方法。所有切换都走与 CLI 相同的校验写入（未知主题/样式/动作与不可能按键会被拒绝），只是打开页面绝不会创建主题/样式目录。

**Provider 与认证**页（快捷键 `g ;`）是 `ih provider status|validate` 的控制台一侧，只读呈现当前 profile、环境变量覆盖后实际生效的模型/provider/API 格式/base URL（只显示生效的变量名），以及凭证来自 `env`、凭证文件、系统 keyring、本地端点还是 `settings.json`——`missing` / `unreadable` / `invalid` 状态绝不会伪装成绿色可用。每个合并后的 profile 列出一次，标出来源（内置 / 自定义 / 覆盖内置 / 旧版导入）、生效模型与 URL、凭证槽与命名空间；带凭证槽的 profile 不再因为存在 provider 级密钥就显示为已配置。问题优先展示且每条都带可复制修复方法：非法 `auth_source`、API 格式、base URL、允许模型、上下文窗口或自动压缩阈值，重复凭证槽，当前 profile 缺失或无效，凭证文件损坏或权限过宽，旧版明文存储与无法解密的条目。页面绝不回显密钥、不写设置或凭证、不迁移明文，也绝不会因为被打开而创建配置目录。

**会话与恢复**页（快捷键 `g ,`）是 `ih sessions` 的控制台一侧：顶部卡片汇总会话快照、最近会话、检查点、恢复入口、上次运行与问题计数，并以最坏状态领起。恢复面板给出继续中断 iterate 运行（`ih iterate resume --run`）或恢复某个会话（`ih iterate resume --session <id>`）的精确命令并可一键复制；问题列表把错误排在警告之前，每条都带可复制修复方法。会话表支持自由搜索与 全部 / 可恢复 / 有问题 / 最新 筛选，点开一行即可查看详情（角色、工具调用/结果、图片、iterate 状态摘要、有上限的消息预览、恢复与查看命令）。删除走控制台统一的二次确认并写入 `sessions.remove` 审计；服务端对未知 ID 返回 404 并附近似建议、非法 ID 返回 422、缺少确认返回 422、符号链接或非普通文件返回 409 并拒绝删除。只是打开页面绝不会创建会话目录、数据目录或项目里的 `.iterate/`。

**团队协作**页（快捷键 `g .`）是 `ih teams` 的控制台一侧：摘要卡片以最坏严重度领起，汇总团队总数/有效/损坏、成员、运行中/空闲/已停止、待审批/已处理权限请求、未读/已读消息与问题计数。问题优先列表按 error → warning → info 排序，每条都带可复制修复方法。团队表支持自由搜索与 全部 / 有问题 / 运行中 / 待审批 筛选，点开一行打开详情面板：lead、成员、团队与成员允许路径、待审批与已处理权限请求、收件箱预览（最多 5 条未读，新到旧）、该团队问题，以及可复制的查看/校验/删除命令。删除走控制台统一的二次确认并写入 `teams.remove` 审计；服务端对未知团队返回 404 并附近似建议、非法名称 422、缺少确认 422、符号链接/非目录团队或仍有运行中后台任务归属该团队返回 409。只读打开绝不会创建 `~/.iterate-harness/teams` 或任何数据目录。

**沙箱**页（快捷键 `g z`）是 `ih sandbox` 的控制台一侧：顶部卡片先给出状态徽标、当前后端、可用后端、问题计数、环境变量覆盖名与 Docker 会话，随后问题优先列出无效后端、Docker 忽略域名规则、allow/deny 路径冲突与非法 Docker 限制，每条都带可复制修复方法。后端表分别展示 `srt` 与 Docker 的可用性、探测状态（已探测 / 未探测）、原因、安装提示与 remedy；可关闭「探测 Docker 守护进程」，此时不运行 `docker info`，状态如实显示未知而不是健康。路径边界预演接收路径与读取/写入模式（带「读取项目源码」「读取 .env」「写入项目外路径」一键示例），按当前配置回答允许/拒绝，给出命中规则、解析后路径、拒绝优先原因、Docker 执行说明，以及可复制的等价 `ih sandbox check` 命令——全程不读写目标路径、不改设置、不启动 shell；Docker `extra_env` 值永不显示（只列键名），只是打开页面也绝不会创建配置目录。

**本地规则**页（快捷键 `g o`）是 `ih personalization` 的控制台一侧：引擎从历史会话自动学习、并注入每次系统提示词的环境事实，逐条显示类型/标签/值/置信度，附类型计数、注入字符数与搜索/类型筛选。页面以最坏状态领起——`facts.json` 损坏、`rules.md` 不是普通文件、或 `rules.md` 与事实不一致（注入的是旧内容）——每条问题都带可复制的修复方法。实际注入的文本就在页面上，可一键复制；整份清单可下载为 JSON 或 Markdown。删除单条或清空全部事实走控制台统一的二次确认，删除后按剩余事实重建 `rules.md`，并写入审计台账。页面在你明确删除之前始终只读：只是打开它绝不会创建存储目录，损坏的存储会被解释清楚而不是让页面崩溃。

**仪表盘**同时是「另一个终端里启动的无头运行」的控制面板：当 `.iterate/run-control.json` 指向一个仍然存活的运行时，**外部运行控制**面板显示它的 pid、已运行时长、当前轮次、排队命令与最近 checkpoint，并提供督促 / 暂停 / 停止 / 清空排队——走的是与 `ih iterate control` 完全相同的磁盘通道（停止与清空需要二次确认；暂停/停止在下一轮边界生效并保留 checkpoint，可 `ih iterate resume --run` 续跑）。若运行租约被另一个 TUI/WebUI 持有，面板会明确写出「不可控制」，而不是摆出一排收不到命令的按钮；上一次运行留下的残留状态也会如实标注为「残留状态」。

**自检**页（快捷键 `g k`）是 `ih doctor` 的控制台一侧：确定性的、无网络的机器就绪度报告——解释器下限、包导入、配置解析、活动 profile 凭证是否存在（绝不泄露密钥本身）、数据目录可写性、项目/git 状态、iterate 配置与受信校验命令、运行锁状态、Docker 沙箱可用性与 pre-commit 钩子——每项都带可复制的 remedy。本页只读，标题以最差状态领起，坏掉的机器不会被一长串绿色检查淹没。**审计**页（快捷键 `g u`）是控制台审计日志的读取侧：每一次写操作——配置保存、检查点恢复/清除、计划登记/启停/删除、分诊决定、子代理停止、工作区移除与运行控制——都带时间、操作、目标与参数摘要；可按操作前缀（下拉框）、目标子串与起始时间筛选，最新在前分页并诚实显示「显示 m / n 条」，还可把筛选窗口导出为 Markdown / CSV / JSON。本页只读，「谁改了什么、何时」不再需要开终端——且与 `ih audit` 共用同一份读取器，CLI 与页面不会各说各话。**记忆**页（快捷键 `g m`）是 `ih memory` 的控制台一侧：引擎注入每次运行提示词的项目记忆库，带每文件大小、修改时间与描述，引擎自己的相关度搜索（按排名排列，因此「这个主题会浮出哪些记忆」按提示词真实回答的方式回答），以及一个**注入预览**——输入任务文本，渲染运行时提示词将注入的精确记忆段落，由同一条代码路径生成，因此不会漂移，并点名任何被每文件字符预算截断的记忆。它还把 `MEMORY.md` 的失效链接（索引指向已不存在的文件）列为可修复问题，而不是让模型去追一个不存在的文件。操作者在控制台合理需要的两个写操作——新增/覆盖与删除——就在页面上，与其它写操作一样走二次确认与审计；覆盖已存在文件需要显式勾选，一次误保存不会悄悄替换已记住的上下文。只读面绝不创建记忆目录：空项目显示「尚未创建」，而不是因为有人看了一眼就写盘。**生命周期钩子**页（快捷键 `g h`）是 `ih hooks` 的控制台一侧：引擎从 `settings.hooks` 与已启用插件加载的每个生命周期钩子，按事件分组列出类型、来源、匹配器、命令/提示/URL、超时、失败拦截与**检查**徽章（可执行文件缺失、URL 畸形、空提示会当场点名，而不是留到运行中才失败），加上引擎为每个真正运行的钩子写下的执行台账——按事件/类型/结果筛选、最新在前分页，并可导出 Markdown / CSV / JSON。每个事件分组都有「复制试运行命令」，给出该事件载荷字段（工具名 / 提示 / 通知类型）对应的精确 `ih hooks test <事件> …` 命令，因此「这个钩子会不会通过」在提交一整轮运行之前就能回答。注册在拼错事件名下的钩子（加载器静默丢弃）作为带可复制 remedy 的问题报告，而不是被隐藏。本页仍只读且无网络：不启动任何钩子命令或模型（复制出的命令由你在终端自行执行）。**权限**页（快捷键 `g x`）是 `ih permissions` 的控制台一侧：引擎实际执行的合并策略（模式、允许/拒绝工具列表、路径与命令规则、内置敏感路径集合、iterate `protected_paths` / `risk_areas` / `forbidden_fix_patterns`）连同计数，以及一个**策略预演**表单——回答「这条调用会直接执行、停下来问我，还是被拒绝，以及为什么」，走的是引擎自己的检查器。一键示例（读 `.env`、改写源码、写入风险区、执行 shell 命令、读文档）逐条覆盖不同边界；判定是徽章（允许 / 需确认 / 拒绝）附精确原因与可复制的 `ih permissions check …` 等价命令；永远不会生效的规则带可复制 remedy 列出，而不是一行无声的日志。页面只读：不写设置、不执行工具、不联系提供商，并显示项目与读取时间，让操作者知道策略来自哪份配置。

**防御守卫**页（快捷键 `g f`）是 `ih defense` 的控制台一侧：code 模式实际会执行的守卫——解析出的来源（`invariants` / `validation.commands` 回退 / 显式停用 / 未配置）、检查数、`ensure` 条目与逐模块命令列表——以及会让每次编辑都被回滚的配置问题（被拒绝的命令、空守卫）附可复制 remedy、agent 声明/成立/证伪的假设、以及 `.iterate/defense-journal.jsonl` 里 append-only 的回滚台账（按 kind/outcome/tool 筛选、最新在前分页、可导出 Markdown / CSV / JSON）。页面同时给出与 `ih defense check` 逐字一致的复制命令，让你在终端跑同一套门禁。页面只读：不执行检查命令、不调用模型、不写配置。

启动对话框在允许开跑前会先做一次**只读启动前检查**。过去只有在点下「启动」之后才会发现环境问题——已有运行、另一个前端持有运行租约、git ref 非法、工作区干净却勾了「仅审查变更文件」、没有可续跑的检查点、缺少模型凭证——全部表现为一个含糊的 400/409。现在只要模式 / 范围 / ref / 权限姿态发生变化，对话框就调用 `GET /api/v1/preflight`：每个关注点是一条结构化检查，带明确状态（就绪 / 注意 / 阻塞）、说明行，以及任何未就绪项的**可复制补救方法**；阻塞项会禁用「启动」并把按钮改成「存在阻塞项」，提醒项则只作提示。该探针复用真实启动路径完全相同的引擎助手（`git_scope`、`last_state`、`settings`），因此预览不会与点下「启动」后的实际行为漂移，并且绝不写入项目。

**报告**页现在不只列出产物，还能**按需生成**。该页过去是只读下载：`report.html` / `replay.html` / `report.csv` 只有某个 CLI 命令已经写过才会出现，所以在最近一次运行早于该命令的项目里打开页面只会看到空列表。新的**生成报告**面板调用 `POST /api/v1/reports/generate`，传 `html` / `replay` / `csv` 之一；路由用与 CLI 相同的渲染器针对当前决策日志生成，把规范文件名写入 `.iterate/`，并返回新条目让列表刷新并在原地预览。写入会覆盖同名产物，因此沿用控制台统一的 `confirm=true` 二次确认并记入审计台账；决策日志为空时明确提示「先完成一次 review/run」，而不是产出空文件。

### 成本、资源与门禁

- **成本透明** — token 用量按内置价格表换算为每轮/累计 USD（可按模型覆盖）。
- **token 预算强制** — `token_budget` 在引擎层封顶整轮运行（超限硬停并转入收尾报告）；`iterate_review(operation="aggregate", dimension_usage=…, dimension_usage_io=…)` 审计各维度用量，把 reviewer 上报的累计 token 回传引擎成本表——上报 input/output 拆分的维度按精确单价计费、仅上报总量的按混合价估算——下一轮自动跳过已超限维度。
- **per-dimension 资源** — `iterate.config.yaml` 的 `dimension_resources` 支持按维度设置 `model` / `concurrency`（1–8）/ `token_budget`——security 用强模型、style-tests 用快模型；评审计划会携带到每次 reviewer 派发。
- **阈值门禁** — `thresholds.max_critical` / `max_high` / `max_medium` / `max_low`（全局或按维度）封顶最终报告中的发现数量——违规即把结论翻转为 `needs_revision`，并让 `ih iterate report` 退出码失败（`threshold gate: FAIL`）。
- **CLI 校验执行器** — `ih iterate validate --list` 列出 `validation.commands` 可信命令清单（分组、`--json`、畸形条目问题），`ih iterate validate "<command>" [--timeout-ms N] [--json]` 精确匹配后一次性运行，输出 `allowed` / `reject_reason` / `exit_code`——适合在 CI 里编排防御式 pre/post-check，与工具层共用同一执行器。执行期间持续限流捕获输出（再吵的构建也不会撑爆内存），超时会杀掉整个进程组，派生的测试进程不会活过这次调用。WebUI **验证**页（`g l`）是同一份清单与执行器的控制台一侧。
- **会话列表** — `ih iterate sessions` 列出已存会话（summary / model / 时间戳 / 消息数，`--limit` / `--json`），再用 `ih iterate resume --session <id>` 精确续接——不必记住上次跑的是哪次。
- **评审模板** — `review` / `run` 支持 `--template`：在 `standard`（默认）、`strict`（保守、安全优先）与 `quick`（只看影响面）三种评审提示词模板间切换。

### Onboarding、安全与配置

- **检测式 init** — `ih iterate init` 探测项目标记文件（package.json / pyproject / go.mod / Cargo.toml / …），基于真实证据推断测试命令，推荐评审维度（前端依赖解锁 `frontend-backend` / `ui-ux`），预览 yaml 并确认后才写入；TUI 内 `/iterate init` 同效。
- **模型驱动 onboarding** — `ih iterate onboard` 串联凭证门禁 → 检测证据 → 模型扫描 → `ITERATE.md` 知识库（AI/用户分区标记）+ manifest 指纹；`refresh` 重采指纹、`reonboard` 保留手写区重扫；每次 kickoff 注入知识库并检测漂移——产物与 skill 生态字节兼容。TUI onboard 的指纹会在下一次 review/run 自动补录，无需手动 `refresh`。
- **个性化向导** — `ih iterate personalize` 走完 skill 同款 9 类（禁区、风险区、已知意图、维度定制、修复优先级、禁止修复方式、注意点、代码约定、补充验证命令）：结构化规则写入 `iterate.config.yaml`（禁区同时由内核权限层强制拦截），自由文本写入 `ITERATE.md` 用户区，每次 kickoff 附带约束；补充命令先过严格白名单再合并进 `validation.commands`。
- **安全边界代码化** — 设置中的 `protected_paths` 与 `forbidden_fix_patterns` 自动装配进权限层（deny 路径规则 + 写载荷正则）；验证命令走精确匹配白名单。
- **pre-commit 钩子** — `ih iterate hook install` 写入带标记的托管 `.git/hooks/pre-commit`：提交前跑 1 轮 changed-only 评审并按 `--fail-on` 严重度门禁；拒绝覆盖第三方钩子，可用 `ITERATE_SKIP_HOOK=1` / `--no-verify` 跳过。
- **维度 doctor** — `ih iterate doctor` 一条命令检查整个维度体系：内置 canonical 定义 vs harness 内部常量 vs 你的 `iterate.config.yaml`（未知维度键、惰性的资源/门禁条目、超出启用集的个性化引用）；发现漂移退出码 1，可直接做 CI 门禁。
- **定时评审时区** — `ih iterate schedule add "0 9 * * 1-5" --timezone Asia/Shanghai` 按本地时区解释 cron（存储为 UTC 标准化时间），"每天 9 点"就是你所在地的 9 点。

### 记录与双模式

- **决策日志** — append-only `.iterate/decision-log.jsonl`：每轮、每次修复、验证与分诊决策全部落盘。
- **项目知识** — `ITERATE.md` 项目知识 + 按项目隔离的 9 类结构化个性化数据。
- **双模式架构** — `task_mode`（`code` / `iterate`）与 `permission_mode` 正交：`iterate` 保留 1.x 审查/修复闭环，`code` 为通用编程 agent 模式、叠加防御式内核——CLI 用 `--task-mode`，TUI 按 Tab。
- **防御式内核（code 模式）** — 原子事务（快照 → 失败自动回滚）、不变量守护（`invariants.ensure` + `invariants.commands`，无段时回退 `validation.commands`；命令精确匹配、拒绝 shell 元字符）与假设审计（`record_assumption` → 决策日志）——全部由代码机械强制。
- **worker 防御内核继承** — `--task-mode` 经 CLI → AppState → `agent_tool` → subprocess backend 全链路穿透（设计 §20.5）：code 模式子代理以同一防御式内核运行。

## 🔧 七个 iterate 工具

- `iterate_config` — 生效配置（默认值 + `iterate.config.yaml` 覆盖）
- `iterate_validate` — 运行预配置验证命令（仅精确匹配）
- `iterate_review` — 确定性引擎：plan / aggregate / meta-review
- `iterate_decision_log` — append-only 决策日志
- `record_assumption` — 声明 / 验证一条假设，写入决策日志（code 模式审计轨迹）
- `iterate_context` — SKILL.md / ITERATE.md / 个性化上下文
- `iterate_triage` — 交互式 y/n/a findings 分诊，`a` 持久化 known_intentional

`/iterate` 斜杠命令与内置 `iterate` skill 提供同样闭环的不同入口——不带参数执行 `/iterate`
打印这个项目的当前状态，而不认识的子命令会打印当前清单（status、config、onboard、personalize、
review、run、resume、log、trend、diff、gate、glasspane-ledger、report、init、doctor、dimensions、
validate）。

## 🔬 与 GlassPane 的双向集成

被审的代码是图形界面应用时，"测试过了"说明不了界面到底变没变。
[GlassPane](https://github.com/jingzhao-l/GlassPane) 在 macOS 上回答这个问题，本 harness 是它在
审查这一侧的对应物。这个交换是**双向的**——量到的证据进来，过闸的判定出去——而且两个方向上传的
都是**可核验的记录**而不是文字，走的是同一份发布出去的契约层（`iterate-kernel`）。

**从 GlassPane 进到回路里：**

- **证据落进哈希链账本。** 回证据包的那次调用是 `gp_last_evidence`——其余 `gp_*` 不回证据包，这正是
  在它们身上声明的维度会被一直报成"没验过"的原因——围着它的那一侧为每条从包里记下的决定追加一条
  哈希链账本条目。`fix_proof` 用内核的链校验器读这样一条链——本项目的 `.iterate/decision-log.jsonl`，
  或 GlassPane 自己那本，一次性用 `ih iterate glasspane-ledger <绝对路径>`（session 里
  `/iterate glasspane-ledger <路径>`）记下来。链接只可能在整链验通之后落笔，并钉住链的首条：被
  **替换**而不是被延长的账本因此不再够格。断链会被拒绝并说清断在第几行——"这条主张可不可验"这个问题
  没有宽松回退可读。
- **审查维度跟着调用走。** 这次运行的计划发布在 `.iterate/run-plan.json`——本项目写的是这个文件，
  `GLASSPANE_RUN_PLAN` 是操作者把计划放到别处时的显式交接——接受 `dimension` 的那些验证调用把维度
  声明带上，被记成见证的是**你调的那一面**回显的东西：`dimension` 这个词在请求发出前就被剥掉了，
  引擎从头到尾不看见它，所以那行回显是壳或 fork 自己写的，不是引擎的主张。
  同一个 operationId 已经在一个维度下有见证、却要按另一个维度记决定，会被拒
  （`KERNEL_E_DIMENSION_CONTEST`），而不是留下两份互相矛盾的记录——而且回路自己的维度账会把"没验过
  的维度"报成没验过。
- **复核失败是去重验，不是回去猜。** 一轮 invariant 复核失败时，回路通过宿主的 MCP 通道发出由内核
  构造的重验请求。它真正构造的调用是每个已记录操作一条 `gp_last_evidence` 加一条 `gp_diagnose`；
  决定"允许问什么"的那张名单是只读那五个（`gp_probe_status` / `gp_observe` / `gp_diagnose` /
  `gp_last_evidence` / `gp_recent_reports`），回包逐 content item 分类。请求只从**失败**的报告里生成
  ——判定通过的轮次什么都不发，并且说清它为什么什么都没发。
- **修复要过闸，不代理自称。** 一份修复配方要推进之前，回路读三件实测：本轮的 invariant 判定、项目的
  配方（工具面项目注册表里的 `recipeConfigPath`，或 `GLASSPANE_RECIPE`），以及一条链可验、按
  operationId 记着通过结果的账本行。缺任何一件或判定是"未量到"都具名拒绝（`RECIPE_GATE_E_*`）。答案
  落进本项目的账本——发出去的那一轮落，判定通过、因此什么都没发的轮次也落——两扇门都读得回来：
  session 里 `/iterate gate`，终端里 `ih iterate gate`，WebUI 里是「判定闸」页（`g j`）。而契约拒绝这条分支一个字节都不写，因为一个
  从未做成的决定不该变成一条审计记录。

**从回路回到 GlassPane：**

- **一份两边都读得到的闸答案。** 判定是一条账本行，不是一条消息。终端里的 `ih iterate gate` 与
  session 里的 `/iterate gate` 读的是同一条记录——发出去的那一轮读得到，判定通过、因此什么都没发的
  那一轮也读得到——而"被契约拒绝"与"没做成决定"仍然分得开：只有后者一个字节都不留。
- **GlassPane 自己的仓库就跑在这条回路上。** GlassPane 仓库里的 `ITERATE.md` 与
  `iterate.config.yaml` 是这个生态的 onboarding 产物，所以在那里跑一次 `/iterate`，是拿它 CI 强制的
  同一批验证命令来审引擎与 MCP 层——2026-09-22 实测：`iterate doctor` 18 项全部通过、
  `iterate fingerprint` 无漂移。

分工正是这件事的重点：应用做了什么由 GlassPane 判，一轮可不可以把那件事当成已验证由本 harness 判，
谁都不替对方判证据。那道闸只报与拦——它不执行配方，两边都没有配方执行器；进度指针由真正动手修的
那一侧写进账本。

反方向的交换——账本格式、`gp_*` 转录记了什么、压缩时锚点怎么留住——写在 GlassPane Harness 的 README 里
（[与 iterate-harness 的双向集成](https://github.com/jingzhao-l/glasspane-harness/blob/main/README.zh-CN.md#与-iterate-harness-的双向集成)），
引擎自己那一侧写在
[GlassPane 的双向集成一节](https://github.com/jingzhao-l/GlassPane/blob/main/README.zh-CN.md#与审查回路的双向集成)。

## 🧭 架构

```
src/iterate_harness/
├── iterate/            # 语义层（TS skill 的 Python 移植）
│   ├── review.py       # 去重 / known_intentional 过滤 / severity 排序 / 收敛
│   ├── meta_review.py  # 6 项报告一致性审计
│   ├── config_loader.py# Master + Overrides 合并
│   ├── validate.py     # 精确匹配验证执行器
│   ├── decision_log.py # append-only JSONL
│   ├── loop_policy.py  # 引擎级收敛强制 + 成本计量
│   ├── personalization.py # 9 类按项目存储
│   ├── worktree_flow.py# git 隔离：enter/commit/exit + 回滚
│   └── prompts.py      # canonical dry-run/normal 循环模板
├── defensive/          # code 模式防御式内核（设计 §20.3.2）
│   ├── kernel.py       # 每查询协调器：快照 → 后检 → commit/rollback
│   ├── transaction.py  # 原子文件事务缓冲
│   ├── invariants.py   # ensure 断言 + 精确匹配命令守护
│   └── assumptions.py  # 假设审计轨迹 → 决策日志
├── engine/             # 内核 agent loop（上游 + iterate 控制块）
├── permissions/        # 权限检查 + iterate 自动装配（protected_paths…）
├── appearance/         # 只读主题/样式/按键/语音清单 + 写入
├── auth/
│   └── inventory.py    # 只读 Provider/认证工作台 + 校验
├── sessions/
│   ├── inventory.py    # 只读快照/checkpoint 工作台 + 恢复命令
│   └── store.py        # 安全删除会话（校验 ID，仅普通文件）
├── swarm/
│   ├── teams_inventory.py  # 只读团队/权限/收件箱工作台 + 校验
│   └── teams_store.py      # 安全删除团队（拦截运行中任务，拒绝符号链接）
├── sandbox/
│   ├── inventory.py    # 只读后端/策略工作台 + 路径边界预演
│   └── path_validator.py  # 运行时共享的路径边界规则
├── mcp/                # MCP 客户端 + settings/插件配置合并
│   └── inventory.py    # 实时探测、工具/资源，ih mcp + GET /api/v1/mcp
├── tools/iterate_tools.py  # 七个 iterate_* 工具
└── ui/                 # React TUI 后端宿主 + review_progress 协议
```

## 📦 安装与测试

任选一种安装方式：

- **npm（最简）**：`npm install -g iterate-harness` —— 轻量包装器，首次运行时把
  发布 tarball pip 安装进托管 venv（`~/.iterate-harness-npm`），版本与 npm 包同步
- **macOS / Linux / WSL**：`bash scripts/install.sh`（克隆 + venv + 可编辑
  安装，把 `ih` 与 `iterate-harness` 链入 `~/.local/bin`）
- **Windows (PowerShell)**：`scripts/install.ps1`
- **本地检出**：`bash scripts/install_dev.sh`
- 依赖 Python ≥ 3.10；Node.js ≥ 18 启用 React TUI（缺失时自动跳过，
  纯文本回退 UI 仍可用）

运行测试：

```bash
python -m pytest tests/test_iterate -q   # 语义层 + 内核集成
python -m pytest -q                      # 全量

# CI 上那颗进程看门狗，想故意把一次运行挂住时可以用：
ITERATE_TEST_WATCHDOG=420 python -m pytest -q
```

CI 不再把整套当**一个进程**跑。`scripts/split_suite.py` 把 `pytest --collect-only -q` 的输出切成
以完整测试模块为单位的桶（first-fit-decreasing），`Python tests` 这个 job 展开成
`python-version × bucket` 的矩阵——每桶小到**能结束**，而"结束"是它的日志存在的先决条件。
拆分不会悄悄少跑：脚本要求 pytest 自己打印的总数等于解析到的 node id 数；每桶跑前重新收集并用
`--expect-total` 对上计划里那一行的数字；桶数多于模块数是拒绝，而不是一条什么都不测的绿色 job。

四道上限由内到外嵌套，判据钉住这个次序：**一条用例**（`pyproject.toml` 里的 `timeout`）＜
**进程看门狗**（`ITERATE_TEST_WATCHDOG`，本机不设、CI 设 420 s）＜ **步骤预算**
（`PYTEST_HARD_STOP`）＜ **job 上限**。判据在 `tests/test_ci_workflow_shape.py`、
`tests/test_split_suite.py`、`tests/test_ci_suite_step_program.py`（用 stub 把 CI 那段 bash 当程序跑）
与 `tests/test_test_watchdog.py`（故意挂一条用例，证明看门狗会把它的名字打出来）。

有一条已关闭的缺陷值得写下名字，因为它对所有指向它的仪器都不可见。`bucket 06` 那两条腿过去让 runner
**结束不了那一步**——没日志、没 artifact、步骤内任何一张表都收不了它。判据不是再加仪器，而是把那一桶拆成
"一个模块一条腿"（`suite-bisect.yml`：只能手动派发，模块清单由 CI 自己的 plan 现算，不是手抄）：32 条腿里
31 条结束了，唯一没结束的是 `tests/test_services/test_cron_scheduler.py`，它也是唯一没留下日志的那条。
根因是一个信号打在"号"上而不是打在"进程"上。`_kill_process_group()` 无条件跑
`os.killpg(os.getpgid(pid), SIGKILL)`，而 `test_timeout_job` 递给它的 mock 进程 `pid.__index__()` 回 **1**
——Linux 上 `killpg(1, …)` 就是 `kill(-1, …)`，kill(2) 写明它是"发给调用者有权发给的每一个进程"，runner 的
Worker、步骤的 shell、actions 的 node 都在其中，且只要打中一个就返回 0，旧代码那句
`except PermissionError` 因此什么都接不到。另一半是 `read_pid()` 过去只问"这个号活着吗"，从不问"这个号
是不是写文件的那个进程"：本机实测，把一个从没见过这个 daemon 的活子进程写进 pid 文件，`stop_scheduler()`
先 SIGTERM 再 SIGKILL 把它打死（退出码 `-15`），随后还报这个 pid"扛住了 SIGKILL"——因为僵尸也答 signal 0；
同一个函数对**真** daemon 也返回 False，而那个 daemon 其实已退 0。现在的形状：pid 文件写"号 + 写它的进程
当时的命令行"，`read_pid()` 先验活（僵尸算已死）再验连续，比对取 argv 尾（解释器会在 exec 之后重写
argv[0]，这是量出来的；整行比对会拒绝一个从未变过的好凭证，第一版就是这么把 7 条原本绿的用例打红的），
`killpg` 只准打本任务用 `start_new_session` 自己造出来的组。修后 `Python tests` **12/12 绿**：`bucket 06`
现在打出 `pytest_exit=0 stopped=finished elapsed=38s`，日志末尾是 **518 passed, 5 skipped in 32.10s**，
并按规矩删掉自己的诊断 ref。哪一桶再结束不了，第一步是跑 `suite-bisect.yml`——被点名的模块才是能修的模块。

## 🚑 故障排查

### TLS / SSL 证书错误
**症状**：调用模型 API 时出现 `SSL: CERTIFICATE_VERIFY_FAILED` 或 `certificate verify failed`。

**成因与修复**：
1. **系统 CA 证书过旧**——运行 `pip install --upgrade certifi`，或更新操作系统证书。
2. **企业代理 / 中间人**——把 `REQUESTS_CA_BUNDLE` 或 `SSL_CERT_FILE` 环境变量设为你企业的 CA 证书。
3. **本地自签名端点**——若使用本地模型服务（ollama、lmstudio），在 provider profile 里设置 `auth_source: local`（对 localhost 关闭证书校验）。

### 认证 / API Key 错误
**症状**：调用模型 API 时出现 `401 Unauthorized` 或 `403 Forbidden`。

**成因与修复**：
1. **Key 缺失或过期**——运行 `ih provider use <profile>` 按交互提示重新输入 Key。
2. **认证源错误**——确认 provider profile 的 `auth_source` 与你的凭证槽位一致。用 `ih provider list` 检查，再用 `ih provider edit <name>` 更正。
3. **被限流**——见下方「限流 / 配额」章节。

### 限流 / 配额超限
**症状**：`429 Too Many Requests` 或配额耗尽错误。

**成因与修复**：
1. **每分钟请求过多**——在 harness 设置或 `iterate.config.yaml` 里设置 `max_turns_per_minute` 来节流。
2. **token 预算超限**——在 `iterate.config.yaml` 里设置 `token_budget` 或 `budget_usd` 封顶单轮开销。
3. **供应商账户配额**——查看供应商用量面板，必要时升级套餐。

### 断点 / 续跑失败
**症状**：`Resume` 找不到上次检查点，或检查点已过期。

**成因与修复**：
1. **检查点被清除**——一次成功运行会清除检查点；只有未完成/被打断的运行才持有有效检查点。
2. **残留 worktree**——若开了 `worktree_isolation: true`，此前异常退出可能残留过期 worktree，运行 `git worktree prune` 清理。
3. **人工改动**——如果你在 worktree 里手动改过文件，检查点可能失效，请重新开始一次运行。

### 供应商 / 模型不存在
**症状**：`model not found` 或 `unknown provider` 错误。

**成因与修复**：
1. **模型名拼写错误**——运行 `ih provider list` 查看可用供应商及其默认模型。
2. **自定义供应商配置错误**——运行 `ih provider edit <name>` 核对 `base_url`、`api_format`、`default_model` 字段。
3. **本地端点未启动**——对本地 / ollama 供应商，确认服务在运行：`curl http://localhost:11434/api/tags`。

## 📄 许可与免责声明

### 许可与致谢

MIT。iterate-harness 维护于
[jingzhao-l/iterate-harness](https://github.com/jingzhao-l/iterate-harness)。
iterate 语义层源自 [iterate-skill](https://github.com/jingzhao-l/iterate-skill)
项目。

### ⚠️ 免责声明

本项目按「现状」（AS IS）提供，不附带任何明示或暗示的担保，包括但不限于对适销性、特定用途适用性及不侵权性的担保。

**自动化的代码审查与修复存在固有风险。** normal 模式下产生的改动均由 AI 模型生成，可能引入缺陷、回归或非预期行为。在合并改动前，你应当：

- 在应用到主分支或推送前，逐条 review 每一处 diff。
- 确保项目处于 git 版本控制之下，并可随时回滚（`git restore`、revert 或从备份恢复）。
- 在每轮修复后运行项目自身的测试与构建检查。
- 切勿在密钥、凭证、`.env` 或任何不允许修改的文件上运行本项目；请在配置中设置 `protected_paths` 予以保护。

使用者需为本项目使用过程中所产生、修改或提交的代码负全部责任。使用本项目即表示你同意：维护者与贡献者不对因使用本项目而导致的任何损失、损害或法律后果承担责任。