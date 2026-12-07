"""数据库连接：MySQL 连接工厂 + MongoDB 单例。"""
import pymysql
from pymongo import MongoClient

import config


def mysql_conn(autocommit: bool = False):
    """每次取一条独立连接，事务边界由调用方控制（命令侧必须显式 commit）。"""
    return pymysql.connect(
        host=config.MYSQL["host"],
        port=config.MYSQL["port"],
        user=config.MYSQL["user"],
        password=config.MYSQL["password"],
        database=config.MYSQL["database"],
        charset=config.MYSQL["charset"],
        autocommit=autocommit,
        cursorclass=pymysql.cursors.DictCursor,
    )


_client = None


def mongo_db():
    """MongoClient 内部自带连接池，进程内复用同一个客户端即可。"""
    global _client
    if _client is None:
        _client = MongoClient(config.MONGO_URI)
    return _client[config.MONGO_DB]


def qwide():
    return mongo_db()[config.COLL_QWIDE]


def tag_stats():
    return mongo_db()[config.COLL_TAGS]


def checkpoint():
    return mongo_db()[config.COLL_CKPT]
