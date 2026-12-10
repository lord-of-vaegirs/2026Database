-- 017：群组讨论帖 + 群内 AI 会话
--
-- 迁移 015 已经让群组可以共享课程 / 会话 / 知识点，组内讨论只能作为批注挂在
-- 某条消息下面。本迁移补上两件群组自己的东西：
-- 1. app.group_posts：群组页里的讨论帖与一层回复，群成员都能发；
-- 2. app.group_ai_sessions / app.group_ai_messages：群内共享的 AI 会话，
--    提问与回答对所有成员可见，而不是各人私有的辅导会话。
--
-- 可见性仍然只维护一份：t2s 视图里用 app.is_group_member 判定，应用层
-- 查询走同一套「是不是这个群的人」。

-- ---------------------------------------------------------------------------
-- 1. 群组讨论帖
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS app.group_posts (
    id         bigint      GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    group_id   bigint      NOT NULL REFERENCES app.study_groups(id) ON DELETE CASCADE,
    author_id  bigint      NOT NULL REFERENCES app.users(id) ON DELETE CASCADE,
    parent_id  bigint      REFERENCES app.group_posts(id) ON DELETE CASCADE,
    content    text        NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT group_posts_content_nonempty CHECK (length(btrim(content)) > 0),
    CONSTRAINT group_posts_content_length CHECK (length(content) <= 4000)
);

CREATE INDEX IF NOT EXISTS group_posts_group_idx
    ON app.group_posts (group_id, created_at DESC, id DESC);
CREATE INDEX IF NOT EXISTS group_posts_parent_idx ON app.group_posts (parent_id);
CREATE INDEX IF NOT EXISTS group_posts_author_idx
    ON app.group_posts (group_id, author_id);

-- 发帖人必须是群成员；回复只能指向同一群组的主帖（回复不做二级嵌套）
CREATE OR REPLACE FUNCTION app.check_group_post() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    v_parent app.group_posts%ROWTYPE;
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM app.group_members
         WHERE group_id = NEW.group_id AND user_id = NEW.author_id
    ) THEN
        RAISE EXCEPTION 'user % is not a member of group %', NEW.author_id, NEW.group_id
            USING ERRCODE = '42501';
    END IF;

    IF NEW.parent_id IS NOT NULL THEN
        SELECT * INTO v_parent FROM app.group_posts WHERE id = NEW.parent_id;
        IF v_parent.id IS NULL THEN
            RAISE EXCEPTION 'parent post % is missing', NEW.parent_id
                USING ERRCODE = '23503';
        END IF;
        IF v_parent.group_id <> NEW.group_id THEN
            RAISE EXCEPTION 'reply must stay in the same group'
                USING ERRCODE = '23514';
        END IF;
        IF v_parent.parent_id IS NOT NULL THEN
            RAISE EXCEPTION 'replies are one level deep'
                USING ERRCODE = '23514';
        END IF;
    END IF;

    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS trg_group_posts_member ON app.group_posts;
CREATE TRIGGER trg_group_posts_member
    BEFORE INSERT OR UPDATE ON app.group_posts
    FOR EACH ROW EXECUTE FUNCTION app.check_group_post();

DROP TRIGGER IF EXISTS trg_group_posts_updated_at ON app.group_posts;
CREATE TRIGGER trg_group_posts_updated_at
    BEFORE UPDATE ON app.group_posts
    FOR EACH ROW EXECUTE FUNCTION app.set_updated_at();

-- ---------------------------------------------------------------------------
-- 2. 群内 AI 会话
--    一个群可以有多个会话；消息落在会话里，可见性由群成员关系决定。
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS app.group_ai_sessions (
    id         bigint       GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    group_id   bigint       NOT NULL REFERENCES app.study_groups(id) ON DELETE CASCADE,
    created_by bigint       NOT NULL REFERENCES app.users(id) ON DELETE CASCADE,
    title      varchar(120) NOT NULL,
    created_at timestamptz  NOT NULL DEFAULT now(),
    updated_at timestamptz  NOT NULL DEFAULT now(),
    CONSTRAINT group_ai_sessions_title_nonempty CHECK (length(btrim(title)) > 0)
);

CREATE INDEX IF NOT EXISTS group_ai_sessions_group_idx
    ON app.group_ai_sessions (group_id, created_at DESC, id DESC);

CREATE OR REPLACE FUNCTION app.check_group_ai_session() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM app.group_members
         WHERE group_id = NEW.group_id AND user_id = NEW.created_by
    ) THEN
        RAISE EXCEPTION 'user % is not a member of group %', NEW.created_by, NEW.group_id
            USING ERRCODE = '42501';
    END IF;
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS trg_group_ai_sessions_member ON app.group_ai_sessions;
CREATE TRIGGER trg_group_ai_sessions_member
    BEFORE INSERT OR UPDATE ON app.group_ai_sessions
    FOR EACH ROW EXECUTE FUNCTION app.check_group_ai_session();

DROP TRIGGER IF EXISTS trg_group_ai_sessions_updated_at ON app.group_ai_sessions;
CREATE TRIGGER trg_group_ai_sessions_updated_at
    BEFORE UPDATE ON app.group_ai_sessions
    FOR EACH ROW EXECUTE FUNCTION app.set_updated_at();

CREATE TABLE IF NOT EXISTS app.group_ai_messages (
    id         bigint      GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    session_id bigint      NOT NULL
        REFERENCES app.group_ai_sessions(id) ON DELETE CASCADE,
    group_id   bigint      NOT NULL REFERENCES app.study_groups(id) ON DELETE CASCADE,
    author_id  bigint      REFERENCES app.users(id) ON DELETE SET NULL,
    sender     varchar(10) NOT NULL,
    content    text        NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT group_ai_messages_sender_check CHECK (sender IN ('user', 'assistant')),
    CONSTRAINT group_ai_messages_content_nonempty CHECK (length(btrim(content)) > 0)
);

CREATE INDEX IF NOT EXISTS group_ai_messages_session_idx
    ON app.group_ai_messages (session_id, id);
CREATE INDEX IF NOT EXISTS group_ai_messages_group_idx
    ON app.group_ai_messages (group_id, created_at DESC);

-- 消息必须落在同群的会话里；成员提问要署名且是群成员，AI 回答不署名
CREATE OR REPLACE FUNCTION app.check_group_ai_message() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    v_group bigint;
BEGIN
    SELECT group_id INTO v_group FROM app.group_ai_sessions WHERE id = NEW.session_id;
    IF v_group IS NULL THEN
        RAISE EXCEPTION 'session % is missing', NEW.session_id
            USING ERRCODE = '23503';
    END IF;
    IF v_group <> NEW.group_id THEN
        RAISE EXCEPTION 'message must stay in the session group'
            USING ERRCODE = '23514';
    END IF;

    IF NEW.sender = 'user' THEN
        IF NEW.author_id IS NULL THEN
            RAISE EXCEPTION 'a member question must carry its author'
                USING ERRCODE = '23514';
        END IF;
        IF NOT EXISTS (
            SELECT 1 FROM app.group_members
             WHERE group_id = NEW.group_id AND user_id = NEW.author_id
        ) THEN
            RAISE EXCEPTION 'user % is not a member of group %',
                NEW.author_id, NEW.group_id USING ERRCODE = '42501';
        END IF;
    END IF;

    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS trg_group_ai_messages_member ON app.group_ai_messages;
CREATE TRIGGER trg_group_ai_messages_member
    BEFORE INSERT OR UPDATE ON app.group_ai_messages
    FOR EACH ROW EXECUTE FUNCTION app.check_group_ai_message();

-- ---------------------------------------------------------------------------
-- 3. 授权：roles.sql 会统一重授；这里保证已有库升级后也能立即使用
-- ---------------------------------------------------------------------------
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'ls_app') THEN
        GRANT SELECT, INSERT, UPDATE, DELETE ON
            app.group_posts, app.group_ai_sessions, app.group_ai_messages
            TO ls_app;
        GRANT USAGE, SELECT ON SEQUENCE
            app.group_posts_id_seq,
            app.group_ai_sessions_id_seq,
            app.group_ai_messages_id_seq
            TO ls_app;
        GRANT EXECUTE ON FUNCTION
            app.check_group_post(),
            app.check_group_ai_session(),
            app.check_group_ai_message()
            TO ls_app;
    END IF;
END;
$$;
