import { ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { unbindErpBatch, unbindErpLine } from './apis/requisitions'
import { hasPerm } from './store'
import { closeTab, findTab } from './tabs'

// 申请详情按「当前申请 + 金蝶单据」返回分组。同一张金蝶单可能还绑定了其他申请。
export function unbindableIds(doc) {
  if (!hasPerm('issue:unbind')) return []
  const allowed = new Set(doc.unbindable_line_ids)
  return doc.items.filter(item => !item.signed && item.can_unbind && allowed.has(item.line_id))
    .map(item => item.line_id)
}

export function useIssueUnbind(refresh, onUnbound) {
  const route = useRoute()
  const router = useRouter()
  const unbinding = ref(false)

  function unbindLine(line) {
    if (line.signed || !(line.can_unbind ?? line.actions?.unbind)) return
    return submit([line.id], `确认撤销未签收领用行 ${line.code} 的绑定？`)
  }

  function unbindDoc(req, doc) {
    const ids = unbindableIds(doc)
    return submit(ids, `确认撤销申请 ${req.no} 下，金蝶单据 ${doc.no} 的 ${ids.length} 行未签收绑定？已签收行和其他申请不受影响。`)
  }

  async function submit(ids, message) {
    if (unbinding.value || !ids.length || !hasPerm('issue:unbind')) return
    const origin = route.fullPath
    unbinding.value = true
    try {
      const reply = await ElMessageBox.prompt(message, '撤销绑定', {
        type: 'warning', confirmButtonText: '确认撤销', inputPlaceholder: '选填：撤销原因'
      }).catch(() => null)
      if (!reply || route.fullPath !== origin) return
      const reason = reply.value?.trim() || ''
      const result = ids.length === 1
        ? await unbindErpLine(ids[0], reason)
        : await unbindErpBatch(ids, reason)
      const reqId = result.req_id || result.items?.[0]?.req_id
      ElMessage.success(`已撤销 ${ids.length} 行绑定`)
      onUnbound?.()

      // 撤销后原领用行被删除，不能再打开其缓存的详情。
      const detailPath = findTab('/line/:id')?.fullPath.split('?')[0]
      if (ids.some(id => detailPath === `/line/${id}`)) closeTab('/line/:id', '')
      if (route.fullPath !== origin) return
      const mobile = route.path.startsWith('/m/')
      const onLine = route.path.startsWith(mobile ? '/m/line/' : '/line/')
      if (reqId && !mobile && hasPerm('issue:view')) {
        const target = `/issue?req=${reqId}`
        return onLine ? router.replace(target) : router.push(target)
      }
      if (onLine) return router.replace((mobile ? '/m' : '') + (reqId ? `/req/${reqId}` : '/ledger'))
      return refresh?.()
    } finally {
      unbinding.value = false
    }
  }

  return { unbinding, unbindLine, unbindDoc }
}
