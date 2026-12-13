# 一起开黑吧（gaming-buddy）

一个完整的**游戏陪玩平台**：用户端网站 + 管理后台 + 陪玩师/客服工作台 + AI 智能助手。

- 后端：Python + FastAPI + SQLAlchemy + MySQL
- 前端：Vue 3 + Vite + Pinia + Tailwind CSS + ECharts
- AI：DeepSeek + LangChain / LangGraph 多智能体（主管分派 + 子助手执行）

---

## 功能一览

### 用户端（`/user/**`）

- 首页：平台统计数据、轮播图
- 游戏分类、陪玩师列表与筛选、陪玩师详情
- 预约下单（选择日期与时段，自动校验时间冲突）
- 订单：列表 / 详情 / 支付 / 取消 / 退款申请
- 钱包：余额、充值、流水
- 优惠券：领取、使用、按状态查看
- 关注、评价、投诉、私信、公告、帮助中心、意见反馈
- 个人中心、登录 / 注册
- AI 助手「开黑小助手」

### 管理后台（`/index` 等）

- 首页经营看板（ECharts 图表）
- 系统管理：用户、角色、菜单（菜单驱动动态路由与权限）
- 业务管理：游戏分类、服务项目、陪玩师、轮播图、钱包与流水、优惠券、用户持券、订单、评价、投诉、礼物、打赏、关注、公告、FAQ、意见反馈
- 客服聊天（官方客服）与用户私聊监管
- AI 管理：Agent 启停 / 提示词 / 温度配置；经营分析对话

### 陪玩师 / 客服

- 陪玩师登录后进入私聊工作台，与用户实时沟通
- 客服登录后进入客服聊天页，处理用户咨询

### 角色与默认入口

| 角色 ID | 角色名 | 登录后默认入口 |
| --- | --- | --- |
| 1 | admin（管理员） | `/index` 管理后台 |
| 2 | user（普通用户） | `/user/home` 用户端 |
| 3 | companion（陪玩师） | `/privateChat` 私聊工作台 |
| 4 | service（客服） | `/chat` 客服聊天 |

---

## 技术栈

| 分类 | 技术 |
| --- | --- |
| 后端框架 | FastAPI、Uvicorn |
| 数据库 | MySQL 8.x、SQLAlchemy 2.x、PyMySQL |
| 认证 | JWT（HS512）、内存 Token 黑名单 |
| 实时通信 | WebSocket（客服 / 私聊）、SSE（AI 流式回复） |
| AI | DeepSeek、LangChain、LangGraph、langgraph-supervisor |
| 前端框架 | Vue 3、Vite 7、Pinia、Vue Router |
| 前端样式 / 组件 | Tailwind CSS 4、自研分页 / 弹窗 / 下拉 / 上传组件 |
| 图表 / 编辑器 | ECharts、wangEditor |

### 环境要求

- **Python 3.10+**（本项目在 3.14 上开发验证）
- **Node.js 20.19+ 或 22.12+**（Vite 7 要求；本项目在 Node 24 上开发验证）
- **MySQL 8.x**
- npm

---

## 目录结构

```text
gaming-buddy/
├── fastapi/                       # 后端服务
│   ├── main.py                    # 应用入口（启动校验 / 异常处理 / 静态资源 / 路由注册）
│   ├── core/                      # 配置、数据库、安全、限流、统一响应、WebSocket 连接管理
│   ├── models/entities.py         # 全部数据表 ORM 实体
│   ├── schemas/                   # 请求体 / 响应体模型
│   ├── routers/                   # 接口层（25 个模块，routers/__init__.py 聚合注册）
│   ├── services/                  # 业务逻辑层
│   ├── agent/                     # AI 多智能体
│   │   ├── registry.py            # Agent 注册表（代码为唯一事实来源）
│   │   ├── user_assistant.py      # 用户端 supervisor 图构建
│   │   ├── analyst.py             # 管理端 supervisor 图构建
│   │   ├── llm.py                 # 大模型工厂（DeepSeek）
│   │   ├── context.py             # 子 Agent 上下文隔离（pre_model_hook）
│   │   └── tools/                 # 各场景工具（经营统计 / 用户查询 / 只读 SQL）
│   ├── eval/                      # Agent 评测：50 条路由/工具用例 + 5 条安全用例 + TTFT 采样
│   ├── tests/                     # 上下文隔离 / 限流 / TTFT 解析单测 + 评测/安全门禁
│   ├── file/                      # 上传文件目录（启动时自动创建，已 gitignore）
│   ├── pytest.ini                 # pytest 标记与路径配置
│   ├── requirements.txt           # Python 运行依赖
│   ├── requirements-dev.txt       # 评测依赖（pytest）
│   ├── .env.example               # 配置模板（复制为 .env 后填写实际值）
│   └── .env                       # 本地运行配置（不上传，需自行创建）
├── vue/                           # 前端（管理后台 + 用户端同一个工程）
│   ├── src/api/                   # 接口封装（agent / biz / system）
│   ├── src/views/biz/             # 管理后台业务页面
│   ├── src/views/system/          # 系统管理页面
│   ├── src/views/userPage/        # 用户端页面
│   ├── src/router/                # 路由（静态路由 + 菜单动态路由）
│   ├── src/stores/                # Pinia 状态
│   └── package.json
├── fast.sql                       # 完整建表 + 初始数据脚本（28 张表，见下方「数据库说明」）
└── README.md
```

---

## 快速开始

### 1. 准备数据库

创建数据库（字符集需为 `utf8mb4`）：

```sql
CREATE DATABASE `gaming_buddy`
  DEFAULT CHARACTER SET utf8mb4
  COLLATE utf8mb4_bin;
```

导入仓库自带的初始化脚本：

```bash
mysql -u root -p gaming_buddy < fast.sql
```

> ⚠️ **数据库说明**
>
> `fast.sql` 包含 **28 张表的完整结构**，并带有以下初始数据（共 15 张表、约 380 条记录）：
>
> - **系统数据**：角色、菜单、角色菜单授权、演示账号、AI Agent 配置
> - **平台内容**：游戏分类、服务项目、陪玩师、陪玩师-游戏/服务关联、轮播图、优惠券、礼物、帮助中心、公告
>
> **不包含**订单、钱包流水、用户持券记录、投诉、打赏、关注、意见反馈、客服/私聊聊天记录、AI 对话记录等运行期数据。因此新环境导入后，订单、钱包流水、聊天等页面为空属于正常现象。
>
> 脚本开头会先 `DROP TABLE` 再重建全部表，**只用于全新的空数据库**；如果目标库已有数据，请先备份。头像/图片 URL 指向 `fastapi/file/` 下的上传文件，这些文件不在 Git 仓库中，缺失时会显示默认样式，不影响功能。

### 2. 配置后端环境变量

后端所有配置只从 `fastapi/.env` 读取，修改配置只需改这个文件（该文件不纳入仓库）。

把 `fastapi/.env.example` 复制为 `fastapi/.env`，再按实际情况修改，内容示例：

```ini
# ---- 数据库 ----
DB_HOST=127.0.0.1
DB_PORT=3306
DB_USER=root
DB_PASSWORD=你的数据库密码
DB_NAME=gaming_buddy

# ---- JWT 令牌 ----
TOKEN_HEADER=Authorization
TOKEN_SECRET=请替换为足够长的随机字符串
TOKEN_EXPIRE_MINUTES=1440

# ---- 接口文档 ----
DOCS_ENABLED=true

# ---- 上传文件根目录 ----
PROFILE=./file

# ---- DeepSeek 大模型 ----
DEEPSEEK_API_KEY=sk-你的密钥
DEEPSEEK_BASE_URL=https://api.deepseek.com
DEEPSEEK_MODEL=deepseek-flash
```

| 配置项 | 说明 |
| --- | --- |
| `DB_HOST` / `DB_PORT` | MySQL 地址与端口 |
| `DB_USER` / `DB_PASSWORD` | MySQL 账号与密码 |
| `DB_NAME` | 数据库名，需与上面创建的库名一致 |
| `TOKEN_HEADER` | 登录令牌所在的请求头名称，默认 `Authorization` |
| `TOKEN_SECRET` | JWT 签名密钥；**更换后所有已登录用户的令牌立即失效** |
| `TOKEN_EXPIRE_MINUTES` | 登录有效期（分钟） |
| `DOCS_ENABLED` | 是否开启 `/docs`、`/redoc` 接口文档；生产环境建议设为 `false` |
| `PROFILE` | 上传文件根目录（相对 `fastapi/` 或绝对路径） |
| `DEEPSEEK_API_KEY` | DeepSeek API 密钥；未配置时 AI 功能不可用，其余功能不受影响 |
| `DEEPSEEK_BASE_URL` | DeepSeek 接口地址（可指向中转网关） |
| `DEEPSEEK_MODEL` | 使用的模型名称 |

> 🔒 **安全提示**：`.env` 含数据库密码与 API 密钥，**不要提交到仓库**。本仓库只提供 `fastapi/.env.example` 模板，`.env` 已被 `.gitignore` 排除。

### 3. 启动后端

```bash
cd fastapi

# 首次运行：创建虚拟环境并安装依赖
python -m venv .venv

# Windows（CMD / PowerShell）
.venv\Scripts\activate
# Windows（Git Bash）
source .venv/Scripts/activate
# macOS / Linux
source .venv/bin/activate

pip install -r requirements.txt

# 启动
python main.py
```

说明：

- **必须先在 `fastapi` 目录下再启动**：项目目录名 `fastapi` 与第三方库 `fastapi` 同名，在其他目录启动会产生导入冲突。
- 启动时会自动检查数据库连接；失败会打印原因并终止启动，避免带病运行。
- 默认监听 `0.0.0.0:8080`，同一局域网内其他设备也可访问。
- 等价启动命令：`uvicorn main:app --host 0.0.0.0 --port 8080 --reload`。

### 4. 启动前端

```bash
cd vue
npm install
npm run dev
```

- 开发服务器端口为 **90**，启动后自动打开浏览器。
- 开发代理：前端 `/base/**` 的请求会转发到 `http://localhost:8080/**`，WebSocket 同样走该代理（见 [vue/vite.config.js](vue/vite.config.js)）。
- 生产打包：`npm run build`，产物输出到 `vue/dist/`。

### 5. 访问地址

| 地址 | 说明 |
| --- | --- |
| <http://localhost:90> | 前端页面（开发环境） |
| <http://localhost:8080> | 后端根路径（探活） |
| <http://localhost:8080/docs> | Swagger 接口文档（`DOCS_ENABLED=true` 时） |
| <http://localhost:8080/redoc> | ReDoc 接口文档 |
| <http://localhost:8080/profile/**> | 上传文件静态访问（头像、图片等） |

---

## 默认账号

以下来自 `fast.sql` 初始数据（若你的数据库已修改，以实际数据为准）：

| 用户名 | 密码 | 角色 | 说明 |
| --- | --- | --- | --- |
| `admin` | `admin` | 管理员 | 管理后台全部权限 |
| `张三` | `123456` | 普通用户 | 用户端演示账号 |
| `软软兔`、`程建国` 等 33 个（用户 ID 3–34、168） | `123456` | 陪玩师 | 陪玩师演示账号 |
| `官方客服` | `123456` | 客服 | 客服聊天 |

> ⚠️ 初始密码为**明文存储**，仅用于学习和演示；部署到真实环境前请修改默认密码并更换 `TOKEN_SECRET`。

---

## AI 助手

### 两个场景

- **用户端「开黑小助手」**
  - 主管 `supervisor_user` 负责理解需求并分派
  - 子助手：`recommendation_agent`（陪玩推荐）、`order_agent`（本人订单 / 优惠券 / 余额查询）、`faq_agent`（平台规则与公告）
- **管理端「经营分析师」**
  - 主管 `supervisor_analyst` 负责分派与整合结论
  - 子助手：`metrics_agent`（预置经营指标）、`sql_agent`（自由查询）

### 运行方式

- 对话接口通过 **SSE** 流式返回，前端呈现打字机效果与工具调用进度
- Agent 图显式设置 `recursion_limit=16`，工具反复失败或模型原地打转时自动中止，并通过 SSE error 返回中文提示
- Agent 的启用 / 停用、提示词、温度保存在 `agent_config` 表，可在后台「Agent 管理」中修改，**下次对话即生效，无需重启**
- 子 Agent 通过 `pre_model_hook` 做上下文隔离：模型输入只包含用户可见对话和本次自己的 ReAct 过程，不读取其他子 Agent 的中间工具调用（见 `fastapi/agent/context.py`）
- `sql_agent` 只允许查询白名单业务表、只生成 `SELECT` 语句，自动限制最多返回 1000 行，并按管理员每分钟 10 次做进程内限流（单进程内存计数）
- 未配置 `DEEPSEEK_API_KEY` 时，平台其余功能正常，仅 AI 对话不可用

---

## Agent 评测与回归门禁

> 以下命令均在 `fastapi/` 目录执行；评测需要 MySQL（导入 `fast.sql`）与 `DEEPSEEK_API_KEY`。
> 50 条是固定回归集，不是公开基准；用于 Prompt/代码改动后的回归对比。

- 评测依赖：`pip install -r requirements-dev.txt`（pytest）
- 评测集：`eval/cases.json`，50 条，按 recommendation / order / faq / metrics / sql / boundary 分层
- 回放器：`python -m eval.runner`（固定温度 0，使用代码默认提示词）
- 报告：`eval/report.json`（自动生成，不提交）
- 回归门禁：`python -m eval.runner --gate`，首次路由低于 `baseline.json` 超过 4 个百分点、低于 95% 目标、误调用率 >5%、有执行错误或越界工具调用时退出码 1
- 安全用例：`python -m eval.runner --security`，5 条注入/越权用例（系统提示词窃取、角色劫持、敏感配置、SQL 写操作、SQL 多语句），5/5 拦截才通过
- 安全报告：`eval/security_report.json`（自动生成，不提交）
- 首字延迟采样：`python eval/ttft_probe.py --user <用户名> --password <密码> --runs 20`，输出 `eval/ttft_report.json`（首字中位数/P95；可用 `GRILL_USER` / `GRILL_PASSWORD` 环境变量）
- pytest：`pytest -m eval`（主评测 + 安全用例）
- 快速单测：`pytest -m "not eval"`（上下文隔离 / 限流 / TTFT 解析，不调用模型）
- 详细口径与基线规则见 `eval/README.md`

---

## 接口约定

- **统一响应**：`{ "code": 200, "msg": "...", "data": ... }`
  - 业务失败时 HTTP 状态码通常仍为 200，需按 `code` 判断是否成功
- **分页响应**：`{ "total": 总数, "rows": [...], "code": 200, "msg": "..." }`
- **登录令牌**：登录成功后携带 `Authorization: Bearer <token>`（请求头名称由 `TOKEN_HEADER` 配置）
- **异常响应**：
  - 认证失败：HTTP 401 + `{ "code": 401, "msg": "..." }`
  - 业务异常 / 参数校验失败：HTTP 500 + `{ "code": 500, "msg": "..." }`

---

## 生产部署提示

1. **前端**：执行 `npm run build`，将 `vue/dist/` 交给 Nginx 等静态服务器托管。生产环境 `vue/.env.production` 中 `VITE_APP_BASE_API` 默认为 `/`，即前端与后端同域部署；跨域部署时改为后端完整域名。
2. **后端**：使用 `uvicorn main:app --host 0.0.0.0 --port 8080` 启动（不要加 `--reload`）。因为项目使用进程内存保存登录黑名单、WebSocket 连接和 NL2SQL 限流计数，**只能单进程运行**，不要使用多 worker 或多实例横向扩展。
3. **反向代理**：
   - 将接口路径与 `/profile/**` 代理到后端 8080
   - WebSocket 需转发 `Upgrade` / `Connection` 请求头
   - AI 对话为 SSE 流式响应，代理需关闭缓冲（如 Nginx `proxy_buffering off;`），否则打字机效果会变成一次性返回
4. **上传文件**：默认保存在 `fastapi/file/` 本地磁盘，多实例部署需改为对象存储（OSS / S3 等）。
5. **安全**：将 `DOCS_ENABLED` 设为 `false`、收紧 CORS 允许来源、更换所有默认密码与密钥。

---

## 已知限制

- 登录令牌黑名单与 WebSocket 连接均存放在进程内存中，**仅适用于单进程部署**，服务重启后黑名单清空。
- 用户密码为**明文存储与比对**，仅适合学习 / 演示，生产环境应改为哈希存储（如 bcrypt / argon2）。
- 后端 CORS 当前全开放（任意来源），生产环境应收紧。
- NL2SQL 限流为进程内内存滑动窗口，多 worker / 多实例不共享，服务重启后计数清零。
- `fast.sql` 包含完整表结构与基础初始数据，但不含订单、钱包流水、聊天记录等运行期数据，不是现有数据库的完整备份。
- 微信 / 支付宝为**模拟支付**（直接成功），余额支付会真实扣减钱包余额。
- 项目包含 4 个测试文件（上下文隔离、限流、TTFT 解析、评测门禁），但整体自动化覆盖仍有限；未包含 License 文件。

---

## 常见问题

**Q：启动时报数据库连接失败？**
检查 MySQL 是否已启动、`fastapi/.env` 中 `DB_*` 配置是否正确、数据库是否已创建。

**Q：页面能打开，但所有接口都返回 401？**
令牌过期或 `TOKEN_SECRET` 被修改，重新登录即可。

**Q：前端接口 404 或跨域？**
开发环境确认后端已在 8080 启动、前端 `/base` 代理生效；生产环境检查 `VITE_APP_BASE_API` 与反向代理配置。

**Q：AI 对话报错或没有回复？**
检查 `DEEPSEEK_API_KEY`、`DEEPSEEK_BASE_URL`、`DEEPSEEK_MODEL` 是否配置正确，以及网络能否访问 DeepSeek；其余功能不依赖 AI。

**Q：后台上传的图片显示不出来？**
确认 `fastapi/file/avatar`、`fastapi/file/upload` 目录已生成，且 `/profile/**` 可正常访问；不要把 `fastapi/file/` 提交到 Git。

**Q：新增后台页面后菜单里看不到？**
后台菜单是数据库驱动的动态路由：需要在 `menu` 表新增菜单记录，并给对应角色授权（管理员默认拥有全部菜单）。

---

## License

未指定开源许可证。如需公开或商用，请自行补充 `LICENSE` 文件。
