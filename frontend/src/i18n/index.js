/**
 * 轻量多语言模块（简中 zh-CN / English en-US / Tiếng Việt vi-VN），
 * 支持运行时无刷新切换并同步切换 Element Plus 组件语言包。
 */
import { computed, ref } from 'vue'
import elEn from 'element-plus/es/locale/lang/en'
import elVi from 'element-plus/es/locale/lang/vi'
import elZhCn from 'element-plus/es/locale/lang/zh-cn'
import enUS from './locales/en-US.json'
import viVN from './locales/vi-VN.json'
import zhCN from './locales/zh-CN.json'

export const SUPPORTED_LOCALES = [
  { code: 'zh-CN', label: '简体中文' },
  { code: 'en-US', label: 'English' },
  { code: 'vi-VN', label: 'Tiếng Việt' }
]

const MESSAGES = { 'zh-CN': zhCN, 'en-US': enUS, 'vi-VN': viVN }
const EL_LOCALES = { 'zh-CN': elZhCn, 'en-US': elEn, 'vi-VN': elVi }
const STORAGE_KEY = 'rmlm_locale'

// 企业微信中的应用会话名固定为中文，不随网页语言切换。
export const wecomAppName = zhCN['app.brand']

function initialLocale() {
  try {
    const saved = localStorage.getItem(STORAGE_KEY)
    if (saved && MESSAGES[saved]) return saved
  } catch { /* ignore storage restrictions */ }
  return 'zh-CN'
}

export const locale = ref(initialLocale())
export const elementLocale = computed(() => EL_LOCALES[locale.value] || elZhCn)

export function setLocale(code) {
  if (!MESSAGES[code]) return
  locale.value = code
  try {
    localStorage.setItem(STORAGE_KEY, code)
  } catch { /* ignore */ }
}

export function t(key, params = null) {
  const dict = MESSAGES[locale.value] || zhCN
  let text = dict[key] ?? zhCN[key] ?? key
  if (params) {
    for (const [k, v] of Object.entries(params)) {
      text = text.replaceAll(`{${k}}`, String(v))
    }
  }
  return text
}

export default {
  install(app) {
    app.config.globalProperties.$t = t
  }
}
