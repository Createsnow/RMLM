<template>
  <div>
    <div v-if="!mobile || isAdmin()" class="page-head">
      <div v-if="!mobile" class="head-title">
        <h2>领用审核</h2>
        <span class="sub">{{ $t(isAdmin() ? 'approval.adminHint' : 'approval.hint') }}</span>
      </div>
      <div class="head-actions">
        <el-switch
          v-if="isAdmin()" v-model="showAll" size="small"
          :active-text="$t('approval.showAll')" :aria-label="$t('approval.showAll')"
        />
        <el-button size="small" :loading="loading" @click="load">
          <el-icon v-if="!loading"><Refresh /></el-icon>刷新
        </el-button>
      </div>
    </div>

    <el-tabs v-model="tab" class="page-tabs">
      <el-tab-pane name="reqs">
        <template #label>
          <span class="tab-lbl">领料申请 <span class="tab-cnt" :class="{ active: reqs.length }">{{ reqs.length }}</span></span>
        </template>

        <!-- PC 表格 -->
        <div v-if="!mobile" class="table-card" v-loading="loading">
          <el-table :data="reqs" row-key="id" empty-text="当前没有待审核的领料申请" style="cursor: pointer" @row-click="onReqRowClick">
            <el-table-column type="expand">
              <template #default="{ row }">
                <div class="expand-wrap">
                  <div class="expand-title">
                    <span>申请物料明细（{{ row.items.length }} 项）</span>
                    <span class="muted">预计归还日：{{ row.expected_return }}</span>
                  </div>
                  <el-table :data="row.items" size="small" border>
                    <el-table-column label="物料编码" width="150">
                      <template #default="{ row: it }"><span class="mono">{{ it.material_code }}</span></template>
                    </el-table-column>
                    <el-table-column prop="material" label="物料名称" min-width="150" />
                    <el-table-column label="规格型号" min-width="150">
                      <template #default="{ row: it }"><span class="muted">{{ it.spec || '—' }}</span></template>
                    </el-table-column>
                    <el-table-column label="申请数量" width="100" align="right">
                      <template #default="{ row: it }"><b class="num">{{ it.qty }}</b> {{ it.unit }}</template>
                    </el-table-column>
                  </el-table>
                </div>
              </template>
            </el-table-column>
            <el-table-column label="申请号" width="165">
              <template #default="{ row }">
                <div class="cell-stack">
                  <span class="mono cell-main">{{ row.no }}</span>
                  <div v-if="row.long_cycle || row.escalated_to || selfApproval(row)" class="tag-group" style="margin-top: 2px">
                    <el-tag v-if="selfApproval(row)" size="small" type="warning">可自审</el-tag>
                    <el-tag v-if="row.long_cycle" size="small" effect="plain">长周期 {{ row.long_cycle_months }}月</el-tag>
                    <el-tag v-if="row.escalated_to" size="small" type="warning">已升级</el-tag>
                  </div>
                </div>
              </template>
            </el-table-column>
            <el-table-column prop="user" label="申请人" width="88" />
            <el-table-column label="项目" width="145" show-overflow-tooltip>
              <template #default="{ row }">
                <div class="cell-stack">
                  <span class="mono cell-main">{{ row.project }}</span>
                  <span v-if="row.project_name" class="cell-sub">{{ row.project_name }}</span>
                </div>
              </template>
            </el-table-column>
            <el-table-column label="客户代码" width="95">
              <template #default="{ row }"><span class="mono">{{ row.customer_code || '—' }}</span></template>
            </el-table-column>
            <el-table-column label="领料原因" width="115" show-overflow-tooltip>
              <template #default="{ row }">{{ dictName('REASON', row.reason_code) }}</template>
            </el-table-column>
            <el-table-column label="物料汇总" min-width="170">
              <template #default="{ row }">
                <div class="mat-summary">
                  <span class="count-pill">{{ row.items.length }} 项</span>
                  <span v-if="row.items.length" class="mat-first" :title="row.items.map(i => `${i.material}×${i.qty}${i.unit}`).join('，')">
                    {{ row.items[0].material }} × {{ row.items[0].qty }}{{ row.items[0].unit }}
                  </span>
                </div>
              </template>
            </el-table-column>
            <el-table-column prop="remark" label="用途备注" min-width="150" show-overflow-tooltip />
            <el-table-column label="提交时间" width="148">
              <template #default="{ row }"><span class="muted num">{{ row.created_at }}</span></template>
            </el-table-column>
            <el-table-column label="审核操作" :width="isAdmin() ? 245 : 205" fixed="right" align="center">
              <template #default="{ row }">
                <div class="tag-group" @click.stop>
                  <template v-if="row.can_approve">
                    <el-button type="primary" size="small" :loading="busyReqId === row.id" :disabled="busyReqId !== null" @click="decide(row, true)">同意</el-button>
                    <el-button type="danger" plain size="small" :loading="busyReqId === row.id" :disabled="busyReqId !== null" @click="rejectReq(row)">驳回</el-button>
                  </template>
                  <el-button size="small" link @click="$router.push(`${p}/req/${row.id}`)">详情</el-button>
                  <el-button v-if="row.can_delete && isAdmin()" size="small" link type="danger" @click="doDeleteReq(row)">删除</el-button>
                </div>
              </template>
            </el-table-column>
          </el-table>
        </div>

        <!-- 移动端结构化卡片 -->
        <div v-else v-loading="loading">
          <div v-for="r in reqs" :key="r.id" class="m-card" @click="$router.push(`${p}/req/${r.id}`)">
            <div class="m-card-head">
              <span class="mono" style="font-weight: 700">{{ r.no }}</span>
              <div class="tag-group">
                <el-tag v-if="selfApproval(r)" size="small" type="warning">可自审</el-tag>
                <el-tag v-if="r.long_cycle" size="small">长周期 {{ r.long_cycle_months }}月</el-tag>
                <el-tag v-if="r.escalated_to" type="warning" size="small">已升级</el-tag>
              </div>
            </div>
            <div class="m-kv-grid">
              <div class="m-kv"><span class="k">申请人</span><span class="v">{{ r.user }}</span></div>
              <div class="m-kv"><span class="k">项目</span><span class="v mono">{{ r.project }}</span></div>
              <div class="m-kv"><span class="k">原因</span><span class="v">{{ dictName('REASON', r.reason_code) }}</span></div>
              <div class="m-kv"><span class="k">客户代码</span><span class="v mono">{{ r.customer_code || '—' }}</span></div>
              <div class="m-kv full">
                <span class="k">申请物料（{{ r.items.length }} 项）</span>
                <span class="v">{{ r.items.map(i => `${i.material} × ${i.qty}${i.unit}`).join('；') }}</span>
              </div>
              <div v-if="r.remark" class="m-kv full"><span class="k">备注</span><span class="v muted">{{ r.remark }}</span></div>
            </div>
            <div class="m-card-foot">
              <span class="muted">{{ r.created_at }}</span>
              <div class="tag-group" @click.stop>
                <template v-if="r.can_approve">
                  <el-button type="primary" size="small" :loading="busyReqId === r.id" :disabled="busyReqId !== null" @click="decide(r, true)">同意</el-button>
                  <el-button type="danger" plain size="small" :loading="busyReqId === r.id" :disabled="busyReqId !== null" @click="rejectReq(r)">驳回</el-button>
                </template>
                <el-button size="small" @click="$router.push(`${p}/req/${r.id}`)">详情</el-button>
                <el-button v-if="r.can_delete && isAdmin()" size="small" link type="danger" @click="doDeleteReq(r)">删除</el-button>
              </div>
            </div>
          </div>
          <el-empty v-if="!reqs.length" description="没有待审核的领料申请" :image-size="60" />
        </div>
      </el-tab-pane>

      <el-tab-pane name="lineReqs">
        <template #label>
          <span class="tab-lbl">续期 / 改归还日 <span class="tab-cnt" :class="{ active: lineReqs.length }">{{ lineReqs.length }}</span></span>
        </template>

        <TodoFocus v-if="focusedEvent && !loading" label="申请" :found="!!visibleLines.length"
          :target="{ path: route.path, query: { tab: 'lineReqs' } }" />
        <div v-if="!mobile" class="table-card" v-loading="loading">
          <el-table :data="visibleLines" empty-text="当前没有待审核的续期 / 改归还日申请">
            <el-table-column label="申请类型" width="125">
              <template #default="{ row }">
                <el-tag :type="row.etype === 'RENEW' ? 'primary' : 'warning'" size="small" effect="plain">
                  {{ row.etype === 'RENEW' ? '长周期续期' : '改归还日' }}
                </el-tag>
                <div v-if="selfApproval(row)"><el-tag size="small" type="warning">可自审</el-tag></div>
              </template>
            </el-table-column>
            <el-table-column label="物料码" width="145">
              <template #default="{ row }">
                <router-link :to="`${p}/line/${row.line_id}`" class="mono">{{ row.code }}</router-link>
              </template>
            </el-table-column>
            <el-table-column label="当前持有人" min-width="120">
              <template #default="{ row }">
                {{ row.holder }}
                <div v-if="row.operator_id !== row.holder_id" class="muted">提交人 {{ row.operator }}</div>
              </template>
            </el-table-column>
            <el-table-column label="原归还日" width="115">
              <template #default="{ row }"><span class="num">{{ row.due_date }}</span></template>
            </el-table-column>
            <el-table-column label="申请变更" width="145">
              <template #default="{ row }">
                <b class="num" style="color: var(--brand)">
                  {{ row.etype === 'RENEW' ? `续期 ${row.extra.months} 个月` : `改至 ${row.extra.new_date}` }}
                </b>
              </template>
            </el-table-column>
            <el-table-column prop="reason" label="申请原因" min-width="200" show-overflow-tooltip />
            <el-table-column label="审核操作" :width="isAdmin() ? 200 : 155" fixed="right" align="center">
              <template #default="{ row }">
                <template v-if="row.can_approve">
                  <el-button type="primary" size="small" :loading="busyLineId === row.id" :disabled="busyLineId !== null" @click="decideLine(row, true)">同意</el-button>
                  <el-button size="small" type="danger" plain :loading="busyLineId === row.id" :disabled="busyLineId !== null" @click="decideLine(row, false)">驳回</el-button>
                </template>
                <el-button v-else size="small" link @click="$router.push(`${p}/line/${row.line_id}`)">详情</el-button>
                <el-button v-if="isAdmin()" size="small" link type="danger" :loading="busyLineId === row.id" :disabled="busyLineId !== null" @click="doDeleteLineReq(row)">删除</el-button>
              </template>
            </el-table-column>
          </el-table>
        </div>

        <div v-else v-loading="loading">
          <div v-for="e in visibleLines" :key="e.id" class="m-card">
            <div class="m-card-head">
              <router-link :to="`${p}/line/${e.line_id}`" class="mono" style="font-weight: 700">{{ e.code }}</router-link>
              <el-tag :type="e.etype === 'RENEW' ? 'primary' : 'warning'" size="small">
                {{ e.etype === 'RENEW' ? `续期 ${e.extra.months} 个月` : `改至 ${e.extra.new_date}` }}
              </el-tag>
            </div>
            <div class="m-kv-grid">
              <div class="m-kv"><span class="k">当前持有人</span><span class="v">{{ e.holder }}</span></div>
              <div class="m-kv"><span class="k">原归还日</span><span class="v num">{{ e.due_date }}</span></div>
              <div v-if="e.operator_id !== e.holder_id" class="m-kv full"><span class="k">提交人</span><span class="v">{{ e.operator }}</span></div>
              <div class="m-kv full"><span class="k">原因</span><span class="v">{{ e.reason }}</span></div>
            </div>
            <div class="m-card-foot">
              <el-tag v-if="selfApproval(e)" size="small" type="warning">可自审</el-tag>
              <span v-else class="muted">行申请</span>
              <div class="tag-group">
                <template v-if="e.can_approve">
                  <el-button type="primary" size="small" :loading="busyLineId === e.id" :disabled="busyLineId !== null" @click="decideLine(e, true)">同意</el-button>
                  <el-button size="small" type="danger" plain :loading="busyLineId === e.id" :disabled="busyLineId !== null" @click="decideLine(e, false)">驳回</el-button>
                </template>
                <el-button v-else size="small" @click="$router.push(`${p}/line/${e.line_id}`)">详情</el-button>
                <el-button v-if="isAdmin()" size="small" link type="danger" :loading="busyLineId === e.id" :disabled="busyLineId !== null" @click="doDeleteLineReq(e)">删除</el-button>
              </div>
            </div>
          </div>
          <el-empty v-if="!visibleLines.length" description="暂无续期 / 改归还日申请" :image-size="60" />
        </div>
      </el-tab-pane>

      <el-tab-pane name="history">
        <template #label>
          <span class="tab-lbl">我已审核 <span class="tab-cnt">{{ reviewedReqs.length }}</span></span>
        </template>

        <div v-if="!mobile" class="table-card" v-loading="loading">
          <el-table :data="reviewedReqs" row-key="id" empty-text="暂无我已审核的申请记录" style="cursor: pointer" @row-click="onReqRowClick">
            <el-table-column label="申请号" width="165">
              <template #default="{ row }"><span class="mono cell-main">{{ row.no }}</span></template>
            </el-table-column>
            <el-table-column label="审批结果" width="95">
              <template #default="{ row }">
                <el-tag :type="REQ_STATUS[row.status]?.[1] || 'info'" size="small">
                  {{ REQ_STATUS[row.status]?.[0] || row.status }}
                </el-tag>
                <div v-if="row.decided_as === 'SELF_REVIEW'" class="muted">本人自审</div>
              </template>
            </el-table-column>
            <el-table-column prop="user" label="申请人" width="88" />
            <el-table-column label="项目" width="145" show-overflow-tooltip>
              <template #default="{ row }">
                <div class="cell-stack">
                  <span class="mono cell-main">{{ row.project }}</span>
                  <span v-if="row.project_name" class="cell-sub">{{ row.project_name }}</span>
                </div>
              </template>
            </el-table-column>
            <el-table-column label="物料汇总" min-width="175">
              <template #default="{ row }">
                <div class="mat-summary">
                  <span class="count-pill">{{ row.items.length }} 项</span>
                  <span v-if="row.items.length" class="mat-first">
                    {{ row.items[0].material }} × {{ row.items[0].qty }}{{ row.items[0].unit }}
                  </span>
                </div>
              </template>
            </el-table-column>
            <el-table-column label="审批说明" min-width="140" show-overflow-tooltip>
              <template #default="{ row }"><span class="muted">{{ row.decision_note || '—' }}</span></template>
            </el-table-column>
            <el-table-column label="审批时间" width="150">
              <template #default="{ row }"><span class="muted num">{{ row.decided_at || '—' }}</span></template>
            </el-table-column>
            <el-table-column label="操作" :width="isAdmin() ? 130 : 80" fixed="right" align="center">
              <template #default="{ row }">
                <el-button size="small" link type="primary" @click.stop="$router.push(`${p}/req/${row.id}`)">详情</el-button>
                <el-button v-if="row.can_delete && isAdmin()" size="small" link type="danger" @click.stop="doDeleteReq(row)">删除</el-button>
              </template>
            </el-table-column>
          </el-table>
        </div>

        <div v-else v-loading="loading">
          <div v-for="r in reviewedReqs" :key="r.id" class="m-card" @click="$router.push(`${p}/req/${r.id}`)">
            <div class="m-card-head">
              <span class="mono" style="font-weight: 700">{{ r.no }}</span>
              <div class="tag-group">
                <el-tag v-if="r.decided_as === 'SELF_REVIEW'" size="small" type="info">本人自审</el-tag>
                <el-tag :type="REQ_STATUS[r.status]?.[1] || 'info'" size="small">{{ REQ_STATUS[r.status]?.[0] || r.status }}</el-tag>
              </div>
            </div>
            <div class="m-kv-grid">
              <div class="m-kv"><span class="k">申请人</span><span class="v">{{ r.user }}</span></div>
              <div class="m-kv"><span class="k">项目</span><span class="v mono">{{ r.project }}</span></div>
              <div class="m-kv full"><span class="k">物料（{{ r.items.length }} 项）</span><span class="v">{{ r.items.map(i => `${i.material} × ${i.qty}${i.unit}`).join('；') }}</span></div>
            </div>
            <div class="m-card-foot">
              <span class="muted num">{{ r.decided_at || r.created_at }}</span>
              <div class="tag-group" @click.stop>
                <el-button v-if="r.can_delete && isAdmin()" size="small" link type="danger" @click="doDeleteReq(r)">删除</el-button>
                <el-button size="small" link type="primary" @click="$router.push(`${p}/req/${r.id}`)">详情 ›</el-button>
              </div>
            </div>
          </div>
          <el-empty v-if="!reviewedReqs.length" description="暂无已审核记录" :image-size="60" />
        </div>
      </el-tab-pane>
    </el-tabs>
  </div>
</template>

<script setup>
import { computed, inject, ref, watch } from 'vue'
import TodoFocus from '../components/TodoFocus.vue'
import { businessId } from '../todoLink'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { api } from '../api'
import { deleteLineRequest, deleteRequisition, formatCascadeHint } from '../apis/requisitions'
import { isAdmin, store } from '../store'
import { canSelfApprove } from '../reviewIdentity'
import { REQ_STATUS, dictName } from '../utils'
import { useRefresh } from '../useRefresh'
import { useApprovalQueue } from '../useApprovalQueue'

const route = useRoute()
const router = useRouter()
const mobile = computed(() => route.path.startsWith('/m'))
const p = computed(() => mobile.value ? '/m' : '')

const refreshCounts = inject('refreshTodoCounts', () => {})
const eventId = computed(() => businessId(route.query.event))
const tab = ref(eventId.value || route.query.tab === 'lineReqs' ? 'lineReqs' : 'reqs')
watch(eventId, id => { if (id && route.path.endsWith('/approve')) tab.value = 'lineReqs' })
const { showAll, loading, reqs, lineReqs, reviewedReqs, load } = useApprovalQueue(api.get, isAdmin)
const focusedEvent = computed(() => showAll.value ? null : eventId.value)
const visibleLines = computed(() => focusedEvent.value ? lineReqs.value.filter(e => e.id === focusedEvent.value) : lineReqs.value)
const busyReqId = ref(null)
const busyLineId = ref(null)
const selfApproval = row => canSelfApprove(row, store.user?.id)

watch([reqs, lineReqs], ([rList, lList]) => {
  if (!rList.length && lList.length && tab.value === 'reqs') tab.value = 'lineReqs'
})

function onReqRowClick(row, col) {
  if (col?.type === 'expand') return
  router.push(`${p.value}/req/${row.id}`)
}

async function decide(r, approve, note = '') {
  if (!r.can_approve || busyReqId.value !== null) return
  busyReqId.value = r.id
  try {
    await api.post(`/api/requisitions/${r.id}/decide`, { approve, note: note || null })
    refreshCounts()
    ElMessage.success(approve ? '已同意' : '已驳回')
    await load()
  } finally { busyReqId.value = null }
}

async function rejectReq(r) {
  let note = ''
  try {
    const res = await ElMessageBox.prompt('请填写驳回原因（必填）', `驳回申请 ${r.no}`, {
      confirmButtonText: '确认驳回',
      inputPlaceholder: '如：数量过多、项目有误等',
      inputValidator: v => (v || '').trim() ? true : '请填写驳回原因'
    })
    note = res.value
  } catch { return }
  await decide(r, false, note)
}

async function decideLine(e, approve) {
  if (!e.can_approve || busyLineId.value !== null) return
  let note = ''
  if (!approve) {
    try {
      const res = await ElMessageBox.prompt('请填写驳回原因', '驳回', {
        inputValidator: v => (v || '').trim() ? true : '请填写驳回原因'
      })
      note = res.value
    } catch { return }
  }
  busyLineId.value = e.id
  try {
    await api.post(`/api/line-requests/${e.id}/decide`, { approve, note })
    refreshCounts()
    ElMessage.success('已处理')
    await load()
  } finally { busyLineId.value = null }
}

async function doDeleteReq(r) {
  const msg = r.has_lines
    ? `申请「${r.no}」已开单生成领用行。作为系统管理员强制删除将级联清理其全部领用行（含子行）、流转事件、物料码、退库分摊与待办，并释放原金蝶单据绑定与分摊、自动刷新对账（若关联单据已关账请谨慎确认）。删除后无法恢复！`
    : `确认作为系统管理员删除申请「${r.no}」并清理关联待办？删除后无法恢复。`
  try {
    await ElMessageBox.confirm(msg, r.has_lines ? '强制删除已开单申请' : '删除申请', {
      type: 'warning',
      confirmButtonText: '确认删除'
    })
  } catch { return }
  const res = await deleteRequisition(r.id)
  ElMessage.success(`已删除${formatCascadeHint(res)}`)
  await load()
}

async function doDeleteLineReq(e) {
  const label = e.etype === 'RENEW' ? '长周期续期' : '改归还日'
  try {
    await ElMessageBox.confirm(
      `确认作为系统管理员删除物料 ${e.code} 的待审核「${label}」申请并清理关联待办？删除后无法恢复。`,
      '删除延期申请',
      { type: 'warning', confirmButtonText: '确认删除' }
    )
  } catch { return }
  busyLineId.value = e.id
  try {
    await deleteLineRequest(e.id)
    ElMessage.success('已删除延期申请')
    await load()
  } finally { busyLineId.value = null }
}
useRefresh(() => {
  if (eventId.value) tab.value = 'lineReqs'
  return load()
})
</script>

<style scoped>
.tab-lbl { display: inline-flex; align-items: center; gap: 6px; }
.tab-cnt {
  display: inline-flex; align-items: center; justify-content: center;
  min-width: 18px; height: 18px; padding: 0 6px; border-radius: 9px;
  background: #edf2f9; color: var(--ink2); font-size: 11px; font-weight: 700;
}
.tab-cnt.active { background: #fee2e2; color: #c0392b; }
.mat-summary { display: flex; align-items: center; gap: 6px; min-width: 0; }
.mat-first { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-size: 13px; }
</style>
