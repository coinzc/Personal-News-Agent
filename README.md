<div align="center">

# Personal News Agent

**面向个人的自托管深度情报早报 Agent**

把过去 24 小时的全球信息噪音，整理成一份有正文深度、多源视角对比与历史脉络的每日中文早报。

`Python 3.12+` · `FastAPI` · `PostgreSQL (pgvector)` · `Redis` · `DeepSeek` · `OpenAI Embeddings` · `React + Vite` · `MIT`

[核心特性](#-核心特性) · [技术栈](#-技术栈) · [快速开始](#-快速开始) · [配置说明](#-配置说明) · [API 概览](#-api-概览) · [开发与测试](#-开发与测试)

</div>

---

## ✨ 核心特性

- **24 小时滚动窗口早报**：按配置时间（默认 `09:00 Asia/Shanghai`）覆盖完整 `[昨日 09:00, 今日 09:00)` 滚动窗口，零漏报、幂等防重，支持手动强制重生成与历史归档查阅。
- **跨语言混合事件聚类**：基于 `pgvector` HNSW 索引与 OpenAI Embeddings（`text-embedding-3-small`），在 72 小时活跃窗口内融合词法去重、向量近邻召回与灰区 LLM 二元确认，自动聚合中英文与跨领域同事件并增量更新事件质心。
- **两阶段按需正文深读**：采集期仅入库 RSS 摘要以保持轻量；进入早报候选后，通过 `trafilatura`（含 BeautifulSoup 降级与单域名限流）按需抓取正文全文，既控成本又抗反爬。
- **双模型分流与多源视角合成**：
  - 快速模型（如 `deepseek-chat`）负责初筛打分、翻译、灰区聚类确认与日常 Agent 对话；
  - 深度模型（可选 `deepseek-reasoner` 等）专用于事件多源全文合成与每日宏观趋势洞察，输出**核心事实 / 💡 影响研判 / 🔍 多源视角 / 🕰️ 脉络延续**（自动关联近 30 天历史事件）。
- **透明个人偏好引擎**：支持自定义关注关键词加权、屏蔽词过滤以及各领域早报条数配额，可直接在管理台实时调整。
- **RAG 历史记忆 Agent**：内置工具调用与完整多轮工具消息记忆，支持语义搜索（`semantic_search_news`）与 30 天事件演进时间线（`get_event_timeline`）。
- **企业微信深度早报推送**：自动隐藏空领域、清理互动噪音、按 UTF-8 字节安全分片，集中分组展示多源原文链接。
- **轻量新闻编辑台（`/admin/`）**：React + Vite 同域管理面板，覆盖系统真实状态与任务日志、一键采集、新闻流、可展开多源报道与深度卡片的事件聚合、历史早报、信源增删改测试及偏好设置。
- **生产级安全与韧性**：全接口可配置 `X-API-Key` 鉴权、采集与正文抓取内置 SSRF 内网/重定向逐跳拦截、PostgreSQL + Redis 分布式锁、`/health` 与 `/ready` 探针。

---

## 🧭 技术栈

处理流水线：`RSS 异步采集` → `URL/Hash 去重入库` → `OpenAI Embedding 批处理` → `72h 混合聚类` → `快速模型初筛 + 个人偏好加权` → `按需正文提取 + 30 天历史脉络召回` → `深度模型事件合成与趋势洞察` → `企业微信分片推送`。

| 层 | 核心组件 |
| --- | --- |
| **Backend & API** | Python 3.12 · FastAPI · Pydantic v2 · APScheduler |
| **Database & Vector** | PostgreSQL 16 (`pgvector`) · SQLAlchemy 2.x (Async) · Alembic · Redis 7 |
| **AI & Retrieval** | DeepSeek（Fast + Synthesis 双模型） · OpenAI Embeddings · Tool-Calling RAG |
| **Ingestion & Parsing** | `httpx` · `feedparser` · `trafilatura` · `BeautifulSoup4` |
| **Frontend & Deploy** | React 18 · Vite · Nginx · Docker Compose |
| **Quality** | Pytest（100+ 零外部依赖异步单测，SQLite 自动降级） · Ruff · MyPy (strict) |

---

## 🚀 快速开始

### 前置条件

- Docker Engine 与 Docker Compose v2
- DeepSeek API Key（必填）
- OpenAI Embedding API Key（可选，不配置时自动优雅降级为词法模式）
- 企业微信群机器人 Webhook（用于接收每日早报）

### 1. 克隆并配置环境变量

```bash
git clone https://github.com/coinzc/Personal-News-Agent.git
cd Personal-News-Agent
cp .env.example .env
```

编辑 `.env`，至少填写以下关键项：

```dotenv
POSTGRES_PASSWORD=replace-with-a-strong-password
ADMIN_API_KEY=replace-with-a-long-random-secret

# LLM（支持双模型分流，DEEPSEEK_SYNTHESIS_MODEL 留空则复用 DEEPSEEK_MODEL）
DEEPSEEK_API_KEY=sk-...
DEEPSEEK_MODEL=deepseek-chat
DEEPSEEK_SYNTHESIS_MODEL=deepseek-reasoner

# OpenAI Embedding（可选，用于跨语言聚类、语义搜索与历史脉络召回）
EMBEDDING_API_KEY=sk-...
EMBEDDING_MODEL=text-embedding-3-small

# 定时调度与企业微信推送
ENABLE_SCHEDULER=true
MESSAGE_CHANNEL=wecom_group_bot
WECOM_GROUP_BOT_WEBHOOK=https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=...
```

### 2. 启动服务并初始化数据库

```bash
docker compose up -d --build
docker compose exec backend alembic upgrade head
docker compose exec backend python -m app.db.seed_sources
```

### 3. 访问入口

- **新闻编辑台**：`http://<SERVER_IP>/admin/`（首次进入输入 `ADMIN_API_KEY`，仅保存在当前标签页 `sessionStorage`）
- **OpenAPI 文档**：`http://<SERVER_IP>/docs`
- **健康 / 就绪检查**：`http://<SERVER_IP>/health` · `http://<SERVER_IP>/ready`

> [!TIP]
> Ubuntu 22.04/24.04 服务器可使用内置一键脚本 `sudo bash scripts/deploy.sh` 完成环境安装、部署与健康校验；HTTPS、防火墙与备份见 [UBUNTU_DEPLOYMENT.md](./UBUNTU_DEPLOYMENT.md)。

### 从旧版本升级

```bash
git pull
docker compose up -d --build
docker compose exec backend alembic upgrade head
```

---

## ⚙️ 配置说明

所有配置通过 `.env` 注入，完整模板见 [.env.example](./.env.example)。

<details>
<summary><strong>展开查看完整环境变量清单</strong></summary>

| 分组 | 变量 | 说明 | 默认值 |
| --- | --- | --- | --- |
| **基础** | `APP_ENV` / `TIMEZONE` | 运行环境 / 本地时区 | `development` / `Asia/Shanghai` |
| **鉴权** | `ADMIN_API_KEY` | 管理与 API 密钥（生产环境强制校验） | 空 |
| **鉴权** | `REQUIRE_AUTH_FOR_READ` | 是否对所有 `/api/*` 读接口启用密钥鉴权 | `true` |
| **数据** | `DATABASE_URL` / `REDIS_URL` | PostgreSQL (`pgvector`) 与 Redis 连接串 | Compose 内网地址 |
| **双模型 LLM** | `DEEPSEEK_API_KEY` / `DEEPSEEK_MODEL` | 快速模型密钥与名称 | `deepseek-chat` |
| **双模型 LLM** | `DEEPSEEK_SYNTHESIS_MODEL` | 深度合成/趋势模型（可选，如 `deepseek-reasoner`） | 空（回退主模型） |
| **双模型 LLM** | `SYNTHESIS_LLM_TIMEOUT` | 深度模型请求超时（秒） | `120` |
| **向量** | `EMBEDDING_API_KEY` / `EMBEDDING_BASE_URL` | Embedding 密钥与端点（支持 OpenAI、阿里云百炼及兼容中转） | `https://api.openai.com/v1` |
| **向量** | `EMBEDDING_MODEL` / `EMBEDDING_DIM` | 向量模型与维度（百炼推荐 `text-embedding-v4` / `1536`） | `text-embedding-3-small` / `1536` |
| **聚类** | `CLUSTERING_WINDOW_HOURS` | 活跃事件聚类时间窗（小时） | `72` |
| **聚类** | `CLUSTERING_VECTOR_THRESHOLD` / `CLUSTERING_GRAY_ZONE_LOW` | 向量直接合并阈值 / 灰区 LLM 确认下界 | `0.84` / `0.76` |
| **正文** | `FULL_TEXT_ENABLED` / `FULL_TEXT_TIMEOUT` | 按需正文抓取开关与单篇超时（秒） | `true` / `10` |
| **正文** | `FULL_TEXT_MAX_SOURCES_PER_EVENT` | 单事件深度合成最多选取的不同来源数 | `4` |
| **调度** | `ENABLE_SCHEDULER` / `NEWS_COLLECTION_INTERVAL_MINUTES` | 定时调度开关 / RSS 采集间隔（分钟） | `false` / `30` |
| **早报** | `DIGEST_SCHEDULE_TIME` / `DIGEST_WINDOW_HOURS` | 早报发送时间 / 滚动覆盖窗口（小时） | `09:00` / `24` |
| **推送** | `MESSAGE_CHANNEL` / `WECOM_GROUP_BOT_WEBHOOK` | 推送渠道与企业微信群机器人 Webhook | `wechat` / 空 |
| **推送** | `WECOM_MESSAGE_MAX_CHARS` | 单条企业微信推送最大 UTF-8 字节数 | `3800` |

</details>

---

## 🔌 API 概览

所有 `/api/*` 路由默认通过 `X-API-Key` 鉴权（可在 `/docs` 查看完整 Schema）：

| 模块 | 方法与路径 | 说明 |
| --- | --- | --- |
| **健康与运维** | `GET /health` · `GET /ready` | 存活检查与 PostgreSQL/Redis 就绪检查 |
| | `GET /api/system/status` · `POST /api/collect/run` | 聚合基础设施/双模型/向量状态与任务日志 · 手动触发采集 |
| **新闻与事件** | `GET /api/news` · `GET /api/news/{id}` | 关键词或语义检索（`?q=...&semantic=true&days=30`）与详情 |
| | `GET /api/events` · `GET /api/events/{id}/timeline` | 聚合事件列表（含深度简报）与近 30 天关联历史时间线 |
| **每日早报** | `GET /api/digest/today` · `GET /api/digest/history` · `GET /api/digest/{date}` | 查看今日或历史早报 |
| | `POST /api/digest/generate` · `POST /api/digest/send` | 生成（支持 `?force=true` 强制重生成）与推送早报 |
| **信源与偏好** | `GET/POST/PUT/DELETE /api/sources` · `POST /api/sources/{id}/test` | 新闻源 CRUD 与单源实时测试抓取 |
| | `GET/PUT /api/preferences` | 读取或更新关注关键词、屏蔽词与各领域配额 |
| **对话 Agent** | `POST /api/agent/chat` · `POST /api/wechat/webhook` | Tool-Calling 多轮新闻问答与微信网关回调 |

---

## 📂 项目结构

```text
app/
├── agent/        # NewsAgent、Tool Registry（含 RAG 工具）、多轮协议安全 Memory
├── api/          # FastAPI 路由与统一鉴权（news / events / digest / sources / preferences / system）
├── channels/     # 企业微信/微信消息适配器、早报深度排版与幂等投递
├── collectors/   # RSSCollector 与 SSRF 安全按需正文提取器（FullTextExtractor）
├── db/           # Async SQLAlchemy 会话、跨方言 pgvector/JSON 类型、默认信源种子
├── llm/          # DeepSeek 双模型客户端、OpenAIEmbeddingClient、严格 Pydantic 输出契约
├── models/       # ORM 模型（news / event / source / digest / preference / conversation / task）
├── scheduler/    # APScheduler 定时采集与早报调度
├── services/     # 采集、入库、去重、72h 混合聚类、排序、多源事件合成、偏好引擎、早报编排
└── utils/        # SSRF URL / IP / DNS 安全校验
db/migrations/    # Alembic 增量迁移（含 pgvector HNSW 索引）
frontend/         # React + Vite 新闻编辑台（/admin/）
docker/           # Nginx 反向代理与前端构建配置
tests/            # 全异步单元测试与 API 集成测试
```

---

## 🧪 开发与测试

所有测试均使用 SQLite 内存/临时文件与 Mock 客户端，**无需真实外部数据库、Redis 或 API Key**：

```bash
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\Activate.ps1
pip install -e ".[dev]"

pytest                           # 运行全量单测（100+ cases，含 Alembic 升级/回滚）
ruff check app tests             # 代码风格与静态检查
mypy app                         # 严格类型检查
```

本地构建管理面板：

```bash
cd frontend
npm install
npm run build
```

---

## 🔒 安全特性

- **密钥隔离**：`.env`、API Key、Webhook 与数据库密码不进入 Git 与日志；管理密钥仅存于前端 `sessionStorage`。
- **SSRF 防护**：新建/编辑新闻源与抓取 RSS/正文时，校验协议与主机名、拒绝内网/环回/云元数据 IP，并在 HTTP 重定向每一跳复检。
- **Prompt Injection 缓解**：所有抓取的新闻标题与正文均作为不可信数据隔离传入，结构化输出强制 Pydantic 校验且来源 URL 取自数据库可信记录。

---

## 📄 License

本项目基于 [MIT License](./LICENSE) 开源。
