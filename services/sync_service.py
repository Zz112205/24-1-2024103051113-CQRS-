"""投影器：把 Outbox 事件投影成 MongoDB 读模型。

这是全项目唯一允许写 MongoDB 的组件（对应 A1：写侧不得直接改读模型）。

三条保证：
  1) 事件只在业务事务里产生，投影失败不会丢消息，留在 events 表里等重试；
  2) 投影按问题维度整体重算，天然幂等，重复投递不会写乱；
  3) 宽文档每个字段都能从权威库重算（A4），不信任任何缓存。
"""
import datetime
import json
import re
import threading
import time

from pymongo import UpdateOne

import config
import db
from models import mysql_models as m

_CJK = re.compile(r"[\u4e00-\u9fff]")
_WORD = re.compile(r"[a-zA-Z0-9]+")


# --------------------------------------------------------------------------
# 检索用的切词：中文二元组 + 英文单词
# --------------------------------------------------------------------------
def extract_grams(text: str):
    text = (text or "").lower()
    grams = set()

    buf = []
    for ch in text:
        if _CJK.match(ch):
            buf.append(ch)
            continue
        _flush_cjk(buf, grams)
        buf = []
    _flush_cjk(buf, grams)

    for w in _WORD.findall(text):
        grams.add(w)
    return sorted(grams)


def _flush_cjk(buf, grams):
    if len(buf) >= 2:
        for i in range(len(buf) - 1):
            grams.add(buf[i] + buf[i + 1])
    elif buf:
        grams.add(buf[0])


# --------------------------------------------------------------------------
# 从权威库重算一个问题的宽文档
# --------------------------------------------------------------------------
def build_wide(qid: int):
    conn = db.mysql_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """SELECT q.qid, q.title, q.content, q.tags, q.status,
                          q.created_at, q.updated_at, u.nickname AS author
                   FROM questions q JOIN users u ON u.uid = q.author_id
                   WHERE q.qid = %s""",
                (qid,),
            )
            q = cur.fetchone()
            if not q:
                return None

            # A4：计数一律从流水重算，不读取 questions 上的冗余字段
            cur.execute("SELECT COUNT(*) AS c FROM answers WHERE qid = %s", (qid,))
            answer_count = int(cur.fetchone()["c"])

            cur.execute(
                """SELECT COALESCE(SUM(direction = 1), 0) AS up,
                          COALESCE(SUM(direction = -1), 0) AS down
                   FROM votes
                   WHERE target_type = 'question' AND target_id = %s""",
                (qid,),
            )
            v = cur.fetchone()
            up, down = int(v["up"]), int(v["down"])
    finally:
        conn.close()

    answers = m.fetch_answers_all(qid)
    tags = json.loads(q["tags"]) if q["tags"] else []
    content = q["content"] or ""
    summary = re.sub(r"\s+", " ", content).strip()[:120]

    top = []
    for r in answers[: config.TOP_ANSWERS]:
        top.append(
            {
                "aid": int(r["aid"]),
                "author": r["author"],
                "content": r["content"],
                "up_count": int(r["up_count"]),
                "down_count": int(r["down_count"]),
                "created_at": r["created_at"],
            }
        )

    doc = {
        "_id": int(q["qid"]),
        "title": q["title"],
        "summary": summary,
        "content": content,
        "author": q["author"],
        "tags": tags,
        "grams": extract_grams(f"{q['title']} {summary} {' '.join(tags)}"),
        "answer_count": answer_count,
        "up_count": up,
        "down_count": down,
        "hot": config.hot_score(up, answer_count, down, q["created_at"]),
        "status": int(q["status"]),
        "top_answers": top,
        "created_at": q["created_at"],
        "updated_at": q["updated_at"],
        "projected_at": datetime.datetime.now(),
    }
    return doc, answers


def project_question(qid: int) -> bool:
    """把一个问题的读模型整体重算写回。不存在则删除，保证删除也能同步。"""
    built = build_wide(qid)
    coll = db.qwide()

    # 问题被软删除（status=0）或已不存在：读模型同步移除，保证删除也能投影
    if built is None or int(built[0]["status"]) != 1:
        coll.delete_one({"_id": int(qid)})
        db.mongo_db()[config.COLL_ANSWERS].delete_many({"qid": int(qid)})
        return False

    doc, answers = built
    coll.replace_one({"_id": doc["_id"]}, doc, upsert=True)

    # 回答明细同步（F5 分页读这里，不再回查 MySQL）
    acoll = db.mongo_db()[config.COLL_ANSWERS]
    acoll.delete_many({"qid": doc["_id"]})
    if answers:
        acoll.insert_many(
            [
                {
                    "_id": int(r["aid"]),
                    "qid": int(r["qid"]),
                    "author": r["author"],
                    "content": r["content"],
                    "up_count": int(r["up_count"]),
                    "down_count": int(r["down_count"]),
                    "created_at": r["created_at"],
                }
                for r in answers
            ]
        )

    _refresh_tags(doc["tags"])
    return True


def _refresh_tags(tags):
    if not tags:
        return
    stats = db.tag_stats()
    for t in tags:
        n = db.qwide().count_documents({"tags": t, "status": 1})
        stats.update_one(
            {"tag": t},
            {"$set": {"tag": t, "questions": n, "updated_at": datetime.datetime.now()}},
            upsert=True,
        )


# --------------------------------------------------------------------------
# 消费待投递事件
# --------------------------------------------------------------------------
def project_pending(limit: int = 200) -> int:
    conn = db.mysql_conn()
    handled = 0
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT eid, event_type, aggregate_id FROM events "
                "WHERE status = 0 ORDER BY eid LIMIT %s",
                (limit,),
            )
            pending = cur.fetchall()

        for ev in pending:
            eid = int(ev["eid"])
            try:
                project_question(int(ev["aggregate_id"]))
            except Exception as exc:  # 投影失败不能影响写侧，标记待重试
                with conn.cursor() as cur:
                    conn.begin()
                    cur.execute(
                        "UPDATE events SET status = 2, retry = retry + 1 WHERE eid = %s",
                        (eid,),
                    )
                conn.commit()
                print(f"[投影失败] eid={eid} type={ev['event_type']} err={exc}")
                continue

            with conn.cursor() as cur:
                conn.begin()
                cur.execute("UPDATE events SET status = 1 WHERE eid = %s", (eid,))
            conn.commit()
            handled += 1

        _save_checkpoint(pending)
        return handled
    finally:
        conn.close()


def _save_checkpoint(pending):
    if not pending:
        return
    try:
        db.checkpoint().update_one(
            {"name": "question_wide"},
            {
                "$set": {
                    "name": "question_wide",
                    "last_eid": int(pending[-1]["eid"]),
                    "updated_at": datetime.datetime.now(),
                }
            },
            upsert=True,
        )
    except Exception:
        pass


def reset_stuck_events() -> int:
    """把投递失败(status=2)的事件重新放回队列，便于演示重试。"""
    conn = db.mysql_conn()
    try:
        conn.begin()
        with conn.cursor() as cur:
            cur.execute("UPDATE events SET status = 0 WHERE status = 2")
            n = cur.rowcount
        conn.commit()
        return n
    finally:
        conn.close()


# --------------------------------------------------------------------------
# 热度衰减：只更新 hot 字段，不重建整个文档，代价极小
# --------------------------------------------------------------------------
def refresh_hot(limit: int = 2000) -> int:
    coll = db.qwide()
    now = datetime.datetime.now()
    ops = []

    cursor = coll.find(
        {},
        {"up_count": 1, "answer_count": 1, "down_count": 1, "created_at": 1, "hot": 1},
    ).limit(limit)

    for d in cursor:
        h = config.hot_score(
            int(d.get("up_count", 0)),
            int(d.get("answer_count", 0)),
            int(d.get("down_count", 0)),
            d.get("created_at"),
            now,
        )
        if h != d.get("hot"):
            ops.append(UpdateOne({"_id": d["_id"]}, {"$set": {"hot": h}}))

    if ops:
        coll.bulk_write(ops, ordered=False)
    return len(ops)


# --------------------------------------------------------------------------
# 后台投影线程：写请求只负责“叫一声”，投影与写响应彻底解耦
# --------------------------------------------------------------------------
_wake = threading.Event()
_worker_started = False
_last_hot = 0.0
HOT_REFRESH_SECONDS = 60


def notify() -> None:
    """写侧调用：有新事件了，唤醒后台线程立刻投递，不阻塞当前请求。"""
    _wake.set()


def _loop() -> None:
    global _last_hot
    while True:
        try:
            _wake.wait(timeout=0.5)
            _wake.clear()

            project_pending(limit=200)

            if time.time() - _last_hot >= HOT_REFRESH_SECONDS:
                _last_hot = time.time()
                refresh_hot()
        except Exception as exc:  # 后台线程不能死，出错就等一秒继续
            print(f"[投影线程] {type(exc).__name__}: {exc}")
            time.sleep(1)


def start_worker() -> None:
    """幂等启动：重复调用只会有一个线程。首次循环会立刻刷新一次热度。"""
    global _worker_started
    if _worker_started:
        return
    _worker_started = True
    threading.Thread(target=_loop, name="projection-worker", daemon=True).start()
