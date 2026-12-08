"""实训环境自检脚本。
用法（在项目根目录）：
    .venv\\Scripts\\python.exe scripts\\check_env.py
输出每一项的状态，最后给出“是否可以开始实训”的结论。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

results = []


def check(name, fn):
    try:
        detail = fn()
        results.append((name, True, detail))
    except Exception as e:  # 环境类异常统一收集，不中断后续检查
        results.append((name, False, f"{type(e).__name__}: {e}"))


def python_env():
    from importlib.metadata import version
    return (
        f"Python {sys.version.split()[0]} | Flask {version('flask')} | "
        f"PyMySQL {version('pymysql')} | pymongo {version('pymongo')}"
    )


def mysql_env():
    import db
    conn = db.mysql_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT VERSION() AS v")
            v = cur.fetchone()["v"]
            cur.execute("SELECT COUNT(*) AS c FROM information_schema.tables "
                        "WHERE table_schema=%s", (db.config.MYSQL["database"],))
            c = cur.fetchone()["c"]
        return f"MySQL {v} | 库 {db.config.MYSQL['database']} | 表/视图 {c} 个"
    finally:
        conn.close()


def mongo_env():
    import db
    d = db.mongo_db()
    v = d.client.server_info()["version"]
    names = sorted(d.list_collection_names())
    return f"MongoDB {v} | 库 {db.config.MONGO_DB} | 集合 {names}"


def index_env():
    import db
    q = db.qwide()
    idx = [i["name"] for i in q.list_indexes()]
    need = {"idx_text_title_summary", "idx_hot_desc", "idx_tags", "idx_grams"}
    missing = need - set(idx)
    if missing:
        raise RuntimeError(f"question_wide 缺少索引: {missing}")

    a = db.mongo_db()[db.config.COLL_ANSWERS]
    aidx = [i["name"] for i in a.list_indexes()]
    if "idx_qid_up" not in aidx:
        raise RuntimeError("answer_read 缺少 idx_qid_up 索引")
    return f"question_wide 索引齐全: {idx} | answer_read: {aidx}"


def main():
    check("Python 与三方包", python_env)
    check("MySQL 连接与建表", mysql_env)
    check("MongoDB 连接与集合", mongo_env)
    check("读模型索引", index_env)

    print("=" * 68)
    for name, ok, detail in results:
        print(f"[{'通过' if ok else '失败'}] {name}\n         {detail}")
    print("=" * 68)

    if all(ok for _, ok, _ in results):
        print("结论：环境已就绪，可以开始项目三的开发与验收。")
        return 0
    print("结论：存在未通过项，请先修复再开始实训。")
    return 1


if __name__ == "__main__":
    sys.exit(main())
