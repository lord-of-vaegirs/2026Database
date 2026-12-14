# 数据库设计说明

本文档说明「个人学习空间」的概念模型、关系模式、范式分析、完整性约束、索引、权限视图与事务边界。DDL 以 `sql/schema.sql`、`sql/views.sql`、`sql/roles.sql` 为准；文中只摘录关键部分。

## 1. 设计目标与边界

系统围绕一条学习链路建模：

> 平台来源 → 会话 → 消息 → 批注 → 复习项

同时用课程、标签、课程成员组织内容，用导入批次记录“文件如何进入数据库”，用 Text2SQL 日志记录“自然语言查询如何被审计”。

设计边界：

- 不保存真实用户的聊天导出；全部聊天内容为模拟数据。
- 不保存密码明文；只保存 PBKDF2 哈希。
- 管理员不读取他人消息正文、批注与复习内容。
- 不引入 ORM、向量库、消息队列；所有关键 SQL 可在服务层和 `sql/` 中直接定位。
- 单机部署，不追求分布式事务；通过唯一键、行锁与 advisory lock 保证单库并发正确性。

## 2. 概念模型（E-R）

教材风格 Chen 记法见 [er-chen.svg](er-chen.svg)（PNG 版 [screenshots/16-er-chen.png](screenshots/16-er-chen.png)）。核心 8 个实体、12 组联系：

![核心 E-R 图](er-chen.svg)

Mermaid 版本见 [er.mmd](er.mmd)，便于在支持 Mermaid 的编辑器中查看。操作型实体 `import_batches`、`text2sql_log`、`review_logs`、`api_tokens` 未画入核心图，但存在于关系模式中；`review_logs` 通过用户/复习项与核心模型相连。

### 2.1 核心基数

| 联系 | 基数 | 说明 |
| --- | --- | --- |
| 用户 — 课程（创建） | 1:N | 一门课只有一个创建者 |
| 用户 — 课程（加入） | M:N | 通过 `course_members` 携带 owner/editor/viewer |
| 用户 — 来源 | 1:N | 一个用户可有多个平台账号 |
| 来源 — 会话 | 1:N | 同一来源下的外部会话 ID 唯一 |
| 课程 — 会话 | 1:N，可选 | 会话可以暂时不归类；删课程置空 |
| 会话 — 消息 | 1:N | `(conversation_id, seq_no)` 唯一 |
| 用户 — 标签 | 1:N | 标签属于个人，不跨用户共享 |
| 会话 — 标签 | M:N | 通过 `conversation_tags`，带标注人与时间 |
| 消息 — 批注 | 1:N | 一条消息可有多条批注 |
| 用户 — 批注 | 1:N | 批注必须由有编辑权限的用户撰写 |
| 批注 — 复习项 | 1:N | 同一批注可被多个有权限的用户各自复习 |
| 用户 — 复习项 | 1:N | 每人独立的复习队列 |

批注与复习项在 E-R 图中标为弱实体：它们的身份依赖于消息 / 批注，删除上级对象时级联删除。

## 3. 关系模式

31 张表全部位于 `app` schema（12 张基线表 + 迁移新增的 `review_logs`、`api_tokens`、`tag_edges`、`audit_log`、`user_onboarding`、`knowledge_mastery`、`quiz_attempts`、`ai_settings`、`course_materials` 等）。迁移 008 只为观测页条件安装 `pg_stat_statements` 并授权，不新增表；迁移 010 只记录新手指南的收起/重新开始状态，四步进度仍按业务表实时计算；迁移 013 增加会话分类与掌握度、答题记录；迁移 014 增加部署级 AI 供应商配置；迁移 016 增加课程教材与已保存问答资料。

### 3.1 用户 `users`

| 列 | 类型 | 约束 |
| --- | --- | --- |
| id | bigint identity | PK |
| username | varchar(50) | UNIQUE、非空、格式 `^[A-Za-z0-9_]{3,50}$` |
| password_hash | text | 非空、长度 ≥ 32 |
| display_name | varchar(100) | 非空、去空格后非空 |
| system_role | varchar(10) | `student` / `admin` |
| is_active | boolean | 默认 true；停用代替删除 |
| created_at | timestamptz | 默认 now() |

### 3.2 课程 `courses`

| 列 | 类型 | 约束 |
| --- | --- | --- |
| id | bigint identity | PK |
| code | varchar(20) | 非空、格式 `^[A-Za-z0-9-]{2,20}$` |
| name | varchar(100) | 非空 |
| semester | varchar(20) | 非空 |
| instructor / description | varchar / text | 可空 |
| created_by | bigint | FK → users(id) ON DELETE RESTRICT |
| created_at | timestamptz | 默认 now() |

`UNIQUE (created_by, code, semester)`：同一创建者在同一学期不能重复建同编号课程。

### 3.3 课程成员 `course_members`

| 列 | 类型 | 约束 |
| --- | --- | --- |
| course_id | bigint | FK → courses(id) ON DELETE CASCADE |
| user_id | bigint | FK → users(id) ON DELETE CASCADE |
| role | varchar(10) | `owner` / `editor` / `viewer` |
| joined_at | timestamptz | 默认 now() |

`PRIMARY KEY (course_id, user_id)`；部分唯一索引 `course_members_one_owner ON (course_id) WHERE role = 'owner'` 保证每门课最多一个 owner；延迟约束触发器保证事务结束时**恰好**一个 owner。

### 3.4 来源 `sources`

| 列 | 类型 | 约束 |
| --- | --- | --- |
| id | bigint identity | PK |
| owner_id | bigint | FK → users(id) ON DELETE CASCADE |
| platform | varchar(20) | `qoder` / `chatgpt` / `deepseek` / `claude` / `codex` / `opencode` / `learning_space` / `other` |
| account_label | varchar(100) | 默认 `default` |
| created_at | timestamptz | 默认 now() |

`UNIQUE (owner_id, platform, account_label)`：同一用户的同一平台账号只建一条来源。

### 3.5 导入批次 `import_batches`

| 列 | 类型 | 约束 |
| --- | --- | --- |
| id | bigint identity | PK |
| user_id | bigint | FK → users(id) ON DELETE CASCADE |
| source_id | bigint | FK → sources(id) ON DELETE RESTRICT |
| file_name | varchar(255) | 非空 |
| file_sha256 | char(64) | 非空、64 位小写十六进制 |
| file_size | integer | 1 B – 5 MB |
| status | varchar(10) | `preview` / `imported` / `failed` / `expired` |
| preview_token | uuid | UNIQUE |
| payload | jsonb | 可空；仅预览期保存解析结果，导入成功后置 NULL |
| summary | jsonb | 非空、必须是 JSON 对象 |
| created_at / expires_at | timestamptz | `expires_at > created_at` |
| imported_at | timestamptz | 可空 |

这是一张操作型/暂存表，用于跨请求保存预览状态，避免把解析结果放在进程内存中。

### 3.6 会话 `conversations`

| 列 | 类型 | 约束 |
| --- | --- | --- |
| id | bigint identity | PK |
| source_id | bigint | FK → sources(id) ON DELETE RESTRICT |
| course_id | bigint | FK → courses(id) ON DELETE SET NULL |
| external_id | varchar(200) | 非空、去空格后非空 |
| title | varchar(255) | 非空 |
| started_at / ended_at | timestamptz | 可空；`ended_at >= started_at` |
| is_archived | boolean | 默认 false |
| mode | varchar(10) | `theory` / `quiz`，默认 `theory`；迁移 013 新增 |
| created_at | timestamptz | 默认 now() |

`UNIQUE (source_id, external_id)`：同一来源内外部会话 ID 唯一，是重复导入去重的依据。

### 3.7 消息 `messages`

| 列 | 类型 | 约束 |
| --- | --- | --- |
| id | bigint identity | PK |
| conversation_id | bigint | FK → conversations(id) ON DELETE CASCADE |
| seq_no | integer | `> 0` |
| sender | varchar(10) | `user` / `assistant` / `system` |
| content | text | 去空格后非空 |
| created_at | timestamptz | 默认 now() |
| embedding | vector(1536) | 可空；迁移 004 新增，仅混合检索启用时写入 |
| embedding_model / embedded_at | text / timestamptz | 可空；记录向量来源与时间，便于重算 |

`UNIQUE (conversation_id, seq_no)`：会话内消息序号唯一；重复导入时 `ON CONFLICT DO NOTHING`。向量列是派生数据，不属于业务范式讨论；它不参与任何唯一键，删除后可由 `scripts/embed_messages.py` 重新生成。

### 3.8 标签 `tags`

| 列 | 类型 | 约束 |
| --- | --- | --- |
| id | bigint identity | PK |
| owner_id | bigint | FK → users(id) ON DELETE CASCADE |
| name | varchar(50) | 非空 |
| kind | varchar(20) | `knowledge_point` / `topic` / `custom` |
| color | varchar(7) | `^#[0-9A-Fa-f]{6}$` |
| created_at | timestamptz | 默认 now() |

`UNIQUE (owner_id, name)`：标签是个人资产，同名标签在用户内唯一。

### 3.9 会话标签 `conversation_tags`

| 列 | 类型 | 约束 |
| --- | --- | --- |
| conversation_id | bigint | FK → conversations(id) ON DELETE CASCADE |
| tag_id | bigint | FK → tags(id) ON DELETE CASCADE |
| created_by | bigint | FK → users(id) ON DELETE CASCADE |
| created_at | timestamptz | 默认 now() |

`PRIMARY KEY (conversation_id, tag_id)`。触发器校验：标签必须属于标注人；标注人必须是会话所有者或课程 owner/editor。

### 3.10 批注 `annotations`

| 列 | 类型 | 约束 |
| --- | --- | --- |
| id | bigint identity | PK |
| message_id | bigint | FK → messages(id) ON DELETE CASCADE |
| user_id | bigint | FK → users(id) ON DELETE CASCADE |
| kind | varchar(15) | `note` / `question` / `correction` / `summary` |
| content | text | 去空格后非空 |
| status | varchar(10) | `open` / `resolved` |
| created_at / updated_at | timestamptz | `updated_at` 由触发器维护 |

触发器校验：只有会话所有者或课程 owner/editor 能创建/迁移批注。

### 3.11 复习项 `review_items`

| 列 | 类型 | 约束 |
| --- | --- | --- |
| id | bigint identity | PK |
| user_id | bigint | FK → users(id) ON DELETE CASCADE |
| annotation_id | bigint | FK → annotations(id) ON DELETE CASCADE |
| status | varchar(10) | `pending` / `reviewing` / `mastered` |
| due_date | date | 默认 current_date |
| interval_days | integer | `> 0` |
| review_count | integer | `>= 0` |
| last_reviewed_at | timestamptz | 可空 |
| created_at | timestamptz | 默认 now() |

`UNIQUE (user_id, annotation_id)`：同一个人不能重复把同一批注加入队列；但不同用户可以各自复习同一批注，这是共享课程场景的刻意设计。

### 3.12 Text2SQL 日志 `text2sql_log`

| 列 | 类型 | 约束 |
| --- | --- | --- |
| id | bigint identity | PK |
| user_id | bigint | FK → users(id) ON DELETE CASCADE |
| question | text | 非空 |
| generated_sql | text | 可空；被拒绝或生成失败时可能为空 |
| status | varchar(10) | `success` / `rejected` / `error` |
| error_message | text | 可空 |
| latency_ms | integer | `>= 0` 或 NULL |
| row_count | integer | `>= 0` 或 NULL |
| created_at | timestamptz | 默认 now() |

`row_count`、`latency_ms` 是执行结果快照，属于审计意义上的受控冗余，不参与学习数据的一致性。

### 3.13 复习事件 `review_logs`（迁移 001）

| 列 | 类型 | 约束 |
| --- | --- | --- |
| id | bigint identity | PK |
| user_id | bigint | FK → users(id) ON DELETE CASCADE |
| review_item_id | bigint | FK → review_items(id) ON DELETE SET NULL |
| action | varchar(10) | `review` / `mastered` / `reset` |
| event_id | uuid | 可空；与 user_id 组成唯一键 |
| interval_days | integer | `> 0` |
| due_date | date | 非空 |
| review_count | integer | `>= 0` |
| created_at | timestamptz | 默认 now() |

`review_items` 只保存最新聚合状态，`review_logs` 记录每一次复习动作，供热力图、留存统计与离线 outbox 幂等重放使用。`UNIQUE (user_id, event_id)` 保证同一客户端事件只落一次；普通页面操作不传 `event_id`，不受影响。

### 3.14 采集令牌 `api_tokens`（迁移 003、006）

| 列 | 类型 | 约束 |
| --- | --- | --- |
| id | bigint identity | PK |
| user_id | bigint | FK → users(id) ON DELETE CASCADE |
| name | varchar(60) | 非空、去空格后 1–60 字符 |
| token_prefix | varchar(12) | 可读前缀，便于识别 |
| token_hash | bytea | UNIQUE；只存 SHA-256 |
| scopes | text[] | 默认 `{read,ingest}`；CHECK 为非空且是 `read/ingest/annotate` 的子集 |
| window_started_at | timestamptz | 当前固定窗口起点 |
| window_count | integer | `>= 0`，每分钟最多 60 次 |
| last_used_at | timestamptz | 可空 |
| created_at | timestamptz | 默认 now() |
| revoked_at | timestamptz | 可空；撤销后认证失败 |

令牌明文只在创建响应中返回一次；服务端不保存可逆密文。`(user_id, created_at DESC)` 索引用于令牌管理页。作用域由服务端逐端点校验：`read` 允许搜索与会话读取，`ingest` 允许写入统一 JSON，`annotate` 才允许 MCP 写批注；默认不授予写批注权限。

### 3.15 标签先修关系 `tag_edges`（迁移 005）

| 列 | 类型 | 约束 |
| --- | --- | --- |
| id | bigint identity | PK |
| from_tag_id | bigint | FK → tags(id) ON DELETE CASCADE |
| to_tag_id | bigint | FK → tags(id) ON DELETE CASCADE |
| created_at | timestamptz | 默认 now() |

- `UNIQUE (from_tag_id, to_tag_id)` 阻止重复边，`CHECK (from_tag_id <> to_tag_id)` 阻止自环，`(to_tag_id)` 索引支持反向“后继”查询。
- 表不冗余 `owner_id`：标签已带属主，边的属主由端点决定。触发器 `check_tag_edge_access` 要求两端标签属于同一用户，并用递归 CTE 检查 `to_tag_id` 是否已经可达 `from_tag_id`，是则拒绝插入，从而在数据库层保证有向无环图。
- 先修链查询使用递归 CTE；标签删除时边随外键级联删除。

### 3.16 审计历史 `audit_log`（迁移 007）

| 列 | 类型 | 约束 |
| --- | --- | --- |
| id | bigint identity | PK |
| occurred_at | timestamptz | 默认 now() |
| actor_user_id | bigint | FK → users(id) ON DELETE SET NULL；NULL 表示系统操作 |
| table_name | text | `courses` / `course_members` / `users` |
| action | text | `insert` / `update` / `delete` |
| row_pk | jsonb | 非空；课程/用户为 `{id}`，成员为 `{course_id, user_id}` |
| changed_columns | text[] | 变更列名，不含值；排除 `password_hash` |

- 通用触发器 `audit_row_change()` 通过 `TG_TABLE_NAME`、`TG_OP`、`TG_ARGV` 识别对象与主键列，用 `to_jsonb(OLD/NEW)` 的键级差集生成 `changed_columns`。
- 操作者从事务内 GUC `app.actor_user_id` 读取；课程服务与管理员的启停操作用 `set_actor()` 在同一事务内设置，业务回滚则审计一并回滚。
- 触发器函数 `SECURITY DEFINER`，应用角色不需要 `audit_log` 的写权限；`ls_app` 仅被授予 `SELECT`。清理函数 `prune_audit_log(retain_days)` 同样以属主身份执行，至少保留 90 天。
- `messages`、`annotations`、`review_items` 等学习内容表不建审计触发器，避免管理员通过审计时间线推断或读取正文/批注内容。

### 3.17 新手指南状态 `user_onboarding`（迁移 010）

| 列 | 类型 | 约束 |
| --- | --- | --- |
| user_id | bigint | PK，FK → users(id) ON DELETE CASCADE |
| status | varchar(12) | `pending` / `skipped` / `completed`，默认 `pending` |
| created_at | timestamptz | 默认 now() |
| updated_at | timestamptz | 默认 now()，更新时刷新 |

- 只存用户主动“收起/重新开始”的状态；课程、导入、批注、复习四步是否完成始终按当前业务数据实时计算，避免状态与事实脱节。
- 首次登录且四步均为零进度时插入 `pending` 并跳转 `/welcome`；已有任意进度或已存在状态行的用户不被强制跳转。
- `ls_app` 拥有该表的增删改查权限，便于服务层直接更新。

### 3.18 知识点掌握度 `knowledge_mastery`（迁移 013）

| 列 | 类型 | 约束 |
| --- | --- | --- |
| id | bigint identity | PK |
| user_id | bigint | FK → users(id) ON DELETE CASCADE |
| course_id | bigint | FK → courses(id) ON DELETE CASCADE |
| tag_id | bigint | FK → tags(id) ON DELETE CASCADE |
| score | smallint | 非空、1–10，默认 1 |
| last_score | smallint | 可空、1–10 |
| sample_count | integer | 非空、≥ 0 |
| created_at / updated_at | timestamptz | 默认 now()，更新掌握度时刷新 |

- `UNIQUE (user_id, course_id, tag_id)`：同一个人在同一课程下每个知识点只有一条掌握度。
- 知识点复用 `tags`：标签仍属于个人，但掌握度按“用户 × 课程 × 标签”记录；共享课程里成员可以复用同一批知识点标签，分数互不影响。
- 触发器 `check_mastery_access` 校验：用户必须是课程成员，标签必须确实出现在该课程的会话上；避免为无关标签或未参与课程写分。
- 分数只由 `quiz_attempts` 评分触发器维护，页面不提供直接改分入口；`last_score` 保留最近一次作答，便于解释曲线。

### 3.19 答题记录 `quiz_attempts`（迁移 013）

| 列 | 类型 | 约束 |
| --- | --- | --- |
| id | bigint identity | PK |
| user_id | bigint | FK → users(id) ON DELETE CASCADE |
| course_id | bigint | FK → courses(id) ON DELETE CASCADE |
| tag_id | bigint | FK → tags(id) ON DELETE CASCADE |
| conversation_id | bigint | FK → conversations(id) ON DELETE CASCADE |
| question_message_id | bigint | FK → messages(id) ON DELETE CASCADE，UNIQUE |
| answer_message_id | bigint | FK → messages(id) ON DELETE SET NULL，可空 |
| reference_answer | text | 非空 |
| key_points | text[] | 默认空数组 |
| score | smallint | 可空、1–10；未评分时为 NULL |
| feedback | text | 可空 |
| created_at / answered_at | timestamptz | 作答后写入 answered_at |

- `quiz_attempts` 同时承载“题目”和“作答”：出题时先插入一行（`score IS NULL`），用户提交后更新作答消息、分数、反馈与 `answered_at`。
- `quiz_attempts_state_check` 保证状态一致：未评分时不得有作答消息或作答时间；已评分时必须有作答时间。
- 触发器 `check_quiz_attempt_access` 校验会话属于本人、`mode='quiz'`、课程一致、题目/答案消息属于同一会话，且知识点确实关联到该课程。
- 触发器 `apply_mastery_from_attempt` 在 `score` 首次写入或变化时更新 `knowledge_mastery`：首次取本次得分，之后按 `0.6×旧分 + 0.4×本次` 平滑并限制在 1–10。这样“根据出题对话推出掌握情况”有可审计的事件来源。

### 3.20 AI 供应商配置 `ai_settings`（迁移 014）

| 列 | 类型 | 约束 |
| --- | --- | --- |
| id | smallint | PK，固定为 1（单例） |
| llm_enabled / embedding_enabled | boolean | 默认 true |
| llm_base_url / llm_model | text | 非空 |
| llm_api_key_enc | bytea | 可空；`pgp_sym_encrypt` 密文 |
| embedding_base_url / embedding_model | text | 非空 |
| embedding_dim | integer | 1–4096 |
| embedding_api_key_enc | bytea | 可空；`pgp_sym_encrypt` 密文 |
| updated_by | bigint | FK → users(id) ON DELETE SET NULL |
| updated_at | timestamptz | 保存时刷新 |

- 这是**部署级单例**，不是每用户配置；Web 部署由管理员维护，桌面个人模式下本地管理员同时是学习者。
- API Key 不落明文：写入时调用 `pgp_sym_encrypt(..., 'cipher-algo=aes256')`，读取时在事务内解密；页面只拿到末四位掩码。解密密钥优先 `AI_SETTINGS_KEY`，否则从 `SESSION_SECRET` 派生；轮换后旧密文无法解密，页面提示重新保存。
- 环境变量仍是默认值与强制降级开关：数据库行不存在时完全使用 `.env`；行存在时非空字段覆盖环境变量，空 Key 回退环境变量。`SUGGEST_MODE` / `TUTOR_MODE` / `TEXT2SQL_MODE` / `EMBEDDING_MODE` 仍可强制关闭。
- 测试连接只发送最小请求（`/models` 或 `/chat/completions`、`/embeddings`），不写日志、不返回 Key。

### 3.21 知识点 `knowledge_points`（迁移 015）

| 列 | 类型 | 约束 |
| --- | --- | --- |
| id | bigint | PK |
| course_id | bigint | NOT NULL，FK → courses(id) ON DELETE CASCADE |
| name | varchar(80) | 非空；`UNIQUE (course_id, lower(btrim(name)))` |
| description | text | 可空 |
| origin | varchar(10) | `manual` / `llm` |
| created_by | bigint | FK → users(id) ON DELETE SET NULL |
| created_at / updated_at | timestamptz | 默认 now() |

知识点属于课程，课程成员天然共享；群组共享课程即共享其知识点。旧 `tags(kind='knowledge_point')` 在迁移 015 中按课程去重回填，无法映射的掌握度记录会让迁移失败而不是静默丢数据。

### 3.22 会话知识点 `conversation_knowledge_points`（迁移 015）

`(conversation_id, knowledge_point_id)` 复合主键，附带 `origin`、`confidence`、`created_by`。触发器 `check_conversation_knowledge_point` 保证两者属于同一门课程。

### 3.23 群组 `study_groups` / `group_members`（迁移 015）

- `study_groups(id, name, description, owner_id, join_code?, created_at, updated_at)`；`join_code` 唯一（可空）。
- `group_members(group_id, user_id, role in ('leader','member'), joined_at)`，复合主键；部分唯一索引 `group_members_one_leader` 保证每群一个组长。
- 触发器 `create_group_leader` 在建群时自动写入组长；`protect_group_leader` 阻止直接删除组长。

### 3.24 群组共享 `group_courses` / `group_conversations` / `group_knowledge_points`（迁移 015）

三张类型化共享表，字段一致：`(group_id, 资源 id, permission in ('read','comment'), shared_by, shared_at)`。触发器校验共享者是群成员、分享课程时能访问该课程。共享课程的会话与知识点按 `group_courses` **派生可见**，不物化共享行。

### 3.25 批注线程（迁移 015）

`annotations` 增加 `group_id`（FK → study_groups）与 `parent_id`（自引用）。触发器 `check_annotation_group` 校验：作者是组员、消息所在会话已共享给该组、回复必须同一条消息且同组；私密批注不能被他人回复。

### 3.26 课程资料 `course_materials`（迁移 016）

| 列 | 类型 | 约束 |
| --- | --- | --- |
| id | bigint | PK |
| course_id | bigint | NOT NULL，FK → courses(id) ON DELETE CASCADE |
| kind | text | `textbook` / `answer` |
| title | text | NOT NULL |
| citation | text | 默认空串；书目、作者、版次与页码 |
| excerpt | text | 默认空串；教材正文或 AI 回答正文 |
| question | text | 默认空串；`answer` 类型保存对应提问 |
| source_message_id | bigint | UNIQUE，FK → messages(id) ON DELETE SET NULL；同一条回答只能入库一次 |
| knowledge_point_id | bigint | FK → knowledge_points(id) ON DELETE SET NULL |
| created_by | bigint | FK → users(id) ON DELETE SET NULL |

索引 `course_materials_course_idx(course_id, id DESC)` 服务课程资料列表。写入由应用层校验课程 `editor` 角色；理论答疑检索时只读取 `app.can_read_course(course_id, user_id)` 为真的行，因此课程成员共享教材与已保存问答，群组共享课程也同样生效。回答入库使用 `ON CONFLICT (source_message_id) DO NOTHING` 保证幂等。

### 3.27 群组讨论 `group_posts`（迁移 017）

| 列 | 类型 | 约束 |
| --- | --- | --- |
| id | bigint | PK |
| group_id | bigint | NOT NULL，FK → study_groups(id) ON DELETE CASCADE |
| author_id | bigint | NOT NULL，FK → users(id) ON DELETE CASCADE |
| parent_id | bigint | FK → group_posts(id) ON DELETE CASCADE；为空是主帖 |
| content | text | NOT NULL；`btrim` 后非空，且不超过 4000 字符 |
| created_at / updated_at | timestamptz | 默认 `now()`；更新由触发器刷新 |

索引 `group_posts_group_idx(group_id, created_at DESC, id DESC)` 服务群组页的倒序列表，`group_posts_parent_idx` 与 `group_posts_author_idx` 服务回复归集与“我发过的帖”。触发器 `trg_group_posts_member` 调用 `app.check_group_post()`：校验作者是群成员、`parent_id` 指向同群主帖（回复不得再被回复）；`trg_group_posts_updated_at` 刷新 `updated_at`。

### 3.28 群内 AI `group_ai_sessions` / `group_ai_messages`（迁移 017）

| 列 | 类型 | 约束 |
| --- | --- | --- |
| group_ai_sessions.id | bigint | PK |
| group_ai_sessions.group_id | bigint | NOT NULL，FK → study_groups(id) ON DELETE CASCADE |
| group_ai_sessions.created_by | bigint | NOT NULL，FK → users(id) ON DELETE CASCADE |
| group_ai_sessions.title | text | NOT NULL；`btrim` 后非空，应用层限 120 字符 |
| group_ai_messages.id | bigint | PK |
| group_ai_messages.session_id | bigint | NOT NULL，FK → group_ai_sessions(id) ON DELETE CASCADE |
| group_ai_messages.group_id | bigint | NOT NULL，FK → study_groups(id) ON DELETE CASCADE |
| group_ai_messages.author_id | bigint | FK → users(id) ON DELETE SET NULL；`assistant` 消息为空 |
| group_ai_messages.sender | text | `user` / `assistant` |
| group_ai_messages.content | text | NOT NULL；`btrim` 后非空 |

`group_ai_messages` 冗余 `group_id`，使“我所在群组的问答”能由 `app.is_group_member` 一次过滤，不必回连会话表。索引 `group_ai_sessions_group_idx`、`group_ai_messages_session_idx`、`group_ai_messages_group_idx` 分别服务群组页会话列表、会话内消息与跨组问答视图。触发器 `trg_group_ai_sessions_member` / `trg_group_ai_messages_member` 校验创建人、提问人是群成员且消息与会话同群，`trg_group_ai_sessions_updated_at` 刷新会话 `updated_at`。

AI 回答的上下文只由“这个群组已共享的内容”拼装：共享会话的消息、共享课程带出的会话、共享课程资料与共享知识点。服务层先用 `app.can_read_conversation` / `app.can_read_course` 过滤，再截断到 6000 字符、10 条片段，因此组员在群组之外无权访问的内容不会经 AI 泄漏。调用沿用部署级 AI 设置（`tutor_service.chat_completion`）；未配置云端模型时走离线规则回答，页面标注当前模式。

## 4. 范式分析

### 4.1 第一范式（1NF）

所有列都是原子值。标签、课程成员、会话标签均使用关联表，不存逗号分隔字符串；消息正文整体作为 `text`，不在数据库内拆分句子。

### 4.2 第二范式（2NF）

所有实体表使用单列代理主键，不存在“非主属性依赖复合主键的一部分”：

- `course_members` 的非键属性 `role`、`joined_at` 依赖完整主键 `(course_id, user_id)`。
- `conversation_tags` 的非键属性 `created_by`、`created_at` 依赖完整主键 `(conversation_id, tag_id)`。

### 4.3 第三范式（3NF）与 BCNF

核心表无非主属性之间的传递依赖：

- `conversations` 不冗余 `owner_id`，通过 `source_id → sources.owner_id` 取得所有者；否则会引入 `conversation → source → owner` 的传递依赖。
- `messages` 不冗余课程、来源、所有者；这些信息通过会话关联取得。
- 不保存 `message_count`、`conversation_count` 等可派生计数；统计页全部实时 `COUNT`。
- `md5(content)` 使用表达式索引而不是生成列，避免 `id → content → content_hash` 的传递依赖；同时仍能支持跨会话查重。
- `courses.created_by` 表示“创建者”，`course_members(role='owner')` 表示“当前所有者”。两者语义不同，允许所有权转移，因此不构成冗余。
- `review_items.user_id` 与 `annotations.user_id` 表示不同的主体：批注作者与复习者。共享课程中两者可以不同。

候选键：

- `users(username)`
- `courses(created_by, code, semester)`
- `sources(owner_id, platform, account_label)`
- `conversations(source_id, external_id)`
- `messages(conversation_id, seq_no)`
- `tags(owner_id, name)`
- `review_items(user_id, annotation_id)`
- `course_members(course_id, user_id)`、`conversation_tags(conversation_id, tag_id)` 为复合主键

除上述候选键外，没有其他决定因素决定非主属性，核心表满足 BCNF。

### 4.4 受控冗余

| 位置 | 冗余内容 | 原因 | 一致性措施 |
| --- | --- | --- | --- |
| `import_batches.payload` | 解析后的会话/消息 JSON | 跨请求预览需要持久化；导入成功后清空 | 成功后 `payload = NULL`；30 分钟过期 |
| `import_batches.summary` | 导入计数快照 | 审计“这次导入新增/跳过/冲突多少” | 事务内一次写入 |
| `text2sql_log.row_count/latency_ms` | 执行结果快照 | 审计与性能统计 | 只追加，不更新业务表 |
| `conversation_tags.created_by` | 标注人 | 共享课程中需要区分谁打了标签 | 触发器校验访问权与标签归属 |

## 5. 完整性约束与删除策略

### 5.1 外键与删除行为

| 子表 | 父表 | 删除行为 | 理由 |
| --- | --- | --- | --- |
| messages | conversations | CASCADE | 删会话即删消息 |
| annotations | messages | CASCADE | 消息不存在则批注无意义 |
| review_items | annotations | CASCADE | 批注删除后复习项失效 |
| conversations | courses | SET NULL | 删课程不删学习记录 |
| conversations | sources | RESTRICT | 有会话的来源不可误删 |
| sources | users | CASCADE | 用户删除时清理其来源 |
| import_batches | sources | RESTRICT | 有批次审计的来源不可删 |
| courses.created_by | users | RESTRICT | 保留课程创建者历史 |
| course_members | courses/users | CASCADE | 成员关系随主体删除 |

用户不做硬删除，使用 `is_active = false` 停用，避免破坏历史批注、复习与审计记录。

### 5.2 触发器

| 触发器 | 时机 | 作用 |
| --- | --- | --- |
| `trg_courses_owner_required` | 课程 INSERT 后，延迟到事务结束 | 新课程在事务结束时必须有 owner |
| `trg_course_members_owner_required` | 成员 INSERT/UPDATE/DELETE 后，延迟到事务结束 | 每门课必须恰好一个 owner（防止删除或降级最后一个 owner） |
| `trg_conversation_tags_access` | 会话标签 INSERT/UPDATE | 标签属于标注人；标注人有会话或课程编辑权 |
| `trg_annotations_access` | 批注 INSERT/UPDATE | 批注人必须有会话或课程编辑权 |
| `trg_review_items_access` | 复习项 INSERT/UPDATE | 复习人必须对批注所属会话有编辑权 |
| `trg_annotations_updated_at` | 批注 UPDATE 前 | 自动维护 `updated_at` |
| `trg_knowledge_mastery_access` | 掌握度 INSERT/UPDATE | 用户是课程成员，知识点关联到该课程 |
| `trg_quiz_attempts_access` | 答题记录 INSERT/UPDATE | 会话属于本人、`mode='quiz'`、课程与消息一致 |
| `trg_quiz_attempts_mastery` | 答题记录评分后 | 按 0.6×旧分 + 0.4×本次更新掌握度 |

两个 owner 约束触发器都使用 `CONSTRAINT TRIGGER ... DEFERRABLE INITIALLY DEFERRED`：前者允许“先插课程、再插 owner 成员”在同一事务内完成；后者在成员增删改后同样延迟到事务结束，重复校验该课程 owner 恰好为 1，因此删除或降级最后一个 owner 会在 `COMMIT` 时以 SQLSTATE 23514 失败并整体回滚。两者共用 `app.check_course_owner_count()`，对已被删除的课程跳过检查，避免级联删除误报。

## 6. 索引设计

| 索引 | 表 / 列 | 用途 |
| --- | --- | --- |
| `course_members_one_owner` | `course_members(course_id) WHERE role='owner'` | 部分唯一索引，保证单 owner |
| `conversations_course_idx` | `(course_id, started_at DESC NULLS LAST)` | 课程详情按时间列会话 |
| `conversations_title_trgm` | GIN `title gin_trgm_ops` | 中文标题子串检索 |
| `messages_content_trgm` | GIN `content gin_trgm_ops` | 中文正文子串检索 |
| `messages_content_md5_idx` | 表达式 `md5(content)` | 跨会话重复内容检测 |
| `messages_conversation_seq_idx` | `(conversation_id, seq_no)` | 会话上下文顺序读取 |
| `messages_embedding_hnsw` | HNSW `(embedding vector_cosine_ops)` | 可选语义召回；仅在存在向量时参与查询 |
| `conversation_tags_tag_idx` | `tag_id` | 按标签反查会话 |
| `annotations_user_status_idx` | `(user_id, status)` | 我的批注 / 待解决筛选 |
| `review_items_queue_idx` | `(user_id, status, due_date) WHERE status <> 'mastered'` | 复习队列部分索引 |
| `import_batches_user_idx` | `(user_id, created_at DESC)` | 最近导入批次 |
| `text2sql_log_user_idx` | `(user_id, created_at DESC)` | 查询历史 |
| `review_logs_user_time_idx` | `(user_id, created_at DESC)` | 个人复习热力图与留存 |
| `review_logs_item_time_idx` | `(review_item_id, created_at DESC)` | 单个复习项的事件回放 |
| `api_tokens_user_idx` | `(user_id, created_at DESC)` | 令牌管理页 |
| `conversations_course_mode_idx` | `(course_id, mode, started_at DESC NULLS LAST)` | 按课程区分理论 / 出题对话 |
| `knowledge_mastery_course_idx` | `(course_id, user_id, score)` | 课程掌握度排序 |
| `knowledge_mastery_tag_idx` | `(tag_id)` | 按知识点回查掌握度 |
| `quiz_attempts_user_idx` | `(user_id, created_at DESC)` | 个人答题历史 |
| `quiz_attempts_course_tag_idx` | `(course_id, tag_id, created_at DESC)` | 知识点作答统计 |
| `quiz_attempts_conversation_idx` | `(conversation_id)` | 单个出题会话的题目列表 |

### 6.1 中文检索取舍

PostgreSQL 内置的 `to_tsvector` 对中文没有词典分词，直接把整段中文当作一个 token，无法满足“搜索一个词、命中一句话”的需求。因此选择：

- `pg_trgm` 三元组 GIN 索引 + `ILIKE '%关键词%'`；
- 查询串中的 `%`、`_`、`\` 通过 `ESCAPE '\'` 转义，避免用户输入变成通配符；
- 1–2 个汉字的查询选择性较差，规划器可能选择顺序扫描；演示数据 420 条时顺序扫描反而更快，索引能力通过强制关闭顺序扫描的计划验证。

### 6.2 可选混合检索

`pg_trgm` 解决“字面相同”，但问“并发控制怎么保证一致性”时不一定命中讲锁与隔离级别的段落。因此增加可选向量通道：

- 迁移 004 引入 `vector` 扩展、`messages.embedding vector(1536)` 与 HNSW cosine 索引；
- 词法候选：标题/正文 `ILIKE` + 时间排序，最多 100 个会话；
- 向量候选：pgvector 0.8+ 启用 `hnsw.iterative_scan=relaxed_order`，过滤条件下推后继续扫描；先在消息级取 Top-N 近邻，再按会话折叠，最多 100 个会话；
- RRF 融合：每个候选得分 `Σ 1/(60 + rank)`，两路都出现的会话自然靠前；
- 两路候选共用同一段可见性条件（本人来源或课程成员），向量列永不出现在 `t2s` 视图中。

阈值和模型都可配置：`EMBEDDING_MODEL`、`EMBEDDING_DIM`、`HYBRID_SEARCH`、`HYBRID_EF_SEARCH`。维度不符、未配置 Key、调用失败都会退回词法，不阻塞搜索。切换镜像、升级 libc 或重建排序规则后，需要对数据库执行 `REINDEX DATABASE`；`verify.schema.index_health` 会用索引查找逐项核对标签数据。

### 6.3 整理建议的数据落点

AI 建议本身不建表：它是用户点击保存前的草稿，只存在于页面表单中。保存时复用已有结构：

- 新标签写入 `app.tags`，依赖 `(owner_id, name)` 唯一键与 `ON CONFLICT` 去重；
- 摘要写入 `app.annotations`，固定 `kind='summary'`，挂在最后一条助手消息上；同一用户在同一会话只保留最新一条总结，重复保存执行 UPDATE，清空则 DELETE；
- 标签与会话的关联仍写入 `app.conversation_tags`，由触发器校验标签归属与课程编辑权。

这样既不引入“建议表”这类操作型实体，也避免把摘要复制到 `conversations` 造成传递依赖。建议调用只读消息、不写库；真正的写入只在用户提交归类表单时发生，并与课程归属、标签勾选处于同一个事务。发送给模型的内容是该用户可编辑会话的前 40 条消息节选，未配置 Key 时不会发生任何外部调用。

### 6.4 知识先修图

标签先修关系是有向无环图（DAG）：一条边 `from → to` 表示“先掌握 from，再学 to”。实现分三层：

- **数据层**：`tag_edges` 只存两个端点与时间；同属主约束与无环约束由触发器完成。环检测使用递归 CTE：插入 `a → b` 前，从 `b` 沿现有边向前走，如果能到达 `a`，说明会成环，直接拒绝。
- **查询层**：`t2s.v_my_tag_prerequisites` 用 `WITH RECURSIVE` 展开传递闭包，并用 `DISTINCT ON (tag_id, prerequisite_tag_id) ... ORDER BY depth` 保留最短距离；页面详情与 Text2SQL 都复用这一思路。
- **展示层**：服务按“无入边的根 → 最长路径层号”计算每个节点的列，同层按名称排序，再用三次贝塞尔曲线连接端点。SVG 由服务端渲染，不依赖前端图库；按课程拆分卡片，避免 59 个标签挤在一张图里。390px 下卡片单列、图区域横向滚动，页面本身不横向溢出。

### 6.5 两类对话与掌握度

会话按用途分成两类，复用同一对 `conversations` / `messages` 基表：

- `mode='theory'`：学习理论知识的对话，导入的历史会话默认归入此类；它提供上下文，但不直接产生掌握度。
- `mode='quiz'`：AI 根据课程理论对话与当前掌握度出题、用户作答、AI 评分的对话；评分写入 `quiz_attempts`，再由触发器维护 `knowledge_mastery`。

`app.v_theory_dialogues` / `app.v_quiz_dialogues` 只做结构分类与消息聚合；`t2s` 层再包一层 `security_barrier` 视图，按 `app.user_id` 过滤本人或共享课程。应用内 AI 会话的 `sources.platform='learning_space'`，仍然沿用同一套会话可见性、搜索与导出逻辑。

掌握度不是模型直接给出的结论，而是可追溯的聚合：每道题先落 `quiz_attempts`，评分后由 `apply_mastery_from_attempt()` 更新；因此可以用 SQL 复算、解释“为什么是这个分数”，也能在无模型时用离线规则评分继续跑通闭环。

## 7. 权限模型

### 7.1 系统角色

- `student`：使用课程、导入、批注、复习、统计、Text2SQL。
- `admin`：只访问 `/admin` 与聚合统计；所有课程/会话/导入路由都会拒绝管理员。

### 7.2 课程角色

| 操作 | owner | editor | viewer | admin |
| --- | --- | --- | --- | --- |
| 查看课程 / 会话 / 消息 | ✓ | ✓ | ✓ | ✗ |
| 编辑课程、共享成员 | ✓ | ✗ | ✗ | ✗ |
| 导入、归类会话、打标签、写摘要 | ✓ | ✓ | ✗ | ✗ |
| 新建 / 编辑批注 | ✓ | ✓ | ✗ | ✗ |
| 复习打卡 | ✓ | ✓ | ✗ | ✗ |
| 删除课程 | ✓（会话置空） | ✗ | ✗ | ✗ |
| 管理用户 | ✗ | ✗ | ✗ | ✓ |
| 查看数据库观测与审计 | ✗ | ✗ | ✗ | ✓（仅聚合与元数据） |

三层防护：

1. **服务层**：`permissions.require_course_role` / `require_conversation_edit` 检查角色。
2. **SQL 作用域**：列表与会话查询强制带 `s.owner_id = uid OR EXISTS (course_members ...)` 条件。
3. **数据库层**：触发器阻止越权写；约束阻止非法数据；Text2SQL 使用独立只读角色。

### 7.3 采集令牌与扩展

- 令牌属于单个用户，管理员也无法读取明文或列表；认证时对 `token_hash` 做常量时间比较，并拒绝已撤销令牌与停用账号。
- 固定窗口计数更新在同一条 `UPDATE ... RETURNING` 中完成，避免并发请求绕过限流；每分钟 60 次。
- 浏览器扩展只申请 `activeTab` / `storage`，学习空间地址的访问权限在首次发送时按需请求；内容脚本不自行上传、不轮询。
- Bearer 接口复用导入事务，并按 `course_code` 只映射到当前用户可编辑的课程；管理员被拒绝参与采集。

### 7.4 审计与只读边界

`audit_log` 对 `ls_app` 只授予 `SELECT`；写入由 `SECURITY DEFINER` 触发器完成，清理走至少保留 90 天的 `app.prune_audit_log(integer)`，且 `PUBLIC` 无执行权限。审计只记录对象、主键与变更列名，不记录字段值；`password_hash` 不进入列名；消息、批注、复习内容表不开启审计。管理员页面因此只能回答“谁改了哪条课程/成员/账号”，不能回答“他写了什么”。

### 7.5 观测页与执行计划

`/admin/observability` 读取 `pg_stat_database`、`pg_stat_io`、`pg_stat_user_tables`、`pg_stat_user_indexes` 与可选的 `pg_stat_statements`，只做聚合与展示。页面没有 SQL 输入框；执行计划仅接受 4 个白名单键，使用 `EXPLAIN (FORMAT JSON)` 估算而不执行。慢查询只保留 SELECT/WITH/INSERT/UPDATE/DELETE，并排除 `pg_stat_statements` 与 `EXPLAIN` 自身。迁移 008 在扩展可用时条件创建 `pg_stat_statements`，`ls_app` 通过 `pg_read_all_stats` 读取集群统计；未预加载扩展时页面降级，不影响其他管理功能。管理员因此能判断“库是否健康”，但不能借观测页读取消息或批注正文。

### 7.6 群组权限

群组权限由 `SECURITY DEFINER` 的 `app.is_group_member(group_id, user_id)` 与 `app.group_role(group_id, user_id)` 提供，服务层与 t2s 视图复用同一份判断，不各写一套。

| 操作 | leader | member | 非成员 / admin |
| --- | --- | --- | --- |
| 查看群组、成员、共享内容、讨论、群内 AI | ✓ | ✓ | ✗ |
| 发帖与回复 | ✓ | ✓ | ✗ |
| 删除自己的帖，删除本群任意帖 | ✓ | 仅自己的 | ✗ |
| 开 AI 会话、在群里提问 | ✓ | ✓ | ✗ |
| 共享自己可访问的课程 / 会话 / 知识点，撤销自己的共享 | ✓ | ✓ | ✗ |
| 编辑群组、增删成员、撤销他人共享、删除群组 | ✓ | ✗ | ✗ |

三层防护与课程一致：服务层 `require_member` / `require_leader`，应用层查询带 `app.is_group_member` 或成员表连接，数据库层由迁移 017 的三个触发器拒绝非成员写入和跨群关联。讨论与 AI 消息因此不会被非成员读到，也不会被绕过服务层的直接写入污染。

共享的边界是「资源的直接访问权」：课程要求本人是课程成员，会话要求本人是来源所有者或课程成员；因为群组共享才读到的会话不能再次转发到另一个群组，避免资源静默扩散。组长行由触发器保护，单独删除会被拒绝；删除整个群组时随级联清理放行（迁移 018 修正了此前删除群组被拦截的问题）。

## 8. Text2SQL 权限视图

`sql/views.sql` 定义了 25 个 `t2s` 视图，全部使用 `WITH (security_barrier = true)`，以视图属主（postgres）权限读取 `app` 基表，`t2s_reader` 只被授予这些视图的 `SELECT`。

| 视图 | 内容 |
| --- | --- |
| `v_my_courses` | 可访问课程、我的角色、会话/消息计数 |
| `v_my_conversations` | 可访问会话、课程、来源、消息数、标签数组 |
| `v_my_messages` | 可访问消息正文与所属会话/课程 |
| `v_my_tags` | 我创建的标签及使用次数 |
| `v_my_conversation_tags` | 可访问会话上的标签关系 |
| `v_my_annotations` | 可访问会话上的批注 |
| `v_my_review_items` | 我自己的复习项 |
| `v_my_course_stats` | 课程维度会话/消息/批注计数 |
| `v_my_monthly_activity` | 最近 12 个月活跃度，空月补零 |
| `v_my_tag_stats` | 标签使用统计 |
| `v_my_sender_stats` | 按课程统计提问/助手消息量 |
| `v_my_import_stats` | 我的导入批次 |
| `v_my_t2s_stats` | 我的 Text2SQL 查询历史 |
| `v_my_tag_edges` | 我的标签之间的直接先修关系 |
| `v_my_tag_prerequisites` | 先修传递闭包，带最短距离 `depth` |
| `v_my_theory_conversations` | 理论对话：课程、平台、消息数与标签 |
| `v_my_quiz_conversations` | 出题对话：消息数、已答题数、平均分与最近作答时间 |
| `v_my_knowledge_mastery` | 当前用户各课程知识点的 1–10 分掌握度 |
| `v_my_knowledge_points` | 可访问课程下的知识点与所属课程 |
| `v_my_imported_conversations` | 我导入的会话及其课程归类 |
| `v_my_groups` | 我所在群组的名称、角色与成员数 |
| `v_my_group_members` | 我所在群组的成员名单 |
| `v_my_group_mastery` | 组内掌握度聚合，只给聚合值、隐藏个人分数 |
| `v_my_group_posts` | 我所在群组的讨论主帖与回复 |
| `v_my_group_ai_messages` | 我所在群组的 AI 问答记录 |

用户身份通过事务内的 `set_config('app.user_id', <id>, true)` 注入；`nullif(current_setting('app.user_id', true), '')::bigint` 在未设置时返回 NULL，视图返回 0 行。`t2s_reader` 的角色级设置：

```sql
ALTER ROLE t2s_reader SET default_transaction_read_only = on;
ALTER ROLE t2s_reader SET statement_timeout = '3s';
ALTER ROLE t2s_reader SET idle_in_transaction_session_timeout = '5s';
ALTER ROLE t2s_reader SET lock_timeout = '2s';
```

`t2s_reader` 对 `app` schema 没有任何基线权限，因此即使 SQL 守卫被绕过，也无法读取基表或执行写操作。

应用层的 SQL 守卫以 `sqlglot` 的 PostgreSQL AST 为主：只接受单条 SELECT/WITH/UNION，遍历语法树拒绝嵌套 DML、`SELECT INTO`、`FOR UPDATE`、表函数和 `pg_*` / `lo_*` / `dblink` 等函数；所有 `FROM` / `JOIN` 对象必须属于 25 个 `t2s` 视图或当前语句定义的 CTE。正则黑名单保留为第二层，匹配前先屏蔽字符串字面量与引用标识符，避免正文关键词误伤。

守卫通过后先做执行计划预检：在同一只读角色下执行 `EXPLAIN (FORMAT JSON)`，不实际取数；根节点 `Total Cost` 超过 500000 或 `Plan Rows` 超过 200000 时拒绝，预检超时 1 秒。阈值可通过 `TEXT2SQL_MAX_COST`、`TEXT2SQL_MAX_EST_ROWS` 调整，预检拒绝写入 `text2sql_log.status = 'rejected'`。

### 8.1 评测方法

安全边界之外，Text2SQL 的效果由固定金标准数据集度量：30 题覆盖课程统计、关键词检索、排行、复习与批注；每题给出金标准 SQL 与用户。评测器分别执行金标准与生成 SQL，按“列集合 + 行多重集”比较结果，避免 SQL 文本不同造成误判；10 条恶意 SQL 与 2 条跨用户用例单独统计拦截率。离线 mock 基线为 17/30，金标准与生成 SQL 合法率均为 100%，越权拦截 12/12；真实模型通过 `--provider llm` 复测。

### 8.2 RLS 对比实验

`app/services/rls_experiment.py` 只在 `force_rollback` 事务内建对象：随机 schema、NOLOGIN 探针角色、`sources` / `course_members` 与两张 `conversations` 克隆表。一张克隆表不启用策略，用显式 WHERE 过滤；另一张启用 `FORCE ROW LEVEL SECURITY`，策略与视图相同的“来源所有者或课程成员”谓词。三种方式都通过事务内 `set_config('app.user_id', <id>, true)` 识别当前用户，事务结束全部回滚。

结果为三种方式行集合一致；`security_barrier` 视图出现 `Subquery Scan`，应用层 WHERE 与 RLS 的执行计划相同（GUC 比较 + hashed SubPlan），GUC 未设置时视图与 RLS 均返回 0 行。RLS 的注意点：表属主和超级用户默认绕过策略，必须 `FORCE ROW LEVEL SECURITY` 并用独立运行角色；策略需要逐表维护。因此个人场景保留视图方案，实验用于答辩与多租户演进的参考。

## 9. 事务与并发

### 9.1 导入确认事务

```
BEGIN
  SELECT ... FROM import_batches WHERE id = ? FOR UPDATE   -- 防止同一预览被重复确认
  校验 token 所有权 / 状态 / 过期时间
  pg_advisory_xact_lock(source_id)                          -- 同一来源串行导入
  UPSERT sources
  INSERT / UPDATE conversations（按 source_id + external_id）
  INSERT messages ... ON CONFLICT (conversation_id, seq_no) DO NOTHING
  get-or-create tags；INSERT conversation_tags ... ON CONFLICT DO NOTHING
  UPDATE import_batches SET status='imported', payload=NULL, summary=...
COMMIT
```

任一步失败则整体回滚；随后在独立事务中把批次标记为 `failed`，不影响已经导入的历史数据。

### 9.2 复习事务

`review_once` 在事务中先 `SELECT ... FOR UPDATE` 读取复习项与 FSRS 状态，用应用层 `fsrs.schedule()` 计算稳定性、难度与新间隔，再执行单条 `UPDATE ... RETURNING`：

```sql
UPDATE app.review_items
   SET review_count = review_count + 1,
       interval_days = %(interval)s,
       due_date = current_date + %(interval)s,
       status = CASE WHEN status = 'pending' THEN 'reviewing' ELSE status END,
       last_reviewed_at = now(),
       fsrs_stability = %(stability)s,
       fsrs_difficulty = %(difficulty)s,
       fsrs_lapses = %(lapses)s
 WHERE id = %(id)s AND user_id = %(user_id)s
 RETURNING interval_days, due_date, review_count,
           fsrs_stability, fsrs_difficulty, fsrs_lapses;
```

行锁保证同一复习项串行更新；调度结果是参数而不是 SQL 表达式，避免把浮点公式塞进数据库。`REVIEW_ALGORITHM=simple` 时仍使用旧的 `LEAST(interval_days * 2, 60)` 回退路径，便于对照。

### 9.3 验收脚本事务

`scripts/verify.py` 在演示库上开启外层事务执行全部写入检查，最后主动抛出 `Rollback`，保证验收结束后演示库计数不变。

### 9.4 出题与评分事务

出题时先构建上下文（只读），模型或离线模板返回题目后再在单个事务中写入题目消息与 `quiz_attempts`；评分时同样先算分，再在一个事务中写入用户答案、AI 反馈并更新 `quiz_attempts`。掌握度由 `AFTER UPDATE OF score` 触发器在同一事务内更新，因此“答案、反馈、分数、掌握度”要么一起提交，要么一起回滚。

同一道题只允许评分一次：`quiz_attempts.score` 已非空时服务层返回 409，数据库的 `quiz_attempts_question_unique` 与状态 CHECK 作为兜底。模型调用失败时，服务层退回离线关键词覆盖评分并在反馈中标注，避免把“模型不可用”误当成“未作答”。

## 10. 关键设计取舍

| 取舍 | 选择 | 原因 |
| --- | --- | --- |
| ORM vs 手写 SQL | 手写参数化 SQL | 课程要求关键 SQL 可定位；避免 ORM 生成 SQL 的黑盒 |
| 中文全文检索 | `pg_trgm` + `ILIKE`；可选向量 + RRF | PostgreSQL 中文分词弱；trgm 保底、向量补语义、RRF 免调权重 |
| 向量能力开关 | 默认关闭，配置 Key 才启用 | 不新增强制外部依赖；无模型时行为与 v1 一致 |
| 会话所有者 | 通过来源关联，不冗余 | 避免传递依赖；所有者变更时无需批量更新 |
| 内容指纹 | 表达式索引 `md5(content)` | 避免生成列带来的传递依赖 |
| 预览状态 | 持久化到 `import_batches` | 多 worker / 重启后仍可继续预览；带 TTL 与所有权校验 |
| 复习项唯一键 | `(user_id, annotation_id)` | 共享课程中不同用户可各自复习同一批注 |
| 复习历史 | `review_items` 聚合 + `review_logs` 流水 | 队列读取保持单行状态；热力图与离线重放依赖事件流水 |
| 采集令牌 | 只存 SHA-256 + 前缀 | 数据库泄露也无法直接还原令牌；明文只展示一次 |
| 浏览器采集 | MV3 + 点击才读取 | 避免常驻权限与后台抓取；平台改版时回退到导出文件 |
| Text2SQL 安全 | 视图 + 只读角色 + SQL 守卫 | Prompt 不可信；数据库层兜底才是最终边界 |
| 两类对话 | `conversations.mode` + 结构视图 + `t2s` 权限视图 | 应用内 AI 会话复用同一对基表，搜索、导出、权限不另起一套 |
| 掌握度 | `knowledge_mastery`（1–10 分）+ `quiz_attempts` 事件 | 分数由答题事件聚合而非模型直接写入，可复算、可解释；共享课程复用标签、按用户隔离 |
| AI 密钥 | `ai_settings` + `pgcrypto` | 部署级配置，密钥加密存库、页面只显示掩码；环境变量保留为默认值与降级开关 |
| 删除用户 | `is_active=false` | 保留批注、复习与审计历史 |

更完整的方案分歧与人工决策见 [ai-collaboration.md](ai-collaboration.md)。

## 11. Schema 演进与迁移

v1 的基线结构保存在 `sql/schema.sql`。v2 起所有结构变更以编号 SQL 存入 `sql/migrations/`，由 `scripts/migrate.py` 按文件名顺序执行，并在 `meta.schema_migrations` 记录版本。

- `000_baseline` 表示 `schema.sql` 已应用，它不对应迁移文件；旧库首次执行迁移时自动补记。
- 每个迁移在单独事务中执行，失败整体回滚且不写版本记录。
- 初始化顺序为 `schema.sql → migrations → views.sql → roles.sql`，保证 `t2s` 视图始终基于最新结构创建。
- 业务表仍集中在 `app` schema（31 张，含审计表、引导状态、掌握度、答题记录、AI 设置、课程资料、群组讨论与群内 AI），迁移登记表放在独立的 `meta` schema，不参与业务计数与权限视图。
- 当前迁移：`001_add_review_logs`（复习事件流水）、`002_add_annotation_event_id`（批注客户端事件 ID）、`003_add_api_tokens`（采集令牌）、`004_add_message_embeddings`（可选向量）、`005_add_tag_edges`（知识先修关系）、`006_add_token_scopes`（令牌作用域）、`007_add_audit_log`（审计历史与通用触发器）、`008_add_observability`（观测扩展）、`009_add_fsrs_state`（FSRS 状态）、`010_user_onboarding`（新手指南状态）、`011_extend_platforms`（Codex / opencode 来源平台）、`012_enforce_course_owner`（成员级 owner 延迟约束触发器）、`013_add_knowledge_mastery_and_tutor`（会话分类、掌握度与答题记录）、`014_add_ai_settings`（部署级 AI 供应商配置）、`015_add_groups_and_knowledge_points`（群组共享、课程级知识点、掌握度换键）、`016_course_materials`（课程教材与已保存问答资料）、`017_group_discussions_and_ai`（群组讨论与群内 AI 会话）。
