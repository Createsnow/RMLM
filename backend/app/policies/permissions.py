"""岗位（角色）与原子权限点目录（按岗定责，无上层业务依赖）。

所有接口与前端界面统一按原子权限点判定能力，岗位仅作为权限集合的载体，
不写死到具体人员；支持一人多岗（小团队兼岗）与一岗多人（同岗协同）。
"""
from __future__ import annotations

# 原子权限点（code -> 中文说明）
PERMISSIONS: dict[str, str] = {
    # 申请域
    "req:create": "提交领料申请",
    "req:manage_own": "修改/重提/撤回/删除本人未开单申请",
    # 审核域
    "req:approve": "审核领料申请与延期（按审核岗）",
    "team:unfreeze": "解冻账号新领用权限",
    # 领料执行域（开单、领料、退料、退单）
    "issue:view": "查看待开单队列",
    "issue:claim": "接单锁定与释放待开单申请",
    "issue:bind": "绑定 ERP 领料单生成领用行",
    "issue:unbind": "撤销未签收的错绑领用行",
    "issue:return_req": "退单（将已审核未开单申请打回修改重提）",
    "transfer:assign": "指派外部受让人",
    "proxy:operate": "代他人登记领用台账动作",
    "disposal:view": "查看退库与报废工作台",
    "disposal:allocate": "退料单分摊与报废批次核销",
    "scrap:build": "生成整件报废批次",
    # 仓库域
    "wh:receive": "退料/报废单实物收货确认",
    "wh:location": "维护库位/工位/报废箱",
    # ERP 单据与基础资料域
    "erp:view": "查看 ERP 单据",
    "erp:manage": "录入/导入/同步 ERP 单据与切换过账状态",
    "erp:finance_approve": "财务审核 ERP 调整单（TZ）",
    "master:view": "查看基础资料",
    "master:edit": "维护项目与物料基础资料",
    # 对账与财务关账域
    "recon:view": "查看对账差异与汇总",
    "recon:run": "执行对账",
    "recon:claim": "认领对账差异",
    "recon:resolve": "关闭对账差异",
    "recon:close": "执行月末关账",
    "reversal:view": "查看冲销记录",
    "reversal:request": "发起中台冲销",
    "reversal:review": "复核冲销",
    "parallel:view": "查看双轨抽查",
    "parallel:manage": "抽取与登记双轨抽查",
    # 报表、历史台账与字典治理域
    "report:monthly": "查看月度清单",
    "history:view": "查看历史台账",
    "history:import": "导入历史台账",
    "dict:propose": "提出数据字典变更",
    "dict:approve": "批准数据字典变更",
    # 系统管理域
    "sys:users": "管理账号、岗位与企微同步",
    "sys:sync_settings": "配置金蝶自动同步策略",
    "sys:audit": "查看审计日志与定时任务运维",
}

ALL_PERMISSIONS: frozenset[str] = frozenset(PERMISSIONS)

# 标准岗位定义（code -> 名称）
ROLES: dict[str, str] = {
    "USER": "使用人",
    "APPROVER": "审核专员",
    "KEEPER": "领料专员",
    "RECON": "对账专员",
    "WAREHOUSE": "仓库",
    "FINANCE": "财务",
    "DEPT_HEAD": "部门负责人",
    "VP": "研发副总",
    "PROJECT_VIEW": "项目视图",
    "ADMIN": "系统管理员",
}

# 岗位职责说明（用于用户管理界面提示与岗位说明书）
ROLE_DESC: dict[str, str] = {
    "USER": "领料申请岗（全员默认）：提交、修改重提与撤回申请，本人签收及登记领用去向/退库/报废",
    "APPROVER": "领料审核岗：审核非本人领料申请与延期、解冻账号（直属上级由汇报关系自动具备，无需重复勾选）",
    "KEEPER": "领料执行岗：开单绑定、接单防撞车、退单打回、错绑撤绑、退料分摊、报废核销、代录与基础资料维护",
    "RECON": "对账专员岗：执行对账、认领差异、发起冲销与双轨抽查（小团队可与领料专员兼岗）",
    "WAREHOUSE": "仓库管理岗：查看 ERP 单据、确认退料/报废实物收货、维护库位与报废箱",
    "FINANCE": "财务关账岗：审核 ERP 调整单（TZ）、关闭已认领差异、执行月末关账、查看成本报表",
    "DEPT_HEAD": "部门管理岗：查看台账、挂账、损耗与对账报表，承接异常升级",
    "VP": "高层治理岗：顶层审批兜底、批准数据字典变更、接收三级挂账督办",
    "PROJECT_VIEW": "项目管理岗：只读查看项目领用明细、结存与金额",
    "ADMIN": "系统管理岗（IT）：账号与岗位分配、企微/金蝶同步、审计日志、冲销复核与差异关闭",
}

# 岗位 → 原子权限点映射（按岗定责核心映射表）
ROLE_PERMS: dict[str, frozenset[str]] = {
    "USER": frozenset({
        "req:create",
        "req:manage_own",
    }),
    "APPROVER": frozenset({
        "req:approve",
        "team:unfreeze",
    }),
    "KEEPER": frozenset({
        "issue:view",
        "issue:claim",
        "issue:bind",
        "issue:unbind",
        "issue:return_req",
        "transfer:assign",
        "proxy:operate",
        "disposal:view",
        "disposal:allocate",
        "scrap:build",
        "erp:view",
        "erp:manage",
        "master:view",
        "master:edit",
        "wh:location",
        "history:view",
        "history:import",
        "report:monthly",
    }),
    "RECON": frozenset({
        "erp:view",
        "recon:view",
        "recon:run",
        "recon:claim",
        "reversal:view",
        "reversal:request",
        "parallel:view",
        "parallel:manage",
        "report:monthly",
        "history:view",
    }),
    "WAREHOUSE": frozenset({
        "erp:view",
        "disposal:view",
        "wh:receive",
        "wh:location",
        "master:view",
        "history:view",
    }),
    "FINANCE": frozenset({
        "erp:view",
        "erp:finance_approve",
        "recon:view",
        "recon:run",
        "recon:resolve",
        "recon:close",
        "reversal:view",
        "parallel:view",
        "report:monthly",
        "history:view",
    }),
    "DEPT_HEAD": frozenset({
        "recon:view",
        "parallel:view",
        "report:monthly",
        "history:view",
    }),
    "VP": frozenset({
        "recon:view",
        "parallel:view",
        "report:monthly",
        "history:view",
        "dict:approve",
    }),
    "PROJECT_VIEW": frozenset(),
    "ADMIN": ALL_PERMISSIONS,
}


def role_perms(role: str) -> frozenset[str]:
    """返回指定岗位对应的原子权限点集合。"""
    return ROLE_PERMS.get(role, frozenset())


def roles_with_perm(*perms: str) -> list[str]:
    """返回拥有任一指定原子权限点的岗位代码列表（不含系统管理员以外的无权岗位）。"""
    wanted = set(perms)
    return [r for r, pset in ROLE_PERMS.items() if pset & wanted]
