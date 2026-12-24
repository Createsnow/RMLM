<template>
  <div class="entries">
    <ReconMaterialFields />
    <div ref="list" class="rows">
      <button v-for="entry in entries" :key="entry.key" type="button" class="receipt"
        :aria-pressed="isCurrent(entry)" :disabled="!entry.doc"
        :style="{ '--track': materialColor(entry.line.index) }" @click="emit('select', entry)">
        <ReconMaterialFields :line="entry.line" :active="isCurrent(entry)" />
        <span class="info">
          <span><code>{{ entry.ref.doc_no }}</code> / {{ entry.ref.line_no }}</span>
          <span>原行 <b>{{ entry.ref.doc_line_qty ?? '—' }}</b></span>
          <span>核销 <b>{{ entry.ref.allocated_qty ?? '—' }}</b></span>
          <span class="result" :class="{ warning: entry.warning }">{{ entry.warning || '✓ 一致' }}</span>
        </span>
        <span v-if="showDoc" class="info">
          <span>{{ entry.ref.doc_date || entry.doc?.doc_date || '—' }}</span>
          <span v-if="entry.doc">单据 · {{ entry.doc.link_status_name || '待核实' }}</span>
        </span>
      </button>
    </div>
  </div>
</template>

<script setup>
import { onMounted, ref, watch } from 'vue'
import { materialColor } from '../../utils/reconCompare'
import ReconMaterialFields from './ReconMaterialFields.vue'

const props = defineProps({
  entries: { type: Array, required: true },
  current: { type: Object, required: true },
  showDoc: Boolean
})
const emit = defineEmits(['select'])
const list = ref(null)
const isCurrent = entry => entry.ref === props.current

// 只在当前行不在列表可视范围时滚动，不影响主单和页面的位置。
function reveal() {
  const box = list.value
  const target = box?.querySelector('[aria-pressed="true"]')
  if (!target) return
  const top = target.offsetTop
  const bottom = top + target.offsetHeight
  if (top < box.scrollTop) box.scrollTop = top
  else if (bottom > box.scrollTop + box.clientHeight) box.scrollTop = bottom - box.clientHeight
}
onMounted(reveal)
watch(() => props.current, reveal, { flush: 'post' })
defineExpose({ reveal })
</script>

<style scoped>
.entries { background: #fff; }
.entries .labels { padding-inline: 8px; }
.rows { position: relative; max-height: 395px; overflow: auto; }
.receipt { display: grid; grid-template-columns: minmax(0,1fr); gap: 4px; width: 100%; border: 0; border-top: 1px solid var(--line); background: #fff; padding: 9px 8px; text-align: left; font: inherit; cursor: pointer; }
.receipt[aria-pressed="true"], .receipt:hover:enabled { background: color-mix(in srgb, var(--track) 7%, white); }
.receipt[aria-pressed="true"] { box-shadow: inset 3px 0 var(--track); }
.receipt:disabled { cursor: not-allowed; background: #fafbfd; }
.receipt:focus-visible { outline: 2px solid var(--track); outline-offset: -2px; }
.info { display: flex; align-items: center; gap: 3px 8px; flex-wrap: wrap; color: #536781; font-size: 12px; overflow-wrap: anywhere; }
.info code { font: 12px Consolas, Menlo, monospace; }
.info b, .info code { color: var(--ink); font-weight: 500; }
.result { padding: 1px 5px; margin-left: auto; border-radius: 4px; color: #087567; background: #e8f7f3; }
.warning { color: #ac4108; background: #fff3e7; }
</style>
