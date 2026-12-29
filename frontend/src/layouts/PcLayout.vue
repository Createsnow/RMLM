<template>
  <!--
    电脑版框架（参考溯码中台双栏结构）：
    左侧：全高深藏青色通栏侧边栏（顶部品牌 + 置顶首页 + 折叠二级树形菜单 + 底部当前账号）
    右侧：单行白色顶栏（折叠按钮 + 多页签 + 紧凑搜索/扫码 + 待办铃铛 + 语言切换）+ 主内容区
  -->
  <div class="pc" :class="{ folded: collapsed }">
    <aside class="side" :style="{ width: collapsed ? '64px' : '220px' }">
      <a class="brand" href="/" :title="t('app.backHome')" @click.prevent="onMenu('/')">
        <span class="logo" aria-hidden="true">
          <svg viewBox="0 0 24 24" width="18" height="18" fill="none">
            <path d="M12 2.8L20 7.2v9.6L12 21.2 4 16.8V7.2L12 2.8z" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round" />
            <path d="M12 12l8-4.8M12 12v9.2M12 12L4 7.2" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round" />
          </svg>
        </span>
        <span v-if="!collapsed" class="brand-text">
          <span class="brand-title">{{ t('app.brand') }}</span>
          <span class="brand-sub">{{ t('app.subtitle') }}</span>
        </span>
      </a>

      <el-scrollbar class="side-scroll">
        <nav class="nav" aria-label="主导航">
          <!-- 置顶：首页 -->
          <el-tooltip :disabled="!collapsed" :content="homeLabel" placement="right">
            <a class="nav-home" :class="{ on: activeMenu === '/' }" href="/" :aria-current="activeMenu === '/' ? 'page' : undefined"
              @click.prevent="onMenu('/')">
              <el-icon :size="17" class="nav-ic"><HomeFilled /></el-icon>
              <span v-if="!collapsed" class="nav-txt">{{ homeLabel }}</span>
            </a>
          </el-tooltip>

          <div class="nav-sep" aria-hidden="true" />

          <!-- 展开态：二级折叠树形菜单（只有 1 个可见功能的模块直接平铺该功能） -->
          <template v-if="!collapsed">
            <template v-for="m in navGroups" :key="m.key">
              <a v-if="m.single" class="nav-home nav-direct" :class="{ on: m.items[0].path === activeMenu }" :href="m.items[0].path"
                :title="m.items[0].desc || m.items[0].name" :aria-current="m.items[0].path === activeMenu ? 'page' : undefined"
                @click.prevent="onMenu(m.items[0].path)">
                <el-icon :size="16" class="nav-ic"><component :is="m.items[0].icon" /></el-icon>
                <span class="nav-txt">{{ m.items[0].name }}</span>
                <span v-if="m.items[0].badge" class="nav-badge">{{ m.items[0].badge > 99 ? '99+' : m.items[0].badge }}</span>
              </a>
              <div v-else class="grp">
                <button type="button" class="grp-hd" :class="{ open: isGroupOpen(m.key), 'has-on': isGroupActive(m) }"
                  :aria-expanded="isGroupOpen(m.key)" @click="toggleGroup(m.key)">
                  <el-icon :size="16" class="nav-ic"><component :is="m.icon" /></el-icon>
                  <span class="grp-title">{{ m.title }}</span>
                  <span v-if="m.badge && !isGroupOpen(m.key)" class="nav-badge">{{ m.badge > 99 ? '99+' : m.badge }}</span>
                  <el-icon :size="13" class="grp-arrow"><ArrowDown /></el-icon>
                </button>
                <div v-show="isGroupOpen(m.key)" class="grp-items">
                  <a v-for="it in m.items" :key="it.path" class="sub-item" :class="{ on: it.path === activeMenu }"
                    :href="it.path" :title="it.desc || it.name" :aria-current="it.path === activeMenu ? 'page' : undefined"
                    @click.prevent="onMenu(it.path)">
                    <el-icon :size="14" class="sub-ic"><component :is="it.icon" /></el-icon>
                    <span class="sub-name">{{ it.name }}</span>
                    <span v-if="it.badge" class="nav-badge">{{ it.badge > 99 ? '99+' : it.badge }}</span>
                  </a>
                </div>
              </div>
            </template>
          </template>

          <!-- 收起态：图标 + 悬停弹出子菜单（单功能模块点击直达） -->
          <template v-else>
            <template v-for="m in navGroups" :key="m.key">
              <el-tooltip v-if="m.single" :content="m.items[0].name" placement="right">
                <button type="button" class="mini-grp" :class="{ 'has-on': m.items[0].path === activeMenu }"
                  :aria-label="m.items[0].name" @click="onMenu(m.items[0].path)">
                  <el-icon :size="18"><component :is="m.items[0].icon" /></el-icon>
                  <i v-if="m.items[0].badge" class="mini-dot" />
                </button>
              </el-tooltip>
              <el-popover v-else placement="right-start" trigger="hover"
                :show-after="60" :hide-after="120" :offset="8" :width="208" popper-class="side-flyout">
                <template #reference>
                  <button type="button" class="mini-grp" :class="{ 'has-on': isGroupActive(m) }"
                    :aria-label="m.title" @click="onMenu(m.items[0].path)">
                    <el-icon :size="18"><component :is="m.icon" /></el-icon>
                    <i v-if="m.badge" class="mini-dot" />
                  </button>
                </template>
                <div class="fly-hd">{{ m.title }}</div>
                <a v-for="it in m.items" :key="it.path" class="fly-item" :class="{ on: it.path === activeMenu }"
                  :href="it.path" @click.prevent="onMenu(it.path)">
                  <el-icon :size="15"><component :is="it.icon" /></el-icon>
                  <span class="fly-name">{{ it.name }}</span>
                  <span v-if="it.badge" class="fly-badge">{{ it.badge > 99 ? '99+' : it.badge }}</span>
                </a>
              </el-popover>
            </template>
          </template>
        </nav>
      </el-scrollbar>

      <!-- 左下角：当前账号，点开为个人菜单 -->
      <el-dropdown trigger="click" :placement="collapsed ? 'right-end' : 'top-start'" class="me-wrap" @command="onCommand">
        <button type="button" class="me" :class="{ mini: collapsed }" :title="`${store.user?.name || ''} · ${roleText}`">
          <span class="avatar">{{ initial }}</span>
          <span v-if="!collapsed" class="me-text">
            <span class="me-name">{{ store.user?.name }}</span>
            <span class="me-role">{{ roleText }}</span>
          </span>
          <el-icon v-if="!collapsed" class="caret"><MoreFilled /></el-icon>
        </button>
        <template #dropdown>
          <div class="me-card">
            <span class="avatar lg">{{ initial }}</span>
            <div class="card-main">
              <div class="card-name">{{ store.user?.name }}</div>
              <div class="card-line">账号 {{ store.user?.username }}<template v-if="store.user?.manager_name"> · 直属上级 {{ store.user.manager_name }}</template></div>
              <div class="card-tags">
                <el-tag v-for="r in store.user?.role_names || []" :key="r" size="small" effect="plain">{{ r }}</el-tag>
                <el-tag v-if="store.user?.frozen" size="small" type="danger">{{ t('app.frozenTag') }}</el-tag>
              </div>
            </div>
          </div>
          <el-dropdown-menu>
            <el-dropdown-item command="password" divided :icon="Lock">{{ t('personal.password') }}</el-dropdown-item>
            <el-dropdown-item v-if="canDelegate" command="delegates" :icon="Switch">{{ t('personal.delegates') }}</el-dropdown-item>
            <el-dropdown-item command="mobile" :icon="Iphone">切换到手机版</el-dropdown-item>
            <!-- 同一浏览器可同时登录多个账号：每个浏览器页签各用一个账号 -->
            <el-dropdown-item command="switch" divided :icon="Avatar">切换账号</el-dropdown-item>
            <el-dropdown-item command="newtab" :icon="CirclePlus">新页签登录其他账号</el-dropdown-item>
            <el-dropdown-item command="logout" divided :icon="SwitchButton">退出登录</el-dropdown-item>
          </el-dropdown-menu>
        </template>
      </el-dropdown>
    </aside>

    <section class="content">
      <header class="topbar">
        <el-tooltip :content="collapsed ? t('app.expandMenu') : t('app.collapseMenu')">
          <button type="button" class="fold" :aria-label="collapsed ? t('app.expandMenu') : t('app.collapseMenu')" @click="setCollapsed(!collapsed)">
            <el-icon :size="17"><component :is="collapsed ? 'Expand' : 'Fold'" /></el-icon>
          </button>
        </el-tooltip>

        <TabBar :group-of="groupOf" :title-of="tabTitleOf" />

        <div class="top-tools">
          <el-tag v-if="store.user?.clearance_only" type="warning">离职待清零 · 仅处理本人未结事项</el-tag>
          <el-tag v-if="store.user?.frozen" type="danger" effect="dark" size="small" class="frozen-pill">{{ t('app.frozenTag') }}</el-tag>

          <el-input v-model="lookup" class="top-lookup" size="small" :placeholder="t('app.searchPlaceholder')" clearable @keyup.enter="doLookup">
            <template #prefix><el-icon><Search /></el-icon></template>
            <template #suffix>
              <el-tooltip :content="t('app.scanTip')">
                <el-icon class="cam" @click.stop="onMenu('/scan')"><Camera /></el-icon>
              </el-tooltip>
            </template>
          </el-input>

          <el-tooltip :content="t('app.scanTip')">
            <button type="button" class="top-btn scan-only" :aria-label="t('menu.scan.name')" @click="onMenu('/scan')">
              <el-icon :size="17"><Camera /></el-icon>
            </button>
          </el-tooltip>

          <el-tooltip :content="t('menu.todos.name')">
            <el-badge :value="todoCount" :hidden="!todoCount" :max="99" class="bell">
              <button type="button" class="top-btn" :aria-label="t('menu.todos.name')" @click="onMenu('/todos')">
                <el-icon :size="17"><Bell /></el-icon>
              </button>
            </el-badge>
          </el-tooltip>

          <el-dropdown trigger="click" placement="bottom-end" @command="setLocale">
            <button type="button" class="lang-btn" :title="t('app.language')" :aria-label="t('app.language')">
              <svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.7" aria-hidden="true">
                <circle cx="12" cy="12" r="9.2" />
                <path d="M2.8 12h18.4M12 2.8a14.5 14.5 0 0 1 0 18.4M12 2.8a14.5 14.5 0 0 0 0 18.4" />
              </svg>
              <span>{{ t('app.localeShort') }}</span>
            </button>
            <template #dropdown>
              <el-dropdown-menu>
                <el-dropdown-item v-for="loc in SUPPORTED_LOCALES" :key="loc.code" :command="loc.code"
                  :class="{ 'locale-active': locale === loc.code }">
                  <span>{{ loc.label }}</span>
                </el-dropdown-item>
              </el-dropdown-menu>
            </template>
          </el-dropdown>
        </div>
      </header>

      <main class="main" :class="{ 'main-fixed': route.meta.fixedLayout }">
        <!-- 页签缓存：切换页签不重新加载，页面内容保留；关闭或刷新页签时释放（见 pageOf） -->
        <router-view v-slot="{ Component, route: r }">
          <transition name="page">
            <keep-alive :include="cached">
              <component :is="pageOf(Component, tabKeyOf(r))" :key="pageName(tabKeyOf(r))" />
            </keep-alive>
          </transition>
        </router-view>
      </main>
    </section>
  </div>
</template>

<script setup>
import { computed, defineComponent, h, markRaw, onMounted, onUnmounted, provide, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { Avatar, CirclePlus, Iphone, Lock, Switch, SwitchButton } from '@element-plus/icons-vue'
import { api } from '../api'
import { SUPPORTED_LOCALES, locale, setLocale, t } from '../i18n'
import { store, setUser, logout } from '../store'
import { loadDicts } from '../utils'
import { PERSONAL, menuOf, moduleBadge, moduleOf, visibleModules } from '../nav'
import { isApprover } from '../modules'
import { tabs, findTab, visitTab, restoreTabs, resetTabs, tabKeyOf } from '../tabs'
import TabBar from './TabBar.vue'

const route = useRoute()
const router = useRouter()
const todoCount = computed(() => (store.counts.tasks || 0) + (store.counts.notices || 0))

// 本机偏好（侧栏收起状态 + 展开的菜单分组）
const PREF_KEY = 'rmlm_pc_nav'
function readPref() { try { return JSON.parse(localStorage.getItem(PREF_KEY) || '{}') || {} } catch { return {} } }
function writePref(patch) {
  try { localStorage.setItem(PREF_KEY, JSON.stringify({ ...readPref(), ...patch })) } catch { /* ignore */ }
}
const pref = readPref()
const collapsed = ref(!!pref.collapsed)
function setCollapsed(v) {
  collapsed.value = v
  writePref({ collapsed: v })
}

// ================================================================ 导航菜单（深色通栏二级树）

const modules = computed(() => visibleModules())
const currentKey = computed(() => tabKeyOf(route))
const activeMenu = computed(() => menuOf(currentKey.value))
const homeLabel = computed(() => t('menu.home.name'))

/** 左侧分组菜单：首页单独置顶，其余子项按模块分组折叠展示；只剩 1 个可见功能的模块标记为 single，直接平铺 */
const navGroups = computed(() => modules.value
  .map(m => {
    const items = m.items.filter(it => it.path !== '/')
    return { ...m, items, badge: moduleBadge(items), single: items.length === 1 }
  })
  .filter(m => m.items.length))

/** 代理审核只对有审核职责的账号有意义（审核人、直属上级、被委托代理人、系统管理员） */
const canDelegate = computed(() => isApprover())

const initialOpen = Array.isArray(pref.openGroups) ? pref.openGroups : ['work', 'use']
const openGroups = reactive(Object.fromEntries(initialOpen.map(k => [k, true])))

const isGroupOpen = key => !!openGroups[key]
const isGroupActive = m => m.items.some(it => it.path === activeMenu.value)
function toggleGroup(key) {
  openGroups[key] = !openGroups[key]
  writePref({ openGroups: Object.keys(openGroups).filter(k => openGroups[k]) })
}

/** 切换路由时自动展开所属分组（首页不强制展开其他分组；平铺的单功能模块无须展开） */
watch([activeMenu, navGroups], () => {
  if (activeMenu.value === '/') return
  const g = navGroups.value.find(m => !m.single && m.items.some(it => it.path === activeMenu.value))
  if (g && !openGroups[g.key]) {
    openGroups[g.key] = true
    writePref({ openGroups: Object.keys(openGroups).filter(k => openGroups[k]) })
  }
}, { immediate: true })

/** 路径 -> 多语言名称映射（供页签栏同步切换语言） */
const menuTitleMap = computed(() => {
  const m = { '/password': t('personal.password'), '/delegates': t('personal.delegates') }
  for (const mod of modules.value) {
    for (const it of mod.items) m[it.path] = it.name
  }
  return m
})
const tabTitleOf = tab => menuTitleMap.value[tab.key] || ''

/** 页签悬停提示「模块 / 页面」 */
const groupOf = key => moduleOf(key, modules.value)?.title || (PERSONAL[key] ? '个人设置' : '')

const roleText = computed(() => {
  if (store.user?.clearance_only) return '仅限本人清零'
  const r = store.user?.role_names || []
  return r.length > 1 ? `${r[0]} 等 ${r.length} 个角色` : (r[0] || '')
})
const initial = computed(() => (store.user?.name || '?').trim().slice(-2))

// ================================================================ 扫码查找

/** 顶栏查找：物料码 / 申请号直接打开详情；ERP 单据号、仓储条码、库位码到扫码页列出结果 */
const lookup = ref('')
async function doLookup() {
  const code = lookup.value.trim()
  if (!code) return onMenu('/scan')
  let r
  try { r = await api.get(`/api/scan/${encodeURIComponent(code)}`) } catch { return }
  lookup.value = ''
  if (r.kind === 'line') router.push(`/line/${r.line_id}`)
  else if (r.kind === 'req') router.push(`/req/${r.req_id}`)
  else router.push({ path: '/scan', query: { code } })
}

// ================================================================ 页签

/** F5 恢复页签时只留还存在的电脑版页面 */
restoreTabs(store.user?.id, t => {
  const r = router.resolve(t.fullPath)
  return r.matched[0]?.path === '/' && !!r.meta.title && tabKeyOf(r) === t.key
})
watch(() => route.fullPath, () => {
  // 离开电脑版框架（打印标签、手机版、登录页）时不记页签
  if (route.matched[0]?.path === '/') {
    visitTab({ key: tabKeyOf(route), fullPath: route.fullPath, reuseOnQuery: route.meta.reuseOnQuery })
  }
}, { immediate: true })
// 切换页面时顺带更新待办数（侧栏、铃铛上的数字；首页与待办页自身会刷新，跳过重复请求）
watch(() => route.path, p => {
  if (p !== '/' && p !== '/todos') refreshCounts()
})

/** 菜单：已打开的功能切回上次的地址（保留页面内的参数和内容），未打开的新开页签 */
function onMenu(path) {
  router.push(findTab(path)?.fullPath ?? path)
}

/**
 * 每个页签一个缓存实例：按「页签#版本」包一层具名组件交给 keep-alive。
 * 刷新、按新地址重开时版本变化，旧实例随 include 变化释放。
 */
const pageName = key => `${key}#${findTab(key)?.ver ?? 0}`
const wrappers = new Map()
function pageOf(vnode, key) {
  if (!vnode) return undefined
  const name = pageName(key)
  let w = wrappers.get(name)
  if (!w) {
    const type = vnode.type
    w = markRaw(defineComponent({ name, setup: () => () => h(type) }))
    wrappers.set(name, w)
  }
  return w
}
/** 各页面切回时自行重新取数（见 useRefresh），页面实例本身都缓存，保留筛选条件和填了一半的内容 */
const cached = ref([])
watch([() => tabs.list.map(x => pageName(x.key)).join('|'), () => route.path], () => {
  const names = tabs.list.map(x => pageName(x.key))
  cached.value = names
  for (const name of wrappers.keys()) if (!names.includes(name)) wrappers.delete(name)
}, { immediate: true, flush: 'post' })

// ================================================================ 个人菜单

function toMobile() { sessionStorage.removeItem('rmlm_pc'); sessionStorage.setItem('rmlm_mobile', '1'); router.push('/m') }
function onCommand(cmd) {
  if (cmd === 'password') onMenu('/password')
  else if (cmd === 'delegates') onMenu('/delegates')
  else if (cmd === 'mobile') toMobile()
  else if (cmd === 'switch') router.push('/login?switch=1') // 本页签换账号；原账号仍保持登录，其他页签照常用
  else if (cmd === 'newtab') window.open('/login?switch=1', '_blank', 'noopener')
  else if (cmd === 'logout') { resetTabs(); logout() }
}

let timer
let countsPending = null
async function refreshCounts() {
  if (countsPending) return countsPending
  countsPending = api.get('/api/todos/count', { silent: true })
    .then(c => { store.counts = c })
    .catch(() => { /* 401 已跳登录 */ })
    .finally(() => { countsPending = null })
  return countsPending
}
provide('refreshTodoCounts', refreshCounts)
async function refresh() {
  try {
    const [me] = await Promise.all([
      api.get('/api/auth/me', { silent: true }),
      refreshCounts()
    ])
    setUser(me)
  } catch { /* 401 已跳登录 */ }
}
// 窗口变窄时自动收起侧栏（不改本机偏好）
function onResize() { if (window.innerWidth < 1100) collapsed.value = true }
onMounted(() => {
  sessionStorage.removeItem('rmlm_mobile')
  sessionStorage.setItem('rmlm_pc', '1')
  loadDicts(); refresh(); timer = setInterval(refresh, 60000)
  onResize(); window.addEventListener('resize', onResize)
})
onUnmounted(() => { clearInterval(timer); window.removeEventListener('resize', onResize) })
</script>

<style scoped>
.pc { height: 100vh; display: flex; flex-direction: row; overflow: hidden; background: var(--bg); }

/* ---------------- 左侧：深藏青色通栏导航 */
.side { flex: none; height: 100%; display: flex; flex-direction: column; background: var(--brand-dark);
  color: #b4c6dc; transition: width .2s ease; overflow: hidden; user-select: none; }

.brand { flex: none; height: 60px; display: flex; align-items: center; gap: 11px; padding: 0 16px; color: #fff;
  border-bottom: 1px solid rgba(255, 255, 255, .07); transition: background .15s; }
.brand:hover { background: rgba(255, 255, 255, .03); }
.folded .brand { justify-content: center; padding: 0; }
.logo { width: 32px; height: 32px; flex: none; border-radius: 8px;
  background: linear-gradient(135deg, #2d84ff 0%, #1558c4 100%);
  box-shadow: 0 2px 8px rgba(21, 88, 196, .45); color: #fff;
  display: grid; place-items: center; }
.brand-text { min-width: 0; display: flex; flex-direction: column; line-height: 1.25; }
.brand-title { font-weight: 700; font-size: 15px; color: #fff; white-space: nowrap; letter-spacing: .4px; }
.brand-sub { font-size: 10.5px; color: #7990ac; margin-top: 2px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }

.side-scroll { flex: 1; min-height: 0; }
.nav { padding: 10px 0; display: flex; flex-direction: column; gap: 2px; }
.nav-sep { height: 1px; margin: 6px 14px; background: rgba(255, 255, 255, .07); }
.folded .nav-sep { margin: 6px 12px; }

.nav-home { display: flex; align-items: center; gap: 10px; height: 39px; margin: 1px 8px; padding: 0 11px; border-radius: 8px;
  color: #c0d2e8; font-size: 13.5px; font-weight: 500; text-decoration: none; transition: background .14s, color .14s, box-shadow .14s; }
.folded .nav-home { justify-content: center; height: 40px; padding: 0; }
.nav-home:hover { color: #fff; background: rgba(255, 255, 255, .06); text-decoration: none; }
.nav-home.on { background: linear-gradient(90deg, #1b65d4 0%, #174e9e 100%); color: #fff; font-weight: 600;
  box-shadow: 0 2px 8px rgba(27, 101, 212, .32); }
/* 平铺的单功能模块：与分组标题同高同缩进，右侧可带待办数 */
.nav-direct { height: 38px; color: #a7bdd6; }
.nav-direct .nav-txt { flex: 1; }

.nav-ic { flex: none; opacity: .92; }
.nav-txt { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }

/* 折叠分组 */
.grp { display: flex; flex-direction: column; }
.grp-hd { display: flex; align-items: center; gap: 10px; width: calc(100% - 16px); height: 38px; margin: 2px 8px 0; padding: 0 10px 0 11px;
  border: 0; border-radius: 8px; background: none; color: #9cb3ce; font: inherit; font-size: 13px; font-weight: 600;
  cursor: pointer; text-align: left; transition: background .14s, color .14s; }
.grp-hd:hover { color: #fff; background: rgba(255, 255, 255, .05); }
.grp-hd.has-on { color: #eef5ff; }
.grp-title { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.grp-arrow { flex: none; color: #6e86a3; transition: transform .18s ease; }
.grp-hd.open .grp-arrow { transform: rotate(180deg); color: #9cb3ce; }

.grp-items { display: flex; flex-direction: column; gap: 1px; margin: 2px 0 4px 26px; padding-left: 10px;
  border-left: 1px solid rgba(255, 255, 255, .1); }
.sub-item { display: flex; align-items: center; gap: 8px; height: 35px; margin-right: 8px; padding: 0 10px; border-radius: 7px;
  color: #8ea5c0; font-size: 12.5px; text-decoration: none; transition: background .14s, color .14s, box-shadow .14s; }
.sub-item:hover { color: #fff; background: rgba(255, 255, 255, .06); text-decoration: none; }
.sub-item.on { background: rgba(27, 101, 212, .26); box-shadow: inset 2px 0 0 #3b8bff; color: #fff; font-weight: 600; }
.sub-ic { flex: none; opacity: .85; }
.sub-name { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }

.nav-badge { flex: none; background: #ef4444; color: #fff; font-size: 10.5px; font-weight: 600; line-height: 17px;
  min-width: 17px; text-align: center; padding: 0 5px; border-radius: 9px; }

/* 收起态图标按钮 */
.mini-grp { position: relative; width: calc(100% - 16px); height: 40px; margin: 1px 8px; border: 0; border-radius: 8px;
  background: none; color: #9ab0c9; cursor: pointer; display: grid; place-items: center; transition: background .14s, color .14s; }
.mini-grp:hover { background: rgba(255, 255, 255, .07); color: #fff; }
.mini-grp.has-on { background: #1a4f8b; color: #fff; }
.mini-dot { position: absolute; top: 8px; right: 10px; width: 7px; height: 7px; border-radius: 50%; background: #ef4444; }

/* 左下角：当前账号（深色栏适配） */
.me-wrap { display: block; flex: none; border-top: 1px solid rgba(255, 255, 255, .08); }
.me { display: flex; align-items: center; gap: 10px; width: 100%; padding: 11px 14px; border: 0; background: none; color: #e2ecf8;
  cursor: pointer; font: inherit; text-align: left; transition: background .14s; }
.me:hover { background: rgba(255, 255, 255, .06); }
.me.mini { justify-content: center; padding: 11px 0; }
.avatar { flex: none; width: 32px; height: 32px; border-radius: 50%; background: #2574e8; color: #fff; font-size: 12px; font-weight: 700; display: grid; place-items: center; }
.avatar.lg { width: 40px; height: 40px; font-size: 14px; }
.me-text { flex: 1; min-width: 0; display: flex; flex-direction: column; line-height: 1.3; }
.me-name { font-size: 13px; font-weight: 600; color: #f1f6fc; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.me-role { font-size: 11px; color: #7c93ae; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; margin-top: 1px; }
.caret { flex: none; color: #7c93ae; }
.me-card { display: flex; gap: 12px; padding: 14px 16px 10px; min-width: 260px; max-width: 340px; }
.card-main { min-width: 0; }
.card-name { font-weight: 600; font-size: 14px; color: var(--ink); }
.card-line { font-size: 12px; color: var(--ink2); margin-top: 2px; }
.card-tags { display: flex; flex-wrap: wrap; gap: 4px; margin-top: 8px; }

/* ---------------- 右侧：单行白色顶栏 + 内容区 */
.content { flex: 1; min-width: 0; min-height: 0; display: flex; flex-direction: column; overflow: hidden; }
.topbar { flex: none; height: 48px; display: flex; align-items: center; gap: 8px; padding: 0 14px 0 8px;
  background: #fff; border-bottom: 1px solid var(--line); }
.fold { flex: none; width: 32px; height: 32px; padding: 0; border: 0; border-radius: 6px; background: none; color: #52647a;
  cursor: pointer; display: grid; place-items: center; transition: background .14s, color .14s; }
.fold:hover { background: #eef3f9; color: var(--brand); }

.top-tools { flex: none; display: flex; align-items: center; gap: 6px; margin-left: 4px; }
.frozen-pill { flex: none; }
.top-lookup { width: 214px; }
.top-lookup :deep(.el-input__wrapper) { background: #f3f6fa; box-shadow: inset 0 0 0 1px transparent; border-radius: 16px; padding: 1px 10px; transition: background .15s, box-shadow .15s; }
.top-lookup :deep(.el-input__wrapper:hover) { background: #edf2f8; }
.top-lookup :deep(.el-input__wrapper.is-focus) { background: #fff; box-shadow: inset 0 0 0 1px var(--brand); }
.top-lookup :deep(.el-input__inner) { font-size: 12.5px; color: var(--ink); }
.top-lookup :deep(.el-input__inner::placeholder) { color: #8a9bb0; }
.cam { cursor: pointer; color: #7d90a7; }
.cam:hover { color: var(--brand); }

.top-btn { width: 32px; height: 32px; padding: 0; border: 0; border-radius: 8px; background: none; color: #4e6076;
  cursor: pointer; display: grid; place-items: center; transition: background .14s, color .14s; }
.top-btn:hover { background: #eef3f9; color: var(--brand); }
.scan-only { display: none; }
.bell :deep(.el-badge__content) { top: 4px; right: 6px; border: 0; }

.lang-btn { display: inline-flex; align-items: center; gap: 5px; height: 30px; padding: 0 10px; border: 1px solid #e2e8f0;
  border-radius: 15px; background: #fff; color: #334155; font: inherit; font-size: 12.5px; font-weight: 500;
  cursor: pointer; transition: border-color .14s, color .14s, background .14s; }
.lang-btn:hover { border-color: #b5cef2; color: var(--brand); background: #f5f9ff; }

.main { flex: 1; min-height: 0; overflow: auto; padding: 16px 20px 24px; }
.main.main-fixed { overflow: hidden; display: flex; flex-direction: column; padding: 14px 20px 14px; }

@media (max-width: 1280px) {
  .top-lookup { width: 168px; }
}
@media (max-width: 1024px) {
  .top-lookup { display: none; }
  .scan-only { display: grid; }
}
</style>

<style>
/* 页面切换过渡（无退场阻塞，点击菜单即刻挂载并拉数） */
.page-enter-active { transition: opacity .1s ease; }
.page-enter-from { opacity: 0; }
.page-leave-active { display: none; }

/* 收起态侧栏弹出菜单 */
.side-flyout.el-popover.el-popper { padding: 6px !important; border-radius: 10px; background: #0f2138;
  border: 1px solid rgba(255, 255, 255, .1); box-shadow: 0 12px 28px rgba(7, 17, 31, .35); }
.side-flyout .fly-hd { padding: 6px 10px 8px; font-size: 12px; font-weight: 600; color: #7e96b3;
  border-bottom: 1px solid rgba(255, 255, 255, .08); margin-bottom: 4px; }
.side-flyout .fly-item { display: flex; align-items: center; gap: 8px; padding: 8px 10px; border-radius: 6px;
  color: #b8cae0; font-size: 13px; text-decoration: none; transition: background .12s, color .12s; }
.side-flyout .fly-item:hover { background: rgba(255, 255, 255, .08); color: #fff; }
.side-flyout .fly-item.on { background: #1a4f8b; color: #fff; font-weight: 600; }
.side-flyout .fly-name { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.side-flyout .fly-badge { background: #ef4444; color: #fff; font-size: 10.5px; line-height: 16px; min-width: 16px;
  text-align: center; padding: 0 5px; border-radius: 8px; }

.locale-active { color: var(--brand) !important; font-weight: 600; }
</style>
