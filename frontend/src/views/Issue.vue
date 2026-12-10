<template>
  <div>
    <div class="page-head">
      <h2>出库开单</h2>
      <span class="sub">按岗接单防撞车；金蝶开领料单备注写申请号自动匹配，匹配不上再手工绑定；缺料或有误可退单打回</span>
    </div>

    <div class="card" v-if="ext.length">
      <h3>外部受让待认领（{{ ext.length }}）<span class="muted">受让人不在通讯录；指派到系统账号后由受让人确认，确认前持有人不变</span></h3>
      <el-table :data="ext" size="small">
        <el-table-column label="物料" min-width="160"><template #default="{ row }"><router-link :to="`/line/${row.line.id}`" class="mono">{{ row.line.code }}</router-link> {{ row.line.material }}<div class="muted">结存 {{ row.line.balance }} {{ row.line.unit }} · 持有人 {{ row.line.holder }}</div></template></el-table-column>
        <el-table-column prop="external" label="外部受让人" width="160" />
        <el-table-column prop="reason" label="原因" />
        <el-table-column prop="created_at" label="登记时间" width="160" />
        <el-table-column label="指派到账号" width="290"><template #default="{ row }">
          <div style="display: flex; gap: 6px"><RemoteSelect v-model="assign[row.event_id]" kind="user" :exclude="[row.line.holder_id]" />
          <el-button size="small" type="primary" :disabled="!assign[row.event_id]" @click="doAssign(row)">指派</el-button></div>
        </template></el-table-column>
      </el-table>
    </div>

    <div class="card" v-if="sug.length">
      <h3>自动匹配建议（{{ sug.length }}）</h3>
      <el-table :data="sug" size="small">
        <el-table-column prop="req_no" label="申请号" />
        <el-table-column label="ERP 单据"><template #default="{ row }">{{ row.erp_doc_no }} 第 {{ row.erp_line_no }} 行</template></el-table-column>
        <el-table-column prop="qty" label="ERP 数量" width="100" />
        <el-table-column width="100"><template #default="{ row }"><el-button size="small" type="primary" @click="bind(row.req_item_id, row.erp_line_id)">绑定</el-button></template></el-table-column>
      </el-table>
    </div>

    <div class="card">
      <h3>待开单的申请（已审核）</h3>
      <el-table :data="items" size="small" border empty-text="当前没有待开单的申请">
        <el-table-column label="申请" width="210"><template #default="{ row }">
          <span class="copy-cell">
            <router-link :to="`/req/${row.req.id}`" class="mono">{{ row.req.no }}</router-link>
            <el-button link type="primary" size="small" class="copy-btn" @click="doCopy(row.req.no, '申请号')"><el-icon><CopyDocument /></el-icon></el-button>
          </span>
          <div class="muted copy-cell">
            <span>{{ row.req.user }} ·</span>
            <span class="mono">{{ row.req.project }}</span>
            <el-button v-if="row.req.project" link type="primary" size="small" class="copy-btn" title="复制项目编码" @click="doCopy(row.req.project, '项目编码')"><el-icon><CopyDocument /></el-icon></el-button>
            <span v-if="row.req.customer_code">· 客户 {{ row.req.customer_code }}</span>
          </div>
          <div v-if="row.req.project_name" class="muted">{{ row.req.project_name }}</div>
        </template></el-table-column>
        <el-table-column label="接单状态" width="115"><template #default="{ row }">
          <el-tag v-if="row.req.issue_claimed_by" :type="row.req.issue_claimed_by_id === store.user?.id ? 'success' : 'warning'" size="small">
            {{ row.req.issue_claimed_by }} 处理中
          </el-tag>
          <span v-else class="muted">待接单</span>
        </template></el-table-column>
        <el-table-column label="物料编码" width="150"><template #default="{ row }">
          <span class="copy-cell">
            <span class="mono">{{ row.it.material_code }}</span>
            <el-button v-if="row.it.material_code" link type="primary" size="small" class="copy-btn" title="复制物料编码" @click="doCopy(row.it.material_code, '物料编码')"><el-icon><CopyDocument /></el-icon>复制</el-button>
          </span>
        </template></el-table-column>
        <el-table-column prop="it.material" label="物料名称" min-width="130" />
        <el-table-column label="规格型号" min-width="180"><template #default="{ row }">{{ row.it.spec || '—' }}</template></el-table-column>
        <el-table-column label="申请数量" width="95"><template #default="{ row }">{{ row.it.qty }} {{ row.it.unit }}</template></el-table-column>
        <el-table-column label="操作" width="270"><template #default="{ row }">
          <el-button v-if="row.req.can_claim_issue" size="small" @click="doClaim(row.req)">接单</el-button>
          <el-button v-if="row.req.can_release_issue" size="small" type="warning" plain @click="doRelease(row.req)">释放</el-button>
          <el-button
            v-if="hasPerm('issue:bind')"
            size="small"
            type="primary"
            :disabled="lockedByOther(row.req)"
            @click="openBind(row)"
          >绑定 ERP 单行</el-button>
          <el-button v-if="row.req.can_return_req" size="small" type="danger" plain @click="doReturn(row.req)">退单</el-button>
        </template></el-table-column>
      </el-table>
    </div>

    <div class="card" v-if="unsignedBound.length">
      <h3>已绑定待签收（错绑可撤销绑定）</h3>
      <el-table :data="unsignedBound" size="small">
        <el-table-column label="申请" width="180"><template #default="{ row }">
          <router-link :to="`/req/${row.req.id}`" class="mono">{{ row.req.no }}</router-link>
          <div class="muted">{{ row.req.user }} · {{ row.req.project }}<span v-if="row.req.customer_code"> · 客户 {{ row.req.customer_code }}</span></div>
        </template></el-table-column>
        <el-table-column label="物料"><template #default="{ row }">{{ row.it.material_code }} {{ row.it.material }}</template></el-table-column>
        <el-table-column label="领用行" width="150"><template #default="{ row }">
          <router-link :to="`/line/${row.line.id}`" class="mono">{{ row.line.code }}</router-link>
        </template></el-table-column>
        <el-table-column label="操作" width="120"><template #default="{ row }">
          <el-button v-if="row.line.can_unbind" size="small" type="danger" plain @click="doUnbind(row.line)">撤销绑定</el-button>
        </template></el-table-column>
      </el-table>
    </div>

    <el-dialog v-model="dlg" title="绑定金蝶领料单行" width="560px">
      <div class="muted" style="margin-bottom: 8px">{{ cur?.it.material_code }} {{ cur?.it.material }} · 申请 {{ cur?.it.qty }} {{ cur?.it.unit }}</div>
      <el-table :data="candidates" size="small" highlight-current-row @current-change="r => (pick = r)">
        <el-table-column prop="doc_no" label="单据号" />
        <el-table-column prop="line_no" label="行" width="50" />
        <el-table-column prop="qty" label="数量" width="80" />
        <el-table-column label="金蝶状态" width="110">
          <template #default="{ row }">
            <template v-if="row.erp_doc_status_name">
              {{ row.erp_doc_status_name }}<span v-if="row.erp_cancel_status === 'B'" style="color: #c0392b">（已作废）</span>
            </template>
            <span v-else>{{ row.erp_approved ? '已审核' : '未审核' }}</span>
          </template>
        </el-table-column>
        <el-table-column label="过账" width="60"><template #default="{ row }">{{ row.posted ? '是' : '否' }}</template></el-table-column>
      </el-table>
      <div class="muted" style="margin-top: 8px">只列出同物料、未绑定的领料出库单 / A 转 B 单行（任何金蝶状态均可绑定，金蝶审核生效后使用人方可签收）。ERP 数量与申请不一致时以 ERP 为准，差异进对账。</div>
      <template #footer><el-button type="primary" :disabled="!pick" @click="bind(cur.it.id, pick.id); dlg = false">绑定</el-button></template>
    </el-dialog>
  </div>
</template>

<script setup>
import { computed, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { api } from '../api'
import {
  claimIssueRequisition,
  releaseIssueRequisition,
  returnRequisition,
  unbindErpLine
} from '../apis/requisitions'
import { hasPerm, isAdmin, store } from '../store'
import { copyText } from '../utils'
import RemoteSelect from '../components/RemoteSelect.vue'
import { useRefresh } from '../useRefresh'

const reqs = ref([])
const ext = ref([])
const assign = reactive({})
const sug = ref([])
const docs = ref([])
const dlg = ref(false)
const cur = ref(null)
const pick = ref(null)
const needsBind = x => !x.it.lines.length
const items = computed(() => reqs.value.flatMap(r => r.items.map(it => ({ req: r, it }))).filter(needsBind))
const unsignedBound = computed(() =>
  reqs.value.flatMap(r =>
    r.items.flatMap(it =>
      (it.lines || []).filter(l => !l.signed && l.can_unbind).map(line => ({ req: r, it, line }))
    )
  )
)
const candidates = computed(() => !cur.value ? [] : docs.value.flatMap(d => d.lines.filter(l => !l.bound_line && l.material_code === cur.value.it.material_code)
  .map(l => ({
    ...l, doc_no: d.no, posted: d.posted, erp_approved: d.erp_approved,
    erp_doc_status_name: d.erp_doc_status_name, erp_cancel_status: d.erp_cancel_status
  }))))

function lockedByOther(req) {
  return !!(req.issue_claimed_by_id && req.issue_claimed_by_id !== store.user?.id && !isAdmin())
}

async function doAssign(row) {
  await api.post(`/api/transfers/${row.event_id}/assign?to_user_id=${assign[row.event_id]}`)
  ElMessage.success('已指派，等待受让人确认')
  delete assign[row.event_id]
  ext.value = await api.get('/api/transfers/external')
}
async function load() {
  ext.value = hasPerm('transfer:assign') ? await api.get('/api/transfers/external') : []
  reqs.value = await api.get('/api/requisitions?scope=issue')
  sug.value = await api.get('/api/erp/suggestions')
  docs.value = [...await api.get('/api/erp/docs?doc_type=LL'), ...await api.get('/api/erp/docs?doc_type=AB')]
}
function openBind(row) { cur.value = row; pick.value = null; dlg.value = true }
async function bind(req_item_id, erp_line_id) {
  const l = await api.post('/api/erp/bind', { req_item_id, erp_line_id })
  ElMessage.success(`已生成领用行 ${l.code}，已通知使用人签收`)
  load()
}
async function doClaim(req) {
  await claimIssueRequisition(req.id)
  ElMessage.success(`已接单 ${req.no}`)
  load()
}
async function doRelease(req) {
  await releaseIssueRequisition(req.id)
  ElMessage.success(`已释放 ${req.no}`)
  load()
}
async function doReturn(req) {
  let reason = ''
  try {
    const res = await ElMessageBox.prompt(
      `请填写申请 ${req.no} 的退单原因（如仓库无库存、物料停用、数量或项目有误），退单后将通知申请人修改重提。`,
      '退单打回',
      { confirmButtonText: '确认退单', inputPlaceholder: '必填：退单原因', inputValidator: v => (v || '').trim() ? true : '请填写退单原因' }
    )
    reason = res.value
  } catch { return }
  await returnRequisition(req.id, reason)
  ElMessage.success(`已退单 ${req.no}`)
  load()
}
async function doUnbind(line) {
  let reason = ''
  try {
    const res = await ElMessageBox.prompt(
      `确认撤销未签收领用行 ${line.code} 的开单绑定？`,
      '撤销绑定',
      { confirmButtonText: '确认撤销', inputPlaceholder: '选填：撤销原因' }
    )
    reason = res.value || ''
  } catch { return }
  await unbindErpLine(line.id, reason)
  ElMessage.success(`已撤销 ${line.code} 的开单绑定`)
  load()
}
async function doCopy(val, label) {
  if (!val) return
  const ok = await copyText(val)
  if (ok) ElMessage.success(`已复制${label}：${val}`)
  else ElMessage.warning('复制失败，请手动选中复制')
}
useRefresh(load)
</script>

<style scoped>
.copy-cell { display: inline-flex; align-items: center; gap: 4px; flex-wrap: wrap; }
.copy-btn { padding: 0 2px; height: auto; font-size: 12px; flex: none; }
</style>
