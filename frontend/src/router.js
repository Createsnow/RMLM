import { watch } from 'vue'
import { createRouter, createWebHistory } from 'vue-router'
import { hasPerm, store, safeNext } from './store'
import { locale, t } from './i18n'
import { isMobile } from './utils'
import { legacyWarehouseLocation } from './components/warehouse/navigation'
import { canOpen } from './nav'
import { ElMessage } from 'element-plus'

const PcLayout = () => import('./layouts/PcLayout.vue')
const MobileLayout = () => import('./layouts/MobileLayout.vue')
const views = import.meta.glob('./views/**/*.vue')
const v = name => views[`./views/${name}.vue`]

const shared = [
  { path: 'todos', component: v('Todos'), meta: { title: '我的待办' } },
  { path: 'apply', component: v('ReqForm'), meta: { title: '新建申请' } },
  { path: 'reqs', component: v('ReqList'), meta: { title: '领料申请' } },
  { path: 'req/:id', component: v('ReqDetail'), meta: { title: '申请详情' } },
  { path: 'approve', component: v('Approvals'), meta: { title: '领用审核' } },
  { path: 'ledger', component: v('Ledger'), meta: { title: '领用台账', fixedLayout: true } },
  { path: 'line/:id', component: v('LineDetail'), meta: { title: '物料详情' } },
  { path: 'scan', component: v('Scan'), meta: { title: '扫码签收' } }
]

const routes = [
  { path: '/login', component: v('Login'), meta: { public: true } },
  { path: '/labels', component: v('Labels'), meta: { title: '打印标签' } },
  {
    path: '/',
    component: PcLayout,
    children: [
      { path: '', component: v('Dashboard'), meta: { title: '首页' } },
      ...shared,
      { path: 'team', component: v('Team'), meta: { title: '团队管控' } },
      { path: 'issue', component: v('Warehouse'), meta: { title: '出库配单', fixedLayout: true, reuseOnQuery: true } },
      { path: 'returns', component: v('Warehouse'), meta: { title: '退库核销', fixedLayout: true, reuseOnQuery: true } },
      {
        path: 'warehouse',
        redirect: to => legacyWarehouseLocation(to, !hasPerm('issue:view') && hasPerm('disposal:view'))
      },
      { path: 'dispose', redirect: legacyWarehouseLocation },
      { path: 'scrap', redirect: legacyWarehouseLocation },
      { path: 'erp', component: v('ErpDocs'), meta: { title: '金蝶单据', fixedLayout: true } },
      { path: 'recon', component: v('Recon'), meta: { title: '对账关账' } },
      {
        path: 'recon/materials/:id', name: 'recon-materials', component: v('ReconMaterials'),
        meta: { title: '物料详情（对账）', reuseOnQuery: true }
      },
      { path: 'reversals', redirect: '/recon?tab=reversals' },
      { path: 'reports', component: v('Reports'), meta: { title: '统计报表' } },
      { path: 'master', component: v('Master'), meta: { title: '主档资料' } },
      { path: 'dicts', component: v('Dicts'), meta: { title: '业务字典' } },
      { path: 'history', component: v('History'), meta: { title: '历史台账' } },
      { path: 'recon-push', component: v('ReconPush'), meta: { title: '企微推送' } },
      { path: 'users', component: v('Users'), meta: { title: '账号权限' } },
      { path: 'delegates', component: v('Delegates'), meta: { title: '代理审核' } },
      { path: 'audit', component: v('Audit'), meta: { title: '审计日志' } },
      { path: 'password', component: v('Password'), meta: { title: '修改密码' } }
    ]
  },
  {
    path: '/m',
    component: MobileLayout,
    children: [
      { path: '', component: v('m/MHome'), meta: { title: '首页' } },
      { path: 'mine', component: v('m/MMine'), meta: { title: '我的领用' } },
      { path: 'ledger', component: v('m/MLedger'), meta: { title: '台账' } },
      { path: 'password', component: v('Password'), meta: { title: '修改密码' } },
      ...shared
    ]
  },
  { path: '/:pathMatch(.*)*', redirect: '/' }
]

const router = createRouter({ history: createWebHistory(), routes })

function mobileToPcLocation(to) {
  const sub = to.path === '/m' ? '' : to.path.slice(2)
  if (!sub || sub === '/') return { path: '/', query: to.query, hash: to.hash }
  if (sub === '/mine') return { path: '/ledger', query: { ...to.query, scope: 'mine' }, hash: to.hash }
  return { path: sub, query: to.query, hash: to.hash }
}

// 使用与侧栏一致的权限。单据详情由服务端按对象判定，不因菜单隐藏而拦住合法待办。
const managedPaths = new Set(['/users', '/recon-push', '/audit', '/master', '/dicts', '/history',
  '/reports', '/erp', '/issue', '/returns', '/recon', '/team', '/apply'])
function allowed(to) {
  if (!store.user || to.meta.public) return true
  const path = to.path.replace(/^\/m\//, '/').replace(/\/+$/, '') || '/'
  if (store.user.clearance_only && ['/delegates', '/approve'].includes(path)) return false
  if (to.name === 'recon-materials') return hasPerm('recon:view')
  return !managedPaths.has(path) || canOpen(path)
}
router.beforeEach(to => {
  // 已登录（例如在新页签打开登录地址）直接进系统；企微授权回调（带 code）、切换账号（带 switch）仍交给登录页处理
  if (to.path === '/login' && store.token && !to.query.code && to.query.switch === undefined) return safeNext(to.query.next) || '/'
  if (!to.meta.public && !store.token) return { path: '/login', query: to.fullPath === '/' ? {} : { next: to.fullPath } }
  if (!allowed(to)) {
    ElMessage.warning(store.user.clearance_only ? '离职清零期间仅可处理本人未结事项' : '当前岗位无权访问该页面')
    return { path: to.path.startsWith('/m/') ? '/m' : '/', replace: true }
  }
  if (to.path === '/' && isMobile() && !sessionStorage.getItem('rmlm_pc')) return '/m'
  // 电脑宽屏（含 PC 企业微信点开消息卡片 /m/req/:id 等）自动进入电脑完整版；手动切到手机版时以 rmlm_mobile 放行
  if ((to.path === '/m' || to.path.startsWith('/m/')) && !isMobile() && !sessionStorage.getItem('rmlm_mobile')) {
    return mobileToPcLocation(to)
  }
})

watch(() => store.user, () => {
  if (store.token && !allowed(router.currentRoute.value)) router.replace('/')
})

// 浏览器页签标题；本浏览器登录了多个账号时在前面加上本页签的账号，方便分辨
let pageTitle = ''
function renderTitle() {
  const who = store.accounts.length > 1 && store.token && store.user?.name ? `[${store.user.name}] ` : ''
  document.title = `${who}${pageTitle ? pageTitle + ' · ' : ''}${t('app.brand')}`
}
router.afterEach(to => { pageTitle = to.meta.title || ''; renderTitle() })
watch([locale, () => store.accounts.length, () => store.token && store.user?.name], renderTitle)

export default router
