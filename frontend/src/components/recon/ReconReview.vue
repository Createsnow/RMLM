<template>
  <section class="review" aria-label="逐料复核" @click.stop>
    <aside class="rail">
      <div class="spread" aria-live="polite">
        <strong>{{ items.length < row.materials.length ? '异常物料' : '本单物料' }}</strong>
        <span>已看 {{ done }} / {{ items.length }}</span>
      </div>
      <progress aria-label="当前范围已看物料" :value="done" :max="items.length || 1" />
      <div ref="menu" class="menu">
        <button v-for="{ material: mat, index } in items" :key="index" type="button" :data-material-index="index"
          :style="{ '--track': materialColor(index) }"
          :aria-pressed="index === activeIndex" @click="emit('select', index)">
          <span class="name">
            <ReconMaterialMark :index="index" :active="index === activeIndex" />
            <span class="indicator" :class="{ seen: seen.has(index) }" role="img"
              :aria-label="seen.has(index) ? '已看' : '未看'">{{ seen.has(index) ? '✓' : '' }}</span>
            <b>{{ mat.material_name || mat.material_code }}</b>
          </span>
          <span class="spread">
            <code>{{ mat.material_code }}</code>
            <el-tag size="small" :type="checkTagType(mat.status)" :effect="isIssue(mat) ? 'plain' : 'light'">
              {{ mat.status_name }}
            </el-tag>
          </span>
        </button>
      </div>
    </aside>

    <div v-if="material" class="review-body">
      <header class="spread">
        <div aria-live="polite">
          <div class="name">
            <strong>
              <ReconMaterialMark :index="activeIndex" active />
              {{ material.material_name || material.material_code || '未填写物料名称' }}
            </strong>
            <code>{{ material.material_code }}</code>
            <el-tag size="small" :type="checkTagType(material.status)">{{ material.status_name }}</el-tag>
          </div>
          <div class="spec">
            <span v-if="material.spec">{{ material.spec }}</span>
            <span v-if="material.out_line_nos?.length">出库行 {{ material.out_line_nos.map(n => '#' + n).join('、') }}</span>
            <span v-else-if="!material.in_out_doc">未找到同编码出库行</span>
          </div>
        </div>
        <div class="steps">
          <el-button size="small" aria-label="上一种物料" :disabled="items.length < 2" @click="step(-1)">
            <el-icon><ArrowLeft /></el-icon>
          </el-button>
          <span>{{ position + 1 }} / {{ items.length }}</span>
          <el-button size="small" aria-label="下一种物料" :disabled="items.length < 2" @click="step(1)">
            <el-icon><ArrowRight /></el-icon>
          </el-button>
        </div>
      </header>

      <slot />

      <div class="spread return-heading">
        <strong>对应退库分录 · {{ entries.length }} 行<span v-if="material.unit">（{{ material.unit }}）</span></strong>
        <div class="checks">
          <span v-for="[field, label] in checks" :key="field" :class="{ bad: material[field] === false }">
            {{ label }} {{ material[field] == null ? '—' : material[field] ? '✓' : '×' }}
          </span>
        </div>
      </div>
      <div v-if="entries.length" :key="activeIndex" class="returns">
        <table aria-label="对应退库分录">
          <thead>
            <tr>
              <th>退库单 / 行</th><th>日期</th><th>行源单号</th><th>对应关系</th>
              <th class="qty">原行量</th><th class="qty">计入本单</th><th class="qty">本单核销</th><th>核查</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="{ doc, line, issue } in entries" :key="line.ref.doc_id + '-' + line.ref.line_no"
              :class="{ flagged: issue, linked: doc }" @click="doc && openReturn(doc, line, $event)">
              <td>
                <router-link v-if="doc && hasPerm('erp:view')" :to="erpLink(doc.doc_no)" @click.stop>
                  <code>{{ doc.doc_no }}</code> ↗
                </router-link>
                <code v-else>{{ doc?.doc_no || line.ref.doc_no || '退库单' }}</code>
                <button v-if="doc" type="button" class="line-no" aria-haspopup="dialog"
                  :aria-label="'查看 ' + doc.doc_no + ' 第 ' + line.ref.line_no + ' 行物料详情'"
                  @click.stop="openReturn(doc, line, $event)">退 {{ line.ref.line_no }}</button>
                <span v-else>退 {{ line.ref.line_no }}</span>
              </td>
              <td>{{ line.ref.doc_date || doc?.doc_date || '—' }}</td>
              <td data-label="行源单号" :class="{ bad: line.ref.src_matched === false }">
                <router-link v-if="line.ref.src_bill_no && hasPerm('erp:view')" :to="erpLink(line.ref.src_bill_no)" @click.stop>
                  <code>{{ line.ref.src_bill_no }}</code> ↗
                </router-link>
                <code v-else>{{ line.ref.src_bill_no || '未填源单号' }}</code>
              </td>
              <td>{{ sourceLabel(material, line.ref) }}</td>
              <td class="qty" data-label="原行量">{{ line.ref.doc_line_qty ?? '—' }}</td>
              <td class="qty" data-label="计入本单">{{ line.ref.qty ?? '—' }}</td>
              <td class="qty" data-label="本单核销">{{ line.ref.allocated_qty ?? '—' }}</td>
              <td :class="issue ? 'bad' : 'ok'">{{ issue || '一致' }}</td>
            </tr>
          </tbody>
        </table>
      </div>
      <div v-else class="empty">该物料暂无关联退库分录</div>

      <details class="trace">
        <summary>单据溯源</summary>
        <ReconMaterialTrace class="sources" :row="row" :material="material" />
      </details>
      <footer class="spread">
        <div class="actions">
          <router-link v-if="hasPerm('recon:view')" :to="materialPage">查看整单物料 ↗</router-link>
          <router-link v-if="action" :to="action.to">{{ action.label }} ↗</router-link>
        </div>
        <div class="actions">
          <el-button v-if="seen.has(activeIndex)" size="small" @click="emit('mark', activeIndex)">撤销已看</el-button>
          <el-button size="small" type="primary" :disabled="done === items.length" @click="advance">
            {{ advanceLabel }}
          </el-button>
        </div>
      </footer>
      <div class="hint">已看标记仅用于浏览，不影响整单对账与关账。</div>
    </div>
    <div v-else class="empty">当前范围暂无对应物料</div>
  </section>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import { hasPerm } from '../../store'
import { checkTagType, erpLink, materialAction, materialLocation } from '../../utils/reconMaterials'
import { isIssue, materialColor, returnWarning, sourceLabel } from '../../utils/reconCompare'
import ReconMaterialMark from './ReconMaterialMark.vue'
import ReconMaterialTrace from './ReconMaterialTrace.vue'

const props = defineProps({
  row: { type: Object, required: true },
  items: { type: Array, required: true },
  groups: { type: Array, required: true },
  activeIndex: { type: Number, required: true },
  seen: { type: Set, required: true }
})
const emit = defineEmits(['select', 'mark', 'open-material'])
const checks = [['src_ok', '源单'], ['mat_ok', '物料'], ['qty_ok', '数量']]

// 筛选只改变浏览顺序。已看标记、明细定位和分录关联始终使用整单中的原始下标。
const position = computed(() => props.items.findIndex(item => item.index === props.activeIndex))
const material = computed(() => props.items[position.value]?.material)
const done = computed(() => props.items.filter(item => props.seen.has(item.index)).length)
const advanceLabel = computed(() => {
  if (done.value === props.items.length) return '已全部查看'
  if (props.seen.has(props.activeIndex)) return '下一种未看物料'
  return done.value === props.items.length - 1 ? '标记已看' : '标记已看并继续'
})
const action = computed(() => materialAction(props.row, material.value, hasPerm))
const materialPage = computed(() => materialLocation(props.row.id, 'all', props.items[position.value]))

function step(delta) {
  const n = props.items.length
  emit('select', props.items[(position.value + delta + n) % n].index)
}

function advance() {
  if (!props.seen.has(props.activeIndex)) emit('mark', props.activeIndex)
  for (let i = 1; i < props.items.length; i++) {
    const next = props.items[(position.value + i) % props.items.length]
    if (!props.seen.has(next.index)) {
      emit('select', next.index)
      break
    }
  }
}

// 只滚动物料列表，避免切换时带动整张单据所在的页面。
const menu = ref(null)
watch([menu, () => props.activeIndex, () => props.items], () => {
  const list = menu.value
  const current = list?.querySelector('[aria-pressed="true"]')
  if (!current) return
  const bottom = current.offsetTop + current.offsetHeight
  const right = current.offsetLeft + current.offsetWidth
  if (current.offsetTop < list.scrollTop) list.scrollTop = current.offsetTop
  else if (bottom > list.scrollTop + list.clientHeight) list.scrollTop = bottom - list.clientHeight
  if (current.offsetLeft < list.scrollLeft) list.scrollLeft = current.offsetLeft
  else if (right > list.scrollLeft + list.clientWidth) list.scrollLeft = right - list.clientWidth
}, { flush: 'post' })

const entries = computed(() => {
  const rows = props.groups.flatMap(doc => doc.lines
    .filter(line => line.index === props.activeIndex)
    .map(line => ({ doc, line, issue: returnWarning(line.material, line.ref) })))
  // 保留历史记录中缺少单头的分录，不能用同号单据代替原单打开详情。
  const refs = material.value.in_refs || []
  if (rows.length < refs.length) {
    const linked = new Set(rows.map(({ line }) => line.ref))
    for (const ref of refs) {
      if (!linked.has(ref)) rows.push({ line: { ref }, issue: '单头缺失' })
    }
  }
  return rows
})

function openReturn(doc, line, event) {
  const target = event.currentTarget
  if (target.tagName === 'TR' && window.getSelection()?.toString()) return
  const trigger = target.querySelector('.line-no') || target
  emit('open-material', { row: props.row, doc, line, trigger })
}
</script>

<style scoped>
.review {
  container-type: inline-size;
  display: grid;
  grid-template-columns: clamp(210px, 22%, 255px) minmax(0, 1fr);
  gap: 15px;
  padding-top: 12px;
  border-top: 1px solid var(--line);
  color: var(--ink);
  font-size: 13px;
  font-variant-numeric: tabular-nums;
  overflow-wrap: anywhere;
  background: var(--surface);
}
.spread, .name, .steps, .spec, .actions, .checks {
  display: flex; align-items: center; flex-wrap: wrap; gap: 5px 10px;
}
.spread { justify-content: space-between; }
.rail { min-width: 0; background: #f5f8fc; border-radius: 6px; padding: 9px; }
.rail .spread { color: #53667f; font-size: 12px; }
.rail strong { font-size: 13px; color: var(--ink); }
.rail progress { display: block; width: 100%; height: 6px; accent-color: #087567; margin: 7px 0 10px; }
.menu { display: grid; gap: 5px; position: relative; overflow: auto; max-height: min(55dvh, 480px); }
.menu button {
  padding: 9px; font: inherit; color: inherit; text-align: left; background: transparent;
  border: 1px solid transparent; border-radius: 6px; min-width: 0; cursor: pointer;
}
.menu button:hover { background: var(--brand-soft); }
.menu button[aria-pressed="true"] { background: var(--surface); border-color: var(--track); box-shadow: inset 3px 0 var(--track); }
.menu button:focus-visible { outline: 2px solid var(--brand); outline-offset: -2px; }
.menu .name { flex-wrap: nowrap; gap: 6px; }
.menu .name b { min-width: 0; }
.menu .spread { margin-top: 6px; }
.indicator {
  flex: none; display: grid; place-items: center; width: 15px; height: 15px;
  font-size: 11px; color: white; border-radius: 50%; border: 1px solid #b3c3d8;
}
.indicator.seen { background: var(--ok); border-color: var(--ok); }
.review-body { container-type: inline-size; min-width: 0; }
header { margin-bottom: 12px; }
header strong { display: inline-flex; align-items: center; gap: 8px; font-size: 15px; }
.spec, .steps, .hint { color: #586b83; font-size: 12px; }
.spec { margin-top: 4px; }
.steps { margin-left: auto; flex-wrap: nowrap; }
.return-heading { margin: 14px 0 8px; }
.ok, .checks { color: var(--ok); }
.bad, .bad a { color: var(--bad); }
.returns { overflow: auto; max-height: 320px; border: 1px solid var(--line); border-radius: 7px; }
table { width: 100%; border-spacing: 0; font-size: 12px; text-align: left; }
th, td { padding: 9px 8px; }
th { position: sticky; top: 0; font-weight: 500; background: var(--surface-sub); color: #526680; white-space: nowrap; }
td { border-top: 1px solid var(--line); }
tbody tr.linked { cursor: pointer; }
tbody tr.flagged td:last-child { background: #fff3e7; color: #ac4108; font-weight: 600; }
tbody tr:hover, tbody tr:focus-within { background: var(--brand-soft); }
.qty { text-align: right; }
.line-no {
  font: inherit; font-weight: 600; color: var(--brand); background: #eef5ff;
  border: 0; border-radius: 4px; padding: 3px 6px; cursor: pointer;
}
.line-no:hover { text-decoration: underline; }
.empty { padding: 16px; color: var(--ink2); background: var(--surface-sub); text-align: center; }
.trace { margin: 12px 0; }
summary { color: var(--brand); width: fit-content; cursor: pointer; }
.sources { grid-template-columns: auto minmax(0, 1fr) auto minmax(0, 1fr); padding-top: 10px; gap: 6px 12px; }
.sources :deep(dt) { color: var(--ink2); }
footer { border-top: 1px solid var(--line); padding-top: 12px; }
.actions .el-button + .el-button { margin-left: 0; }
.hint { text-align: right; margin-top: 6px; }
@container (max-width: 800px) {
  .rail, .review-body { grid-column: 1 / -1; }
  .menu { grid-template-columns: repeat(2, minmax(0, 1fr)); max-height: 150px; }
  .menu button { padding: 6px; }
  .rail progress { margin: 4px 0 7px; }
}
@container (max-width: 360px) {
  .menu { grid-template-columns: minmax(0, 1fr); }
}
@container (max-width: 700px) {
  table, tbody { display: block; }
  thead { display: none; }
  tbody tr { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 6px; padding: 9px 10px; }
  tbody tr + tr { border-top: 1px solid var(--line); }
  td { padding: 0; border: none; }
  td:nth-child(1), td:nth-child(3) { grid-column: span 2; }
  td:nth-child(2), td:nth-child(4) { text-align: right; }
  td:last-child { grid-column: 1 / -1; }
  td[data-label]::before { content: attr(data-label) ' '; color: var(--ink2); }
  .qty { text-align: left; }
  .qty::before { display: block; }
  .sources { grid-template-columns: auto minmax(0, 1fr); }
  .hint { text-align: left; }
}
</style>
