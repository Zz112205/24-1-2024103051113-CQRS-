"""读模型（MongoDB）集合与索引初始化。
执行： python sql/02_mongo_indexes.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import db
from pymongo import ASCENDING, DESCENDING, TEXT


def main():
    d = db.mongo_db()

    q = d[db.config.COLL_QWIDE]
    # 标题与摘要文本索引：支撑英文/单词检索与 $text 相关度打分
    q.create_index(
        [("title", TEXT), ("summary", TEXT)],
        name="idx_text_title_summary",
        default_language="none",
        weights={"title": 5, "summary": 1},
    )
    # 热度降序：首页排序走索引，不做内存排序
    q.create_index([("hot", DESCENDING), ("_id", ASCENDING)], name="idx_hot_desc")
    # 标签多键索引：标签榜与按标签过滤
    q.create_index([("tags", ASCENDING)], name="idx_tags")
    # 中文二元组（bigram）多键索引：中文检索的相关度计算
    q.create_index([("grams", ASCENDING)], name="idx_grams")

    t = d[db.config.COLL_TAGS]
    t.create_index([("tag", ASCENDING)], name="uk_tag", unique=True)

    # 回答明细：支撑“展开全部回答”按 qid 过滤 + 高票排序分页
    a = d[db.config.COLL_ANSWERS]
    a.create_index(
        [("qid", ASCENDING), ("up_count", DESCENDING), ("_id", ASCENDING)],
        name="idx_qid_up",
    )

    d[db.config.COLL_CKPT].create_index([("name", ASCENDING)], name="uk_name", unique=True)

    print("集合与索引已建立：")
    for coll in (q, a, t, d[db.config.COLL_CKPT]):
        print(f"  {coll.name}: {[i['name'] for i in coll.list_indexes()]}")


if __name__ == "__main__":
    main()
