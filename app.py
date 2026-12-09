"""项目三启动入口：类似“知乎”的问答网站（CQRS + 物化视图）。

启动：
    .venv\\Scripts\\python.exe app.py
访问：
    首页 http://127.0.0.1:5001/      运维 http://127.0.0.1:5001/admin
（端口可用环境变量 PORT 覆盖，默认 5001，避开项目一占用的 5000）
"""
import os

from flask import Flask, jsonify, redirect, request, url_for

import config
import db
from routes.command import bp as command_bp
from routes.query import bp as query_bp
from services import sync_service


def create_app() -> Flask:
    app = Flask(__name__)
    app.secret_key = os.getenv("FLASK_SECRET", "nosql-project-3-zhihu")
    app.json.ensure_ascii = False

    app.register_blueprint(command_bp)
    app.register_blueprint(query_bp)

    # 后台投影线程：写侧只落库 + 唤醒，投影独立于请求执行
    sync_service.start_worker()

    @app.get("/health")
    def health():
        """给验收用的健康检查：一次看清两库连通性、读模型规模和投影积压。"""
        from models import mysql_models as m

        info = {"mysql": False, "mongo": False, "pending_events": None}
        try:
            conn = db.mysql_conn()
            with conn.cursor() as cur:
                cur.execute("SELECT 1 AS ok")
                info["mysql"] = cur.fetchone()["ok"] == 1
            conn.close()
            info["pending_events"] = m.pending_event_count()
        except Exception as exc:
            info["mysql_error"] = str(exc)
        try:
            info["mongo"] = db.mongo_db().client.server_info()["version"] is not None
            info["wide_docs"] = db.qwide().count_documents({})
        except Exception as exc:
            info["mongo_error"] = str(exc)
        return jsonify(info)

    @app.get("/nick")
    def set_nick():
        """本实训不做登录，昵称写进 cookie 当作身份。"""
        nick = (request.args.get("nickname") or "").strip()[:32]
        resp = redirect(request.referrer or url_for("query.index"))
        if nick:
            resp.set_cookie("nickname", nick, max_age=30 * 24 * 3600)
        return resp

    return app


app = create_app()


if __name__ == "__main__":
    port = int(os.getenv("PORT", "5001"))
    # 启动前把上次没投递完的事件补一遍，保证读模型是最新的
    try:
        n = sync_service.project_pending()
        if n:
            print(f"[启动] 补投递 {n} 条积压事件")
    except Exception as exc:
        print(f"[启动] 投影检查失败（不影响启动）：{exc}")

    print("=" * 64)
    print(" 知乎问答 · CQRS 演示服务")
    print(f" 首页  http://127.0.0.1:{port}/")
    print(f" 运维  http://127.0.0.1:{port}/admin")
    print(f" 健康  http://127.0.0.1:{port}/health")
    print(f" MySQL {config.MYSQL['host']}:{config.MYSQL['port']}/{config.MYSQL['database']}"
          f"  MongoDB {config.MONGO_URI.split('//')[-1]}/{config.MONGO_DB}")
    print("=" * 64)
    app.run(host="127.0.0.1", port=port, debug=False)
