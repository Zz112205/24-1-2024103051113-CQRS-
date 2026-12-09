"""命令侧（写）：所有请求只落 MySQL，写完触发投影器，绝不直接改 MongoDB。"""
import re

from flask import Blueprint, jsonify, redirect, request, url_for

from models import mysql_models as m
from services import sync_service

bp = Blueprint("command", __name__)


def _wants_json() -> bool:
    if request.is_json:
        return True
    return request.accept_mimetypes.best == "application/json" and not request.form


def _param(name, default=""):
    if request.is_json:
        return (request.get_json(silent=True) or {}).get(name, default)
    return request.form.get(name, default)


def _nickname():
    return (request.cookies.get("nickname") or _param("nickname") or "游客").strip() or "游客"


def _parse_tags(raw):
    if isinstance(raw, (list, tuple)):
        return [str(t).strip() for t in raw if str(t).strip()]
    return [t for t in re.split(r"[,，\s]+", raw or "") if t]


def _after_write():
    """写成功只唤醒后台投影线程，不在请求里等投影完成。

    好处是写侧响应不受 MongoDB 和投影耗时影响：投影慢了、挂了，帖子照样发得出去，
    事件留在 outbox 里等下一轮投递，不会把用户卡在“提交中”。
    """
    try:
        sync_service.notify()
    except Exception as exc:
        print(f"[唤醒投影失败] {exc}")


def _fail(msg, code=400):
    if _wants_json():
        return jsonify({"ok": False, "error": msg}), code
    return redirect(url_for("query.index", error=msg))


# --------------------------------------------------------------------------
# F1 提问
# --------------------------------------------------------------------------
@bp.post("/q/create")
def create_question():
    nickname = _nickname()
    title = _param("title")
    content = _param("content")
    tags = _parse_tags(_param("tags"))

    try:
        qid = m.create_question(nickname, title, content, tags)
    except m.BizError as exc:
        return _fail(str(exc))
    except Exception as exc:
        return _fail(f"提问失败：{exc}", 500)

    _after_write()

    if _wants_json():
        return jsonify({"ok": True, "qid": qid})
    return redirect(url_for("query.detail", qid=qid))


# --------------------------------------------------------------------------
# F2 回答
# --------------------------------------------------------------------------
@bp.post("/q/<int:qid>/answer")
def create_answer(qid):
    nickname = _nickname()
    content = _param("content")

    try:
        aid = m.create_answer(qid, nickname, content)
    except m.BizError as exc:
        return _fail(str(exc))
    except Exception as exc:
        return _fail(f"回答失败：{exc}", 500)

    _after_write()

    if _wants_json():
        return jsonify({"ok": True, "aid": aid, "qid": qid})
    return redirect(url_for("query.detail", qid=qid))


# --------------------------------------------------------------------------
# F6 投票：赞 / 踩 / 再点一次取消
# --------------------------------------------------------------------------
@bp.post("/vote")
def vote():
    nickname = _nickname()
    target_type = _param("target_type")
    target_id = _param("target_id")
    direction = _param("direction")

    try:
        result = m.vote(target_type, target_id, nickname, direction)
    except m.BizError as exc:
        return _fail(str(exc))
    except Exception as exc:
        return _fail(f"投票失败：{exc}", 500)

    _after_write()

    if _wants_json():
        return jsonify({"ok": True, **result})

    back = request.form.get("next") or url_for("query.index")
    return redirect(back)


# --------------------------------------------------------------------------
# 删除问题（软删除）：权威库置 status=0，读模型由投影器整条移除
# --------------------------------------------------------------------------
@bp.post("/q/<int:qid>/delete")
def delete_question(qid):
    try:
        m.delete_question(qid, _nickname())
    except m.BizError as exc:
        return _fail(str(exc))
    except Exception as exc:
        return _fail(f"删除失败：{exc}", 500)

    _after_write()

    if _wants_json():
        return jsonify({"ok": True, "qid": qid})
    return redirect(url_for("query.index"))
