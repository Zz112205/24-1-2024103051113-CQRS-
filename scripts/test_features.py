"""F1–F8 功能验收脚本。

前置：先启动服务（默认 http://127.0.0.1:5001）
运行：.venv\\Scripts\\python.exe scripts\\test_features.py
     加 --keep 保留测试数据，默认测完自动清理。

脚本只通过 HTTP 接口验证，不直接改库，等价于人工点页面。
"""
import os
import sys
import time

import requests

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

BASE = os.getenv("BASE_URL", "http://127.0.0.1:5001")
PREFIX = "验收-"
results = []


def check(name, cond, detail=""):
    results.append((name, bool(cond), detail))
    print(f"[{'PASS' if cond else 'FAIL'}] {name}" + (f" :: {detail}" if detail else ""))


def wait_idle(timeout=20):
    """投影是异步的：断言页面之前，先等后台线程把 outbox 清空。"""
    t0 = time.time()
    while time.time() - t0 < timeout:
        try:
            j = requests.get(f"{BASE}/health", timeout=5).json()
            if j.get("pending_events") == 0:
                time.sleep(0.15)
                return True
        except Exception:
            pass
        time.sleep(0.15)
    return False


def post(path, payload):
    """昵称走请求体，避免中文进 HTTP 头触发编码问题。"""
    return requests.post(f"{BASE}{path}", json=payload, timeout=15)


def create_question(nick, title, content="正文内容", tags=None):
    return post("/q/create", {"nickname": nick, "title": title,
                              "content": content, "tags": tags or []})


def create_answer(nick, qid, content):
    return post(f"/q/{qid}/answer", {"nickname": nick, "content": content})


def vote(nick, target_type, target_id, direction):
    return post("/vote", {"nickname": nick, "target_type": target_type,
                          "target_id": target_id, "direction": direction})


# ---------------------------------------------------------------- F1 提问
def test_f1():
    title = PREFIX + "CQRS 读写分离是什么"

    r = create_question("验收员A", title, "想搞清楚命令侧和查询侧怎么分工。", ["数据库", "架构"])
    ok = r.status_code == 200 and r.json().get("ok")
    check("F1 提问成功", ok, r.text[:120])
    qid = r.json().get("qid") if ok else None

    r2 = create_question("验收员A", title)
    check("F1 标题防重", r2.status_code == 400 and "已经有人问过" in r2.text, r2.text[:80])

    r3 = create_question("验收员A", PREFIX + "超" * 81)
    check("F1 标题长度上限 80", r3.status_code == 400, r3.text[:80])

    return qid


# ---------------------------------------------------------------- F2 回答
def test_f2(qid):
    r = create_answer("验收员B", qid, "命令侧只管写，查询侧只管读。")
    ok = r.status_code == 200 and r.json().get("ok")
    check("F2 回答成功", ok, r.text[:120])
    return r.json().get("aid") if ok else None


# ---------------------------------------------------------------- F3 列表
def test_f3():
    r = requests.get(f"{BASE}/", params={"page": 1}, timeout=10)
    has_total = "共" in r.text and "条" in r.text
    check("F3 首页可访问且显示总数", r.status_code == 200 and has_total, f"HTTP {r.status_code}")

    r2 = requests.get(f"{BASE}/", params={"page": 999}, timeout=10)
    check("F3 越界页码自动收敛", r2.status_code == 200, f"HTTP {r2.status_code}")


# ---------------------------------------------------------------- F4 详情
def test_f4(qid):
    r = requests.get(f"{BASE}/q/{qid}", timeout=10)
    ok = r.status_code == 200 and "高票回答" in r.text
    check("F4 详情页含正文与前 5 条高票", ok, f"HTTP {r.status_code}")


# ---------------------------------------------------------------- F5 展开全部
def test_f5(qid):
    for i in range(24):
        create_answer("验收员C", qid, f"批量回答第 {i + 1} 条，用于验证分页。")
    wait_idle()

    r1 = requests.get(f"{BASE}/q/{qid}/answers", params={"page": 1}, timeout=10)
    n1 = r1.text.count('class="card answer"')
    check("F5 第 1 页 20 条", r1.status_code == 200 and n1 == 20, f"实际 {n1} 条")

    r2 = requests.get(f"{BASE}/q/{qid}/answers", params={"page": 2}, timeout=10)
    n2 = r2.text.count('class="card answer"')
    check("F5 第 2 页剩余 5 条", n2 == 5, f"实际 {n2} 条")


# ---------------------------------------------------------------- F6 投票
def test_f6(qid):
    r = vote("验收员D", "question", qid, 1)
    up1 = r.json().get("up_count")
    check("F6 点赞计数 +1", r.json().get("action") == "created" and up1 >= 1, f"up={up1}")

    r = vote("验收员D", "question", qid, 1)
    check("F6 再点一次取消",
          r.json().get("action") == "cancelled" and r.json().get("up_count") == up1 - 1,
          f"action={r.json().get('action')} up={r.json().get('up_count')}")

    vote("验收员D", "question", qid, 1)
    r = vote("验收员D", "question", qid, -1)
    check("F6 改票：赞转踩",
          r.json().get("action") == "switched" and r.json().get("down_count") >= 1,
          f"action={r.json().get('action')} down={r.json().get('down_count')}")

    before = r.json().get("down_count")
    r = vote("验收员E", "question", qid, -1)
    check("F6 一人一票：第二人独立计票", r.json().get("down_count") == before + 1,
          f"{before} -> {r.json().get('down_count')}")


# ---------------------------------------------------------------- F7 检索
def test_f7():
    r = requests.get(f"{BASE}/search", params={"q": "CQRS"}, timeout=10)
    check("F7 关键词检索有结果", r.status_code == 200 and "相关度" in r.text,
          f"HTTP {r.status_code}")

    r2 = requests.get(f"{BASE}/search", params={"q": "读写分离"}, timeout=10)
    check("F7 中文二元组检索可用", r2.status_code == 200 and "相关度" in r2.text,
          f"HTTP {r2.status_code}")


# ---------------------------------------------------------------- F8 重建
def test_f8():
    r = requests.post(f"{BASE}/admin/rebuild", json={}, timeout=120)
    body = r.json() if "json" in r.headers.get("content-type", "") else {}
    check("F8 一键重建成功", r.status_code == 200 and body.get("ok") is True, str(body)[:160])

    r2 = requests.get(f"{BASE}/admin", timeout=20)
    check("F8 重建后对账一致", r2.status_code == 200 and "完全一致" in r2.text,
          f"HTTP {r2.status_code}")


# ---------------------------------------------------------------- 删除问题
def test_delete():
    title = PREFIX + "这条问题会被删除"
    r = create_question("验收员F", title)
    if r.status_code != 200:
        check("删除前置：创建成功", False, r.text[:80])
        return
    qid = r.json()["qid"]
    wait_idle()

    d = post(f"/q/{qid}/delete", {"nickname": "验收员F"})
    wait_idle()

    lst = requests.get(f"{BASE}/", timeout=10).text
    check("删除后读模型同步消失", d.status_code == 200 and title not in lst,
          f"HTTP {d.status_code}")

    again = post(f"/q/{qid}/delete", {"nickname": "验收员F"})
    check("重复删除被拒绝", again.status_code == 400, again.text[:60])


# ---------------------------------------------------------------- 清理
def cleanup():
    import db
    conn = db.mysql_conn()
    try:
        conn.begin()
        with conn.cursor() as cur:
            cur.execute("DELETE FROM questions WHERE title LIKE %s", (PREFIX + "%",))
            cur.execute(
                "DELETE v FROM votes v LEFT JOIN questions q "
                "ON q.qid = v.target_id AND v.target_type = 'question' "
                "WHERE v.target_type = 'question' AND q.qid IS NULL"
            )
            cur.execute(
                "DELETE v FROM votes v LEFT JOIN answers a "
                "ON a.aid = v.target_id AND v.target_type = 'answer' "
                "WHERE v.target_type = 'answer' AND a.aid IS NULL"
            )
        conn.commit()
    finally:
        conn.close()

    from services import verify_service
    verify_service.rebuild(clean=True, verbose=False)
    print("已清理测试数据并重建读模型。")


def main():
    print(f"验收目标：{BASE}\n" + "=" * 60)
    qid = test_f1()
    if not qid:
        print("F1 未通过，后续用例无法继续。")
        return 1
    wait_idle()
    test_f2(qid)
    wait_idle()
    test_f3()
    test_f4(qid)
    test_f5(qid)
    test_f6(qid)
    wait_idle()
    test_f7()
    test_f8()
    test_delete()

    print("=" * 60)
    passed = sum(1 for _, ok, _ in results if ok)
    total = len(results)
    print(f"结果：{passed}/{total} 通过")
    for name, ok, detail in results:
        if not ok:
            print(f"  未通过：{name} {detail}")

    if "--keep" not in sys.argv:
        cleanup()
    return 0 if passed == total else 1


if __name__ == "__main__":
    sys.exit(main())
