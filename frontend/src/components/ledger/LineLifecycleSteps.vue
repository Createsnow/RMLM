<template>
  <div class="lc-steps" :class="{ compact, mobile }">
    <div
      v-for="(s, idx) in steps"
      :key="s.no"
      class="lc-step"
      :class="`st-${s.status}`"
    >
      <div class="lc-node-row">
        <span class="lc-dot">
          <el-icon v-if="s.status === 'done'" :size="compact ? 11 : 12"><Check /></el-icon>
          <el-icon v-else-if="s.status === 'error'" :size="compact ? 11 : 12"><Close /></el-icon>
          <el-icon v-else-if="s.status === 'warning'" :size="compact ? 11 : 12"><Warning /></el-icon>
          <span v-else>{{ s.no }}</span>
        </span>
        <span class="lc-title">{{ s.title }}</span>
        <span v-if="idx < steps.length - 1" class="lc-line" :class="{ filled: s.status === 'done' }" />
      </div>
      <div class="lc-desc" :title="s.desc">{{ s.desc }}</div>
    </div>
  </div>
</template>

<script setup>
defineProps({
  steps: { type: Array, required: true },
  compact: Boolean,
  mobile: Boolean
})
</script>

<style scoped>
.lc-steps {
  display: grid;
  grid-template-columns: repeat(5, minmax(0, 1fr));
  gap: 8px;
}
.lc-step {
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.lc-node-row {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
}
.lc-dot {
  width: 21px;
  height: 21px;
  border-radius: 50%;
  flex: none;
  display: grid;
  place-items: center;
  font-size: 11.5px;
  font-weight: 700;
  font-variant-numeric: tabular-nums;
  border: 1.5px solid #cbd5e1;
  background: #fff;
  color: #64748b;
}
.lc-title {
  font-size: 13px;
  font-weight: 600;
  color: #475569;
  white-space: nowrap;
  flex: none;
}
.lc-line {
  flex: 1;
  height: 2px;
  min-width: 8px;
  background: #e2e8f0;
  border-radius: 2px;
}
.lc-line.filled {
  background: #86efac;
}
.lc-desc {
  padding-left: 27px;
  font-size: 11.5px;
  color: var(--ink2);
  line-height: 1.35;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

/* Status accents */
.st-done .lc-dot {
  border-color: #22c55e;
  background: #ecfdf5;
  color: #15803d;
}
.st-done .lc-title { color: #166534; }

.st-active .lc-dot {
  border-color: var(--brand);
  background: var(--brand);
  color: #fff;
  box-shadow: 0 0 0 3px rgba(27, 101, 212, .16);
}
.st-active .lc-title { color: var(--brand); font-weight: 700; }
.st-active .lc-desc { color: #1e40af; font-weight: 500; }

.st-warning .lc-dot {
  border-color: #d97706;
  background: #fef3c7;
  color: #b45309;
  box-shadow: 0 0 0 3px rgba(217, 119, 6, .16);
}
.st-warning .lc-title { color: #b45309; font-weight: 700; }
.st-warning .lc-desc { color: #92400e; font-weight: 500; }

.st-error .lc-dot {
  border-color: #dc2626;
  background: #fef2f2;
  color: #dc2626;
  box-shadow: 0 0 0 3px rgba(220, 38, 38, .15);
}
.st-error .lc-title { color: #b91c1c; font-weight: 700; }
.st-error .lc-desc { color: #b91c1c; font-weight: 500; }

.st-wait .lc-title { color: #94a3b8; font-weight: 500; }
.st-wait .lc-desc { color: #94a3b8; }

/* Compact mode (for Quick Drawer) */
.lc-steps.compact { gap: 6px; }
.lc-steps.compact .lc-dot { width: 18px; height: 18px; font-size: 10.5px; }
.lc-steps.compact .lc-title { font-size: 12px; }
.lc-steps.compact .lc-desc { padding-left: 24px; font-size: 11px; }

/* Mobile vertical layout */
.lc-steps.mobile {
  grid-template-columns: 1fr;
  gap: 8px;
}
.lc-steps.mobile .lc-line { display: none; }
.lc-steps.mobile .lc-step {
  flex-direction: row;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}
.lc-steps.mobile .lc-desc {
  padding-left: 0;
  text-align: right;
  max-width: 56%;
}

@media (max-width: 960px) {
  .lc-steps:not(.mobile) {
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 10px 12px;
  }
  .lc-steps:not(.mobile) .lc-line { display: none; }
}
</style>
