-- ============================================================
-- 项目三：类似“知乎”的问答网站
-- 权威写模型（Normalized Write Model）—— MySQL 8.0 / InnoDB / utf8mb4
-- 执行方式： mysql -u root -p < sql/01_mysql_schema.sql
-- 本脚本为非破坏性初始化：重复执行不会删库，只补建缺失对象。
-- 如需彻底重置，请先执行 sql/00_reset.sql。
-- ============================================================

CREATE DATABASE IF NOT EXISTS zhihu_nosql
  DEFAULT CHARACTER SET utf8mb4
  DEFAULT COLLATE utf8mb4_0900_ai_ci;
USE zhihu_nosql;

-- ---------- 1. 用户表 ----------
CREATE TABLE IF NOT EXISTS users (
    uid         BIGINT       NOT NULL AUTO_INCREMENT COMMENT '用户标识',
    nickname    VARCHAR(32)  NOT NULL               COMMENT '昵称',
    created_at  DATETIME(3)  NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
    PRIMARY KEY (uid),
    UNIQUE KEY uk_users_nickname (nickname)
) ENGINE=InnoDB COMMENT='用户';

-- ---------- 2. 问题表 ----------
CREATE TABLE IF NOT EXISTS questions (
    qid           BIGINT       NOT NULL AUTO_INCREMENT COMMENT '问题标识',
    title         VARCHAR(80)  NOT NULL               COMMENT '标题，≤80字',
    content       TEXT         NOT NULL               COMMENT '正文，必填',
    author_id     BIGINT       NOT NULL               COMMENT '作者',
    tags          JSON         NULL                   COMMENT '标签数组（扩展字段）',
    answer_count  INT          NOT NULL DEFAULT 0     COMMENT '回答数（权威计数）',
    up_count      INT          NOT NULL DEFAULT 0     COMMENT '赞数（权威计数）',
    down_count    INT          NOT NULL DEFAULT 0     COMMENT '踩数（权威计数）',
    status        TINYINT      NOT NULL DEFAULT 1     COMMENT '1 正常 0 下线',
    created_at    DATETIME(3)  NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
    updated_at    DATETIME(3)  NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
    PRIMARY KEY (qid),
    UNIQUE KEY uk_questions_title (title),
    KEY idx_questions_created (created_at),
    KEY idx_questions_hot (up_count, answer_count),
    CONSTRAINT chk_questions_counts CHECK (answer_count >= 0 AND up_count >= 0 AND down_count >= 0),
    CONSTRAINT fk_questions_author FOREIGN KEY (author_id) REFERENCES users (uid)
) ENGINE=InnoDB COMMENT='问题（写模型，规范化）';

-- ---------- 3. 回答表 ----------
CREATE TABLE IF NOT EXISTS answers (
    aid         BIGINT       NOT NULL AUTO_INCREMENT COMMENT '回答标识',
    qid         BIGINT       NOT NULL               COMMENT '所属问题',
    content     TEXT         NOT NULL               COMMENT '回答内容',
    author_id   BIGINT       NOT NULL               COMMENT '作者',
    up_count    INT          NOT NULL DEFAULT 0     COMMENT '赞数',
    down_count  INT          NOT NULL DEFAULT 0     COMMENT '踩数',
    created_at  DATETIME(3)  NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
    PRIMARY KEY (aid),
    KEY idx_answers_qid_up (qid, up_count, aid),
    CONSTRAINT chk_answers_counts CHECK (up_count >= 0 AND down_count >= 0),
    CONSTRAINT fk_answers_qid FOREIGN KEY (qid) REFERENCES questions (qid) ON DELETE CASCADE,
    CONSTRAINT fk_answers_author FOREIGN KEY (author_id) REFERENCES users (uid)
) ENGINE=InnoDB COMMENT='回答';

-- ---------- 4. 投票表 ----------
CREATE TABLE IF NOT EXISTS votes (
    vid         BIGINT      NOT NULL AUTO_INCREMENT COMMENT '投票标识',
    target_type VARCHAR(8)  NOT NULL               COMMENT 'question / answer',
    target_id   BIGINT      NOT NULL               COMMENT '对象标识',
    user_id     BIGINT      NOT NULL               COMMENT '投票用户',
    direction   TINYINT     NOT NULL               COMMENT '1 赞 -1 踩',
    created_at  DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
    PRIMARY KEY (vid),
    -- 一人一票的最终裁决点：一次 INSERT 同时完成判定与记录
    UNIQUE KEY uk_votes_target_user (target_type, target_id, user_id),
    KEY idx_votes_user (user_id, target_type),
    CONSTRAINT chk_votes_direction CHECK (direction IN (1, -1))
) ENGINE=InnoDB COMMENT='投票';

-- ---------- 5. 事件表（Outbox / 事务性发件箱） ----------
CREATE TABLE IF NOT EXISTS events (
    eid          BIGINT      NOT NULL AUTO_INCREMENT COMMENT '事件号（全局单调）',
    event_key    VARCHAR(128) NULL                   COMMENT '幂等键：同一业务动作重复生成事件时保持一致',
    aggregate_id VARCHAR(64) NOT NULL               COMMENT '聚合标识，这里直接用 qid',
    event_type   VARCHAR(32) NOT NULL               COMMENT 'question_created / answer_created / vote_changed',
    payload      JSON        NOT NULL               COMMENT '事件负载',
    status       TINYINT     NOT NULL DEFAULT 0     COMMENT '0 待投递 1 已投影 2 投递失败',
    retry        INT         NOT NULL DEFAULT 0     COMMENT '重试次数',
    created_at   DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
    PRIMARY KEY (eid),
    UNIQUE KEY uk_events_key (event_key),
    KEY idx_events_status_eid (status, eid),
    KEY idx_events_aggregate (aggregate_id)
) ENGINE=InnoDB COMMENT='事务性发件箱：与业务写入同事务，保证事件必达';

-- ---------- 6. 校验视图：从流水反算真实计数 ----------
-- 优化点：原视图直接复制 questions 的冗余计数，无法发现计数漂移；
-- 现改为从 answers / votes 流水聚合，作为对账脚本的“事实来源”。
CREATE OR REPLACE VIEW v_question_truth AS
SELECT q.qid,
       q.title,
       (SELECT COUNT(*) FROM answers a WHERE a.qid = q.qid) AS answer_count,
       (SELECT COUNT(*) FROM votes v
         WHERE v.target_type = 'question' AND v.target_id = q.qid
           AND v.direction = 1) AS up_count,
       (SELECT COUNT(*) FROM votes v
         WHERE v.target_type = 'question' AND v.target_id = q.qid
           AND v.direction = -1) AS down_count
FROM questions q;
