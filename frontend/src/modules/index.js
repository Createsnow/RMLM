/**
 * 前端业务模块菜单声明（与后端 app/modules/* 职责对应，支持多语言词条键）。
 */
import { hasPerm, store } from '../store'
import { t } from '../i18n'

export const isApprover = () => !!(hasPerm('req:approve') || store.user?.is_manager || (store.user?.delegated_by || []).length)
export const isTeamManager = () => !!(hasPerm('team:unfreeze') || store.user?.is_manager)
const perms = (...p) => () => hasPerm(...p)

export const MODULE_SPECS = [
  {
    key: 'work', backendModule: 'ops', titleKey: 'mod.work.title', descKey: 'mod.work.desc', icon: 'Monitor',
    items: [
      { path: '/', nameKey: 'menu.home.name', descKey: 'menu.home.desc', icon: 'HomeFilled' },
      { path: '/todos', nameKey: 'menu.todos.name', descKey: 'menu.todos.desc', icon: 'Bell', kinds: 'ALL' },
      { path: '/scan', nameKey: 'menu.scan.name', descKey: 'menu.scan.desc', icon: 'Camera' }
    ]
  },
  {
    key: 'use', backendModule: 'ledger', titleKey: 'mod.use.title', descKey: 'mod.use.desc', icon: 'Document',
    items: [
      { path: '/reqs', nameKey: 'menu.reqs.name', descKey: 'menu.reqs.desc', icon: 'EditPen', quick: true },
      { path: '/approve', nameKey: 'menu.approve.name', descKey: 'menu.approve.desc', icon: 'Stamp', show: isApprover, kinds: ['APPROVE', 'LINE_APPROVE'], quick: true },
      { path: '/ledger', nameKey: 'menu.ledger.name', descKey: 'menu.ledger.desc', icon: 'Tickets', quick: true },
      { path: '/team', nameKey: 'menu.team.name', descKey: 'menu.team.desc', icon: 'User', show: isTeamManager, kinds: ['UNFREEZE'], quick: true }
    ]
  },
  {
    key: 'wh', backendModule: 'erp', titleKey: 'mod.wh.title', descKey: 'mod.wh.desc', icon: 'Box',
    items: [
      { path: '/issue', nameKey: 'menu.issue.name', descKey: 'menu.issue.desc', icon: 'Sell', show: perms('issue:view'), kinds: ['ISSUE', 'ERP_UNBOUND', 'TRANSFER_ASSIGN'], quick: true },
      { path: '/erp', nameKey: 'menu.erp.name', descKey: 'menu.erp.desc', icon: 'Files', show: perms('erp:view'), kinds: ['ERP_UNPOSTED'], quick: true },
      { path: '/dispose', nameKey: 'menu.dispose.name', descKey: 'menu.dispose.desc', icon: 'Van', show: perms('disposal:view'), kinds: ['RETURN_DOC'], quick: true }
    ]
  },
  {
    key: 'fin', backendModule: 'recon', titleKey: 'mod.fin.title', descKey: 'mod.fin.desc', icon: 'Money',
    items: [
      { path: '/recon', nameKey: 'menu.recon.name', descKey: 'menu.recon.desc', icon: 'Finished', show: perms('recon:view'), kinds: ['RECON_CLAIM', 'RECON_RESOLVE', 'REVERSAL_REVIEW', 'CLOSE_REMIND'], quick: true },
      { path: '/reports', nameKey: 'menu.reports.name', descKey: 'menu.reports.desc', icon: 'DataAnalysis', quick: () => hasPerm('report:monthly') || isApprover() || hasPerm('issue:view', 'recon:view') }
    ]
  },
  {
    key: 'base', backendModule: 'master', titleKey: 'mod.base.title', descKey: 'mod.base.desc', icon: 'Coin',
    items: [
      { path: '/master', nameKey: 'menu.master.name', descKey: 'menu.master.desc', icon: 'Collection', show: perms('master:view') },
      { path: '/dicts', nameKey: 'menu.dicts.name', descKey: 'menu.dicts.desc', icon: 'Notebook', kinds: ['DICT_APPROVE'] },
      { path: '/history', nameKey: 'menu.history.name', descKey: 'menu.history.desc', icon: 'Clock', show: perms('history:view') }
    ]
  },
  {
    key: 'sys', backendModule: 'org', titleKey: 'mod.sys.title', descKey: 'mod.sys.desc', icon: 'Setting',
    items: [
      { path: '/users', nameKey: 'menu.users.name', descKey: 'menu.users.desc', icon: 'UserFilled', show: perms('sys:users'), kinds: ['OFFBOARD', 'SYNC_FAIL', 'JOB_FAIL'], quick: true },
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
