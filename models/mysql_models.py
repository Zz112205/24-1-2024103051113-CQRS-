"""写模型数据访问层：MySQL 权威库是唯一事实来源。

对应指导书硬约束：
  A1  本层只写 MySQL，绝不触碰 MongoDB；投影由 services.sync_service 独占。
  A2  一人一票由 votes 表的联合唯一索引裁决，不做“先查后插”。
  A3  计数变更与流水写入在同一个事务里提交。
"""
import json
import time

from pymysql.err import IntegrityError

import config
import db

ERR_DUP = 1062          # MySQL 唯一键冲突
TARGETS = ("question", "answer")


class BizError(ValueError):
    """业务规则错误，路由层统一转成友好提示。"""


# --------------------------------------------------------------------------
# 身份：本实训不做登录，昵称即用户标识
# --------------------------------------------------------------------------
def ensure_user(nickname: str) -> int:
    """取用户 uid，不存在就创建。唯一索引保证并发下不会建出两个同名用户。"""
    nickname = (nickname or "").strip()
    if not nickname:
        raise BizError("请先填写昵称")
    if len(nickname) > 32:
        raise BizError("昵称最多 32 个字符")

    conn = db.mysql_conn(autocommit=True)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT uid FROM users WHERE nickname = %s", (nickname,))
            row = cur.fetchone()
            if row:
                return row["uid"]
            try:
                cur.execute("INSERT INTO users(nickname) VALUES(%s)", (nickname,))
                return cur.lastrowid
            except IntegrityError as exc:
                if exc.args[0] != ERR_DUP:
                    raise
                cur.execute("SELECT uid FROM users WHERE nickname = %s", (nickname,))
                return cur.fetchone()["uid"]
    finally:
        conn.close()


# --------------------------------------------------------------------------
# F1 提问
# --------------------------------------------------------------------------
def create_question(nickname: str, title: str, content: str, tags=None) -> int:
    title = (title or "").strip()
    content = (content or "").strip()

    if not title:
        raise BizError("标题不能为空")
    if len(title) > config.TITLE_MAX:
        raise BizError(f"标题最多 {config.TITLE_MAX} 个字，当前 {len(title)} 个")
    if not content:
        raise BizError("正文不能为空")

    tag_list = [t.strip() for t in (tags or []) if t and t.strip()][:5]
    uid = ensure_user(nickname)

    conn = db.mysql_conn()
    try:
        conn.begin()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO questions(title, content, author_id, tags) "
                    "VALUES(%s, %s, %s, %s)",
                    (title, content, uid, json.dumps(tag_list, ensure_ascii=False)),
                )
                qid = cur.lastrowid

                # Outbox：事件与业务写在同一个事务，保证“要么都成，要么都不成”
                cur.execute(
                    "INSERT INTO events(event_key, aggregate_id, event_type, payload) "
                    "VALUES(%s, %s, %s, %s)",
                    (
                        f"question_created:{qid}",
                        str(qid),
                        "question_created",
                        json.dumps({"qid": qid}, ensure_ascii=False),
                    ),
                )
            conn.commit()
            return qid
        except IntegrityError as exc:
            conn.rollback()
            if exc.args[0] == ERR_DUP:
                raise BizError("这个标题已经有人问过了，换一个说法吧") from None
            raise
        except Exception:
            conn.rollback()
            raise
    finally:
        conn.close()


# --------------------------------------------------------------------------
# F2 回答
# --------------------------------------------------------------------------
def create_answer(qid: int, nickname: str, content: str) -> int:
    content = (content or "").strip()
    if not content:
        raise BizError("回答内容不能为空")

    uid = ensure_user(nickname)

    conn = db.mysql_conn()
    try:
        conn.begin()
        try:
            with conn.cursor() as cur:
                # 锁住问题行，避免并发回答把 answer_count 加乱
                cur.execute(
                    "SELECT qid FROM questions WHERE qid = %s AND status = 1 FOR UPDATE",
                    (qid,),
                )
                if not cur.fetchone():
                    raise BizError("问题不存在或已下线")

                cur.execute(
                    "INSERT INTO answers(qid, content, author_id) VALUES(%s, %s, %s)",
                    (qid, content, uid),
                )
                aid = cur.lastrowid

                # A3：回答数与回答流水同事务
                cur.execute(
                    "UPDATE questions SET answer_count = answer_count + 1 WHERE qid = %s",
                    (qid,),
                )

                cur.execute(
                    "INSERT INTO events(event_key, aggregate_id, event_type, payload) "
                    "VALUES(%s, %s, %s, %s)",
                    (
                        f"answer_created:{aid}",
                        str(qid),
                        "answer_created",
                        json.dumps({"qid": qid, "aid": aid}, ensure_ascii=False),
                    ),
                )
            conn.commit()
            return aid
        except Exception:
            conn.rollback()
            raise
    finally:
        conn.close()


# --------------------------------------------------------------------------
# F6 投票：赞 / 踩 / 取消，一人一票
# --------------------------------------------------------------------------
def vote(target_type: str, target_id: int, nickname: str, direction) -> dict:
    if target_type not in TARGETS:
        raise BizError("投票对象类型不正确")

    try:
        direction = int(direction)
    except (TypeError, ValueError):
        raise BizError("投票方向不正确") from None
    if direction not in (1, -1):
        raise BizError("投票方向只支持 1（赞）或 -1（踩）")

    uid = ensure_user(nickname)
    target_id = int(target_id)

    conn = db.mysql_conn()
    try:
        conn.begin()
        try:
            with conn.cursor() as cur:
                # 先确认目标存在，并取出它所属的 qid（投影按问题聚合）
                if target_type == "question":
                    cur.execute(
                        "SELECT qid FROM questions WHERE qid = %s AND status = 1 FOR UPDATE",
                        (target_id,),
                    )
                    row = cur.fetchone()
                    qid = target_id
                else:
                    cur.execute(
                        "SELECT qid FROM answers WHERE aid = %s FOR UPDATE",
                        (target_id,),
                    )
                    row = cur.fetchone()
                    qid = row["qid"] if row else None
                if not row:
                    raise BizError("投票对象不存在")

                action = "created"
                old = 0

                try:
                    # A2：直接让联合唯一索引裁决，不做“先查后插”
                    cur.execute(
                        "INSERT INTO votes(target_type, target_id, user_id, direction) "
                        "VALUES(%s, %s, %s, %s)",
                        (target_type, target_id, uid, direction),
                    )
                except IntegrityError as exc:
                    if exc.args[0] != ERR_DUP:
                        raise
                    cur.execute(
                        "SELECT direction FROM votes "
                        "WHERE target_type = %s AND target_id = %s AND user_id = %s",
                        (target_type, target_id, uid),
                    )
                    old = int(cur.fetchone()["direction"])
                    if old == direction:
                        # 再点一次同一方向 = 取消
                        cur.execute(
                            "DELETE FROM votes "
                            "WHERE target_type = %s AND target_id = %s AND user_id = %s",
                            (target_type, target_id, uid),
                        )
                        action = "cancelled"
                    else:
                        # 反方向 = 改票
                        cur.execute(
                            "UPDATE votes SET direction = %s "
                            "WHERE target_type = %s AND target_id = %s AND user_id = %s",
                            (direction, target_type, target_id, uid),
                        )
                        action = "switched"

                delta_up = 0
                delta_down = 0
                if action == "created":
                    delta_up = 1 if direction == 1 else 0
                    delta_down = 1 if direction == -1 else 0
                elif action == "cancelled":
                    delta_up = -1 if old == 1 else 0
                    delta_down = -1 if old == -1 else 0
                else:
                    delta_up = (1 if direction == 1 else 0) - (1 if old == 1 else 0)
                    delta_down = (1 if direction == -1 else 0) - (1 if old == -1 else 0)

                if target_type == "question":
                    cur.execute(
                        "UPDATE questions SET up_count = up_count + %s, "
                        "down_count = down_count + %s WHERE qid = %s",
                        (delta_up, delta_down, target_id),
                    )
                else:
                    cur.execute(
                        "UPDATE answers SET up_count = up_count + %s, "
                        "down_count = down_count + %s WHERE aid = %s",
                        (delta_up, delta_down, target_id),
                    )

                cur.execute(
                    "INSERT INTO events(event_key, aggregate_id, event_type, payload) "
                    "VALUES(%s, %s, %s, %s)",
                    (
                        f"vote_changed:{target_type}:{target_id}:{uid}:{time.time_ns()}",
                        str(qid),
                        "vote_changed",
                        json.dumps(
                            {
                                "target_type": target_type,
                                "target_id": target_id,
                                "action": action,
                                "direction": direction,
                            },
                            ensure_ascii=False,
                        ),
                    ),
                )

                if target_type == "question":
                    cur.execute(
                        "SELECT up_count, down_count, answer_count FROM questions WHERE qid = %s",
                        (target_id,),
                    )
                else:
                    cur.execute(
                        "SELECT up_count, down_count FROM answers WHERE aid = %s",
                        (target_id,),
                    )
                counts = cur.fetchone()

            conn.commit()
            return {
                "qid": qid,
                "action": action,
                "direction": direction,
                "up_count": int(counts["up_count"]),
                "down_count": int(counts["down_count"]),
            }
        except Exception:
            conn.rollback()
            raise
    finally:
        conn.close()


# --------------------------------------------------------------------------
# 供投影器 / 对账重建使用的只读查询
# --------------------------------------------------------------------------
def iter_question_ids():
    """所有在线问题号，按 qid 升序。"""
    conn = db.mysql_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT qid FROM questions WHERE status = 1 ORDER BY qid")
            return [int(r["qid"]) for r in cur.fetchall()]
    finally:
        conn.close()


def fetch_answers_all(qid: int):
    """某问题下全部回答（投影到 answer_read 集合，供 F5 分页）。"""
    conn = db.mysql_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """SELECT a.aid, a.qid, a.content, a.up_count, a.down_count,
                          a.created_at, u.nickname AS author
                   FROM answers a JOIN users u ON u.uid = a.author_id
                   WHERE a.qid = %s
                   ORDER BY a.up_count DESC, a.aid ASC""",
                (qid,),
            )
            return cur.fetchall()
    finally:
        conn.close()


def pending_event_count() -> int:
    conn = db.mysql_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) AS c FROM events WHERE status = 0")
            return int(cur.fetchone()["c"])
    finally:
        conn.close()


# --------------------------------------------------------------------------
# 删除问题（软删除）：保留流水便于追溯，读模型由投影器同步移除
# --------------------------------------------------------------------------
def delete_question(qid: int, nickname: str) -> bool:
    ensure_user(nickname)

    conn = db.mysql_conn()
    try:
        conn.begin()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT status FROM questions WHERE qid = %s FOR UPDATE", (qid,)
                )
                row = cur.fetchone()
                if not row:
                    raise BizError("问题不存在")
                if int(row["status"]) != 1:
                    raise BizError("这个问题已经删除了")

                # 软删除：回答和投票流水保留，读模型里整条文档会被移除
                cur.execute("UPDATE questions SET status = 0 WHERE qid = %s", (qid,))

                cur.execute(
                    "INSERT INTO events(event_key, aggregate_id, event_type, payload) "
                    "VALUES(%s, %s, %s, %s)",
                    (
                        f"question_deleted:{qid}:{time.time_ns()}",
                        str(qid),
                        "question_deleted",
                        json.dumps({"qid": qid, "by": nickname}, ensure_ascii=False),
                    ),
                )
            conn.commit()
            return True
        except Exception:
            conn.rollback()
            raise
    finally:
        conn.close()
