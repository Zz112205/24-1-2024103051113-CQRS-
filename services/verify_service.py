"""对账与一键重建（F8）。

对账口径：MySQL 的 v_question_truth 视图从 answers / votes 流水反算真实计数，
MongoDB 宽文档上的计数是投影结果。两边逐条比对，任何漂移都能定位到具体字段。
"""
import datetime

import db
from models import mysql_models as m
from services import sync_service


def fetch_truth():
    """权威侧：从对账视图取真实计数。"""
    conn = db.mysql_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT t.qid, t.title, t.answer_count, t.up_count, t.down_count "
                "FROM v_question_truth t JOIN questions q ON q.qid = t.qid "
                "WHERE q.status = 1 ORDER BY t.qid"
            )
            rows = cur.fetchall()
            return {int(r["qid"]): r for r in rows}
    finally:
        conn.close()


def fetch_wide():
    """读模型侧：只取计数与热度，避免把大文本拉进内存。"""
    out = {}
    for d in db.qwide().find({}, {"answer_count": 1, "up_count": 1, "down_count": 1, "hot": 1}):
        out[int(d["_id"])] = d
    return out


FIELDS = ("answer_count", "up_count", "down_count")


def verify(verbose: bool = True) -> dict:
    truth = fetch_truth()
    wide = fetch_wide()
    problems = []

    for qid in sorted(set(truth) - set(wide)):
        problems.append({"qid": qid, "field": "文档", "mysql": "存在", "mongo": "缺失"})
    for qid in sorted(set(wide) - set(truth)):
        problems.append({"qid": qid, "field": "文档", "mysql": "不存在", "mongo": "多余"})

    for qid in sorted(set(truth) & set(wide)):
        t, w = truth[qid], wide[qid]
        for f in FIELDS:
            if int(t[f]) != int(w.get(f, -1)):
                problems.append(
                    {"qid": qid, "field": f, "mysql": int(t[f]), "mongo": int(w.get(f, -1))}
                )

    result = {
        "questions": len(truth),
        "checked": len(set(truth) & set(wide)),
        "problems": problems,
        "ok": not problems,
        "at": datetime.datetime.now(),
    }

    if verbose:
        print("=" * 60)
        print(f"对账时间 {result['at']:%Y-%m-%d %H:%M:%S}")
        print(f"权威库问题数 {result['questions']}，已比对 {result['checked']}")
        if problems:
            print(f"发现 {len(problems)} 处不一致：")
            for p in problems[:30]:
                print(f"  qid={p['qid']} {p['field']}: MySQL={p['mysql']} MongoDB={p['mongo']}")
        else:
            print("计数完全一致。")
        print("=" * 60)
    return result


def rebuild(clean: bool = True, verbose: bool = True) -> dict:
    """一键重建读模型：清空 → 按权威库全量重投影 → 对账。

    重建过程只读 MySQL，不依赖任何历史 MongoDB 数据，所以随时可以推倒重来。
    """
    qids = m.iter_question_ids()

    if clean:
        db.qwide().delete_many({})
        db.mongo_db()[db.config.COLL_ANSWERS].delete_many({})
        db.tag_stats().delete_many({})

    for qid in qids:
        sync_service.project_question(qid)

    conn = db.mysql_conn()
    try:
        conn.begin()
        with conn.cursor() as cur:
            cur.execute("UPDATE events SET status = 1 WHERE status <> 1")
        conn.commit()
    finally:
        conn.close()

    result = verify(verbose=False)
    result["rebuilt"] = len(qids)

    if verbose:
        print(f"已重建 {len(qids)} 个问题的读模型，对账结果："
              f"{'一致' if result['ok'] else '仍有 ' + str(len(result['problems'])) + ' 处不一致'}")
    return result
