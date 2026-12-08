"""统一配置：所有连接参数集中在这里，密码从 .env 读取，不写进仓库。"""
import os

try:
    from dotenv import load_dotenv
    load_dotenv()
except Exception:
    pass

# ---------- MySQL（权威写模型） ----------
MYSQL = {
    "host": os.getenv("MYSQL_HOST", "127.0.0.1"),
    "port": int(os.getenv("MYSQL_PORT", "3306")),
    "user": os.getenv("MYSQL_USER", "root"),
    "password": os.getenv("MYSQL_PASSWORD", ""),
    "database": os.getenv("MYSQL_DB", "zhihu_nosql"),
    "charset": "utf8mb4",
}

# ---------- MongoDB（派生读模型 / 物化视图） ----------
MONGO_URI = os.getenv("MONGO_URI", "mongodb://127.0.0.1:27017")
MONGO_DB = os.getenv("MONGO_DB", "zhihu_nosql")

# ---------- 集合名 ----------
COLL_QWIDE = "question_wide"      # 问题宽文档（首页、检索、详情的唯一读源）
COLL_ANSWERS = "answer_read"      # 回答明细（详情页“展开全部回答”的唯一读源）
COLL_TAGS = "tag_stats"           # 标签统计
COLL_CKPT = "projection_checkpoint"  # 投影断点

# ---------- 业务常量 ----------
PAGE_SIZE = 20            # 列表/回答分页大小
TOP_ANSWERS = 5           # 详情页内嵌高票回答条数
TITLE_MAX = 80
HOT_UP_W = 3              # 热度分权重：赞
HOT_ANS_W = 5             # 热度分权重：回答数
HOT_DOWN_W = 2            # 热度分权重：踩


def hot_score(up: int, answers: int, down: int) -> int:
    """热度分：投影时算好写入，查询时直接按索引排序，避免查询期现算。"""
    return up * HOT_UP_W + answers * HOT_ANS_W - down * HOT_DOWN_W
