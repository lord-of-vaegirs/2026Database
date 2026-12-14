-- 018：修正删除群组时被组长保护触发器拦截的问题
--
-- 015 的 app.protect_group_leader 在 BEFORE DELETE 上拒绝删除 leader 行，
-- 用来防止「把组长单独移出群组」。但 study_groups 删除时 ON DELETE CASCADE
-- 也会删到 leader 行，于是组长点「删除群组」会抛 23514，接口直接 500。
--
-- 修正后的语义保持不变：只要群组还在、账号还在，leader 行就不能被单独删除；
-- 群组本身被删除（级联）或账号被删除（级联）时放行。

CREATE OR REPLACE FUNCTION app.protect_group_leader() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF OLD.role = 'leader'
       AND EXISTS (SELECT 1 FROM app.study_groups WHERE id = OLD.group_id)
       AND EXISTS (SELECT 1 FROM app.users WHERE id = OLD.user_id) THEN
        RAISE EXCEPTION 'group % must keep a leader', OLD.group_id
            USING ERRCODE = '23514';
    END IF;
    RETURN OLD;
END;
$$;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'ls_app') THEN
        GRANT EXECUTE ON FUNCTION app.protect_group_leader() TO ls_app;
    END IF;
END;
$$;
