<template>
  <span class="material-mark" :class="{ active }" :style="{ '--mark': materialColor(index) }">{{ materialMark(index) }}</span>
</template>

<script setup>
import { materialColor, materialMark } from '../../utils/reconCompare'

defineProps({
  index: { type: Number, required: true },
  active: Boolean
})
</script>

<style scoped>
.material-mark {
  display: inline-grid;
  place-items: center;
  flex: none;
  min-width: 23px;
  height: 23px;
  padding: 0 4px;
  border-radius: 6px;
  font: 700 13px/1 Arial, sans-serif;
  color: var(--mark);
  background: color-mix(in srgb, var(--mark) 8%, white);
  border: 1px solid color-mix(in srgb, var(--mark) 38%, white);
}
.material-mark.active { color: white; background: var(--mark); border-color: var(--mark); }
</style>
