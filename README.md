# SymHost · 个人 AI 系统开源套件

这是一套运行在你自己电脑上的个人 AI 原生交互、长期记忆与算力账单底座。它不把工作流寄生在第三方聊天软件里，而是直接围绕你本机的 AI 编程与桌面环境（Google Antigravity、Claude Code、OpenAI Codex CLI、Grok Build / Cursor），把「电脑三栏工作台、随身原生手机客户端、跨会话长期记忆检索库、全平台 Token 账单统计」打通成一套闭环，并允许你直接把代码包拖给任何 AI 改成贴合你自己业务的形态。

![AI 小镇 iOS 26 原生液态玻璃随身客户端](./docs/assets/preview-ios-clean.png)

![我们的 AGY 桌面三栏网页工作台 · 三套主题实时切换](./docs/assets/preview-agy-themes-clean.png)

## 30 秒零安装快速体验

克隆仓库后无需预装数据库或第三方包，直接运行顶层一键向导（即使本机还没有任何 AI 聊天记录，也内置了一键示例演示模式）：

macOS / Linux：
```bash
git clone https://github.com/Mukicheung/SymHost.git && cd SymHost
chmod +x quickstart.sh && ./quickstart.sh
```

Windows PowerShell：
```powershell
git clone https://github.com/Mukicheung/SymHost.git; cd SymHost
powershell -ExecutionPolicy Bypass -File .\quickstart.ps1
```

---

## 全系统架构与模块分工

```mermaid
flowchart TD
    subgraph CLI["本机底层 AI 大脑（自由热切任意厂商）"]
        A1["Google Antigravity (Gemini 4 / Claude)"]
        A2["Claude Code CLI"]
        A3["OpenAI Codex CLI / 可选自定义网关"]
    end

    subgraph DATA["本地零依赖记忆与算力账单层（纯 Python 标准库）"]
        M1["palimpsest/chat-recall · 去噪提取原始对话与 SQLite FTS5 毫秒检索"]
        T1["ai-token-ledger · 四源精确去重与官方 API 等额账单曲线看板"]
    end

    subgraph GATE["本地交互网关层（零 npm 第三方依赖 Node.js）"]
        G1["agy-suite/agy-web (:8889) · 三栏网页工作台与三套主题"]
        G2["ai-town/gateway (:8886) + web-console (:8880) · 双端同步与本地视频审片仓"]
    end

    subgraph CLIENT["全平台终端交互层"]
        C1["Mac / Windows / Linux 桌面浏览器 (+ macOS 桌面无损实时汉化)"]
        C2["iPhone / iPad 原生 SwiftUI 客户端 (iOS 26 液态玻璃 + 灵动岛 + 小组件)"]
        C3["Android / 鸿蒙全屏独立 PWA 客户端 (边缘抽屉手势 + 触屏选区引用)"]
    end

    CLI --> M1
    CLI --> T1
    M1 -.->|"Agent 自动检索历史灵感"| CLI
    CLI <--> G1
    CLI <--> G2
    T1 --> G2
    G1 <--> C1
    G1 <--> C3
    G2 <--> C2
    G2 <--> C1
```

---

## 选型路线与跨平台支持边界（按需取用，无需全装）

95% 的个人用户只需运行**纯标准库、零数据库依赖**的前三项核心工具，几秒钟即可跑通：

- **Token 账单与算力统计（`ai-token-ledger/`）**
  - 依赖要求：Python 3.9+（仅用标准库，零 `pip install`）
  - 支持系统：macOS / Windows / Linux
  - 核心能力：自动扫描并去重本机 Antigravity、Claude Code、Codex CLI 会话，按官方 API 标价核算美元与人民币等额账单（9 维零差额平账校验），提供日光风生长曲线网页看板（空机支持 `--demo` 一键预览）与视网膜级分享长图导出。

![AI Token 账单与多厂商生长曲线看板](./docs/assets/preview-token-ledger-clean.png)

- **留白系统 · 轻量记忆检索库（`palimpsest/chat-recall/`，推荐首选）**
  - 依赖要求：Python 3.9+（仅用标准库内置 SQLite FTS5，无需安装 PostgreSQL）
  - 支持系统：macOS / Windows / Linux
  - 核心能力：自动剥离工具调用与系统标签噪音，将你的原始提问与 AI 核心回答以极小体积存入本地 SQLite FTS5 + CJK Bigram 索引库；开箱扫描 Antigravity、Claude Code、Codex 与 Grok Build / Cursor 本地会话，一键将记忆技能挂载进 Antigravity 与 Claude Code，并支持开启「新会话主动联想历史灵感」规则。
  - *进阶可选（`palimpsest/` 根目录完整平台）*：若你还需要带逐段引文溯源的每日第一人称 AI 日记阅读网站与跨月度知识回顾，可按 `palimpsest/README.md` 路线二部署完整的 FastAPI + Next.js + PostgreSQL 17（`pgvector`）平台（已内置网页端一键扫描开箱闭环与词法检索离线降级）。

- **我们的 AGY（`agy-suite/`）**
  - `agy-web/`（三栏网页工作台）：仅需 Node.js 18+（零 npm 第三方依赖），支持 **macOS / Windows PC / Linux**；自带完整中文界面汉化、原装极简浅色 / 曜石深色 / 暖砂创作者三套实时切换主题、局域网免密 + 外网随机强口令防爆破保护；**Android、鸿蒙与手机浏览器**访问时可直接「安装应用 / 添加到主屏幕」成为无地址栏的全屏独立 PWA 客户端。
  - `antigravity-zh/`（桌面客户端无损汉化）：支持 **macOS**（Swift 原生菜单栏应用 + CDP 实时 UI 汉化，不改官方 `.app` 任何字节，完整保留代码签名与自动更新，严格隔离代码块与对话正文）。

- **AI 小镇（`ai-town/`）**
  - `web-console/` 与 `fleet/`（桌面日光总控台与多机探针）：Python 3.9+ 标准库，支持 **macOS / Windows / Linux**，默认零配置自动识别当前本机硬件、服务与 Token 趋势，配置 `config/hosts.json` 即可扩展监控多台主机与 NAS。
  - `gateway/`（双向同步与本地审片网关）：Node.js 20+（零第三方 npm 依赖），一键联动 `:8880` 总控台、本机 Antigravity 实时双向对话、macOS 原生语音播报兜底，以及开箱即用的 `~/Movies/AITownReview` 本地视频逐帧打点审片与 Premiere 标记导出仓。
  - `ios/`（原生 iPhone / iPad 客户端）：基于 SwiftUI **iOS 26 原生液态玻璃 API** 构建，编译与装机需 **macOS + Xcode 26.0 及以上 + iOS 26.0 及以上真机或模拟器**（兼容个人免费 Apple ID 免付费签名，登录页内置「先看演示」离线体验模式）。

![AI 小镇桌面苹果日光亮色总控台](./docs/assets/preview-ai-town-console-clean.png)

---

## 分模块手动启动速查

*(Windows 用户在下方命令中将 `python3` 替换为 `python` 即可。)*

### 1. 查看本机 AI Token 账单与生长曲线
```bash
cd ai-token-ledger
python3 token_ledger.py summary --period all       # 终端查看账单（空机可加 --demo 预览）
python3 token_ledger.py web --port 8795            # 启动日光风交互曲线看板
```

### 2. 建立本地 Agent 长期记忆库并开启跨会话联想
```bash
cd palimpsest/chat-recall
./install.sh --schedule --install-skill --enable-proactive
python3 recall.py sync
python3 recall.py search "关键词"
```

### 3. 启动我们的 AGY 三栏网页工作台（含三套主题与移动端 PWA）
```bash
cd agy-suite/agy-web
./setup.sh            # Windows 请运行: node ops.mjs init
node server.js        # 默认监听 http://127.0.0.1:8889（未开桌面端也可先预览三套主题）
```

### 4. 启动 AI 小镇全栈总控与 iOS 客户端
```bash
cd ai-town
./configure.sh --bundle-id com.yourname.aitown -y   # 一键同步替换主包与小组件签名标识并生成强口令
./start.sh                                          # 一键拉起桌面总控台 (:8880) 与手机同步网关 (:8886)
```
随后用 Xcode 26+ 打开 `ai-town/ios/AITown.xcodeproj`，在 Signing 中选择你自己的个人 Apple ID 即可编译运行。

---

## 直接拖给 AI 改成你自己的系统（`AGENTS.md`）

本总仓及四个子模块根目录均内置了专门写给 AI 编程工具看的架构与改装说明书 **[AGENTS.md](./AGENTS.md)**（内含模块边界、如何三步把 iOS 中间业务 Tab 替换成你自己的行业面板、如何定制新主题色板、如何接入新 AI 客户端日志，以及 3 段可直接复制粘贴的魔改 Prompt 模板）。

下载或克隆代码后，直接把文件夹拖进 Antigravity、Claude Code 或 Cursor 对话框即可按你的日常业务自由重构。

---

## 子模块目录与独立分发包导航

你可以直接进入对应子目录单独运行任意模块，也可以在 [GitHub Releases 最新版页面](https://github.com/Mukicheung/SymHost/releases/latest) 按需点击下载拆好的独立免编译压缩包（或使用 `npx degit Mukicheung/SymHost/ai-token-ledger` 单独拉取任意子目录）：
- [ai-town/](./ai-town/)：AI 小镇（iOS 26 原生客户端 + 双向同步与本地审片网关 + 桌面日光总控台）
- [agy-suite/](./agy-suite/)：我们的 AGY（三栏网页工作台 + 三套主题 + Android/iOS 全屏 PWA + macOS 无损汉化）
- [palimpsest/](./palimpsest/)：留白系统（`chat-recall` 零依赖 SQLite FTS5 记忆检索库 + 完整日记归档平台）
- [ai-token-ledger/](./ai-token-ledger/)：Token 账单统计（四源精确去重 + 生长曲线看板 + 视网膜级分享长图）

## 开源协议

本项目基于 [MIT License](./LICENSE) 免费开源。
