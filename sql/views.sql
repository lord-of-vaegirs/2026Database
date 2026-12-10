-- Text2SQL 专用权限视图（schema t2s）
-- 视图以属主（postgres）权限读取 app 基表，t2s_reader 只被授予这些视图的 SELECT。
-- 当前用户来自事务内的 set_config('app.user_id', ..., true)；未设置时返回 0 行。

CREATE SCHEMA IF NOT EXISTS t2s;

-- 当前用户可访问的课程
CREATE OR REPLACE VIEW t2s.v_my_courses WITH (security_barrier = true) AS
WITH me AS (
    SELECT nullif(current_setting('app.user_id', true), '')::bigint AS uid
)
SELECT c.id AS course_id,
       c.code,
       c.name,
       c.semester,
       c.instructor,
       c.description,
       cm.role AS my_role,
       c.created_at,
       (SELECT count(*) FROM app.conversations conv WHERE conv.course_id = c.id) AS conversation_count,
       (SELECT count(*)
          FROM app.messages m
          JOIN app.conversations conv ON conv.id = m.conversation_id
         WHERE conv.course_id = c.id) AS message_count
FROM app.courses c
JOIN app.course_members cm ON cm.course_id = c.id
CROSS JOIN me
WHERE cm.user_id = me.uid;

-- 当前用户可访问的会话
CREATE OR REPLACE VIEW t2s.v_my_conversations WITH (security_barrier = true) AS
WITH me AS (
    SELECT nullif(current_setting('app.user_id', true), '')::bigint AS uid
)
SELECT conv.id AS conversation_id,
       conv.title,
       conv.external_id,
       conv.course_id,
       co.code AS course_code,
       co.name AS course_name,
       s.platform AS source_platform,
       s.account_label,
       conv.started_at,
       conv.ended_at,
       conv.is_archived,
       (SELECT count(*) FROM app.messages m WHERE m.conversation_id = conv.id) AS message_count,
       (SELECT array_agg(t.name ORDER BY t.name)
          FROM app.conversation_tags ct
          JOIN app.tags t ON t.id = ct.tag_id
         WHERE ct.conversation_id = conv.id) AS tag_names,
       conv.mode
FROM app.conversations conv
JOIN app.sources s ON s.id = conv.source_id
LEFT JOIN app.courses co ON co.id = conv.course_id
CROSS JOIN me
WHERE app.can_read_conversation(conv.id, me.uid);

-- 当前用户可访问的消息
CREATE OR REPLACE VIEW t2s.v_my_messages WITH (security_barrier = true) AS
WITH me AS (
    SELECT nullif(current_setting('app.user_id', true), '')::bigint AS uid
)
SELECT m.id AS message_id,
       m.conversation_id,
       conv.title AS conversation_title,
       conv.course_id,
       co.name AS course_name,
       m.seq_no,
       m.sender,
       m.content,
       m.created_at,
       conv.mode AS conversation_mode
FROM app.messages m
JOIN app.conversations conv ON conv.id = m.conversation_id
JOIN app.sources s ON s.id = conv.source_id
LEFT JOIN app.courses co ON co.id = conv.course_id
CROSS JOIN me
WHERE app.can_read_conversation(conv.id, me.uid);

-- 当前用户自己的标签
CREATE OR REPLACE VIEW t2s.v_my_tags WITH (security_barrier = true) AS
WITH me AS (
    SELECT nullif(current_setting('app.user_id', true), '')::bigint AS uid
)
SELECT t.id AS tag_id,
       t.name,
       t.kind,
       t.color,
       count(DISTINCT ct.conversation_id) AS conversation_count
FROM app.tags t
CROSS JOIN me
LEFT JOIN app.conversation_tags ct ON ct.tag_id = t.id
WHERE t.owner_id = me.uid
GROUP BY t.id, t.name, t.kind, t.color;

-- 当前用户可访问会话上的标签
CREATE OR REPLACE VIEW t2s.v_my_conversation_tags WITH (security_barrier = true) AS
WITH me AS (
    SELECT nullif(current_setting('app.user_id', true), '')::bigint AS uid
)
SELECT ct.conversation_id,
       conv.title AS conversation_title,
       t.id AS tag_id,
       t.name AS tag_name,
       t.kind AS tag_kind,
       ct.created_by,
       u.display_name AS created_by_name,
       ct.created_at
FROM app.conversation_tags ct
JOIN app.tags t ON t.id = ct.tag_id
JOIN app.conversations conv ON conv.id = ct.conversation_id
JOIN app.sources s ON s.id = conv.source_id
JOIN app.users u ON u.id = ct.created_by
CROSS JOIN me
WHERE app.can_read_conversation(conv.id, me.uid);

-- 当前用户可访问会话上的批注
CREATE OR REPLACE VIEW t2s.v_my_annotations WITH (security_barrier = true) AS
WITH me AS (
    SELECT nullif(current_setting('app.user_id', true), '')::bigint AS uid
)
SELECT a.id AS annotation_id,
       a.kind,
       a.status,
       a.content,
       a.created_at,
       a.updated_at,
       m.id AS message_id,
       m.content AS message_content,
       m.sender,
       conv.id AS conversation_id,
       conv.title AS conversation_title,
       co.name AS course_name,
       u.display_name AS author_name,
       (a.user_id = me.uid) AS is_mine,
       a.group_id,
       a.parent_id,
       g.name AS group_name
FROM app.annotations a
JOIN app.messages m ON m.id = a.message_id
JOIN app.conversations conv ON conv.id = m.conversation_id
JOIN app.sources s ON s.id = conv.source_id
LEFT JOIN app.courses co ON co.id = conv.course_id
LEFT JOIN app.study_groups g ON g.id = a.group_id
JOIN app.users u ON u.id = a.user_id
CROSS JOIN me
WHERE app.can_read_conversation(conv.id, me.uid)
  AND (
        a.user_id = me.uid
        OR (a.group_id IS NOT NULL AND app.is_group_member(a.group_id, me.uid))
  );

-- 当前用户自己的复习项
CREATE OR REPLACE VIEW t2s.v_my_review_items WITH (security_barrier = true) AS
WITH me AS (
    SELECT nullif(current_setting('app.user_id', true), '')::bigint AS uid
)
SELECT ri.id AS review_item_id,
       ri.status,
       ri.due_date,
       ri.interval_days,
       ri.review_count,
       ri.last_reviewed_at,
       a.id AS annotation_id,
       a.kind AS annotation_kind,
       a.content AS annotation_content,
       m.id AS message_id,
       conv.id AS conversation_id,
       conv.title AS conversation_title,
       co.name AS course_name
FROM app.review_items ri
JOIN app.annotations a ON a.id = ri.annotation_id
JOIN app.messages m ON m.id = a.message_id
JOIN app.conversations conv ON conv.id = m.conversation_id
LEFT JOIN app.courses co ON co.id = conv.course_id
CROSS JOIN me
WHERE ri.user_id = me.uid
  AND app.can_read_conversation(conv.id, me.uid);

-- 课程维度统计
CREATE OR REPLACE VIEW t2s.v_my_course_stats WITH (security_barrier = true) AS
WITH me AS (
    SELECT nullif(current_setting('app.user_id', true), '')::bigint AS uid
),
accessible AS (
    SELECT c.id, c.code, c.name, c.semester
    FROM app.courses c
    CROSS JOIN me
    WHERE app.can_read_course(c.id, me.uid)
)
SELECT a.id AS course_id,
       a.code,
       a.name,
       a.semester,
       count(DISTINCT conv.id) AS conversation_count,
       count(DISTINCT m.id) AS message_count,
       count(DISTINCT ann.id) AS annotation_count,
       max(m.created_at) AS last_activity
FROM accessible a
LEFT JOIN app.conversations conv ON conv.course_id = a.id
LEFT JOIN app.messages m ON m.conversation_id = conv.id
LEFT JOIN app.annotations ann ON ann.message_id = m.id
GROUP BY a.id, a.code, a.name, a.semester;

-- 近 12 个月活跃度（补齐空月份）
CREATE OR REPLACE VIEW t2s.v_my_monthly_activity WITH (security_barrier = true) AS
WITH me AS (
    SELECT nullif(current_setting('app.user_id', true), '')::bigint AS uid
),
months AS (
    SELECT generate_series(
        date_trunc('month', current_date) - interval '11 months',
        date_trunc('month', current_date),
        interval '1 month'
    ) AS month_start
)
SELECT to_char(mo.month_start, 'YYYY-MM') AS month,
       count(DISTINCT m.id) AS message_count,
       count(DISTINCT conv.id) AS conversation_count,
       count(DISTINCT ann.id) AS annotation_count
FROM months mo
CROSS JOIN me
LEFT JOIN app.messages m
       ON m.created_at >= mo.month_start
      AND m.created_at < mo.month_start + interval '1 month'
LEFT JOIN app.conversations conv ON conv.id = m.conversation_id
LEFT JOIN app.sources s ON s.id = conv.source_id
LEFT JOIN app.annotations ann ON ann.message_id = m.id
WHERE m.id IS NULL
   OR s.owner_id = me.uid
   OR (conv.course_id IS NOT NULL AND EXISTS (
        SELECT 1 FROM app.course_members cm
         WHERE cm.course_id = conv.course_id AND cm.user_id = me.uid
   ))
GROUP BY mo.month_start
ORDER BY mo.month_start;

-- 标签使用统计
CREATE OR REPLACE VIEW t2s.v_my_tag_stats WITH (security_barrier = true) AS
WITH me AS (
    SELECT nullif(current_setting('app.user_id', true), '')::bigint AS uid
)
SELECT t.id AS tag_id,
       t.name,
       t.kind,
       count(DISTINCT ct.conversation_id) AS conversation_count,
       count(DISTINCT m.id) AS message_count
FROM app.tags t
JOIN app.conversation_tags ct ON ct.tag_id = t.id
JOIN app.conversations conv ON conv.id = ct.conversation_id
JOIN app.sources s ON s.id = conv.source_id
LEFT JOIN app.messages m ON m.conversation_id = conv.id
CROSS JOIN me
WHERE t.owner_id = me.uid
  AND (
        s.owner_id = me.uid
        OR (conv.course_id IS NOT NULL AND EXISTS (
            SELECT 1 FROM app.course_members cm
             WHERE cm.course_id = conv.course_id AND cm.user_id = me.uid
        ))
  )
GROUP BY t.id, t.name, t.kind;

-- 提问人/助手消息比例
CREATE OR REPLACE VIEW t2s.v_my_sender_stats WITH (security_barrier = true) AS
WITH me AS (
    SELECT nullif(current_setting('app.user_id', true), '')::bigint AS uid
)
SELECT co.name AS course_name,
       m.sender,
       count(*) AS message_count
FROM app.messages m
JOIN app.conversations conv ON conv.id = m.conversation_id
JOIN app.sources s ON s.id = conv.source_id
LEFT JOIN app.courses co ON co.id = conv.course_id
CROSS JOIN me
WHERE s.owner_id = me.uid
   OR (conv.course_id IS NOT NULL AND EXISTS (
        SELECT 1 FROM app.course_members cm
         WHERE cm.course_id = conv.course_id AND cm.user_id = me.uid
   ))
GROUP BY co.name, m.sender;

-- 当前用户导入批次
CREATE OR REPLACE VIEW t2s.v_my_import_stats WITH (security_barrier = true) AS
WITH me AS (
    SELECT nullif(current_setting('app.user_id', true), '')::bigint AS uid
)
SELECT b.id AS batch_id,
       b.file_name,
       b.status,
       s.platform,
       b.summary,
       b.created_at,
       b.imported_at
FROM app.import_batches b
JOIN app.sources s ON s.id = b.source_id
CROSS JOIN me
WHERE b.user_id = me.uid;

-- 当前用户 Text2SQL 使用记录
CREATE OR REPLACE VIEW t2s.v_my_t2s_stats WITH (security_barrier = true) AS
WITH me AS (
    SELECT nullif(current_setting('app.user_id', true), '')::bigint AS uid
)
SELECT l.id AS log_id,
       l.question,
       l.status,
       l.latency_ms,
       l.row_count,
       l.created_at
FROM app.text2sql_log l
CROSS JOIN me
WHERE l.user_id = me.uid;

-- 当前用户标签之间的直接先修关系
CREATE OR REPLACE VIEW t2s.v_my_tag_edges WITH (security_barrier = true) AS
WITH me AS (
    SELECT nullif(current_setting('app.user_id', true), '')::bigint AS uid
)
SELECT e.id AS edge_id,
       tf.id AS prerequisite_tag_id,
       tf.name AS prerequisite_tag,
       tt.id AS tag_id,
       tt.name AS tag_name,
       e.created_at
FROM app.tag_edges e
JOIN app.tags tf ON tf.id = e.from_tag_id
JOIN app.tags tt ON tt.id = e.to_tag_id
CROSS JOIN me
WHERE tf.owner_id = me.uid
  AND tt.owner_id = me.uid;

-- 先修传递闭包：深度为最短先修距离，供递归 CTE 查询与 Text2SQL 使用
CREATE OR REPLACE VIEW t2s.v_my_tag_prerequisites WITH (security_barrier = true) AS
WITH RECURSIVE me AS (
    SELECT nullif(current_setting('app.user_id', true), '')::bigint AS uid
),
walk AS (
    SELECT e.to_tag_id AS tag_id,
           e.from_tag_id AS prerequisite_tag_id,
           1 AS depth,
           ARRAY[e.to_tag_id, e.from_tag_id] AS path
    FROM app.tag_edges e
    JOIN app.tags tf ON tf.id = e.from_tag_id
    CROSS JOIN me
    WHERE tf.owner_id = me.uid
    UNION ALL
    SELECT w.tag_id,
           e.from_tag_id,
           w.depth + 1,
           w.path || e.from_tag_id
    FROM walk w
    JOIN app.tag_edges e ON e.to_tag_id = w.prerequisite_tag_id
    WHERE NOT e.from_tag_id = ANY(w.path)
),
best AS (
    SELECT DISTINCT ON (tag_id, prerequisite_tag_id)
           tag_id, prerequisite_tag_id, depth
    FROM walk
    ORDER BY tag_id, prerequisite_tag_id, depth
)
SELECT b.tag_id,
       tt.name AS tag_name,
       b.prerequisite_tag_id,
       tp.name AS prerequisite_tag,
       b.depth
FROM best b
JOIN app.tags tt ON tt.id = b.tag_id
JOIN app.tags tp ON tp.id = b.prerequisite_tag_id
CROSS JOIN me
WHERE tt.owner_id = me.uid
  AND tp.owner_id = me.uid;

-- ---------------------------------------------------------------------------
-- 两类对话：理论学习 / AI 出题练习
-- app 层视图只做结构分类，权限由应用查询或 t2s 包装视图施加。
-- ---------------------------------------------------------------------------
CREATE OR REPLACE VIEW app.v_theory_dialogues AS
SELECT v.id AS conversation_id,
       v.course_id,
       co.code AS course_code,
       co.name AS course_name,
       s.owner_id,
       s.platform,
       v.title,
       v.mode,
       v.started_at,
       v.ended_at,
       v.created_at,
       (SELECT count(*) FROM app.messages m WHERE m.conversation_id = v.id) AS message_count,
       (SELECT max(m.created_at) FROM app.messages m WHERE m.conversation_id = v.id) AS last_message_at,
       (SELECT coalesce(array_agg(t.name ORDER BY t.name), '{}')
          FROM app.conversation_tags ct
          JOIN app.tags t ON t.id = ct.tag_id
         WHERE ct.conversation_id = v.id) AS tag_names,
       (SELECT coalesce(array_agg(kp.name ORDER BY kp.name), '{}')
          FROM app.conversation_knowledge_points ckp
          JOIN app.knowledge_points kp ON kp.id = ckp.knowledge_point_id
         WHERE ckp.conversation_id = v.id) AS knowledge_point_names
FROM app.conversations v
JOIN app.sources s ON s.id = v.source_id
LEFT JOIN app.courses co ON co.id = v.course_id
WHERE v.mode = 'theory'
  AND s.platform = 'learning_space';

CREATE OR REPLACE VIEW app.v_quiz_dialogues AS
SELECT v.id AS conversation_id,
       v.course_id,
       co.code AS course_code,
       co.name AS course_name,
       s.owner_id,
       s.platform,
       v.title,
       v.mode,
       v.started_at,
       v.ended_at,
       v.created_at,
       (SELECT count(*) FROM app.messages m WHERE m.conversation_id = v.id) AS message_count,
       (SELECT max(m.created_at) FROM app.messages m WHERE m.conversation_id = v.id) AS last_message_at,
       (SELECT count(*)
          FROM app.quiz_attempts qa
         WHERE qa.conversation_id = v.id AND qa.score IS NOT NULL) AS attempt_count,
       (SELECT round(avg(qa.score)::numeric, 1)
          FROM app.quiz_attempts qa
         WHERE qa.conversation_id = v.id AND qa.score IS NOT NULL) AS avg_score,
       (SELECT max(qa.answered_at)
          FROM app.quiz_attempts qa
         WHERE qa.conversation_id = v.id AND qa.score IS NOT NULL) AS last_answered_at,
       (SELECT coalesce(array_agg(t.name ORDER BY t.name), '{}')
          FROM app.conversation_tags ct
          JOIN app.tags t ON t.id = ct.tag_id
         WHERE ct.conversation_id = v.id) AS tag_names,
       (SELECT coalesce(array_agg(kp.name ORDER BY kp.name), '{}')
          FROM app.conversation_knowledge_points ckp
          JOIN app.knowledge_points kp ON kp.id = ckp.knowledge_point_id
         WHERE ckp.conversation_id = v.id) AS knowledge_point_names
FROM app.conversations v
JOIN app.sources s ON s.id = v.source_id
LEFT JOIN app.courses co ON co.id = v.course_id
WHERE v.mode = 'quiz'
  AND s.platform = 'learning_space';

-- 导入的资料（来自外部平台），不参与掌握度
CREATE OR REPLACE VIEW app.v_imported_conversations AS
SELECT v.id AS conversation_id,
       v.course_id,
       co.code AS course_code,
       co.name AS course_name,
       s.owner_id,
       s.platform,
       v.title,
       v.started_at,
       v.ended_at,
       v.created_at,
       (SELECT count(*) FROM app.messages m WHERE m.conversation_id = v.id) AS message_count,
       (SELECT max(m.created_at) FROM app.messages m WHERE m.conversation_id = v.id) AS last_message_at,
       (SELECT coalesce(array_agg(t.name ORDER BY t.name), '{}')
          FROM app.conversation_tags ct
          JOIN app.tags t ON t.id = ct.tag_id
         WHERE ct.conversation_id = v.id) AS tag_names,
       (SELECT coalesce(array_agg(kp.name ORDER BY kp.name), '{}')
          FROM app.conversation_knowledge_points ckp
          JOIN app.knowledge_points kp ON kp.id = ckp.knowledge_point_id
         WHERE ckp.conversation_id = v.id) AS knowledge_point_names
FROM app.conversations v
JOIN app.sources s ON s.id = v.source_id
LEFT JOIN app.courses co ON co.id = v.course_id
WHERE s.platform <> 'learning_space';

-- 当前用户可访问的理论学习对话
CREATE OR REPLACE VIEW t2s.v_my_theory_conversations WITH (security_barrier = true) AS
WITH me AS (
    SELECT nullif(current_setting('app.user_id', true), '')::bigint AS uid
)
SELECT d.conversation_id,
       d.title,
       d.course_id,
       d.course_code,
       d.course_name,
       d.platform AS source_platform,
       d.started_at,
       d.ended_at,
       d.message_count,
       d.last_message_at,
       d.tag_names,
       d.knowledge_point_names
FROM app.v_theory_dialogues d
CROSS JOIN me
WHERE app.can_read_conversation(d.conversation_id, me.uid);

-- 当前用户可访问的出题练习对话，附带答题统计
CREATE OR REPLACE VIEW t2s.v_my_quiz_conversations WITH (security_barrier = true) AS
WITH me AS (
    SELECT nullif(current_setting('app.user_id', true), '')::bigint AS uid
)
SELECT d.conversation_id,
       d.title,
       d.course_id,
       d.course_code,
       d.course_name,
       d.platform AS source_platform,
       d.started_at,
       d.ended_at,
       d.message_count,
       d.last_message_at,
       d.attempt_count,
       d.avg_score,
       d.last_answered_at,
       d.tag_names,
       d.knowledge_point_names
FROM app.v_quiz_dialogues d
CROSS JOIN me
WHERE app.can_read_conversation(d.conversation_id, me.uid);

-- 当前用户可访问的导入资料
CREATE OR REPLACE VIEW t2s.v_my_imported_conversations WITH (security_barrier = true) AS
WITH me AS (
    SELECT nullif(current_setting('app.user_id', true), '')::bigint AS uid
)
SELECT d.conversation_id,
       d.title,
       d.course_id,
       d.course_code,
       d.course_name,
       d.platform AS source_platform,
       d.started_at,
       d.ended_at,
       d.message_count,
       d.last_message_at,
       d.tag_names,
       d.knowledge_point_names
FROM app.v_imported_conversations d
CROSS JOIN me
WHERE app.can_read_conversation(d.conversation_id, me.uid);

-- 群组维度掌握度聚合（app 层：按 group/course/knowledge_point 汇总组员的掌握度）
CREATE OR REPLACE VIEW app.v_group_mastery AS
SELECT gc.group_id,
       g.name AS group_name,
       gc.course_id,
       c.code AS course_code,
       c.name AS course_name,
       kp.id AS knowledge_point_id,
       kp.name AS knowledge_point,
       count(DISTINCT km.user_id) AS rated_members,
       sum(km.sample_count) AS sample_count,
       round(avg(km.score)::numeric, 1) AS average_score,
       min(km.score) AS min_score,
       max(km.score) AS max_score
FROM app.group_courses gc
JOIN app.study_groups g ON g.id = gc.group_id
JOIN app.courses c ON c.id = gc.course_id
JOIN app.knowledge_points kp ON kp.course_id = gc.course_id
LEFT JOIN app.knowledge_mastery km
       ON km.knowledge_point_id = kp.id
      AND km.course_id = gc.course_id
      AND EXISTS (
          SELECT 1 FROM app.group_members gm
           WHERE gm.group_id = gc.group_id AND gm.user_id = km.user_id
      )
GROUP BY gc.group_id, g.name, gc.course_id, c.code, c.name, kp.id, kp.name;

-- 当前用户所在群组的掌握度（只看聚合，不暴露个人分数）
CREATE OR REPLACE VIEW t2s.v_my_group_mastery WITH (security_barrier = true) AS
WITH me AS (
    SELECT nullif(current_setting('app.user_id', true), '')::bigint AS uid
)
SELECT m.group_id,
       m.group_name,
       m.course_id,
       m.course_code,
       m.course_name,
       m.knowledge_point_id,
       m.knowledge_point,
       m.rated_members,
       m.sample_count,
       m.average_score,
       m.min_score,
       m.max_score
FROM app.v_group_mastery m
CROSS JOIN me
WHERE app.is_group_member(m.group_id, me.uid);

-- 当前用户的知识点掌握度
CREATE OR REPLACE VIEW t2s.v_my_knowledge_mastery WITH (security_barrier = true) AS
WITH me AS (
    SELECT nullif(current_setting('app.user_id', true), '')::bigint AS uid
)
SELECT km.id AS mastery_id,
       km.course_id,
       co.code AS course_code,
       co.name AS course_name,
       km.knowledge_point_id,
       kp.name AS knowledge_point,
       kp.origin AS knowledge_point_origin,
       km.score,
       km.last_score,
       km.sample_count,
       km.updated_at
FROM app.knowledge_mastery km
JOIN app.courses co ON co.id = km.course_id
JOIN app.knowledge_points kp ON kp.id = km.knowledge_point_id
CROSS JOIN me
WHERE km.user_id = me.uid
  AND app.can_read_course(km.course_id, me.uid);

-- 当前用户可访问的知识点
CREATE OR REPLACE VIEW t2s.v_my_knowledge_points WITH (security_barrier = true) AS
WITH me AS (
    SELECT nullif(current_setting('app.user_id', true), '')::bigint AS uid
)
SELECT kp.id AS knowledge_point_id,
       kp.course_id,
       co.code AS course_code,
       co.name AS course_name,
       kp.name AS knowledge_point,
       kp.description,
       kp.origin,
       kp.created_at,
       (SELECT count(*)
          FROM app.conversation_knowledge_points ckp
         WHERE ckp.knowledge_point_id = kp.id) AS conversation_count,
       (SELECT round(avg(qa.score)::numeric, 1)
          FROM app.quiz_attempts qa
         WHERE qa.knowledge_point_id = kp.id AND qa.user_id = me.uid
           AND qa.score IS NOT NULL) AS my_avg_score
FROM app.knowledge_points kp
JOIN app.courses co ON co.id = kp.course_id
CROSS JOIN me
WHERE app.can_read_knowledge_point(kp.id, me.uid);

-- 当前用户所在的群组
CREATE OR REPLACE VIEW t2s.v_my_groups WITH (security_barrier = true) AS
WITH me AS (
    SELECT nullif(current_setting('app.user_id', true), '')::bigint AS uid
)
SELECT g.id AS group_id,
       g.name AS group_name,
       g.owner_id,
       gm.role AS my_role,
       g.created_at,
       (SELECT count(*) FROM app.group_members x WHERE x.group_id = g.id) AS member_count,
       (SELECT count(*) FROM app.group_courses x WHERE x.group_id = g.id) AS course_count,
       (SELECT count(*) FROM app.group_conversations x WHERE x.group_id = g.id) AS conversation_count,
       (SELECT count(*) FROM app.group_knowledge_points x WHERE x.group_id = g.id) AS knowledge_point_count
FROM app.study_groups g
JOIN app.group_members gm ON gm.group_id = g.id
CROSS JOIN me
WHERE gm.user_id = me.uid;

-- 当前用户所在群组的成员
CREATE OR REPLACE VIEW t2s.v_my_group_members WITH (security_barrier = true) AS
WITH me AS (
    SELECT nullif(current_setting('app.user_id', true), '')::bigint AS uid
)
SELECT gm.group_id,
       g.name AS group_name,
       gm.user_id,
       u.username,
       u.display_name,
       gm.role,
       gm.joined_at
FROM app.group_members gm
JOIN app.study_groups g ON g.id = gm.group_id
JOIN app.users u ON u.id = gm.user_id
CROSS JOIN me
WHERE app.is_group_member(gm.group_id, me.uid);

-- 当前用户所在群组的讨论帖（含回复，仅同组成员可见）
CREATE OR REPLACE VIEW t2s.v_my_group_posts WITH (security_barrier = true) AS
WITH me AS (
    SELECT nullif(current_setting('app.user_id', true), '')::bigint AS uid
)
SELECT p.id AS post_id,
       p.group_id,
       g.name AS group_name,
       p.parent_id,
       p.content,
       p.created_at,
       p.updated_at,
       p.author_id,
       u.display_name AS author_name,
       (p.author_id = me.uid) AS is_mine,
       (SELECT count(*) FROM app.group_posts r WHERE r.parent_id = p.id) AS reply_count
FROM app.group_posts p
JOIN app.study_groups g ON g.id = p.group_id
JOIN app.users u ON u.id = p.author_id
CROSS JOIN me
WHERE app.is_group_member(p.group_id, me.uid);

-- 当前用户所在群组的 AI 会话消息（仅同组成员可见）
CREATE OR REPLACE VIEW t2s.v_my_group_ai_messages WITH (security_barrier = true) AS
WITH me AS (
    SELECT nullif(current_setting('app.user_id', true), '')::bigint AS uid
)
SELECT m.id AS message_id,
       m.session_id,
       s.title AS session_title,
       m.group_id,
       g.name AS group_name,
       m.sender,
       m.content,
       m.created_at,
       m.author_id,
       u.display_name AS author_name,
       (m.author_id = me.uid) AS is_mine
FROM app.group_ai_messages m
JOIN app.group_ai_sessions s ON s.id = m.session_id
JOIN app.study_groups g ON g.id = m.group_id
LEFT JOIN app.users u ON u.id = m.author_id
CROSS JOIN me
WHERE app.is_group_member(m.group_id, me.uid);
