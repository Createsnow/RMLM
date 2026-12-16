"""岗位（角色）与原子权限点目录（按岗定责，无上层业务依赖）。

业务核心 4 角色 + 1 系统运维角色：
- 业务方：申请人（USER）、审核人（APPROVER）、领料对账员（KEEPER）
- 财务方：关账复核员（FINANCE）
- IT 运维：系统管理员（ADMIN）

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
    # 领料与退库执行域（开单、领料、退库核销、退单、实物确认与库位）
    "issue:view": "查看待开单队列",
    "issue:claim": "接单锁定与释放待开单申请",
    "issue:bind": "绑定 ERP 出库单生成领用行",
    "issue:unbind": "撤销未签收的错绑领用行",
    "issue:return_req": "退单（将已审核未开单申请打回修改重提）",
    "transfer:assign": "指派外部受让人",
    "proxy:operate": "代他人登记领用台账动作",
    "disposal:view": "查看退库核销工作台",
    "disposal:allocate": "退库单（其他入库单）分摊核销（含良品退库与报废退库）",
    "wh:receive": "退库单实物收货确认",
    "wh:location": "维护库位/工位/暂存位置",
    # ERP 单据与基础资料域
    "erp:view": "查看金蝶单据",
    "erp:manage": "录入/导入/同步金蝶单据",
    "master:view": "查看主档资料",
    "master:edit": "维护项目与物料主档资料",
    # 对账与关账域
    "recon:view": "查看对账与关账台账",
    "recon:view_all": "查看全部单据对账信息（财务复核视图）",
    "recon:run": "刷新单据对账校验",
    "recon:confirm": "认领公共单据并确认对账（领料对账员）",
    "recon:close": "执行单据关账与月末关账（关账复核员）",
    "reversal:view": "查看冲销记录",
    "reversal:request": "发起中台冲销",
    "reversal:review": "复核冲销",
    "parallel:view": "查看双轨抽查",
    "parallel:manage": "抽取与登记双轨抽查",
    # 报表、历史台账与字典治理域
    "report:monthly": "查看月度清单",
    "history:view": "查看历史台账",
    "history:import": "导入历史台账",
    "dict:propose": "提出业务字典变更",
    "dict:approve": "批准业务字典变更",
    # 系统管理域
    "sys:users": "管理账号、岗位与企微同步",
    "sys:sync_settings": "配置金蝶自动同步策略",
    "sys:audit": "查看审计日志与定时任务运维",
}

ALL_PERMISSIONS: frozenset[str] = frozenset(PERMISSIONS)

# 标准岗位定义（code -> 名称）
ROLES: dict[str, str] = {
    "USER": "申请人",
    "APPROVER": "审核人",
    "KEEPER": "领料对账员",
    "FINANCE": "关账复核员",
    "ADMIN": "系统管理员",
}

# 岗位职责说明（用于用户管理界面提示与岗位说明书）
ROLE_DESC: dict[str, str] = {
    "USER": "业务方·申请人（全员默认）：提交、修改重提与撤回领料申请，本人签收及登记领用耗用、暂存、转交与退库（含报废退库）",
    "APPROVER": "业务方·审核人：审核领料申请与延期（含本人提交）、解冻账号、批准数据字典变更、承接异常升级督办（直属上级由汇报关系自动具备，无需重复勾选）",
    "KEEPER": "业务方·领料对账员：出库配单绑定、撤绑与退单、退库核销（良品与报废统一核销退库单）、实物收货确认与代录；对本人经手单据核对源单/物料/数量并确认对账，发起中台冲销",
    "FINANCE": "财务方·关账复核员：查看全部单据对账信息（时间信息、单对单、物料编码对物料编码、数量对数量），自主决定逐单关账与月末总关账，查看冲销与统计报表",
    "ADMIN": "系统管理岗（IT）：具备全权限，负责账号与岗位分配、企微/金蝶同步、冲销复核、异常行解锁、消息推送策略与审计日志",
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
        "dict:approve",
        "report:monthly",
        "parallel:view",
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
        "wh:receive",
        "wh:location",
        "erp:view",
        "erp:manage",
        "master:view",
        "master:edit",
        "recon:view",
        "recon:run",
        "recon:confirm",
        "reversal:view",
        "reversal:request",
        "parallel:view",
        "parallel:manage",
        "history:view",
        "history:import",
        "report:monthly",
    }),
    "FINANCE": frozenset({
        "erp:view",
        "recon:view",
        "recon:view_all",
        "recon:run",
        "recon:close",
        "reversal:view",
        "parallel:view",
        "report:monthly",
        "history:view",
    }),
    "ADMIN": ALL_PERMISSIONS,
}


def role_perms(role: str) -> frozenset[str]:
    """返回指定岗位对应的原子权限点集合。"""
    return ROLE_PERMS.get(role, frozenset())


def roles_with_perm(*perms: str) -> list[str]:
    """返回拥有任一指定原子权限点的岗位代码列表（不含系统管理员以外的无权岗位）。"""
    wanted = set(perms)
    return [r for r, pset in ROLE_PERMS.items() if pset & wanted]
