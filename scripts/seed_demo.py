"""灌入演示数据：让首页、检索、分页、投票都有真实内容可看。

用法：
    .venv\\Scripts\\python.exe scripts\\seed_demo.py          # 库为空时才灌
    .venv\\Scripts\\python.exe scripts\\seed_demo.py --force  # 先清空再灌

数据全部经由业务层写入（不直接 INSERT），因此 Outbox 事件、计数、投影
都和人工点页面产生的结果完全一致。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import db
from models import mysql_models as m
from services import sync_service, verify_service

DATA = [
    {
        "title": "MongoDB 的文本索引对中文分词到底支持到什么程度？",
        "content": "建了 text 索引，默认语言设成 none，结果搜“读写分离”整句搜不到，搜单个词偶尔能中。"
                   "中文到底该怎么建索引才靠谱？",
        "tags": ["MongoDB", "检索", "索引"],
        "author": "张同学",
        "answers": [
            ("李同学", "MongoDB 自带的分词器是按空格和标点切的，中文整段会被当成一个词，所以整句搜不到很正常。", ["王同学", "陈同学", "刘同学"]),
            ("王同学", "我们项目里的做法是自己切中文二元组（bigram）存一个数组字段，再对这个字段建多键索引，"
                       "查询时把关键词也切一遍，用交集打分。", ["张同学", "陈同学", "赵同学", "刘同学"]),
            ("陈同学", "补充一点：text 索引配合 weights 可以让标题权重高于摘要，但只对英文生效，中文还是要靠 bigram。", ["王同学"]),
            ("刘同学", "如果数据量大，可以上 Atlas Search 或者外挂 Elasticsearch，课程项目用 bigram 就够了。", []),
        ],
        "up": ["李同学", "王同学", "陈同学", "赵同学"],
        "down": [],
    },
    {
        "title": "CQRS 里读模型为什么不能用触发器同步？",
        "content": "既然 MySQL 有触发器，写完之后直接让触发器去更新 MongoDB 不是更省事吗？为什么要绕一层 Outbox？",
        "tags": ["CQRS", "架构", "Outbox"],
        "author": "李同学",
        "answers": [
            ("周卓文", "触发器在事务里执行，跨库写 MongoDB 没法参与事务，一旦 Mongo 挂了，整个写事务跟着回滚或者数据不一致。", ["张同学", "王同学", "陈同学"]),
            ("王同学", "而且触发器对应用层是隐式的，出问题很难排查。Outbox 至少事件是可见的，能重试、能对账。", ["李同学", "张同学"]),
            ("张同学", "还有一个点：触发器里做网络 IO，会把事务持锁时间拉长，高并发下很容易拖垮写侧。", ["陈同学"]),
        ],
        "up": ["张同学", "王同学", "陈同学", "赵同学", "刘同学"],
        "down": ["赵同学"],
    },
    {
        "title": "MySQL 的 COUNT 和 Redis 计数器对不上，应该以谁为准？",
        "content": "页面显示的点赞数和数据库 SELECT COUNT 差了几个，运营说看页面，开发说看库。到底以哪个为准？",
        "tags": ["一致性", "MySQL", "Redis"],
        "author": "王同学",
        "answers": [
            ("陈同学", "权威计数一定以事务库为准，缓存和读模型都是派生数据，随时可以从权威库重算出来。", ["张同学", "李同学", "刘同学"]),
            ("刘同学", "对不上通常是并发写导致的：先读缓存再回写，中间被别人插了一脚。要解决就得让计数在同一个事务里自增。", ["王同学"]),
            ("周卓文", "我们项目的做法是 questions 表里存 answer_count，写回答时和 INSERT 放同一个事务，"
                       "再加一个视图从流水反算，定期对账。", ["张同学", "陈同学"]),
        ],
        "up": ["张同学", "李同学", "陈同学", "赵同学"],
        "down": [],
    },
    {
        "title": "一个问题上万条回答，详情页怎么做到只查 5 条高票？",
        "content": "详情页要展示前 5 条高票回答，但回答表可能上万行，每次 ORDER BY 再 LIMIT 会不会很慢？",
        "tags": ["性能", "索引", "MySQL"],
        "author": "陈同学",
        "answers": [
            ("张同学", "给 (qid, up_count, aid) 建联合索引，查询直接走索引顺序，不用回表排序。", ["王同学", "李同学"]),
            ("王同学", "更好的办法是读模型里提前把这 5 条内嵌到问题文档里，详情页一次查询就拿全，根本不碰回答表。", ["陈同学", "张同学", "刘同学"]),
            ("刘同学", "内嵌要注意“可重算”：回答票数变了要能重新投影，不能内嵌完就不管了。", ["周卓文"]),
        ],
        "up": ["张同学", "李同学", "王同学", "赵同学"],
        "down": [],
    },
    {
        "title": "Outbox 模式到底解决了什么问题？",
        "content": "看资料说 Outbox 能保证消息不丢，但事件表也是 MySQL，写它不也要一次事务吗？这和直接发消息有什么区别？",
        "tags": ["分布式", "Outbox", "消息"],
        "author": "赵同学",
        "answers": [
            ("周卓文", "关键在“同一个事务”：业务表和事件表在同一个本地事务里提交，要么都成功要么都失败，"
                       "不会出现“数据写了但消息没发”。", ["张同学", "李同学", "王同学"]),
            ("李同学", "发消息是网络调用，可能超时、可能丢，事务管不到它。事件表是本地写，事务能兜住。", ["陈同学"]),
            ("陈同学", "后面再起一个投递器扫事件表，投递失败就重试，配合幂等键就不会重复消费。", ["赵同学"]),
        ],
        "up": ["张同学", "王同学", "陈同学"],
        "down": [],
    },
    {
        "title": "为什么标题要用唯一索引，而不是先查再插？",
        "content": "提问防重，我是先 SELECT 看有没有重名，没有再 INSERT。压测的时候偶尔还是会出现两条一样的标题。",
        "tags": ["并发", "数据库", "索引"],
        "author": "刘同学",
        "answers": [
            ("王同学", "先查再插在并发下必然有窗口：两个请求同时查到“没有”，然后都插入。唯一索引是数据库层原子裁决，没有窗口。", ["张同学", "李同学", "陈同学"]),
            ("张同学", "正确姿势是直接 INSERT，捕获 1062 重复键错误再提示用户，别自己做检查。", ["刘同学", "赵同学"]),
        ],
        "up": ["张同学", "李同学", "陈同学", "赵同学"],
        "down": [],
    },
    {
        "title": "读模型重建需要停服务吗？",
        "content": "演示前想把 MongoDB 读模型重建一遍，需要把 Flask 停掉吗？重建过程中用户访问会怎样？",
        "tags": ["运维", "CQRS"],
        "author": "周卓文",
        "answers": [
            ("李同学", "如果重建是先清空再逐条灌，中间那段时间用户会看到空页面，最好在低峰期做，或者灌到新集合再原子切换。", ["张同学"]),
            ("陈同学", "课程项目数据量小，几秒钟就重建完了，演示时停一下服务问题不大。", ["王同学"]),
        ],
        "up": ["张同学", "王同学"],
        "down": [],
    },
    {
        "title": "中文搜索用 bigram 和用分词器，差别在哪？",
        "content": "自己切二元组和用 jieba 分词建索引，检索效果差多少？课程项目有必要上分词器吗？",
        "tags": ["检索", "中文", "分词"],
        "author": "张同学",
        "answers": [
            ("王同学", "bigram 召回率高但精确率低，会有一些无关结果；分词器更准，但要维护词典，还要处理新词。", ["李同学", "陈同学"]),
            ("刘同学", "课程项目用 bigram 完全够，实现简单、不依赖第三方库，还能讲清楚相关度怎么算。", ["张同学", "赵同学"]),
            ("陈同学", "真要上分词，建议离线切好存数组字段，查询时同样切分做交集，不要在查询时实时分词。", ["王同学"]),
        ],
        "up": ["张同学", "李同学", "王同学"],
        "down": [],
    },
]


def clear_all():
    conn = db.mysql_conn()
    try:
        conn.begin()
        with conn.cursor() as cur:
            cur.execute("SET FOREIGN_KEY_CHECKS = 0")
            for t in ("votes", "events", "answers", "questions", "users"):
                cur.execute(f"TRUNCATE TABLE {t}")
            cur.execute("SET FOREIGN_KEY_CHECKS = 1")
        conn.commit()
    finally:
        conn.close()


def main():
    force = "--force" in sys.argv

    conn = db.mysql_conn()
    with conn.cursor() as cur:
        cur.execute("SELECT COUNT(*) AS n FROM questions")
        existing = int(cur.fetchone()["n"])
    conn.close()

    if existing and not force:
        print(f"库里已有 {existing} 个问题，跳过。要覆盖请加 --force")
        return 0
    if existing and force:
        print("清空现有数据…")
        clear_all()

    q_total = a_total = v_total = 0
    for item in DATA:
        qid = m.create_question(item["author"], item["title"], item["content"], item["tags"])
        q_total += 1

        for nick, content, voters in item["answers"]:
            aid = m.create_answer(qid, nick, content)
            a_total += 1
            for v in voters:
                m.vote("answer", aid, v, 1)
                v_total += 1

        for nick in item["up"]:
            m.vote("question", qid, nick, 1)
            v_total += 1
        for nick in item["down"]:
            m.vote("question", qid, nick, -1)
            v_total += 1

        print(f"  [{qid}] {item['title'][:32]}…")

    n = sync_service.project_pending(limit=5000)
    report = verify_service.verify(verbose=False)

    print(f"完成：{q_total} 个问题 / {a_total} 条回答 / {v_total} 张票，投影 {n} 个事件")
    print(f"对账：{'一致' if report['ok'] else '发现 ' + str(len(report['problems'])) + ' 处不一致'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
