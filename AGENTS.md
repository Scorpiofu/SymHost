# SymHost · AI 改装与二次开发说明书（AGENTS.md）

本文件专为 AI 编程智能体（Google Antigravity、Claude Code、OpenAI Codex CLI、Cursor 等）编写。当用户将本仓库（或任一子目录）拖入对话框并提出定制需求时，请先阅读本说明书，严格按下方架构边界修改，确保零回归、一次编译通过。

## 一、全仓模块地图与耦合边界

本仓库由四个**松耦合、可独立运行**的子系统组成，彼此仅通过标准本地文件或 HTTP JSON 通信：

1. `ai-town/` — 随身原生 iOS 客户端与桌面多机总控套件
   - `ios/`：原生 SwiftUI iOS 26+ 工程（`AITown.xcodeproj`，主包 `AITown` + 小组件扩展 `AITownWidget` + 共享层 `Shared/TownShared.swift`）。
   - `gateway/gate.mjs`：零第三方 npm 依赖的 Node.js 本地同步网关（默认 `:8886`），直连本机 Antigravity 守护进程，并提供本地视频审片仓、macOS 原生 TTS 语音兜底与内置 Token 统计采集（`gateway/usage/usage_collect.py`）。
   - `web-console/` + `fleet/`：Python 标准库桌面日光风总控台（默认 `:8880`）与跨平台硬件/端口探针（`:8800` / `:18801`），节点拓扑由 `config/hosts.json` 驱动（不配时自动监控当前本机）。

2. `agy-suite/` — 桌面三栏网页工作台与 macOS 无损汉化套件
   - `agy-web/`：零第三方 npm 依赖的 Node.js 跨平台反向代理与移动端 PWA 适配层（默认 `:8889`），主题样式位于 `public/themes/{default-light,obsidian-dark,warm-studio}.css`，注入控制器位于 `public/themes/theme-loader.js`，移动端抽屉手势位于 `public/mobile-adapt.js`。
   - `antigravity-zh/`：macOS 桌面端 CDP 实时中文翻译引擎（`engine/` + 词库 `dict/`）与原生 Swift 菜单栏应用（`menubar/AntigravityZH.swift`，打包脚本 `menubar/build.sh` 会将 `engine/` 与 `dict/` 封入 `.app/Contents/Resources/`）。

3. `palimpsest/` — 留白个人记忆检索库与日记平台
   - `chat-recall/`：**零外部依赖主推模块**。单文件 Python 标准库 SQLite FTS5 + CJK Bigram 毫秒级记忆检索引擎（`recall.py`），直扫本机 `~/.gemini/antigravity/brain`、`~/.claude/projects`、`~/.codex/sessions`、`~/.grok/agent-host-daemon/sessions`、`~/.cursor/projects/*/agent-transcripts` 与 Markdown 记忆目录。
   - `backend/` + `frontend/`：FastAPI + Next.js + PostgreSQL 17（`pgvector`）全功能归档与引文溯源日记阅读平台。

4. `ai-token-ledger/` — 全平台本地 Token 消耗与官方 API 等额账单核算
   - `collectors/`：纯 Python 标准库四源去重采集器（`antigravity.py`、`claude_code.py`、`codex_cli.py`、可选 `sub2api_pg.py` 与 `ssh_fleet.py`）。
   - `config/pricing.json`：各厂商模型官方单价表（USD / 1M Tokens）与汇率配置。
   - `ledger/`：9 维零差额平账引擎（`reconcile.py`）、苹果日光风曲线看板（`web_server.py`）与无头浏览器高清长图渲染器（`card_renderer.py`）。

## 二、三大高频魔改标准操作（AI 执行规范）

### 场景 1：把 iOS 客户端底部中间的「审片」Tab 替换为用户自己的专属业务板块（如：股票盯盘 / 论文精读 / 独立开发看板 / 自媒体选题库）
1. **保持底栏三栏骨架不动**：打开 `ai-town/ios/AITown/App/AITownApp.swift`，定位到底部 `TabView` 的第 2 个 Tab（当前挂载 `StudioView()`）。
2. **新建独立业务视图**：在 `ai-town/ios/AITown/Screens/` 下新建用户的业务视图（例如 `PortfolioBoardView.swift`，工程采用 `PBXFileSystemSynchronizedRootGroup`，放入目录即自动纳入编译，无需手改 `project.pbxproj`）。
3. **复用现有主题与网络层**：
   - 界面组件优先复用 `AITown/UI/Theme.swift` 与 `Kit.swift` 中的玻璃卡片与配色，保持与「工作台」「机房」视觉统一；
   - 如需在 Mac 端跑自定义 Python/Node 数据接口，可在 `ai-town/gateway/gate.mjs` 中新增 `/api/custom/<业务名>` 路由，并在 Swift 侧通过 `store.backend.get("/api/custom/...")` 直接带鉴权调用；
   - 如需像审片页一样一键把业务数据投递给 AI 处理，直接调用 `POST /api/agy-native/send` 发送结构化 Prompt 并切回第 1 个 Tab 即可。
4. **编译自检铁律**：改完后必须执行：
   ```bash
   xcodebuild -project ai-town/ios/AITown.xcodeproj -scheme AITown -destination 'generic/platform=iOS Simulator' CODE_SIGNING_ALLOWED=NO build
   ```
   确认输出 `** BUILD SUCCEEDED **` 后再交付用户。

### 场景 2：给三栏网页端（`agy-web`）或桌面看板定制全新视觉主题
1. 复制 `agy-suite/agy-web/public/themes/obsidian-dark.css` 为新主题文件（如 `nord-slate.css`），仅覆盖 CSS 语义变量与背景/边框色值，**严禁对聊天图片、视频或 Canvas 施加全局 `filter: invert()` 或改变色相的滤镜**。
2. 在 `agy-suite/agy-web/public/themes/theme-loader.js` 与 `server.js` 的 `VALID_THEMES` 数组中注册新主题键名与中文名称即可自动接入右下角胶囊、`Alt+Shift+T` 快捷键、移动端菜单与 `?theme=` 参数。

### 场景 3：为 `chat-recall` 或 `ai-token-ledger` 接入新的本地 AI 客户端（如 Cursor / Windsurf / Cline / Aider）
1. **记忆库扩展**：在 `palimpsest/chat-recall/recall.py` 中参照 `sync_claude_code()` 新增 `sync_<client>(conn)`，只提取用户原始提问与助手最终回复正文（剔除工具调用 JSON 与系统提示词包装），调用统一的入库函数生成 `cjk_index_text` 倒排索引。
2. **账单扩展**：在 `ai-token-ledger/collectors/` 下新增 `<client>.py` 返回标准 `CollectorResult`（`UsageEvent` 列表），并在 `config/pricing.json` 补充对应模型前缀单价，运行 `python3 -m unittest discover -s ai-token-ledger/tests -v` 确保 9 维平账断言全部通过。

## 三、给人类用户的三段「一键魔改 Prompt 模板」（可直接复制发给你的 AI）

- **模板 A（替换 iOS 中间业务板块）**：
  > 请先阅读仓库根目录的 `AGENTS.md`。帮我把 `ai-town` iOS 客户端底部中间的第二个 Tab 改成「我的 GitHub Star 与每日 ArXiv 论文精选看板」，在 `gateway/gate.mjs` 加一个轻量聚合接口，点某篇论文可以一键发送给第 1 个 Tab 的 AI 会话帮我深度拆解，改完跑通 `xcodebuild` 编译测试。

- **模板 B（定制全平台专属配色与工作台布局）**：
  > 请先阅读 `AGENTS.md`。帮我给 `agy-suite/agy-web` 新增一套适合深夜写代码的低对比度深灰护眼主题（使用思源黑体与等宽代码字体，不要荧光色），并把这套配色同步应用到 `ai-token-ledger` 的网页看板上。

- **模板 C（接入新工具对话记忆与费用统计）**：
  > 请先阅读 `AGENTS.md`。我平时除了用 Claude Code 和 Antigravity，还在本机用 `<你的工具名>`（日志目录在 `<路径>`），帮我在 `palimpsest/chat-recall` 和 `ai-token-ledger` 里加上对它的自动增量采集，并跑通单元测试。
