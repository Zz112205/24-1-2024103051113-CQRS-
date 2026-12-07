-- ============================================================
-- 项目三：类似“知乎”的问答网站
-- 权威写模型（Normalized Write Model）—— MySQL 8.0 / InnoDB / utf8mb4
-- 执行方式： mysql -u root -p < sql/01_mysql_schema.sql
-- 脚本可重复执行（先 DROP 后建），便于实训演示与重建验证。
-- ============================================================

DROP DATABASE IF EXISTS zhihu_nosql;
CREATE DATABASE zhihu_nosql DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;
USE zhihu_nosql;

-- ---------- 1. 用户表 ----------
CREATE TABLE users (
    uid         BIGINT       NOT NULL AUTO_INCREMENT COMMENT '用户标识',
    nickname    VARCHAR(32)  NOT NULL               COMMENT '昵称',
    created_at  DATETIME(3)  NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
    PRIMARY KEY (uid),
    UNIQUE KEY uk_users_nickname (nickname)         -- 昵称唯一
) ENGINE=InnoDB COMMENT='用户';

-- ---------- 2. 问题表 ----------
CREATE TABLE questions (
    qid           BIGINT       NOT NULL AUTO_INCREMENT COMMENT '问题标识',
    title         VARCHAR(80)  NOT NULL               COMMENT '标题，≤80字',
    content       TEXT         NOT NULL               COMMENT '正文，必填',
    author_id     BIGINT       NOT NULL               COMMENT '作者',
    tags          JSON         NULL                   COMMENT '标签数组（扩展字段）',
    answer_count  INT          NOT NULL DEFAULT 0     COMMENT '回答数（权威计数）',
    up_count      INT          NOT NULL DEFAULT 0     COMMENT '赞数',
    down_count    INT          NOT NULL DEFAULT 0     COMMENT '踩数',
    status        TINYINT      NOT NULL DEFAULT 1     COMMENT '1 正常 0 下线',
    created_at    DATETIME(3)  NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
    updated_at    DATETIME(3)  NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
    PRIMARY KEY (qid),
    UNIQUE KEY uk_questions_title (title),             -- 标题唯一
    KEY idx_questions_created (created_at),            -- 创建时间索引
    KEY idx_questions_hot (up_count, answer_count),    -- 权威侧热度近似索引
    CONSTRAINT fk_questions_author FOREIGN KEY (author_id) REFERENCES users (uid)
) ENGINE=InnoDB COMMENT='问题（写模型，规范化）';

-- ---------- 3. 回答表 ----------
CREATE TABLE answers (
    aid         BIGINT       NOT NULL AUTO_INCREMENT COMMENT '回答标识',
    qid         BIGINT       NOT NULL               COMMENT '所属问题',
    content     TEXT         NOT NULL               COMMENT '回答内容',
    author_id   BIGINT       NOT NULL               COMMENT '作者',
    up_count    INT          NOT NULL DEFAULT 0,
    down_count  INT          NOT NULL DEFAULT 0,
    created_at  DATETIME(3)  NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
    PRIMARY KEY (aid),
    KEY idx_answers_qid_up (qid, up_count, aid),   -- 问题 + 赞数 复合索引（取高票前5）
    CONSTRAINT fk_answers_qid FOREIGN KEY (qid) REFERENCES questions (qid) ON DELETE CASCADE,
    CONSTRAINT fk_answers_author FOREIGN KEY (author_id) REFERENCES users (uid)
) ENGINE=InnoDB COMMENT='回答';

-- ---------- 4. 投票表 ----------
CREATE TABLE votes (
    vid         BIGINT      NOT NULL AUTO_INCREMENT COMMENT '投票标识',
    target_type VARCHAR(8)  NOT NULL               COMMENT 'question / answer',
    target_id   BIGINT      NOT NULL               COMMENT '对象标识',
    user_id     BIGINT      NOT NULL               COMMENT '投票用户',
    direction   TINYINT     NOT NULL               COMMENT '1 赞 -1 踩',
    created_at  DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
    PRIMARY KEY (vid),
    -- 去重的唯一裁决点：一次 INSERT 同时完成“判定 + 记录”，不做先查后写
    UNIQUE KEY uk_votes_target_user (target_type, target_id, user_id),
    KEY idx_votes_user (user_id, target_type)
) ENGINE=InnoDB COMMENT='投票（一人一票由联合唯一约束保证）';

-- ---------- 5. 事件表（Outbox / 事务性发件箱） ----------
CREATE TABLE events (
    eid          BIGINT      NOT NULL AUTO_INCREMENT COMMENT '事件号（全局单调）',
    aggregate_id VARCHAR(64) NOT NULL               COMMENT '聚合标识，这里直接用 qid',
    event_type   VARCHAR(32) NOT NULL               COMMENT 'question_created / answer_created / vote_changed',
    payload      JSON        NOT NULL               COMMENT '事件负载',
    status       TINYINT     NOT NULL DEFAULT 0     COMMENT '0 待投递 1 已投影 2 投递失败',
    retry        INT         NOT NULL DEFAULT 0     COMMENT '重试次数',
    created_at   DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
    PRIMARY KEY (eid),
    KEY idx_events_status_eid (status, eid),        -- 投影器按 status + eid 顺序拉取
    KEY idx_events_aggregate (aggregate_id)
) ENGINE=InnoDB COMMENT='事务性发件箱：与业务写入同事务，保证事件必达';

-- ---------- 6. 校验视图：权威计数聚合（对账脚本用） ----------
CREATE OR REPLACE VIEW v_question_truth AS
SELECT q.qid,
       q.title,
       q.answer_count,
       q.up_count,
       q.down_count
FROM questions q;
