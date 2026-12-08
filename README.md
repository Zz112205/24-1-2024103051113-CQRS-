# 知问 · 基于 NoSQL 数据库检索技术的问答社区

课程实训项目三：仿“知乎”的问答网站，采用 **CQRS + 物化视图** 架构——
MySQL 作为权威写模型，MongoDB 作为派生读模型，中间用 **Outbox 事务性发件箱** 保证两边最终一致。

## 架构一句话

> 所有写操作只落 MySQL，并在同一个事务里写一条事件；
> 投影器消费事件，把问题重算成 MongoDB 宽文档；
> 所有页面只读 MongoDB，不回查 MySQL；
> 对账时用 MySQL 视图从流水反算真实计数，逐条比对，一键可重建。

```
浏览器
  │  写（提问/回答/投票）
  ▼
Flask 命令侧  ──►  MySQL 权威库（questions/answers/votes + events）★同事务
                        │
                        │ Outbox 事件（status=0）
                        ▼
                  投影器 services/sync_service  ──►  MongoDB 读模型
                        │                            question_wide
                        │                            answer_read
                        ▼                            tag_stats
                  事件标记已投影（status=1）

Flask 查询侧  ◄──  MongoDB 读模型（列表 / 详情 / 分页 / 检索）
```

## 目录结构

```
├── app.py                       启动入口（默认端口 5001）
├── config.py                    配置与业务常量（分页、热度权重）
├── db.py                        MySQL 连接工厂 + MongoDB 单例
├── models/
│   └── mysql_models.py          写模型访问层（事务、唯一索引裁决、Outbox 写入）
├── routes/
│   ├── command.py               命令侧：提问 / 回答 / 投票
│   └── query.py                 查询侧：列表 / 详情 / 全量回答 / 检索 / 运维
├── services/
│   ├── sync_service.py          投影器（唯一允许写 MongoDB 的组件）
│   └── verify_service.py        对账 + 一键重建
├── templates/                   页面模板（首页、详情、回答、检索、运维）
├── static/style.css             页面样式
├── scripts/
│   ├── check_env.py             环境自检（四项）
│   ├── seed_demo.py             灌演示数据
│   ├── test_features.py         F1–F8 自动验收
│   └── rebuild_read_model.py    F8 命令行重建
├── sql/
│   ├── 00_reset.sql             破坏性重置
│   ├── 01_mysql_schema.sql      建库建表（可重复执行）
│   └── 02_mongo_indexes.py      MongoDB 集合与索引
└── docs/                        环境清单、代码评审、功能实现说明
```

## 启动步骤

```powershell
# 1. 确认 MySQL / MongoDB 已启动
# 2. 初始化库表（首次或重置后执行）
.\.venv\Scripts\python.exe -c "import pymysql,re; ..."   # 或用 mysql 客户端执行 sql/01
.\.venv\Scripts\python.exe sql\02_mongo_indexes.py

# 3. 环境自检
.\.venv\Scripts\python.exe scripts\check_env.py

# 4. 灌演示数据（可选）
.\.venv\Scripts\python.exe scripts\seed_demo.py --force

# 5. 启动服务
.\.venv\Scripts\python.exe app.py
```

访问：

| 地址 | 用途 |
| --- | --- |
| http://127.0.0.1:5001/ | 首页（热度排序 + 分页 + 提问框） |
| http://127.0.0.1:5001/q/1 | 问题详情（正文 + 前 5 条高票） |
| http://127.0.0.1:5001/q/1/answers | 展开全部回答（每页 20） |
| http://127.0.0.1:5001/search?q=中文 | 关键词检索 |
| http://127.0.0.1:5001/admin | 对账 + 一键重建 |
| http://127.0.0.1:5001/health | 两库连通性检查 |

> 端口默认 5001，避免与项目一（5000）冲突。可用环境变量 `PORT` 覆盖。

## 功能与实现位置

| 功能 | 实现位置 | 关键约束 |
| --- | --- | --- |
| F1 提问 | `routes/command.py` + `models.create_question` | 标题 ≤80 字、`uk_questions_title` 唯一索引防重 |
| F2 回答 | `models.create_answer` | `answer_count+1` 与回答流水同事务 |
| F3 问题列表 | `routes/query.py: index` | 按 `hot` 索引降序、分页、显示总数 |
| F4 问题详情 | `routes/query.py: detail` | 内嵌前 5 条高票，一次查询拿全 |
| F5 展开全部 | `routes/query.py: answers` | `answer_read` 集合分页，每页 20 |
| F6 投票 | `models.vote` | 唯一索引裁决，赞/踩/取消/改票，计数同事务 |
| F7 关键词检索 | `routes/query.py: search` | 标题+摘要 bigram 交集打分，标题命中加权 |
| F8 一键重建 | `services/verify_service.rebuild` | 清空读模型全量重投影，重建后自动对账 |

## 验收

```powershell
# 自动跑 F1–F8（服务需已启动），共 17 个断言
.\.venv\Scripts\python.exe scripts\test_features.py

# 只重建并对账
.\.venv\Scripts\python.exe scripts\rebuild_read_model.py
```

## 常见问题

**1. 报 `Unknown column 'event_key'`**

库是旧版脚本建的。`CREATE TABLE IF NOT EXISTS` 不会给已存在的表加列，
需要按新脚本重建：

```powershell
mysql -u root -p < sql/00_reset.sql
mysql -u root -p < sql/01_mysql_schema.sql
```

**2. 页面能打开但列表为空**

事件还没投影。启动时 `app.py` 会自动补投，也可以手动：

```powershell
.\.venv\Scripts\python.exe scripts\rebuild_read_model.py
```

**3. 端口被占用**

项目一默认 5000，本项目默认 5001；要改端口设环境变量：

```powershell
$env:PORT=5002; .\.venv\Scripts\python.exe app.py
```
