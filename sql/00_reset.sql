-- ============================================================
-- 破坏性重置脚本：会删除 zhihu_nosql 库中全部数据！
-- 仅在演示“读模型全量重建”或初始化空库时使用。
-- 执行： mysql -u root -p < sql/00_reset.sql
-- ============================================================
DROP DATABASE IF EXISTS zhihu_nosql;
CREATE DATABASE zhihu_nosql
  DEFAULT CHARACTER SET utf8mb4
  DEFAULT COLLATE utf8mb4_0900_ai_ci;
USE zhihu_nosql;

-- 重置后重新执行非破坏性建表脚本即可：
-- mysql -u root -p < sql/01_mysql_schema.sql
