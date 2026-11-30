-- AI交叉校验 表结构参考
--
-- 应用启动时会自动建库建表(见 app/db/bootstrap.py),本文件用于:
--   1. 应用账号无 CREATE 权限时,交给 DBA 手工执行
--   2. 当前表结构的对照基准；受控的向前兼容字段迁移在 app/db/migrations.py
--      中登记，并于启动时检测、补齐
--
-- 字符集固定 utf8mb4:规则里全是中文 prompt。

CREATE DATABASE IF NOT EXISTS `ai_cross_check`
  CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;

USE `ai_cross_check`;

CREATE TABLE IF NOT EXISTS `projects` (
  `id`          BIGINT       NOT NULL AUTO_INCREMENT,
  `key`         VARCHAR(64)  NOT NULL COMMENT '稳定标识,yaml 导入导出引用它',
  `name`        VARCHAR(128) NOT NULL,
  `description` VARCHAR(512) NOT NULL DEFAULT '',
  `sort_order`  INT          NOT NULL DEFAULT 0,
  `created_at`  DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `updated_at`  DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uk_projects_key` (`key`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `rules` (
  `id`                 BIGINT       NOT NULL AUTO_INCREMENT,
  `rule_id`            VARCHAR(64)  NOT NULL COMMENT '业务 ID,下游 /compare 传的就是它',
  `project_id`         BIGINT       NULL COMMENT 'NULL = 未分组',
  `name`               VARCHAR(128) NOT NULL DEFAULT '',
  `description`        VARCHAR(512) NOT NULL DEFAULT '',
  `rule_type`          VARCHAR(16)  NOT NULL DEFAULT 'judge' COMMENT 'judge/custom',
  `field_defs`         JSON         NULL COMMENT 'list[str];NULL 表示用默认 field_a/field_b',
  `require_field_name` TINYINT(1)   NOT NULL DEFAULT 0,
  `system_prompt`      TEXT         NULL,
  `prompt_template`    TEXT         NOT NULL,
  `output_schema`      JSON         NULL COMMENT 'custom 模式的 JSON Schema',
  `sort_order`         INT          NOT NULL DEFAULT 0,
  `revision`           INT          NOT NULL DEFAULT 1 COMMENT '并发写令牌内部计数,不是配置版本号',
  `latest_version`     INT          NOT NULL DEFAULT 1,
  `default_version`    INT          NULL COMMENT 'NULL = 跟随最新,非NULL = 固定版本',
  `version_seq`        INT          NOT NULL DEFAULT 1 COMMENT '版本分配高水位,删除后不回退',
  `created_at`         DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `updated_at`         DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uk_rules_rule_id` (`rule_id`),
  KEY `idx_rules_project` (`project_id`),
  CONSTRAINT `fk_rules_project` FOREIGN KEY (`project_id`)
    REFERENCES `projects` (`id`) ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 版本挂稳定内部主键,业务 rule_id 改名不会断开版本链。
-- config 包含八个完整配置字段；id/project/sort_order 不属于版本。
CREATE TABLE IF NOT EXISTS `rule_versions` (
  `rule_pk`     BIGINT       NOT NULL,
  `version`     INT          NOT NULL,
  `name`        VARCHAR(200) NOT NULL DEFAULT '',
  `config`      JSON         NOT NULL,
  `created_at`  DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `updated_at`  DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`rule_pk`, `version`),
  CONSTRAINT `fk_rule_versions_rule` FOREIGN KEY (`rule_pk`)
    REFERENCES `rules` (`id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 刻意不设外键:存的是调用当时的快照。规则后续改名/删除/换项目
-- 都不该影响既有历史。
CREATE TABLE IF NOT EXISTS `compare_history` (
  `id`           BIGINT       NOT NULL AUTO_INCREMENT,
  `rule_id`      VARCHAR(64)  NOT NULL,
  `rule_name`    VARCHAR(128) NOT NULL DEFAULT '',
  `rule_type`    VARCHAR(16)  NOT NULL DEFAULT 'judge',
  `rule_version` INT          NULL COMMENT '实际执行版本,旧历史保留NULL',
  `version_name` VARCHAR(200) NULL COMMENT '调用前冻结的版本名称',
  `rule_config_snapshot` JSON NULL COMMENT '调用时业务id加八配置字段,旧历史保留NULL',
  `requested_version` INT     NULL COMMENT '/compare query显式指定的版本,自动选版时NULL',
  `project_key`  VARCHAR(64)  NULL,
  `project_name` VARCHAR(128) NULL,
  `fields`       JSON         NOT NULL,
  `result`       JSON         NOT NULL,
  `reason`       TEXT         NULL,
  `time_ms`      INT          NOT NULL,
  `cost`         JSON         NULL,
  `raw_request`  JSON         NULL,
  `created_at`   DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  KEY `idx_hist_rule_created` (`rule_id`, `created_at`),
  KEY `idx_hist_created` (`created_at`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
