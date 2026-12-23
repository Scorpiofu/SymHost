# Palimpsest（留白）与 chat-recall

本地优先的个人 AI 对话记忆检索、确定性日志与可溯源第一人称日记系统。

---

## 请先选择适合你的使用路线

### 路线一（推荐 95% 用户 · 10 秒零依赖）：单文件 `chat-recall` 本地记忆检索库

- **适合谁**：希望本机的 Antigravity、Claude Code、Codex、Grok Build / Cursor 拥有**跨会话毫秒级历史记忆与过往灵感主动联想**，不想装数据库、不想配环境、零大模型 Token 消耗。
- **技术底座**：单文件纯 Python 3.10+ 标准库（内置 `sqlite3` FTS5 + CJK Bigram 双字索引 + 原文二次精校），开箱自动去噪扫描本机 `~/.gemini/antigravity`、`~/.claude/projects`、`~/.codex/sessions`、`~/.grok/agent-host-daemon/sessions`、`~/.cursor/projects/*/agent-transcripts` 与 Markdown 记忆库。

**macOS / Linux 10 秒安装：**

```bash
cd chat-recall

# 安装命令、双目录挂载 Agent Skill、开启跨会话主动联想，并注册每 10 分钟零 Token 后台增量同步
./install.sh --install-skill --enable-proactive --schedule

# 首次建立索引并查看统计（使用完整路径，无需重启终端即可立刻运行）
~/.local/bin/recall sync
~/.local/bin/recall stats

# 毫秒级中日英混合全文检索
~/.local/bin/recall search "FTS5 分词" --chat-only
```

**Windows (PowerShell) 10 秒安装：**

```powershell
cd chat-recall
powershell -ExecutionPolicy Bypass -File .\install.ps1 -InstallSkill -EnableProactive -Schedule
& "$HOME\.local\bin\recall.cmd" sync
& "$HOME\.local\bin\recall.cmd" stats
```

> 装完上面三行，路线一就已经全部就绪了！完整参数与自定义目录说明见 [chat-recall/README.md](chat-recall/README.md)。

---

### 路线二（进阶全功能）：`palimpsest` 个人知识与可溯源日记阅读平台

- **适合谁**：除了给 AI 查记忆，还希望拥有一套**安静的本地网页阅读器**，把每天散落在各编程助手里的对话做 SHA-256 原始字节归档，自动沉淀出**零模型幻觉的确定性每日日志**、**逐段带出处引用的第一人称日记**、跨月度/年度项目演进图谱与可独立离线阅读的便携导出包。
- **技术底座**：FastAPI + 独立 PostgreSQL 17（含 `pgvector`）+ Next.js App Router（TypeScript）。

#### 1. 安装必选系统依赖并执行环境体检

`palimpsest` 数据库迁移依赖 PostgreSQL 17 与 `pgvector` 扩展，且需要 Python 3.11+ 与 Node.js 20+：

```bash
# macOS (Homebrew) 一行装齐必选依赖：
brew install python@3.12 node postgresql@17 pgvector

# 运行环境体检（自动核验 Python 3.11+、PostgreSQL 17 与 pgvector vector.control）
./scripts/doctor.sh
```

#### 2. 20 秒轻量安装与一键启动

核心依赖已将重型 PyTorch 拆分为可选包，基础安装仅需约 20 秒：

```bash
# 1. 复制配置模板（可在 .env 中修改 PALIMPSEST_AUTHOR_NAME=你的称呼 或自定义前后端端口）
cp .env.example .env

# 2. 使用体检探测到的 Python 3.11+ 创建虚拟环境并安装核心后端（约 20 秒）
"$(./scripts/doctor.sh --print-python)" -m venv .venv
.venv/bin/pip install -e backend

# （可选）如需启用本地 384 维离线语义向量检索（multilingual-e5-small，私文不出本机）：
# .venv/bin/pip install -e "backend[semantic]"
# 中国大陆无代理网络可在 .env 中开启 HF_ENDPOINT=https://hf-mirror.com；不装此项也会自动降级为本地词法检索，绝不影响使用。

# 3. 安装前端依赖
cd frontend && npm install && cd ..

# 4. 一键初始化独立 PostgreSQL（默认端口 55432）、执行迁移、构建并启动前后端
./scripts/start_frontend.sh
```

#### 3. 登录与首屏一键开箱闭环

1. 打开浏览器访问 `http://127.0.0.1:3000`（若在 `.env` 修改了 `PALIMPSEST_FRONTEND_PORT`，请访问对应端口）。
2. 查看首次自动生成的本地访问口令并登录：
   ```bash
   cat data/secrets/session_token
   ```
3. 登录后，在首屏中央直接点击 **`一键扫描本机 AI 对话并生成首篇记录`** 按钮——系统会自动只读扫描本机 Antigravity / Claude Code / Codex 会话，生成最近 7 天的确定性日志、首篇带引文的摘录草稿与项目话题图谱，开箱即读。

---

## 核心设计亮点（2026-12）

- **不可变原档与多源只读采集**：所有原始 JSONL 先写入 `data/raw_archive` 留存 SHA-256 与字节偏移游标，绝不修改上游会话文件；跨机 SSH 镜像（`PALIMPSEST_REMOTE_HOSTS`）与飞书对话归档默认关闭，按需配置开启。
- **保守的真人主笔归属鉴别（`primary_user`）**：严格区分真人原话与 Agent 任务书、子代理 sidechain、`isMeta` 系统注入、定时任务模板、工具回显。工具输出只标为 `observed`，助手回复只标为 `reported`，界面本人称呼支持 `PALIMPSEST_AUTHOR_NAME` 自定义（默认显示「我」）。
- **日志与日记双轨分离 + 双无工具安全写手**：
  - **确定性日志（Daily Log）**：纯规则构建，零模型调用，保留当天线程、保守状态标注及字节级出处引用，支持只读历史修复链追溯。
  - **有逐段引文的第一人称日记（Diary）**：默认关闭外部模型（提供诚实标注的原话摘录预览）；开启 `PALIMPSEST_MODEL_PROVIDER_ENABLED=true` 后，支持 **Gemini CLI（`agy`）** 与 **Claude CLI（`claude`）** 双无工具隔离写手——仅发送当天经脱敏（密钥/Cookie/手机/邮箱/地址/主目录）且受 48KB 单次上限与日/月持久化预算硬约束的本人证据，每段散文必须引用当日有效证据 ID，用户手改稿受原子锁保护永不被覆盖。
- **双模块无缝协同**：部署完整 `palimpsest` 平台后，在环境中设置 `CHAT_RECALL_PALIMPSEST_DSN="postgresql://127.0.0.1:55432/palimpsest"`，`recall sync` 即可按游标增量同步 PostgreSQL 归档库，兼顾网页端的深度阅读与终端 Agent 的毫秒级检索。

---

## 常用运维与扩展指南

```bash
# CLI 手动全源采集 / 生成单日日志与日记（--diary-dry-run 仅审计脱敏载荷不调模型）
.venv/bin/palimpsest collect-all
.venv/bin/palimpsest run-day 2026-12-20 --diary-dry-run

# 一致性备份与独立恢复库全表哈希核验
bundle="$PWD/data/backups/manual-$(date -u +%Y%m%dT%H%M%SZ)"
.venv/bin/palimpsest backup-bundle "$bundle"
.venv/bin/palimpsest restore-check "$bundle" --database-name palimpsest_restore_verify

# macOS 常驻服务安装与卸载（日志统一位于 ~/Library/Logs/palimpsest/）
./scripts/install_launchd.sh postgres backend frontend daily-worker
./scripts/uninstall_launchd.sh
```

- **AI 定制与新数据源扩展指南**：[AGENTS.md](AGENTS.md)
- **架构设计**：[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)
- **安全与隐私边界**：[docs/SECURITY.md](docs/SECURITY.md)
- **部署与运维手册**：[docs/OPERATIONS.md](docs/OPERATIONS.md)
- **架构决策记录（ADRs）**：[docs/ADRS.md](docs/ADRS.md)

## 开源许可

本项目采用 [MIT License](LICENSE) 开源。
