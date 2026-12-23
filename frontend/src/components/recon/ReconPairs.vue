<script setup>
import { computed } from 'vue'
import { isIssue, materialColor, qtyDiff, qtySum, sourceLabel } from '../../utils/reconCompare.js'
import ReconMaterialMark from './ReconMaterialMark.vue'

const props = defineProps({
  row: { type: Object, required: true },
  items: { type: Array, required: true },
  groups: { type: Array, required: true },
  activeIndex: Number,
  compact: Boolean
})
const emit = defineEmits(['select', 'review', 'open-material'])

const columns = [
  { key: 'out_qty', label: '出库' },
  { key: 'bound_qty', label: '绑定', compare: 'out_qty' },
  { key: 'consumed_qty', label: '耗用', sep: true },
  { key: 'reg_return_qty', label: '登记退库', compare: 'allocated_qty' },
  { key: 'balance_qty', label: '结存' }
]
const different = delta => delta != null && delta !== '0'
const display = value => value == null || value === '' ? '—' : value

function amounts(qty, allocated) {
  return { qty, allocated, delta: qtyDiff(qty, allocated) }
}

// 同料出库行在后端已合并。按原始物料索引挂回退库分录，保留原对象供详情弹窗定位。
const pairs = computed(() => {
  const byIndex = new Map(props.items.map(({ index }) => [index, []]))
  for (const doc of props.groups) {
    for (const line of doc.lines) byIndex.get(line.index)?.push({ doc, line })
  }
  return props.items.map(({ material, index }) => {
    const linked = byIndex.get(index)
    // 历史快照可能缺对应退库单头。仍展示原始分录，不借用同号单据打开详情。
    if (linked.length < material.in_refs?.length) {
      const seen = new Set(linked.map(({ line }) => line.ref))
      for (const ref of material.in_refs) {
        if (!seen.has(ref)) linked.push({ line: { material, index, ref } })
      }
    }
    const lines = props.compact
      ? [amounts(material.in_qty, material.allocated_qty)]
      : linked.map(({ doc, line }) => ({
          doc, line, ref: line.ref, ...amounts(line.ref.qty, line.ref.allocated_qty)
        }))
    if (!lines.length) lines.push({})
    return { material, index, count: linked.length, lines }
  })
})

// 按筛选后的物料汇总一次，不能累加 rowspan 对应的出库量或跨单退库原行量。
const summary = computed(() => {
  const materials = props.items.map(item => item.material)
  const units = new Set(materials.map(m => m.unit?.trim()))
  const unit = units.size === 1 ? materials[0].unit?.trim() : null
  const sum = key => unit ? qtySum(materials.map(m => m[key])) : null
  return {
    unit,
    partial: materials.length < props.row.materials?.length,
    values: columns.map(({ key }) => sum(key)),
    ...amounts(sum('in_qty'), sum('allocated_qty')),
    count: pairs.value.reduce((n, pair) => n + pair.count, 0),
    issues: materials.filter(isIssue).length
  }
})

function openLine(entry, trigger) {
  emit('select', entry.line.index)
  emit('open-material', { row: props.row, doc: entry.doc, line: entry.line, trigger })
}
</script>

<template>
  <div class="pairs" @click.stop>
    <div v-if="!pairs.length" class="note">当前筛选条件下暂无物料</div>
    <template v-else>
      <div class="pairs-scroll" role="region" aria-label="物料与退库分录逐行对照" tabindex="0">
        <table>
          <thead>
            <tr class="bands">
              <th colspan="4" scope="colgroup">金蝶出库与领用绑定</th>
              <th colspan="3" scope="colgroup">中台台账</th>
              <th colspan="4" scope="colgroup">金蝶退库与本单核销</th>
              <th scope="col">物料核对</th>
            </tr>
            <tr>
              <th scope="col" class="left">物料名称 / 编码</th>
              <th scope="col" class="left">出库行</th>
              <th v-for="col in columns" :key="col.key" scope="col" :class="{ sep: col.sep }">{{ col.label }}</th>
              <th scope="col" class="left sep">{{ compact ? '退库行数' : '退库单 / 行' }}</th>
              <th scope="col">计入本单</th>
              <th scope="col">本单核销</th>
              <th scope="col">退库差额</th>
              <th scope="col" class="left sep">核对结论</th>
            </tr>
          </thead>
          <tbody v-for="{ material: m, index, count, lines } in pairs" :key="index"
            :data-material-index="index" :class="{ active: index === activeIndex }"
            :style="{ '--track': materialColor(index) }"
            @click="emit('select', index)">
            <tr v-for="(entry, i) in lines" :key="i">
              <template v-if="i === 0">
                <td :rowspan="lines.length" class="identity left">
                  <div class="material">
                    <ReconMaterialMark :index="index" :active="index === activeIndex" />
                    <div>
                      <button type="button" class="name" title="逐料复核" @click.stop="emit('review', index)">
                        {{ m.material_name || m.material_code || '未填写物料名称' }}
                      </button>
                      <small><code>{{ m.material_code || '—' }}</code> · {{ m.unit || '单位未填' }}</small>
                    </div>
                  </div>
                </td>
                <td :rowspan="lines.length" class="left out-lines" data-label="出库行">
                  <button type="button" class="select-line" :aria-pressed="index === activeIndex"
                    :aria-label="'选中物料 ' + (m.material_name || m.material_code || index + 1)"
                    @click.stop="emit('select', index)">
                    <template v-if="m.out_line_nos?.length">{{ m.out_line_nos.map(n => '#' + n).join('、') }}</template>
                    <span v-else-if="m.in_out_doc === false" class="danger">无对应出库</span>
                    <template v-else>—</template>
                    <small v-if="m.out_line_nos?.length > 1">同料合计</small>
                  </button>
                </td>
                <td v-for="col in columns" :key="col.key" :rowspan="lines.length" :data-label="col.label"
                  :class="{ sep: col.sep, mismatch: col.compare && different(qtyDiff(m[col.key], m[col.compare])) }">
                  {{ display(m[col.key]) }}
                </td>
              </template>
              <td class="left sep returns">
                <template v-if="compact">退库 {{ count }} 行</template>
                <template v-else-if="entry.ref">
                  <button v-if="entry.doc" type="button" class="bill" aria-haspopup="dialog"
                    @click.stop="openLine(entry, $event.currentTarget)">
                    <code>{{ entry.doc.doc_no || entry.ref.doc_no || '退库单' }}</code>
                    <span>退 {{ display(entry.ref.line_no) }}</span>
                  </button>
                  <span v-else>{{ entry.ref.doc_no || '退库单' }} 退库行 {{ display(entry.ref.line_no) }} · 单头缺失</span>
                  <small :class="{ danger: entry.ref.src_matched === false || entry.ref.erp_approved === false }">
                    <template v-if="entry.ref.erp_approved === false">未审/作废 · </template>
                    {{ sourceLabel(m, entry.ref) }}
                    <template v-if="entry.ref.src_matched === false || different(qtyDiff(entry.ref.doc_line_qty, entry.qty))">
                      · 原行量 {{ display(entry.ref.doc_line_qty) }}
                    </template>
                  </small>
                </template>
                <small v-else>无关联退库行</small>
              </td>
              <td data-label="计入本单">{{ display(entry.qty) }}</td>
              <td data-label="本单核销">{{ display(entry.allocated) }}</td>
              <td data-label="退库差额" :class="{ mismatch: different(entry.delta) }">{{ display(entry.delta) }}</td>
              <td v-if="i === 0" :rowspan="lines.length" class="left sep result">
                <span class="status" :class="{ issue: isIssue(m), matched: m.status === 'MATCHED' }">
                  {{ m.status_name || m.status || '—' }}
                </span>
              </td>
            </tr>
          </tbody>
          <tfoot>
            <tr>
              <td class="left identity" colspan="2">
                {{ summary.partial ? '筛选小计' : '本单合计' }} · {{ items.length }} 种
                <template v-if="summary.unit">（{{ summary.unit }}）</template>
              </td>
              <td v-for="(col, i) in columns" :key="col.key" :data-label="col.label" :class="{ sep: col.sep }">
                {{ display(summary.values[i]) }}
              </td>
              <td class="left sep returns">退库 {{ summary.count }} 行</td>
              <td data-label="计入本单">{{ display(summary.qty) }}</td>
              <td data-label="本单核销">{{ display(summary.allocated) }}</td>
              <td data-label="退库差额">{{ display(summary.delta) }}</td>
              <td class="left sep result">{{ summary.issues }} 种异常</td>
            </tr>
          </tfoot>
        </table>
      </div>
      <div class="note">
        <span v-if="summary.partial">仅统计筛选后的 {{ items.length }} / {{ row.materials.length }} 种物料。</span>
        <span v-if="!summary.unit">单位不同或缺失，数量不合计。</span>
        退库差额 = 计入本单 − 本单核销。点击物料名逐料复核。<template v-if="!compact">点击退库单号查看分录。</template>
      </div>
    </template>
  </div>
</template>

<style scoped>
.pairs { container-type: inline-size; min-width: 0; color: var(--ink); font-size: 13px; line-height: 1.5; }
.pairs-scroll { overflow: auto; border: 1px solid var(--line); border-radius: 7px; }
table { border-spacing: 0; width: 100%; text-align: right; font-variant-numeric: tabular-nums; }
th, td { padding: 9px 11px; vertical-align: middle; white-space: nowrap; border-bottom: 1px solid var(--line); }
th { background: #f5f8fc; font-size: 12px; font-weight: 600; color: #48617d; }
.left { text-align: left; }
.sep { border-left: 1px solid #dce5f0; }
.bands th { padding-block: 7px; text-align: center; font-size: 13px; letter-spacing: .03em; }
.bands th:nth-child(1) { background: #edf5ff; color: #145bbf; }
.bands th:nth-child(2) { background: #e8f7f3; color: #087567; }
.bands th:nth-child(3) { background: #f2effc; color: #6046ac; }
.bands th:nth-child(4) { background: #eef2f7; color: #465c78; }
tbody { cursor: pointer; }
tbody:hover td { background: #f2f7ff; }
tbody.active td { background: color-mix(in srgb, var(--track) 8%, var(--surface)); }
tbody.active .identity { box-shadow: inset 3px 0 var(--track); }
.identity, .returns, .out-lines, .result { white-space: normal; overflow-wrap: anywhere; }
.identity { width: 17%; min-width: 120px; background: #fcfdff; }
.material { display: flex; align-items: center; gap: 7px; }
.material > div { min-width: 0; }
.returns { width: 18%; min-width: 144px; }
.out-lines { max-width: 115px; }
.result { min-width: 86px; }
tbody td.mismatch { background: #fff3e7; color: #ac4108; font-weight: 600; }
.status { display: inline-block; padding: 2px 7px; font-size: 12px; color: #23559b; background: #e8f2ff; border-radius: 5px; }
.status.matched { color: #09695b; background: #eaf7f4; }
.status.issue { color: #a83f04; background: #ffebda; }
button { padding: 0; color: var(--brand); cursor: pointer; border: 0; background: none; font: inherit; text-align: left; overflow-wrap: anywhere; }
button:hover { color: var(--brand); text-decoration: underline; }
button:focus-visible { outline: 2px solid var(--brand); outline-offset: 2px; }
.name { font-size: 14px; font-weight: 600; color: #223f61; }
.select-line { color: #425a75; }
.bill { display: inline-flex; gap: 5px; align-items: center; max-width: 100%; }
.bill span { flex: none; border: 1px solid #dbe5f1; border-radius: 5px; padding: 0 4px; color: #537094; background: #f8fafd; font-size: 12px; }
code { font-family: Consolas, Menlo, monospace; }
small { display: block; color: var(--ink2); font-size: 12px; }
.danger { color: var(--bad); }
tfoot td { background: #f5f8fc; color: #274664; font-weight: 600; border-bottom: 0; }
.note { margin-top: 7px; color: #516681; font-size: 12px; }
.note span { font-weight: 600; }
@container (max-width: 1200px) {
  th, td { padding: 7px 6px; }
  .identity, .returns { width: auto; }
}
@container (max-width: 890px) {
  table, tbody, tfoot { display: block; }
  thead { display: none; }
  tr { display: grid; grid-template-columns: repeat(6, minmax(0, 1fr)); border-bottom: 1px solid var(--line); }
  td { grid-column: span 2; padding: 6px 9px; white-space: normal; overflow-wrap: anywhere; text-align: left; border: 0; }
  td[data-label]::before { display: block; content: attr(data-label); font-size: 12px; color: var(--ink2); font-weight: 400; }
  .identity, .returns, .result, .out-lines { min-width: 0; max-width: none; }
  .identity { grid-column: span 4; }
  .result { grid-column: 5 / -1; grid-row: 1; text-align: right; align-self: center; }
  .sep { border-left: 0; }
  .returns { grid-column: 1 / -1; border-top: 1px solid var(--line); color: #66509f; }
  .returns small { display: inline; margin-left: 6px; }
  tfoot td:nth-child(2), tfoot td:nth-child(3) { grid-column: span 3; }
}
</style>
