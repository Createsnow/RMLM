<template>
  <div class="materials-pane" v-loading="loading">
    <header class="material-heading">
      <div class="material-title">
        <h1>物料详情</h1>
        <template v-if="row">
          <span class="scope-id">
            {{ orphan ? '孤立退库单' : '出库单' }}
            <router-link v-if="hasPerm('erp:view')" :to="erpLink(row.erp_doc_no)">{{ row.erp_doc_no }} ↗</router-link>
            <code v-else>{{ row.erp_doc_no }}</code>
          </span>
          <span class="scope-id">{{ row.projects.join('、') || '—' }}</span>
        </template>
      </div>
      <router-link class="go-back" :to="backTo">← 返回对账</router-link>
    </header>
    <el-result v-if="!row && !loading" icon="warning" :title="failed ? '加载单据失败' : '找不到对应单据或当前账号无权查看'">
      <template #extra v-if="failed">
        <el-button type="primary" @click="load(recordId)">重试</el-button>
      </template>
    </el-result>

    <template v-if="row">
      <section class="md-block">
        <div v-if="!orphan" class="doc-picks">
          <span>查看范围</span>
          <button type="button" class="doc-pick" :aria-pressed="scope === 'all'" @click="pick('all')">全部出库物料</button>
          <button v-for="doc in groups" :key="doc.doc_id" type="button" class="doc-pick"
            :aria-pressed="currentBill === doc" @click="pick(doc.doc_id)">
            退库单 <code>{{ doc.doc_no }}</code>
          </button>
          <button v-if="unlinked.length && groups.length" type="button" class="doc-pick"
            :aria-pressed="scope === 'unlinked'" @click="pick('unlinked')">未关联退库单</button>
        </div>
        <div v-if="currentBill" class="bill-summary">
          <strong>本次退库</strong>
          <span>{{ currentBill.doc_date }}</span>
          <el-tag :type="linkTagType(currentBill.link_status)" effect="plain" size="small">{{ currentBill.link_status_name }}</el-tag>
          <div class="bill-totals">
            <span>退库量 <b>{{ currentBill.qty }}</b></span>
            <span>已核销 <b>{{ currentBill.allocated_qty }}</b></span>
            <span>待核销 <b :class="{ 'qty-warn': +currentBill.unallocated_qty > 0 }">{{ currentBill.unallocated_qty }}</b></span>
          </div>
        </div>
        <div v-else-if="items.length" class="bill-summary">
          <strong>{{ scope === 'all' ? '出库物料汇总' : '未关联退库单的物料' }}</strong><span>共 {{ items.length }} 种</span>
        </div>
        <div v-if="items.length" ref="pickList" class="md-scroll pick-list">
          <table class="md-table pick-table">
            <thead>
              <tr>
                <th v-if="currentBill">退库行</th><th>物料编码</th><th>物料名称</th><th>规格</th><th>单位</th>
                <template v-if="currentBill">
                  <th v-if="showOriginal" class="num">原单行量</th>
                  <th class="num">{{ orphan ? '退库量' : '本单退库量' }}</th>
                  <th class="num">{{ allocatedLabel }}</th><th>行源单号</th>
                </template>
                <template v-else>
                  <th v-for="[key, label] in qtyColumns" :key="key" class="num">{{ label }}</th>
                  <th class="right">核对结论</th>
                </template>
              </tr>
            </thead>
            <tbody>
              <tr v-for="item in items" :key="item.ref?.line_no ?? item.index"
                :class="{ chosen: active === item }" @click="pick(scope, item)">
                <td v-if="item.ref" data-k="退库行">#{{ item.ref.line_no }}</td>
                <td data-k="物料编码">
                  <button type="button" class="md-link" :aria-pressed="active === item" @click.stop="pick(scope, item)">
                    <code>{{ item.material.material_code || '未填写' }}</code>
                  </button>
                </td>
                <td data-k="物料名称">{{ item.material.material_name }}</td>
                <td data-k="规格" class="md-dim">{{ item.material.spec || '—' }}</td>
                <td data-k="单位">{{ item.material.unit }}</td>
                <template v-if="item.ref">
                  <td v-if="showOriginal" class="num" data-k="原单行量">{{ item.ref.doc_line_qty ?? '—' }}</td>
                  <td class="num" :data-k="orphan ? '退库量' : '本单退库量'">{{ item.ref.qty }}</td>
                  <td class="num" :data-k="allocatedLabel">{{ item.ref.allocated_qty ?? '—' }}</td>
                  <td data-k="行源单号">
                    <code :class="{ 'qty-err': !item.ref.src_matched }">{{ item.ref.src_bill_no || '未填源单号' }}</code>
                  </td>
                </template>
                <template v-else>
                  <td v-for="[key, label] in qtyColumns" :key="key" class="num" :data-k="label">{{ item.material[key] }}</td>
                  <td class="right" data-k="核对结论">
                    <el-tag size="small" effect="plain" :type="checkTagType(item.material.status)">{{ item.material.status_name }}</el-tag>
                  </td>
                </template>
              </tr>
            </tbody>
          </table>
        </div>
        <div v-if="!focused" class="no-ref">
          {{ items.length ? '未找到指定物料行，请重新选择物料' : '当前范围暂无对应物料行' }}
        </div>
      </section>

      <section v-if="focused" class="md-block focus-area" aria-live="polite">
        <div class="focus-head">
          <h2>{{ focused.material_name }}</h2>
          <span class="md-dim"><code>{{ focused.material_code }}</code>　{{ focused.spec }}</span>
          <el-tag size="small" :type="checkTagType(focused.status)">{{ focused.status_name }}</el-tag>
          <span v-if="!orphan && !focused.in_out_doc" class="qty-err">不在出库单内</span>
          <div class="focus-links">
            <span v-if="!orphan">出库单汇总（{{ focused.unit }}）</span>
            <el-button v-if="action" type="primary" size="small" @click="router.push(action.to)">{{ action.label }}</el-button>
          </div>
        </div>
        <div v-if="!orphan" class="focus-numbers">
          <div v-for="[key, label] in qtyColumns" :key="key">
            <span>{{ label }}</span>
            <b :class="{
              'qty-warn': key === 'in_qty' && focused.status === 'UNALLOCATED',
              'qty-err': key === 'out_minus_in' && +focused.out_minus_in < 0
            }">{{ focused[key] }}</b>
            <small v-if="key === 'out_qty' && focused.out_line_nos.length">出库行 {{ focused.out_line_nos.map(n => '#' + n).join('、') }}</small>
            <small v-if="key === 'consumed_qty' && +focused.loss_qty">含损耗 {{ focused.loss_qty }}</small>
            <small v-if="key === 'reg_return_qty' && +focused.reg_return_qty">
              良品 {{ focused.reg_good_return_qty || 0 }} · 报废 {{ focused.reg_scrap_return_qty || 0 }}
            </small>
            <small v-if="key === 'in_qty'">{{ focused.in_refs.length ? '共 ' + focused.in_refs.length + ' 行' : '无关联退库单' }}</small>
          </div>
        </div>
        <div v-else class="orphan-alert">这张退库单没有对应的出库单，无法核对出库量与中台结存。</div>
      </section>

      <div v-if="focused" class="md-bottom">
        <section class="md-block">
          <div class="focus-head"><h3>关联退库记录</h3><span class="md-dim">{{ related.length }} 行</span></div>
          <div v-if="related.length" class="md-scroll">
            <table class="md-table refs-table">
              <thead>
                <tr>
                  <th>退库单号</th><th>退库行</th><th>日期</th>
                  <th class="num">退库量</th><th class="num">{{ allocatedLabel }}</th><th class="right">单据结论</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="{ ref, doc } in related" :key="ref.doc_id + '-' + ref.line_no" :class="{ 'ref-current': ref === active.ref }">
                  <td data-k="退库单号">
                    <router-link v-if="hasPerm('erp:view')" :to="erpLink(ref.doc_no)"><code>{{ ref.doc_no }}</code></router-link>
                    <code v-else>{{ ref.doc_no }}</code>
                  </td>
                  <td data-k="退库行">#{{ ref.line_no }}</td>
                  <td data-k="日期">{{ ref.doc_date || doc?.doc_date || '—' }}</td>
                  <td data-k="退库量" class="num">{{ ref.qty }} {{ focused.unit }}</td>
                  <td :data-k="allocatedLabel" class="num">{{ ref.allocated_qty ?? '—' }} {{ focused.unit }}</td>
                  <td data-k="单据结论" class="right">
                    <el-tag v-if="doc" size="small" effect="plain" :type="linkTagType(doc.link_status)">{{ doc.link_status_name }}</el-tag>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
          <div v-else class="no-ref">该物料暂无关联退库单</div>
        </section>
        <section class="md-block">
          <div class="focus-head"><h3>单据溯源</h3></div>
          <dl class="source-info">
            <dt>出库单</dt>
            <dd>
              <span v-if="orphan">无对应出库单</span>
              <router-link v-else-if="hasPerm('erp:view')" :to="erpLink(row.erp_doc_no)">{{ row.erp_doc_no }} ↗</router-link>
              <span v-else>{{ row.erp_doc_no }}</span>
            </dd>
            <template v-if="row.req_nos.length">
              <dt>领料申请</dt>
              <dd>
                <template v-for="(no, i) in row.req_nos" :key="no">
                  <router-link v-if="row.req_ids[i]" :to="'/req/' + row.req_ids[i]">{{ no }} ↗</router-link>
                  <span v-else>{{ no }}</span>
                </template>
              </dd>
            </template>
            <template v-if="focused.ledger_line_ids.length">
              <dt>领用台账</dt>
              <dd>
                <router-link v-for="(id, i) in focused.ledger_line_ids" :key="id" :to="'/line/' + id">
                  {{ focused.ledger_codes?.[i] || '领用行 #' + id }} ↗
                </router-link>
              </dd>
            </template>
            <dt>项目</dt><dd>{{ row.projects.join('、') || '—' }}</dd>
            <dt>领用人</dt><dd>{{ row.applicants.join('、') || '—' }}</dd>
            <dt>领料对账员</dt><dd>{{ row.handlers.join('、') || '待认领' }}</dd>
          </dl>
        </section>
      </div>
    </template>
  </div>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api } from '../api'
import { hasPerm } from '../store'
import { findTab } from '../tabs'
import { businessId } from '../todoLink'
import {
  buildReturnGroups, checkTagType, linkTagType, materialKey, materialLocation, unlinkedMaterials
} from '../utils/reconMaterials'

const route = useRoute()
const router = useRouter()
const backTo = computed(() => findTab('/recon')?.fullPath || '/recon')
const row = ref(null)
const loading = ref(false)
const failed = ref(false)
const recordId = computed(() => route.name === 'recon-materials' && hasPerm('recon:view') ? businessId(route.params.id) : null)
let requestSeq = 0

// 同一页签可跨主单复用。只在进入页签或变更对账记录时读取，不随物料切换重复计算全量对账。
async function load(id) {
  const seq = ++requestSeq
  row.value = null
  failed.value = false
  loading.value = !!id
  if (!id) return
  try {
    const res = await api.get(`/api/recon/docs?record_id=${id}&skip_sync=true`)
    if (seq !== requestSeq) return
    const records = Array.isArray(res) ? res : res.items
    row.value = records.find(r => r.id === id) || null
  } catch {
    if (seq === requestSeq) failed.value = true
  } finally {
    if (seq === requestSeq) loading.value = false
  }
}
watch(recordId, load, { immediate: true })

const orphan = computed(() => row.value?.doc_type === 'TL')
const allocatedLabel = computed(() => orphan.value ? '已核销' : '核销到本单')
const groups = computed(() => buildReturnGroups(row.value))
const unlinked = computed(() => unlinkedMaterials(row.value))
const scope = computed(() => route.query.scope ?? (orphan.value ? String(row.value.erp_doc_id) : 'all'))
const currentBill = computed(() => groups.value.find(d => String(d.doc_id) === scope.value))
const items = computed(() => {
  if (currentBill.value) return currentBill.value.lines
  if (!row.value || orphan.value) return []
  if (scope.value === 'unlinked') return unlinked.value
  if (scope.value === 'all') return row.value.materials.map((material, index) => ({ material, index }))
  return []
})
const showOriginal = computed(() => items.value.some(({ ref }) =>
  ref?.doc_line_qty != null && ref.doc_line_qty !== ref.qty
))
const active = computed(() => {
  const { material, line } = route.query
  if (material === undefined && line === undefined) return items.value[0]
  return items.value.find(item => materialKey(item.material, item.index) === material &&
    (item.ref ? String(item.ref.line_no) === line : line === undefined))
})
const focused = computed(() => active.value?.material)
const related = computed(() => {
  const byId = new Map(groups.value.map(d => [d.doc_id, d]))
  return (focused.value?.in_refs || []).map(ref => ({ ref, doc: byId.get(ref.doc_id) }))
})
const qtyColumns = [
  ['out_qty', '出库量'], ['consumed_qty', '中台耗用'], ['reg_return_qty', '登记退库'],
  ['in_qty', '退库单合计'], ['out_minus_in', '出库−退库'], ['balance_qty', '中台结存']
]

const pickList = ref(null)
watch(items, () => {
  const list = pickList.value
  if (!list) return
  const target = list.querySelector('.chosen')
  const header = list.querySelector('thead')
  list.scrollTop = target ? target.offsetTop - header.offsetHeight : 0
}, { flush: 'post' })

function pick(scope, item) {
  router.replace(materialLocation(recordId.value, scope, item))
}

const erpLink = q => ({ path: '/erp', query: { q } })
const action = computed(() => {
  const mat = focused.value
  const doc = row.value
  if (!mat || !doc) return null
  if (mat.status === 'UNBOUND' && hasPerm('issue:view')) {
    return { label: '去出库配单', to: { path: '/issue', query: { view: 'unbound', q: doc.erp_doc_no } } }
  }
  if (['RETURN_NO_DOC', 'UNALLOCATED'].includes(mat.status) && hasPerm('disposal:view')) {
    const query = orphan.value && doc.erp_doc_id ? { doc: doc.erp_doc_id } : { view: 'pending' }
    return { label: '去退库核销', to: { path: '/returns', query } }
  }
  if ((mat.status === 'ERP_INVALID' || !mat.ledger_line_ids.length) && hasPerm('erp:view')) {
    return { label: '查金蝶单', to: erpLink(doc.erp_doc_no) }
  }
  return null
})
</script>

<style scoped>
.materials-pane { container-type: inline-size; min-height: 220px; overflow-wrap: anywhere; font-size: 13px; font-variant-numeric: tabular-nums; }
.materials-pane code { font-family: Consolas, Menlo, monospace; font-size: 13px; }
.material-heading, .material-title, .doc-picks, .focus-head, .focus-links, .bill-summary, .bill-totals { display: flex; flex-wrap: wrap; align-items: center; gap: 12px; }
.material-heading { justify-content: space-between; margin-bottom: 14px; }
.material-title h1 { margin: 0; font-size: 20px; line-height: 30px; color: #182b45; }
.scope-id { border-left: 1px solid #d4dfec; padding-left: 12px; color: #52647a; }
.go-back { padding: 6px 12px; border: 1px solid #d8e3f0; background: #fff; color: #355578; font-size: 13px; border-radius: 6px; }
.md-link { background: none; color: var(--brand); padding: 0; border: none; font: inherit; }
.md-link:hover { text-decoration: underline; }
.go-back:hover { color: var(--brand); border-color: #a4c5f8; }
.md-block { background: white; border: 1px solid var(--line); border-radius: 9px; overflow: hidden; min-width: 0; }
.doc-picks { padding: 12px 18px; border-bottom: 1px solid var(--line-soft); color: #667790; gap: 6px; }
.doc-picks > span { margin-right: 5px; }
.doc-pick { border: 1px solid transparent; background: #fff; padding: 6px 11px; font-size: 13px; color: #3c516b; border-radius: 6px; }
.doc-pick:hover { color: var(--brand); background: #f6f9fd; }
.doc-pick[aria-pressed=true] { border-color: #c6daf8; color: var(--brand); background: #edf5ff; font-weight: 600; }
.bill-summary, .focus-head { padding: 13px 18px; color: #64748b; }
.bill-summary strong, .focus-head h3 { font-size: 15px; color: #1c314c; font-weight: 600; margin: 0; }
.bill-totals { gap: 26px; margin-left: auto; font-size: 12.5px; }
.bill-totals b { font-size: 16px; color: #192e4a; font-weight: 600; margin-left: 5px; }
.qty-warn, .bill-totals .qty-warn, .focus-numbers .qty-warn { color: #b35b00; }
.qty-err, .focus-numbers .qty-err { color: #bd402b; }
.md-scroll { overflow: auto; }
.pick-list { position: relative; max-height: 40vh; }
.pick-list thead { position: sticky; top: 0; z-index: 1; }
.md-table { width: 100%; border-collapse: collapse; color: #233a55; text-align: left; line-height: 1.5; }
.md-table th, .md-table td { padding: 11px 12px; vertical-align: middle; border-top: 1px solid #edf1f7; white-space: normal; }
.md-table :is(th, td):first-child { padding-left: 18px; }
.md-table :is(th, td):last-child { padding-right: 18px; }
.md-table th { color: #50647e; font-size: 12.5px; background: #f7f9fc; font-weight: 500; padding-block: 8px; }
.md-table .num, .md-table .right { text-align: right; }
.md-table .num { font-variant-numeric: tabular-nums; }
.md-table td.num { font-size: 14px; font-weight: 500; }
.md-table .md-link { font-size: 13px; }
.md-table .md-link[aria-pressed=true] { font-weight: 600; }
.md-table th, .md-table td.num, .md-table td code { white-space: nowrap; }
.md-table td { min-width: 62px; }
.md-table td.md-dim { min-width: 100px; max-width: 280px; }
.source-info dd { display: grid; gap: 6px; }
button { cursor: pointer; font-family: inherit; }
.md-dim { color: #62758d; }
.pick-table tbody tr { cursor: pointer; }
.pick-table tbody tr:hover { background: #f7faff; }
.md-table tbody .chosen, .pick-table tbody .chosen:hover, .md-table tbody .ref-current { background-color: #eef5ff; }
.md-table tbody .chosen td:first-child, .md-table tbody .ref-current td:first-child { box-shadow: inset 3px 0 var(--brand); }
.focus-area, .md-bottom { margin-top: 14px; }
.focus-head h2 { color: #182b45; font-size: 17px; font-weight: 600; margin: 0; }
.focus-links { margin-left: auto; font-size: 12px; }
.focus-numbers { display: grid; grid-template-columns: repeat(6, minmax(0, 1fr)); padding: 16px 0 18px; border-top: 1px solid #edf2f9; }
.focus-numbers > div { min-width: 0; padding: 0 18px; border-left: 1px solid var(--line); display: grid; align-content: start; gap: 4px; color: #61748c; font-size: 12.5px; }
.focus-numbers > div:first-child { border: 0; }
.focus-numbers b { color: #1b304c; font-size: 21px; font-weight: 600; }
.focus-numbers small { font-size: 12px; }
.no-ref, .orphan-alert { padding: 16px 18px; color: #5b6b80; border-top: 1px solid #edf1f8; }
.orphan-alert { color: #9e3b30; background: #fff5f1; }
.md-bottom { display: grid; grid-template-columns: minmax(0,2.1fr) minmax(280px,1fr); gap: 14px; align-items: stretch; }
.source-info { display: grid; grid-template-columns: 100px minmax(0, 1fr); border-top: 1px solid #eff2f8; margin: 0; padding: 14px 18px 18px; gap: 10px; }
.source-info dt, .source-info dd { margin: 0; line-height: 1.35; }
.source-info dt { color: #61748c; }

@container (max-width: 1050px) {
  .md-bottom { grid-template-columns: 1fr; }
  .md-table :is(th, td) { padding-inline: 9px; }
  .focus-numbers > div { padding-inline: 12px; }
  .source-info { grid-template-columns: 88px minmax(0, 1fr) 88px minmax(0, 1fr); }
}

@container (max-width: 860px) {
  .md-table td code { white-space: normal; }
  .md-table td, .md-table td.md-dim { min-width: 0; max-width: none; }
  .md-table, .md-table tbody { display: block; }
  .md-table thead { display: none; }
  .md-table tbody tr { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 10px; padding: 13px 14px; border-top: 1px solid var(--line); }
  .md-table tbody tr td[data-k] { display: block; padding: 0; border: none; white-space: normal; text-align: left; overflow-wrap: anywhere; box-shadow: none !important; }
  .md-table tbody tr.chosen, .md-table tbody tr.ref-current { box-shadow: inset 3px 0 var(--brand); }
  .md-table td[data-k]:before { content: attr(data-k); display: block; color: #61748c; font-size: 12px; margin-bottom: 2px; }
  .focus-numbers { grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 16px 0; }
  .focus-numbers > div:nth-child(4) { border: 0; }
  .focus-numbers b { font-size: 18px; }
  .focus-head, .bill-summary, .doc-picks { padding-inline: 14px; }
  .focus-links, .bill-totals { gap: 14px; flex-wrap: wrap; }
}

@container (max-width: 620px) {
  .material-heading { position: relative; padding-inline: 8px; }
  .material-title { gap: 7px; }
  .material-title h1 { width: 100%; font-size: 18px; }
  .material-title .scope-id:first-of-type { border: none; padding: 0; }
  .go-back { position: absolute; right: 8px; top: 0; }
  .doc-picks { display: grid; grid-template-columns: 1fr 1fr; gap: 4px; padding: 9px; }
  .doc-picks > span { display: none; }
  .doc-pick { padding: 6px 4px; overflow-wrap: anywhere; }
  .bill-totals, .focus-links { margin-left: 0; flex-basis: 100%; justify-content: space-between; }
  .focus-head { gap: 8px; }
  .focus-head h2 { font-size: 16px; }
  .bill-summary strong, .focus-head h3 { font-size: 14px; }
  .source-info { grid-template-columns: 90px minmax(0, 1fr); }
  .md-table td, .materials-pane code, .md-table td.num { font-size: 12px; }
  .md-table tbody tr { gap: 8px; }
  .focus-numbers > div { padding-inline: 9px; }
  .focus-numbers small { font-size: 11.5px; }
}

@container (max-width: 355px) {
  .md-table tbody tr { grid-template-columns: 1fr 1fr; }
  .bill-totals { gap: 7px; }
  .material-title .scope-id { font-size: 12px; }
}
</style>
