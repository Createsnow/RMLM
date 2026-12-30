import { computed, ref, watch } from 'vue'

export function useApprovalQueue(get, isAdmin) {
  const showAll = ref(false)
  const managing = computed(() => isAdmin() && showAll.value)
  const loading = ref(false)
  const reqs = ref([])
  const lineReqs = ref([])
  const reviewedReqs = ref([])
  let version = 0

  async function load() {
    const current = ++version
    const all = managing.value
    loading.value = true
    try {
      const [pending, extensions, history] = await Promise.all([
        get(all ? '/api/requisitions?scope=manage' : '/api/requisitions?scope=approve'),
        get(all ? '/api/line-requests?scope=manage' : '/api/line-requests'),
        get('/api/requisitions?scope=approved_by_me')
      ])
      if (current !== version) return
      reqs.value = all ? pending : pending.filter(row => row.can_approve)
      lineReqs.value = all ? extensions : extensions.filter(row => row.can_approve)
      reviewedReqs.value = history
    } finally {
      if (current === version) loading.value = false
    }
  }

  // 切换范围或失去管理岗时立即移除旧列表，慢请求不能把全部待审单带回个人视图。
  watch(managing, all => {
    if (!all) showAll.value = false
    reqs.value = []
    lineReqs.value = []
    return load()
  }, { flush: 'sync' })

  return { showAll, loading, reqs, lineReqs, reviewedReqs, load }
}
