-- ============================================================================
-- 研发物料管家（RMLM）数据库初始化建表脚本（MySQL 8.0+）
--
-- 设计规范：
--   1. 共 23 张独立业务表，不做水平分表或分区表；
--   2. 不使用数据库物理外键（关联关系与引用完整性由应用层维护，查询列显式建索引）；
--   3. 每张表一次性建齐全部完整字段与索引，不包含任何 ALTER TABLE 补列/改列语句；
--   4. 全部使用 CREATE TABLE IF NOT EXISTS，支持在目标空库或已建库中幂等执行。
--
-- 使用方式（请先由 DBA 建库并授权）：
--   CREATE DATABASE IF NOT EXISTS `rmlm`
--     DEFAULT CHARACTER SET utf8mb4
--     COLLATE utf8mb4_0900_ai_ci;
--   mysql -h <DB_HOST> -P <DB_PORT> -u <DB_USER> -p rmlm < deploy/schema.sql
-- ============================================================================

SET NAMES utf8mb4;

-- ----------------------------------------------------------------------------
-- 1. 账号与组织
-- ----------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS `users` (
    `id` INT NOT NULL AUTO_INCREMENT COMMENT '主键 ID',
    `username` VARCHAR(64) NOT NULL COMMENT '登录账号',
    `name` VARCHAR(64) NOT NULL COMMENT '姓名',
    `emp_no` VARCHAR(32) NULL COMMENT '工号',
    `title` VARCHAR(64) NULL COMMENT '岗位/职务',
    `manager_id` INT NULL COMMENT '直属上级 users.id',
    `roles` VARCHAR(255) NOT NULL DEFAULT 'USER' COMMENT '角色列表（逗号分隔）',
    `active` TINYINT(1) NOT NULL DEFAULT 1 COMMENT '是否启用',
    `frozen` TINYINT(1) NOT NULL DEFAULT 0 COMMENT '是否已冻结（超期未处理）',
    `frozen_at` DATETIME NULL COMMENT '冻结时间',
    `freeze_reason` VARCHAR(255) NULL COMMENT '冻结原因',
    `unfrozen_at` DATETIME NULL COMMENT '解冻时间',
    `unfrozen_by` INT NULL COMMENT '解冻人 users.id',
    `password_hash` VARCHAR(128) NOT NULL COMMENT '密码哈希',
    `wecom_userid` VARCHAR(64) NULL COMMENT '企业微信 UserID（免密登录/通讯录同步/消息推送）',
    `token_version` INT NOT NULL DEFAULT 0 COMMENT '令牌版本号（改密/重置密码时递增以失效旧令牌）',
    `created_at` DATETIME NOT NULL COMMENT '创建时间',
    PRIMARY KEY (`id`),
    UNIQUE KEY `ux_users_username` (`username`),
    UNIQUE KEY `ux_users_wecom_userid` (`wecom_userid`),
    KEY `ix_users_manager_id` (`manager_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='系统账号与组织汇报关系';

CREATE TABLE IF NOT EXISTS `delegate` (
    `id` INT NOT NULL AUTO_INCREMENT COMMENT '主键 ID',
    `principal_id` INT NOT NULL COMMENT '被代理人 users.id',
    `agent_id` INT NOT NULL COMMENT '代理人 users.id（限同级或上级）',
    `start_at` DATETIME NOT NULL COMMENT '代理开始时间',
    `end_at` DATETIME NOT NULL COMMENT '代理结束时间',
    `created_at` DATETIME NOT NULL COMMENT '创建时间',
    PRIMARY KEY (`id`),
    KEY `ix_delegate_principal_id` (`principal_id`),
    KEY `ix_delegate_agent_id` (`agent_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='代理审核关系';

-- ----------------------------------------------------------------------------
-- 2. 主数据与序列表
-- ----------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS `project` (
    `id` INT NOT NULL AUTO_INCREMENT COMMENT '主键 ID',
    `code` VARCHAR(64) NOT NULL COMMENT '项目编码',
    `name` VARCHAR(255) NOT NULL COMMENT '项目名称',
    `closed` TINYINT(1) NOT NULL DEFAULT 0 COMMENT '是否已结项',
    `source` VARCHAR(16) NOT NULL DEFAULT 'ERP' COMMENT '来源：ERP / LOCAL',
    `updated_at` DATETIME NOT NULL COMMENT '更新时间',
    PRIMARY KEY (`id`),
    UNIQUE KEY `ux_project_code` (`code`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='项目主数据';

CREATE TABLE IF NOT EXISTS `material` (
    `id` INT NOT NULL AUTO_INCREMENT COMMENT '主键 ID',
    `code` VARCHAR(64) NOT NULL COMMENT '物料编码',
    `name` VARCHAR(128) NOT NULL COMMENT '物料名称',
    `spec` VARCHAR(255) NULL COMMENT '规格型号',
    `unit` VARCHAR(16) NOT NULL COMMENT '基本单位',
    `unit_price` DECIMAL(14, 4) NULL COMMENT '参考单价',
    `category` VARCHAR(64) NULL COMMENT '金蝶物料分组',
    `active` TINYINT(1) NOT NULL DEFAULT 1 COMMENT '是否启用（金蝶禁用置 0，保留历史引用）',
    `erp_id` INT NULL COMMENT '金蝶物料内码 FMaterialId',
    `synced_at` DATETIME NULL COMMENT '最近一次从金蝶同步时间',
    `updated_at` DATETIME NOT NULL COMMENT '更新时间',
    PRIMARY KEY (`id`),
    UNIQUE KEY `ux_material_code` (`code`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='物料主数据';

CREATE TABLE IF NOT EXISTS `location` (
    `id` INT NOT NULL AUTO_INCREMENT COMMENT '主键 ID',
    `code` VARCHAR(64) NOT NULL COMMENT '库位/工位/报废箱编码',
    `name` VARCHAR(128) NOT NULL COMMENT '名称',
    `kind` VARCHAR(16) NOT NULL DEFAULT 'STOCK' COMMENT '类型：STOCK / STATION / SCRAP_BOX',
    `active` TINYINT(1) NOT NULL DEFAULT 1 COMMENT '是否启用',
    PRIMARY KEY (`id`),
    UNIQUE KEY `ux_location_code` (`code`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='库位、产线工位与报废箱';

CREATE TABLE IF NOT EXISTS `dict_item` (
    `id` INT NOT NULL AUTO_INCREMENT COMMENT '主键 ID',
    `dict_type` VARCHAR(32) NOT NULL COMMENT '字典类型',
    `code` VARCHAR(16) NOT NULL COMMENT '字典项编码',
    `name` VARCHAR(64) NOT NULL COMMENT '字典项名称',
    `meaning` VARCHAR(255) NULL COMMENT '口径说明',
    `active` TINYINT(1) NOT NULL DEFAULT 1 COMMENT '是否启用',
    `sort` INT NOT NULL DEFAULT 0 COMMENT '排序号',
    `version` INT NOT NULL DEFAULT 1 COMMENT '版本号',
    PRIMARY KEY (`id`),
    UNIQUE KEY `ux_dict_item_type_code` (`dict_type`, `code`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='数据字典项';

CREATE TABLE IF NOT EXISTS `seq` (
    `name` VARCHAR(32) NOT NULL COMMENT '序列名称',
    `value` INT NOT NULL DEFAULT 0 COMMENT '当前序列值',
    PRIMARY KEY (`name`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='单据与物料码编号序列';

-- ----------------------------------------------------------------------------
-- 3. 领料申请与审核
-- ----------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS `requisition` (
    `id` INT NOT NULL AUTO_INCREMENT COMMENT '主键 ID',
    `no` VARCHAR(32) NOT NULL COMMENT '申请号',
    `user_id` INT NOT NULL COMMENT '申请人/使用人 users.id',
    `created_by` INT NOT NULL COMMENT '实际提交人 users.id（≠ user_id 为代申请）',
    `project_id` INT NOT NULL COMMENT '关联项目 project.id',
    `customer_code` VARCHAR(32) NULL COMMENT '客户代码',
    `reason_code` VARCHAR(8) NOT NULL COMMENT '领料原因码（R01-R06）',
    `remark` TEXT NOT NULL COMMENT '领料原因明细备注',
    `expected_return` DATE NOT NULL COMMENT '预计归还日',
    `long_cycle` TINYINT(1) NOT NULL DEFAULT 0 COMMENT '是否长周期物料申请',
    `long_cycle_months` INT NULL COMMENT '长周期月数',
    `status` VARCHAR(16) NOT NULL DEFAULT 'PENDING' COMMENT '状态：PENDING/APPROVED/REJECTED/RETURNED/CANCELLED',
    `approver_id` INT NULL COMMENT '指定审核人 users.id',
    `escalated_to_id` INT NULL COMMENT '升级审核人 users.id',
    `escalation` INT NOT NULL DEFAULT 0 COMMENT '催审/升级级别：0 无 / 1 已提醒 / 2 已升级',
    `decided_by` INT NULL COMMENT '实际审批人 users.id',
    `decided_as` VARCHAR(16) NULL COMMENT '审批身份：SELF/DELEGATE/ESCALATED/ROLE/ADMIN',
    `decided_at` DATETIME NULL COMMENT '审批时间',
    `decision_note` VARCHAR(255) NULL COMMENT '审批意见',
    `issue_claimed_by` INT NULL COMMENT '领料接单锁定人 users.id',
    `issue_claimed_at` DATETIME NULL COMMENT '接单锁定时间',
    `returned_by` INT NULL COMMENT '领料退单人 users.id',
    `returned_at` DATETIME NULL COMMENT '退单时间',
    `return_note` VARCHAR(255) NULL COMMENT '退单原因',
    `logs` JSON NULL COMMENT '申请流转与审批历史（JSON 数组）',
    `created_at` DATETIME NOT NULL COMMENT '创建时间',
    PRIMARY KEY (`id`),
    UNIQUE KEY `ux_requisition_no` (`no`),
    KEY `ix_requisition_user_id` (`user_id`),
    KEY `ix_requisition_created_by` (`created_by`),
    KEY `ix_requisition_project_id` (`project_id`),
    KEY `ix_requisition_approver_id` (`approver_id`),
    KEY `ix_requisition_escalated_to_id` (`escalated_to_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='领料申请单主表';

CREATE TABLE IF NOT EXISTS `req_item` (
    `id` INT NOT NULL AUTO_INCREMENT COMMENT '主键 ID',
    `req_id` INT NOT NULL COMMENT '所属申请单 requisition.id',
    `material_id` INT NOT NULL COMMENT '申请物料 material.id',
    `qty` DECIMAL(14, 3) NOT NULL COMMENT '申请数量',
    PRIMARY KEY (`id`),
    KEY `ix_req_item_req_id` (`req_id`),
    KEY `ix_req_item_material_id` (`material_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='领料申请单明细行';

-- ----------------------------------------------------------------------------
-- 4. 金蝶单据镜像（只读）
-- ----------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS `erp_doc` (
    `id` INT NOT NULL AUTO_INCREMENT COMMENT '主键 ID',
    `no` VARCHAR(64) NOT NULL COMMENT '金蝶单据号',
    `doc_type` VARCHAR(8) NOT NULL COMMENT '单据类型：LL 领料 / AB A转B / TL 退料 / BF 报废 / TZ 调整',
    `doc_date` DATE NOT NULL COMMENT '单据日期',
    `posted` TINYINT(1) NOT NULL DEFAULT 0 COMMENT '是否已过账（对账专员确认）',
    `posted_by` INT NULL COMMENT '过账确认人 users.id',
    `posted_at` DATETIME NULL COMMENT '过账确认时间',
    `erp_doc_status` VARCHAR(8) NULL COMMENT '金蝶单据状态 FDocumentStatus（Z暂存/A创建/B审核中/C已审核/D重新审核）',
    `erp_cancel_status` VARCHAR(8) NULL COMMENT '金蝶作废状态 FCancelStatus（A未作废/B已作废）',
    `erp_bill_type` VARCHAR(64) NULL COMMENT '金蝶单据类型名称 FBillTypeID.FName',
    `erp_modified_at` DATETIME NULL COMMENT '金蝶修改时间 FModifyDate',
    `remark` VARCHAR(255) NULL COMMENT '备注',
    `ref_doc_no` VARCHAR(64) NULL COMMENT '调整单所调整的原单号',
    `finance_approved` TINYINT(1) NOT NULL DEFAULT 0 COMMENT '调整单财务/关账复核标记',
    `finance_by` INT NULL COMMENT '关账复核人 users.id',
    `received` TINYINT(1) NOT NULL DEFAULT 0 COMMENT '退料/报废实物收货确认标记',
    `received_by` INT NULL COMMENT '实物收货确认人 users.id',
    `received_at` DATETIME NULL COMMENT '实物收货确认时间',
    `source` VARCHAR(16) NOT NULL DEFAULT 'MANUAL' COMMENT '来源：MANUAL / IMPORT / API',
    `created_by` INT NULL COMMENT '录入人 users.id',
    `created_at` DATETIME NOT NULL COMMENT '创建时间',
    PRIMARY KEY (`id`),
    UNIQUE KEY `ux_erp_doc_no` (`no`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='金蝶 ERP 单据头镜像（只读）';

CREATE TABLE IF NOT EXISTS `erp_line` (
    `id` INT NOT NULL AUTO_INCREMENT COMMENT '主键 ID',
    `doc_id` INT NOT NULL COMMENT '所属单据头 erp_doc.id',
    `line_no` INT NOT NULL COMMENT '单据行号',
    `material_id` INT NOT NULL COMMENT '物料 material.id',
    `qty` DECIMAL(14, 3) NOT NULL COMMENT '单据数量（调整单可为负）',
    `project_code` VARCHAR(64) NULL COMMENT '金蝶单据上的项目编码',
    `unit_price` DECIMAL(14, 4) NULL COMMENT '单价',
    `ref_line_no` INT NULL COMMENT '调整单所调整的原单行号',
    `erp_entry_id` INT NULL COMMENT '金蝶明细行分录内码 FEntity_FEntryId',
    `src_bill_type` VARCHAR(64) NULL COMMENT '金蝶源单类型 FSrcBillTypeId',
    `src_bill_no` VARCHAR(64) NULL COMMENT '金蝶源单编号 FSrcBillNo',
    `src_entry_id` INT NULL COMMENT '金蝶源单明细行内码 FEntity_Link_FSId',
    PRIMARY KEY (`id`),
    UNIQUE KEY `ux_erp_line_doc_line` (`doc_id`, `line_no`),
    KEY `ix_erp_line_material_id` (`material_id`),
    KEY `ix_erp_line_erp_entry_id` (`erp_entry_id`),
    KEY `ix_erp_line_src_bill_no` (`src_bill_no`),
    KEY `ix_erp_line_src_entry_id` (`src_entry_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='金蝶 ERP 单据明细行镜像（只读）';

-- ----------------------------------------------------------------------------
-- 5. 领用台账、物料码、事件与单据处置
-- ----------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS `ledger_line` (
    `id` INT NOT NULL AUTO_INCREMENT COMMENT '主键 ID',
    `code` VARCHAR(64) NOT NULL COMMENT '当前有效物料码（签收前为系统内部行号）',
    `root_id` INT NULL COMMENT '根行 ledger_line.id（根行指向自己）',
    `parent_id` INT NULL COMMENT '父行 ledger_line.id',
    `level` INT NOT NULL DEFAULT 1 COMMENT '层级：1 父行 / 2 子行',
    `requisition_id` INT NOT NULL COMMENT '来源申请单 requisition.id',
    `req_item_id` INT NULL COMMENT '来源申请明细 req_item.id',
    `erp_line_id` INT NULL COMMENT '绑定金蝶单据行 erp_line.id（一单多码可多行共享）',
    `project_id` INT NOT NULL COMMENT '归属项目 project.id',
    `material_id` INT NOT NULL COMMENT '物料 material.id',
    `qty` DECIMAL(14, 3) NOT NULL COMMENT '本行初始数量',
    `unit_price` DECIMAL(14, 4) NULL COMMENT '单价',
    `user_id` INT NOT NULL COMMENT '原领用人 users.id',
    `holder_id` INT NOT NULL COMMENT '当前持有人 users.id',
    `location_id` INT NULL COMMENT '当前固定库位/工位 location.id',
    `location_text` VARCHAR(128) NULL COMMENT '外出（委外/展会出差）自定义临时位置',
    `due_date` DATE NOT NULL COMMENT '应归还/结案日期',
    `long_cycle` TINYINT(1) NOT NULL DEFAULT 0 COMMENT '是否长周期物料',
    `long_cycle_lapsed` TINYINT(1) NOT NULL DEFAULT 0 COMMENT '季度未确认是否已按标准类处理',
    `long_cycle_max` DATE NULL COMMENT '当前许可的最长期限',
    `signed` TINYINT(1) NOT NULL DEFAULT 0 COMMENT '是否已本人签收',
    `signed_at` DATETIME NULL COMMENT '签收时间',
    `locked` TINYINT(1) NOT NULL DEFAULT 0 COMMENT '结存异常是否锁定',
    `lock_reason` VARCHAR(255) NULL COMMENT '锁定原因',
    `self_issue` TINYINT(1) NOT NULL DEFAULT 0 COMMENT '是否自领自开标记',
    `issued_by` INT NULL COMMENT '开单绑定经手人 users.id',
    `split_event_id` INT NULL COMMENT '子行来源拆分事件 event.id',
    `voided` TINYINT(1) NOT NULL DEFAULT 0 COMMENT '拆分被冲销后子行作废标记',
    `created_at` DATETIME NOT NULL COMMENT '创建时间',
    PRIMARY KEY (`id`),
    UNIQUE KEY `ux_ledger_line_code` (`code`),
    KEY `ix_ledger_line_parent_id` (`parent_id`),
    KEY `ix_ledger_line_requisition_id` (`requisition_id`),
    KEY `ix_ledger_line_req_item_id` (`req_item_id`),
    KEY `ix_ledger_line_erp_line_id` (`erp_line_id`),
    KEY `ix_ledger_line_project_id` (`project_id`),
    KEY `ix_ledger_line_material_id` (`material_id`),
    KEY `ix_ledger_line_user_id` (`user_id`),
    KEY `ix_ledger_line_holder_id` (`holder_id`),
    KEY `ix_ledger_line_location_id` (`location_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='研发物料领用台账行';

CREATE TABLE IF NOT EXISTS `material_code` (
    `id` INT NOT NULL AUTO_INCREMENT COMMENT '主键 ID',
    `code` VARCHAR(64) NOT NULL COMMENT '物料条码（仓储 WMS 码或系统 RM 临时码）',
    `line_id` INT NOT NULL COMMENT '关联领用行 ledger_line.id',
    `parent_code` VARCHAR(64) NULL COMMENT '拆分前父码',
    `source` VARCHAR(8) NOT NULL DEFAULT 'RM' COMMENT '码来源：WMS / RM',
    `layer` INT NOT NULL DEFAULT 1 COMMENT '码层级（最多 3 层）',
    `qty_init` DECIMAL(14, 3) NOT NULL COMMENT '赋码初始数量',
    `replaced` TINYINT(1) NOT NULL DEFAULT 0 COMMENT '是否已拆分替换（B4）',
    `replaced_at` DATETIME NULL COMMENT '拆分替换时间',
    `created_at` DATETIME NOT NULL COMMENT '创建时间',
    PRIMARY KEY (`id`),
    UNIQUE KEY `ux_material_code_code` (`code`),
    KEY `ix_material_code_line_id` (`line_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='实物物料码及拆分谱系';

CREATE TABLE IF NOT EXISTS `event` (
    `id` INT NOT NULL AUTO_INCREMENT COMMENT '主键 ID',
    `line_id` INT NOT NULL COMMENT '所属台账行 ledger_line.id',
    `code` VARCHAR(64) NULL COMMENT '事件发生时的物料码',
    `etype` VARCHAR(16) NOT NULL COMMENT '事件类型（SIGN/CONSUME/SPLIT/HOLD/MOVE/TRANSFER_*/RETURN/SCRAP/REVERSAL 等）',
    `qty` DECIMAL(14, 3) NOT NULL DEFAULT 0.000 COMMENT '变动数量',
    `dest` VARCHAR(8) NULL COMMENT '去向代码（D01-D10）',
    `is_loss` TINYINT(1) NOT NULL DEFAULT 0 COMMENT '是否损耗',
    `loss_reason` VARCHAR(8) NULL COMMENT '损耗原因码（L1-L5）',
    `scrap_mode` VARCHAR(8) NULL COMMENT '报废模式：RESIDUE 残料 / WHOLE 整件',
    `scrap_reason` VARCHAR(32) NULL COMMENT '报废原因',
    `box` VARCHAR(32) NULL COMMENT '报废箱编码',
    `location_id` INT NULL COMMENT '库位/工位 location.id',
    `to_user_id` INT NULL COMMENT '转交受让人 users.id',
    `reason` VARCHAR(255) NULL COMMENT '原因说明',
    `note` TEXT NULL COMMENT '备注',
    `operator_id` INT NOT NULL COMMENT '实际操作人 users.id',
    `holder_id` INT NOT NULL COMMENT '事件发生时持有人 users.id',
    `is_proxy` TINYINT(1) NOT NULL DEFAULT 0 COMMENT '是否代登',
    `photos` JSON NULL COMMENT '关联照片 ID 列表',
    `reverses_id` INT NULL COMMENT '冲销指向的原事件 event.id',
    `status` VARCHAR(16) NOT NULL DEFAULT 'EFFECTIVE' COMMENT '状态：EFFECTIVE / PENDING / REJECTED',
    `reviewed_by` INT NULL COMMENT '审核/复核人 users.id',
    `reviewed_at` DATETIME NULL COMMENT '审核/复核时间',
    `extra` JSON NULL COMMENT '扩展字段（批次单号、实验结论、外部受让等）',
    `created_at` DATETIME NOT NULL COMMENT '创建时间',
    PRIMARY KEY (`id`),
    KEY `ix_event_line_id` (`line_id`),
    KEY `ix_event_to_user_id` (`to_user_id`),
    KEY `ix_event_operator_id` (`operator_id`),
    KEY `ix_event_holder_id` (`holder_id`),
    KEY `ix_event_reverses_id` (`reverses_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='台账流向事件表（只增不改，结存由事件推导）';

CREATE TABLE IF NOT EXISTS `doc_alloc` (
    `id` INT NOT NULL AUTO_INCREMENT COMMENT '主键 ID',
    `kind` VARCHAR(8) NOT NULL COMMENT '类型：RET 退料 / SCRAP 报废',
    `erp_line_id` INT NOT NULL COMMENT '金蝶退料/报废单行 erp_line.id',
    `event_id` INT NOT NULL COMMENT '中台退库/报废事件 event.id',
    `qty` DECIMAL(14, 3) NOT NULL COMMENT '分摊数量',
    `cross_doc` TINYINT(1) NOT NULL DEFAULT 0 COMMENT '是否跨原领料单分摊',
    `created_by` INT NOT NULL COMMENT '分摊操作人 users.id',
    `created_at` DATETIME NOT NULL COMMENT '创建时间',
    PRIMARY KEY (`id`),
    KEY `ix_doc_alloc_erp_line_id` (`erp_line_id`),
    KEY `ix_doc_alloc_event_id` (`event_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='退料单/报废单行与中台事件多对多分摊表';

CREATE TABLE IF NOT EXISTS `scrap_batch` (
    `id` INT NOT NULL AUTO_INCREMENT COMMENT '主键 ID',
    `no` VARCHAR(32) NOT NULL COMMENT '报废批次号',
    `box` VARCHAR(32) NOT NULL COMMENT '报废箱编码',
    `week` VARCHAR(10) NOT NULL COMMENT '所属周期（如 2026-W49）',
    `status` VARCHAR(16) NOT NULL DEFAULT 'OPEN' COMMENT '状态：OPEN / BOUND',
    `erp_doc_id` INT NULL COMMENT '关联金蝶报废单 erp_doc.id',
    `event_ids` JSON NOT NULL COMMENT '包含的整件报废事件 ID 列表',
    `created_at` DATETIME NOT NULL COMMENT '创建时间',
    PRIMARY KEY (`id`),
    UNIQUE KEY `ux_scrap_batch_no` (`no`),
    KEY `ix_scrap_batch_erp_doc_id` (`erp_doc_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='整件报废周批次清单';

-- ----------------------------------------------------------------------------
-- 6. 对账与关账
-- ----------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS `recon_diff` (
    `id` INT NOT NULL AUTO_INCREMENT COMMENT '主键 ID',
    `key` VARCHAR(64) NOT NULL COMMENT '差异唯一键',
    `period` VARCHAR(7) NOT NULL COMMENT '账期（YYYY-MM）',
    `kind` VARCHAR(16) NOT NULL COMMENT '差异类型',
    `erp_doc_no` VARCHAR(64) NULL COMMENT '金蝶单据号',
    `erp_line_no` INT NULL COMMENT '金蝶单据行号',
    `line_id` INT NULL COMMENT '台账行 ledger_line.id',
    `event_id` INT NULL COMMENT '事件 event.id',
    `material_id` INT NULL COMMENT '物料 material.id',
    `erp_qty` DECIMAL(14, 3) NOT NULL DEFAULT 0.000 COMMENT 'ERP 数量',
    `detail_qty` DECIMAL(14, 3) NOT NULL DEFAULT 0.000 COMMENT '中台明细数量',
    `diff` DECIMAL(14, 3) NOT NULL DEFAULT 0.000 COMMENT '差额（ERP - 中台）',
    `owner_id` INT NULL COMMENT '差异认领人 users.id',
    `claimed_at` DATETIME NULL COMMENT '认领时间',
    `reason_code` VARCHAR(8) NULL COMMENT '差异原因码（C01-C06）',
    `method` VARCHAR(16) NULL COMMENT '消差方式：REVERSAL / ADJUST',
    `method_ref` VARCHAR(64) NULL COMMENT '关联冲销或调整单号',
    `note` VARCHAR(255) NULL COMMENT '备注',
    `state` VARCHAR(16) NOT NULL DEFAULT 'OPEN' COMMENT '状态：OPEN / CLAIMED / RESOLVED',
    `escalation` INT NOT NULL DEFAULT 0 COMMENT '升级级别',
    `created_at` DATETIME NOT NULL COMMENT '创建时间',
    `resolved_at` DATETIME NULL COMMENT '关闭时间',
    PRIMARY KEY (`id`),
    UNIQUE KEY `ux_recon_diff_key` (`key`),
    KEY `ix_recon_diff_period` (`period`),
    KEY `ix_recon_diff_owner_id` (`owner_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='对账差异池';

-- ----------------------------------------------------------------------------
-- 7. 待办、照片、审计与系统设置
-- ----------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS `todo` (
    `id` INT NOT NULL AUTO_INCREMENT COMMENT '主键 ID',
    `user_id` INT NOT NULL COMMENT '接收人 users.id',
    `kind` VARCHAR(24) NOT NULL COMMENT '待办类型',
    `title` VARCHAR(255) NOT NULL COMMENT '标题内容',
    `ref_type` VARCHAR(24) NULL COMMENT '关联对象类型',
    `ref_id` INT NULL COMMENT '关联对象 ID',
    `level` INT NOT NULL DEFAULT 1 COMMENT '层级：1 责任人 / 2 直属上级 / 3 月度经营会',
    `is_notice` TINYINT(1) NOT NULL DEFAULT 0 COMMENT '是否纯通知类（不需操作）',
    `due_at` DATETIME NULL COMMENT '截止时间',
    `state` VARCHAR(16) NOT NULL DEFAULT 'OPEN' COMMENT '状态：OPEN / DONE / CANCELLED',
    `parent_id` INT NULL COMMENT '上级升级待办来源 todo.id',
    `escalated` INT NOT NULL DEFAULT 0 COMMENT '升级级别',
    `push_state` VARCHAR(8) NULL COMMENT '企微消息推送状态：NULL/PENDING/SENT/FAIL',
    `push_tries` INT NOT NULL DEFAULT 0 COMMENT '企微消息推送重试次数',
    `wecom_todo_id` VARCHAR(128) NULL COMMENT '企业微信原生待办 ID',
    `wecom_todo_state` VARCHAR(16) NULL COMMENT '企微原生待办同步状态：NULL/OPEN/CLOSING/CLOSED/CLOSE_FAIL',
    `wecom_todo_tries` INT NOT NULL DEFAULT 0 COMMENT '企微原生待办销项重试次数',
    `created_at` DATETIME NOT NULL COMMENT '创建时间',
    `done_at` DATETIME NULL COMMENT '完成时间',
    PRIMARY KEY (`id`),
    KEY `ix_todo_user_id` (`user_id`),
    KEY `ix_todo_push_state` (`push_state`),
    KEY `ix_todo_wecom_todo_id` (`wecom_todo_id`),
    KEY `ix_todo_wecom_todo_state` (`wecom_todo_state`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='站内待办与企微推送/待办同步记录';

CREATE TABLE IF NOT EXISTS `photo` (
    `id` INT NOT NULL AUTO_INCREMENT COMMENT '主键 ID',
    `path` VARCHAR(255) NOT NULL COMMENT '相对存储路径',
    `uploader_id` INT NOT NULL COMMENT '上传人 users.id',
    `size` INT NOT NULL COMMENT '压缩后字节数',
    `sha1` VARCHAR(40) NOT NULL COMMENT '文件 SHA1 摘要',
    `created_at` DATETIME NOT NULL COMMENT '上传时间',
    PRIMARY KEY (`id`),
    KEY `ix_photo_uploader_id` (`uploader_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='现场留证照片元数据（永久保存）';

CREATE TABLE IF NOT EXISTS `audit_log` (
    `id` INT NOT NULL AUTO_INCREMENT COMMENT '主键 ID',
    `user_id` INT NULL COMMENT '操作人 users.id',
    `method` VARCHAR(8) NOT NULL COMMENT 'HTTP 方法',
    `path` VARCHAR(255) NOT NULL COMMENT '请求路径',
    `status` INT NOT NULL COMMENT 'HTTP 状态码',
    `body` TEXT NULL COMMENT '脱敏请求体（截断前 4000 字符）',
    `ip` VARCHAR(64) NULL COMMENT '客户端 IP',
    `at` DATETIME NOT NULL COMMENT '请求时间',
    PRIMARY KEY (`id`),
    KEY `ix_audit_log_at` (`at`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='写操作审计日志';

CREATE TABLE IF NOT EXISTS `sys_setting` (
    `key` VARCHAR(64) NOT NULL COMMENT '配置/状态键名',
    `value` MEDIUMTEXT NOT NULL COMMENT '配置值或 JSON 状态快照',
    `updated_by` INT NULL COMMENT '最后修改人 users.id',
    `updated_at` DATETIME NULL COMMENT '最后更新时间',
    PRIMARY KEY (`key`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='系统配置与轻量状态键值表（同步配置/消息策略/定时任务/关账/超期快照/字典变更/双轨抽查/企微部门树）';

-- ----------------------------------------------------------------------------
-- 8. 历史基线与企业微信通讯录缓存
-- ----------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS `history_line` (
    `id` INT NOT NULL AUTO_INCREMENT COMMENT '主键 ID',
    `batch` VARCHAR(32) NOT NULL COMMENT '导入批次号',
    `row_no` INT NOT NULL COMMENT 'Excel 行号',
    `doc_no` VARCHAR(64) NULL COMMENT '金蝶出库单号',
    `doc_date` DATE NULL COMMENT '单据日期',
    `project_code` VARCHAR(64) NOT NULL COMMENT '项目编码',
    `project_source` VARCHAR(16) NOT NULL COMMENT '项目来源：SHEET / ERP / VIRTUAL',
    `customer_code` VARCHAR(32) NULL COMMENT '客户代码',
    `material_code` VARCHAR(64) NULL COMMENT '物料编码',
    `material_name` VARCHAR(128) NULL COMMENT '物料名称',
    `spec` VARCHAR(255) NULL COMMENT '规格型号',
    `unit` VARCHAR(16) NULL COMMENT '单位',
    `qty` DECIMAL(14, 3) NOT NULL DEFAULT 0.000 COMMENT '数量',
    `user_name` VARCHAR(64) NULL COMMENT '领用人姓名',
    `holder_name` VARCHAR(64) NULL COMMENT '持有人姓名',
    `location_text` VARCHAR(128) NULL COMMENT '存放位置',
    `dest_raw` VARCHAR(255) NULL COMMENT '原表去向/现状原文',
    `dest_code` VARCHAR(8) NULL COMMENT '归一后的去向代码',
    `rule` VARCHAR(64) NULL COMMENT '命中的转换规则',
    `remark` TEXT NULL COMMENT '备注',
    `imported_by` INT NOT NULL COMMENT '导入人 users.id',
    `imported_at` DATETIME NOT NULL COMMENT '导入时间',
    PRIMARY KEY (`id`),
    KEY `ix_history_line_batch` (`batch`),
    KEY `ix_history_line_doc_no` (`doc_no`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='旧台账导入历史基线（只读）';

CREATE TABLE IF NOT EXISTS `wecom_member` (
    `userid` VARCHAR(64) NOT NULL COMMENT '企业微信 UserID',
    `name` VARCHAR(64) NOT NULL COMMENT '姓名',
    `emp_no` VARCHAR(32) NULL COMMENT '工号',
    `position` VARCHAR(64) NULL COMMENT '职务',
    `email` VARCHAR(128) NULL COMMENT '邮箱',
    `main_dept_id` INT NULL COMMENT '主部门 ID',
    `dept_ids` JSON NULL COMMENT '所属部门 ID 列表',
    `direct_leader` VARCHAR(64) NULL COMMENT '直属上级企微 UserID',
    `status` INT NOT NULL DEFAULT 1 COMMENT '企微状态：1 已激活 / 2 已禁用 / 4 未激活 / 5 退出企业',
    `in_scope` TINYINT(1) NOT NULL DEFAULT 1 COMMENT '是否在当前同步范围内',
    `synced_at` DATETIME NOT NULL COMMENT '最近同步时间',
    PRIMARY KEY (`userid`),
    KEY `ix_wecom_member_name` (`name`),
    KEY `ix_wecom_member_emp_no` (`emp_no`),
    KEY `ix_wecom_member_main_dept_id` (`main_dept_id`),
    KEY `ix_wecom_member_direct_leader` (`direct_leader`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='企业微信可见范围通讯录成员目录缓存';
