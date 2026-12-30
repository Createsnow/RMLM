/**
 * 前端业务模块菜单声明（与后端 app/modules/* 职责对应，支持多语言词条键）。
 *
 * 左侧栏结构：首页（置顶）→ 工作台 → 领用管理 → 出入库作业 → 核算与报表 → 基础资料 → 系统管理。
 * 某模块对当前用户只有 1 个可见功能时，侧栏直接平铺该功能，不再套一层折叠组（见 PcLayout）。
 */
import { hasPerm, store } from '../store'
import { t } from '../i18n'

export const isApprover = () => !store.user?.clearance_only &&
  !!(hasPerm('req:approve') || store.user?.is_manager || store.user?.delegated_by?.length)
export const isTeamManager = () => !!(hasPerm('team:unfreeze') || store.user?.is_manager)
const perms = (...p) => () => hasPerm(...p)

export const MODULE_SPECS = [
  {
    key: 'work', backendModule: 'ops', titleKey: 'mod.work.title', descKey: 'mod.work.desc', icon: 'Monitor',
    items: [
      { path: '/', nameKey: 'menu.home.name', descKey: 'menu.home.desc', icon: 'HomeFilled' },
      { path: '/todos', nameKey: 'menu.todos.name', descKey: 'menu.todos.desc', icon: 'Bell', kinds: 'ALL' },
      { path: '/scan', nameKey: 'menu.scan.name', descKey: 'menu.scan.desc', icon: 'Camera', kinds: ['SIGN'] }
    ]
  },
  {
    key: 'use', backendModule: 'ledger', titleKey: 'mod.use.title', descKey: 'mod.use.desc', icon: 'Document',
    items: [
      { path: '/reqs', nameKey: 'menu.reqs.name', descKey: 'menu.reqs.desc', icon: 'EditPen', quick: true },
      { path: '/approve', nameKey: 'menu.approve.name', descKey: 'menu.approve.desc', icon: 'Stamp', show: isApprover, kinds: ['APPROVE', 'LINE_APPROVE'], quick: true },
      {
        path: '/ledger', nameKey: 'menu.ledger.name', descKey: 'menu.ledger.desc', icon: 'Tickets', quick: true,
        kinds: ['TRANSFER_ASSIGN', 'OVERDUE', 'MUST_RETURN', 'QCONFIRM', 'LOCKED_LINE', 'RENEW_REMIND', 'LAB_CONCLUSION', 'PROJECT_CLOSED']
      },
      { path: '/team', nameKey: 'menu.team.name', descKey: 'menu.team.desc', icon: 'User', show: isTeamManager, kinds: ['UNFREEZE', 'OFFBOARD'], quick: true }
    ]
  },
  {
    key: 'wh', backendModule: 'erp', titleKey: 'mod.wh.title', descKey: 'mod.wh.desc', icon: 'Box',
    items: [
      { path: '/issue', nameKey: 'menu.issue.name', descKey: 'menu.issue.desc', icon: 'Sell', show: perms('issue:view'), kinds: ['ISSUE', 'ERP_UNBOUND'], quick: true },
      { path: '/returns', nameKey: 'menu.returns.name', descKey: 'menu.returns.desc', icon: 'Connection', show: perms('disposal:view'), kinds: ['RETURN_DOC'], quick: true }
    ]
  },
  {
    key: 'fin', backendModule: 'recon', titleKey: 'mod.fin.title', descKey: 'mod.fin.desc', icon: 'Money',
    items: [
      { path: '/erp', nameKey: 'menu.erp.name', descKey: 'menu.erp.desc', icon: 'Files', show: perms('erp:view'), kinds: ['ERP_UNPOSTED'], quick: true },
      { path: '/recon', nameKey: 'menu.recon.name', descKey: 'menu.recon.desc', icon: 'Finished', show: perms('recon:view', 'reversal:view', 'recon:close'), kinds: ['RECON_CONFIRM', 'RECON_CLOSE', 'REVERSAL_REVIEW', 'CLOSE_REMIND'], quick: true },
      { path: '/reports', nameKey: 'menu.reports.name', descKey: 'menu.reports.desc', icon: 'DataAnalysis', show: () => !store.user?.clearance_only, quick: () => hasPerm('report:monthly') || isApprover() || hasPerm('issue:view', 'recon:view') },
      { path: '/history', nameKey: 'menu.history.name', descKey: 'menu.history.desc', icon: 'Clock', show: perms('history:view') }
    ]
  },
  {
    key: 'base', backendModule: 'master', titleKey: 'mod.base.title', descKey: 'mod.base.desc', icon: 'Coin',
    items: [
      { path: '/master', nameKey: 'menu.master.name', descKey: 'menu.master.desc', icon: 'Collection', show: perms('master:view') },
      // 普通申请人填单时只用下拉选项，不必在侧栏常驻；维护、提出或批准字典变更的岗位才显示
      { path: '/dicts', nameKey: 'menu.dicts.name', descKey: 'menu.dicts.desc', icon: 'Notebook', show: perms('master:view', 'dict:propose', 'dict:approve'), kinds: ['DICT_APPROVE'] }
    ]
  },
  {
    key: 'sys', backendModule: 'org', titleKey: 'mod.sys.title', descKey: 'mod.sys.desc', icon: 'Setting',
    items: [
      { path: '/users', nameKey: 'menu.users.name', descKey: 'menu.users.desc', icon: 'UserFilled', show: perms('sys:users'), kinds: ['SYNC_FAIL', 'JOB_FAIL'], quick: true },
      { path: '/recon-push', nameKey: 'menu.reconPush.name', descKey: 'menu.reconPush.desc', icon: 'Message', show: perms('sys:sync_settings') },
      { path: '/audit', nameKey: 'menu.audit.name', descKey: 'menu.audit.desc', icon: 'List', show: perms('sys:audit') }
    ]
  }
]

export function localizedModules() {
  return MODULE_SPECS.map(m => ({
    ...m,
    title: t(m.titleKey),
    desc: t(m.descKey),
    items: m.items.map(it => ({ ...it, name: t(it.nameKey), desc: t(it.descKey) }))
  }))
}
