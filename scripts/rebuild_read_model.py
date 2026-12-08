"""F8 一键重建读模型（命令行版）。

等价于运维页 /admin 上的“一键重建”按钮：
清空 MongoDB 读模型 → 按 MySQL 权威库全量重投影 → 自动对账。

用法：
    .venv\\Scripts\\python.exe scripts\\rebuild_read_model.py
退出码 0 表示重建后计数完全一致。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from services import verify_service


def main() -> int:
    report = verify_service.rebuild(clean=True, verbose=True)
    if report["ok"]:
        print(f"重建完成：{report['rebuilt']} 个问题，{report['checked']} 条文档对账一致。")
        return 0
    print(f"重建完成但仍有 {len(report['problems'])} 处不一致：")
    for p in report["problems"][:20]:
        print(f"  qid={p['qid']} {p['field']}: MySQL={p['mysql']} MongoDB={p['mongo']}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
