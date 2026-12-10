import * as ww from '@wecom/jssdk'
import { ElMessage } from 'element-plus'

/** 判断当前页面是否运行在企业微信客户端内置浏览器内。 */
export const inWeCom = () => typeof navigator !== 'undefined' && /wxwork/i.test(navigator.userAgent)

let registeredKey = ''
let configCachePromise = null

export function resetWeComCache() {
  registeredKey = ''
  configCachePromise = null
}

export async function isWeComEnabled(api) {
  if (!configCachePromise) {
    configCachePromise = api
      .get('/api/auth/config', { silent: true, anon: true, skipWeComTodo: true })
      .then(r => !!r?.wecom)
      .catch(() => false)
  }
  return configCachePromise
}

function cleanUrl(url) {
  return String(url || (typeof window !== 'undefined' ? window.location.href : '')).split('#')[0]
}

function errMsgOf(err) {
  if (!err) return ''
  if (typeof err === 'string') return err
  return err.errMsg || err.message || String(err)
}

/** 按当前企业与应用注册 @wecom/jssdk（同时提供企业签名与应用签名）。 */
async function ensureRegistered(api) {
  const initialUrl = cleanUrl()
  const initial = await api.get(
    `/api/wecom/jssdk/signature?url=${encodeURIComponent(initialUrl)}&type=both`,
    { silent: true, skipWeComTodo: true }
  )
  const key = `${initial.corp_id}:${initial.agent_id}`
  if (registeredKey === key) return

  let cachedUrl = initialUrl
  let cachedConfig = initial.config || null
  let cachedAgent = initial.agent || null

  ww.register({
    corpId: initial.corp_id,
    agentId: initial.agent_id,
    jsApiList: ['createTodo', 'viewTodo'],
    async getConfigSignature(url) {
      const target = cleanUrl(url)
      if (cachedConfig && target === cachedUrl) {
        const sig = cachedConfig
        cachedConfig = null
        return sig
      }
      const res = await api.get(
        `/api/wecom/jssdk/signature?url=${encodeURIComponent(target)}&type=config`,
        { silent: true, skipWeComTodo: true }
      )
      return res.config
    },
    async getAgentConfigSignature(url) {
      const target = cleanUrl(url)
      if (cachedAgent && target === cachedUrl) {
        const sig = cachedAgent
        cachedAgent = null
        return sig
      }
      const res = await api.get(
        `/api/wecom/jssdk/signature?url=${encodeURIComponent(target)}&type=agent`,
        { silent: true, skipWeComTodo: true }
      )
      return res.agent
    }
  })
  registeredKey = key
}

/**
 * 唤起企业微信原生「新建待办」面板，确认创建后将 todoId 回传绑定到站内待办。
 * @returns {Promise<{status: string, todoId?: string, error?: string}>}
 */
export async function createWeComTodoDraft(api, draft) {
  if (!inWeCom()) {
    ElMessage.info('请在企业微信客户端内打开，以调起企业微信原生「待办」')
    return { status: 'not_wecom' }
  }
  await ensureRegistered(api)
  const params = {
    content: draft.content,
    attendees: draft.attendees || []
  }
  if (draft.end_time) params.endTime = Number(draft.end_time)

  let res
  try {
    res = await ww.createTodo(params)
  } catch (err) {
    const msg = errMsgOf(err)
    if (/cancel/i.test(msg)) return { status: 'cancelled' }
    if (/no permission/i.test(msg)) {
      ElMessage.warning('无权调起企微「待办」：请确认自建应用已设为全员可见，且企业微信版本 ≥ 5.0.9')
      return { status: 'no_permission', error: msg }
    }
    ElMessage.warning(`未能调起企微待办（${msg || '请稍后重试'}），稍后可在「我的待办」补推`)
    return { status: 'failed', error: msg }
  }

  const todoId = res?.todoId
  if (!todoId) return { status: 'failed', error: res?.errMsg || '未返回 todoId' }

  const bindRes = await api.post(
    '/api/wecom/todos/bind',
    { todo_ids: draft.todo_ids, wecom_todo_id: todoId },
    { silent: true, skipWeComTodo: true }
  )
  return { status: 'created', todoId, pushed: Number(bindRes?.pushed || 0) }
}

/** 拉起企业微信原生待办详情页（仅支持本应用创建的待办）。 */
export async function viewWeComTodo(api, todoId) {
  if (!todoId || !inWeCom()) return
  try {
    await ensureRegistered(api)
    await ww.viewTodo({ todoId })
  } catch (err) {
    const msg = errMsgOf(err)
    if (!/cancel/i.test(msg)) ElMessage.warning(`无法打开企微待办详情：${msg || '请稍后重试'}`)
  }
}

/** 企微内唤起原生待办取消或失败时，兜底改发企微自建应用提醒卡片（按批发送，避免大量 ID 被截断）。 */
async function fallbackWeComTodos(api, todoIds) {
  const ids = [...new Set((todoIds || []).map(Number).filter(n => Number.isInteger(n) && n > 0))]
  if (!ids.length) return 0
  let total = 0
  for (let i = 0; i < ids.length; i += 200) {
    try {
      const res = await api.post('/api/wecom/todos/fallback', { todo_ids: ids.slice(i, i + 200) }, {
        silent: true,
        skipWeComTodo: true
      })
      total += Number(res?.queued || 0)
    } catch {
      // 单批失败不阻塞后续批次
    }
  }
  return total
}

/** 拦截接口响应头 X-WeCom-Todos：在企微客户端内自动按草稿唤起原生待办创建面板；取消/失败立即停止继续弹窗并兜底发企微消息卡片。 */
export async function promptWeComTodosByIds(api, headerVal) {
  if (!headerVal || !inWeCom()) return
  const ids = [...new Set(
    String(headerVal)
      .split(',')
      .map(s => s.trim())
      .filter(s => /^\d+$/.test(s))
  )]
  if (!ids.length) return
  try {
    const queryIds = ids.slice(0, 500)
    const overflowQueryIds = ids.slice(500)
    const data = await api.get(`/api/wecom/todos/drafts?ids=${encodeURIComponent(queryIds.join(','))}`, {
      silent: true,
      skipWeComTodo: true
    })
    const drafts = data?.drafts || []
    const fallbackIds = [...(data?.fallback_todo_ids || []), ...overflowQueryIds]
    if (!drafts.length && !fallbackIds.length) return
    let created = 0
    let pushed = 0
    for (let i = 0; i < drafts.length; i += 1) {
      const draft = drafts[i]
      const r = await createWeComTodoDraft(api, draft)
      if (r.status === 'created') {
        created += 1
        pushed += Number(r.pushed || 0)
      } else {
        for (let j = i; j < drafts.length; j += 1) {
          fallbackIds.push(...(drafts[j].todo_ids || []))
        }
        break
      }
    }
    const queued = fallbackIds.length ? await fallbackWeComTodos(api, fallbackIds) : 0
    if (created > 0 && queued === 0) {
      ElMessage.success(
        pushed > 0
          ? `已同步 ${created} 条待办到企业微信「待办」，并已发送直达处理卡片`
          : `已同步 ${created} 条待办到企业微信「待办」`
      )
    } else if (queued > 0) {
      ElMessage.info('已改用企微消息卡片提醒处理人（也可在单据详情或「我的待办」补推至企微待办）')
    }
  } catch (err) {
    const queued = await fallbackWeComTodos(api, ids)
    const msg = errMsgOf(err)
    if (queued > 0) {
      ElMessage.warning('未能调起企微原生待办，已自动兜底发送企微消息卡片提醒处理人')
    } else if (msg) {
      ElMessage.warning(`站内待办已生成，调起企微待办失败：${msg}`)
    }
  }
}
