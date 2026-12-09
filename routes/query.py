"""查询侧（读）：所有页面只读 MongoDB 读模型，不回查 MySQL。"""
import math
import re
import time

from flask import Blueprint, current_app, jsonify, redirect, render_template, request, url_for

import config
import db
from models import mysql_models as m
from services import sync_service, verify_service

bp = Blueprint("query", __name__)


def _page() -> int:
    try:
        p = int(request.args.get("page", 1))
    except (TypeError, ValueError):
        p = 1
    return max(1, p)


def _pg(total, page, size=None):
    size = size or config.PAGE_SIZE
    pages = max(1, math.ceil(total / size)) if total else 1
    return {
        "page": min(page, pages),
        "pages": pages,
        "size": size,
        "total": total,
        "has_prev": page > 1,
        "has_next": page < pages,
    }


# --------------------------------------------------------------------------
# F3 首页：热度降序 + 分页 + 总数
# --------------------------------------------------------------------------
@bp.get("/")
def index():
    page = _page()
    coll = db.qwide()
    total = coll.count_documents({"status": 1})
    pager = _pg(total, page)
    docs = list(
        coll.find({"status": 1})
        .sort([("hot", -1), ("_id", 1)])
        .skip((pager["page"] - 1) * config.PAGE_SIZE)
        .limit(config.PAGE_SIZE)
    )
    hot_tags = list(db.tag_stats().find().sort("questions", -1).limit(8))
    return render_template(
        "index.html",
        docs=docs,
        pager=pager,
        hot_tags=hot_tags,
        error=request.args.get("error", ""),
    )


# --------------------------------------------------------------------------
# F4 详情：正文 + 前 5 条高票回答
# --------------------------------------------------------------------------
@bp.get("/q/<int:qid>")
def detail(qid):
    # 投影是异步的：刚发完问题跳过来时，读模型可能还差一拍。
    # 这里做几次极短重试，避免用户看到“问题不存在”，但依然只读 MongoDB。
    doc = None
    for _ in range(5):
        doc = db.qwide().find_one({"_id": qid})
        if doc:
            break
        time.sleep(0.15)

    if not doc:
        return redirect(url_for("query.index", error="问题不存在或已删除"))
    return render_template("detail.html", doc=doc, error=request.args.get("error", ""))


# --------------------------------------------------------------------------
# F5 展开全部回答：每页 20 条
# --------------------------------------------------------------------------
@bp.get("/q/<int:qid>/answers")
def answers(qid):
    doc = db.qwide().find_one({"_id": qid}, {"title": 1})
    if not doc:
        return redirect(url_for("query.index", error="问题不存在"))

    page = _page()
    coll = db.mongo_db()[config.COLL_ANSWERS]
    total = coll.count_documents({"qid": qid})
    pager = _pg(total, page)
    rows = list(
        coll.find({"qid": qid})
        .sort([("up_count", -1), ("_id", 1)])
        .skip((pager["page"] - 1) * config.PAGE_SIZE)
        .limit(config.PAGE_SIZE)
    )
    return render_template("answers.html", doc=doc, rows=rows, pager=pager, qid=qid)


# --------------------------------------------------------------------------
# F7 关键词检索：标题 + 摘要，相关度排序
# --------------------------------------------------------------------------
@bp.get("/search")
def search():
    kw = (request.args.get("q") or "").strip()
    page = _page()

    if not kw:
        return render_template("search.html", kw="", docs=[], pager=_pg(0, 1), error="")

    grams = sync_service.extract_grams(kw)
    if not grams:
        return render_template("search.html", kw=kw, docs=[], pager=_pg(0, 1), error="关键词太短")

    pipeline = [
        {"$match": {"status": 1, "grams": {"$in": grams}}},
        {
            "$addFields": {
                "hit": {"$size": {"$setIntersection": [{"$ifNull": ["$grams", []]}, grams]}},
                "title_hit": {
                    "$cond": [
                        {
                            "$regexMatch": {
                                "input": "$title",
                                "regex": re.escape(kw),
                                "options": "i",
                            }
                        },
                        100,
                        0,
                    ]
                },
            }
        },
        {"$addFields": {"score": {"$add": ["$hit", "$title_hit"]}}},
        {"$match": {"score": {"$gt": 0}}},
        {"$sort": {"score": -1, "hot": -1, "_id": 1}},
        {
            "$facet": {
                "total": [{"$count": "n"}],
                "docs": [
                    {"$skip": (page - 1) * config.PAGE_SIZE},
                    {"$limit": config.PAGE_SIZE},
                ],
            }
        },
    ]

    res = list(db.qwide().aggregate(pipeline))
    facet = res[0] if res else {"total": [], "docs": []}
    total = facet["total"][0]["n"] if facet["total"] else 0
    pager = _pg(total, page)

    return render_template(
        "search.html", kw=kw, docs=facet["docs"], pager=pager, error=""
    )


# --------------------------------------------------------------------------
# F8 运维页：对账 + 一键重建
# --------------------------------------------------------------------------
@bp.get("/admin")
def admin():
    report = verify_service.verify(verbose=False)
    pending = m.pending_event_count()
    return render_template(
        "admin.html",
        report=report,
        pending=pending,
        total_wide=db.qwide().count_documents({}),
        total_answers=db.mongo_db()[config.COLL_ANSWERS].count_documents({}),
    )


@bp.post("/admin/rebuild")
def rebuild():
    report = verify_service.rebuild(clean=True, verbose=False)
    if request.is_json:
        return jsonify({"ok": report["ok"], "rebuilt": report["rebuilt"],
                        "problems": len(report["problems"])})
    return redirect(url_for("query.admin"))


@bp.post("/admin/retry")
def retry():
    n = sync_service.reset_stuck_events()
    sync_service.project_pending()
    if request.is_json:
        return jsonify({"ok": True, "reset": n})
    return redirect(url_for("query.admin"))


@bp.post("/admin/refresh-hot")
def refresh_hot():
    """手动触发一次热度重算，演示衰减效果时用。"""
    n = sync_service.refresh_hot()
    if request.is_json:
        return jsonify({"ok": True, "updated": n})
    return redirect(url_for("query.admin"))
