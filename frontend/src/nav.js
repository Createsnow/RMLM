/**
 * 电脑版导航入口（复用 src/modules/ 模块声明并结合 i18n 多语言与实时待办数）。
 *
 * 按岗定责：菜单可见性与工作台环节统一依据后端下发的原子权限点（user.perms），
 * 仅在动态汇报关系（直属上级、代理审核人）处补充组织关系判定。
 */
import { isApprover, localizedModules } from './modules'
import { hasPerm, hasRole, store } from './store'

const perms = (...p) => () => hasPerm(...p)

/** 管理、职能岗位：首页显示仓库、对账类数字和验收门槛 */
export const isOps = () => hasRole('APPROVER', 'KEEPER', 'FINANCE', 'ADMIN')

/** 默认静态快照（向后兼容旧导入）；响应式导航请使用 visibleModules() */
export const MODULES = localizedModules()

/** 不在菜单里的页面：高亮其所属的功能 */
const MENU_OF = {
  '/req/:id': '/reqs',
  '/apply': '/reqs',
  '/line/:id': '/ledger',
  '/recon/materials/:id': '/recon',
  '/reversals': '/recon',
  '/dispose': '/returns',
  '/scrap': '/returns'
}
export const menuOf = key => MENU_OF[key] || key

/** 个人设置页（头像菜单进入），不属于任何模块 */
export const PERSONAL = { '/password': '修改密码', '/delegates': '代理审核设置' }

const visible = it => !it.show || it.show()
const isQuick = it => typeof it.quick === 'function' ? it.quick() : !!it.quick

/** 某功能上的待办数 */
export function badgeOf(it) {
  const c = store.counts || {}
  if (it.kinds === 'ALL') return (c.tasks || 0) + (c.notices || 0)
  return (it.kinds || []).reduce((n, k) => n + ((c.by_kind || {})[k] || 0), 0)
}

/**
 * 模块角标：含「我的待办」（全部待办）的模块直接显示全部待办数，避免与其中的分项（如待签收）重复相加；
 * 其他模块为各功能待办数之和。
 */
export function moduleBadge(items) {
  const all = items.find(it => it.kinds === 'ALL')
  return all ? (all.badge || 0) : items.reduce((n, it) => n + (it.badge || 0), 0)
}

/** 当前用户可见的模块（只含可见功能，带数字与当前语言词条）。在 computed 里调用以随登录用户、语言、待办数更新。 */
export function visibleModules() {
  return localizedModules().map(m => {
    const items = m.items.filter(visible).map(it => ({ ...it, badge: badgeOf(it) }))
    return { ...m, items, badge: moduleBadge(items) }
  }).filter(m => m.items.length)
}

/** 页面（页签 key）所属模块 */
export function moduleOf(key, mods = visibleModules()) {
  const p = menuOf(key)
  return mods.find(m => m.items.some(it => it.path === p)) || null
}

/** 能否打开某地址（工作台流程图只给能进的环节加链接） */
export function canOpen(path, mods = visibleModules()) {
  const base = String(path || '').split('?')[0]
  if (base === '/apply' || base === '/scan') return true
  return mods.some(m => m.items.some(it => it.path === base))
}

/** 工作台「常用功能」：本岗位的核心功能，按模块顺序 */
export function quickEntries(mods = visibleModules()) {
  return mods.flatMap(m => m.items.filter(isQuick))
}

/**
 * 工作台「业务流程」：一份物料从申请到关账的七个环节。
 */
export const FLOW = [
  { name: '提交申请', who: '申请人', hint: '选项目、物料和数量；支持修改重提', paths: ['/apply'], mine: () => true },
  { name: '审核把关', who: '直属上级 / 审核人', hint: '4 小时提醒，24 小时升级', paths: ['/approve'], mine: isApprover },
  { name: '出库配单', who: '领料对账员', hint: '接单后绑定金蝶出库单，无法开单时退回申请', paths: ['/issue'], mine: perms('issue:view') },
  { name: '本人签收', who: '使用人', hint: '扫仓储条码、拍照', paths: ['/scan'], mine: () => true },
  { name: '使用 · 暂存 · 转交', who: '持有人', hint: '在物料详情或扫码登记', paths: ['/ledger'], mine: () => true },
  { name: '退库核销', who: '持有人 → 领料对账员', hint: '登记良品或报废退库，按金蝶退库单核销并确认实物收货', paths: ['/returns', '/ledger'], mine: () => true },
  { name: '对账关账', who: '领料对账员 · 关账复核员', hint: '单对单/物料/数量核对确认，财务复核关账', paths: ['/recon'], mine: perms('recon:confirm', 'recon:close') }
]

export function flowSteps(mods = visibleModules()) {
  return FLOW.map((s, i) => ({ ...s, no: i + 1, mine: s.mine(), path: s.paths.find(p => canOpen(p, mods)) || '' }))
}
