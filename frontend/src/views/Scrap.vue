<template>
  <div class="scrap-wb">
    <div v-if="!embedded" class="page-head">
      <div class="head-title">
        <h2>报废核销</h2>
        <span class="sub">步骤① 整件报废按箱归批 → 步骤② 批次关联金蝶报废单核销并确认实物交仓（残料按损耗直接清零）</span>
      </div>
    </div>

    <!-- 步骤 ①：待入批次的整件报废（置顶顺流；无待入批时收折为简洁状态条） -->
    <div v-if="unbatched.length" class="step1-card">
      <div class="s1-head">
        <div class="s1-left">
          <span class="step-tag">步骤 ①</span>
          <span class="s1-title">待入批次的整件报废</span>
          <span class="count-pill warn">{{ unbatched.length }} 项</span>
          <div class="box-chips">
            <span v-for="g in unbatchedGroups" :key="g.box" class="box-chip">
              箱 {{ g.box }} · {{ g.items.length }} 项 (量 {{ g.totalQty }})
            </span>
          </div>
        </div>
        <div class="s1-acts">
          <el-button size="small" link type="primary" @click="unbatchedExpanded = !unbatchedExpanded">
            {{ unbatchedExpanded ? '收起明细' : '展开明细' }}
          </el-button>
          <el-button
            v-if="hasPerm('scrap:build')"
            size="small"
            type="primary"
            :loading="building"
            @click="buildBatches"
          >
            <el-icon><Box /></el-icon>按箱生成本周批次 ({{ unbatchedGroups.length }}箱)
          </el-button>
        </div>
      </div>

      <el-table
        v-show="unbatchedExpanded"
        :data="unbatched"
        size="small"
        style="margin-top: 10px"
        max-height="240"
      >
        <el-table-column label="物料与码" min-width="205">
          <template #default="{ row }">
            <div class="cell-stack">
              <div class="mat-top">
                <span class="cell-main" :title="row.material">{{ row.material }}</span>
                <el-tag v-if="row.overdue_diff" size="small" type="danger" effect="plain">超期·进差异</el-tag>
              </div>
              <div class="cell-sub">
                <router-link :to="`/line/${row.line_id}`" class="mono">{{ row.code }}</router-link>
                <span class="sep">·</span>
                <span class="mono">{{ row.material_code }}</span>
              </div>
            </div>
          </template>
        </el-table-column>
        <el-table-column prop="box" label="报废箱号" width="105">
          <template #default="{ row }">{{ row.box || '未指定' }}</template>
        </el-table-column>
        <el-table-column label="报废原因" width="135" show-overflow-tooltip>
          <template #default="{ row }">{{ dictName('SCRAP_REASON', row.reason) || row.reason || '—' }}</template>
        </el-table-column>
        <el-table-column label="待核销数量" width="105" align="right">
          <template #default="{ row }"><b class="num">{{ row.rest }}</b> {{ row.unit }}</template>
        </el-table-column>
        <el-table-column prop="holder" label="判废人" width="85" />
        <el-table-column label="来源领料单" width="160" show-overflow-tooltip>
          <template #default="{ row }"><span class="mono muted">{{ row.source_doc || '—' }}</span></template>
        </el-table-column>
        <el-table-column label="登记时间" width="145">
          <template #default="{ row }"><span class="muted num">{{ shortTime(row.created_at) }}</span></template>
        </el-table-column>
      </el-table>
    </div>

    <div v-else class="step1-done-strip">
      <el-icon color="#1c7f47"><CircleCheck /></el-icon>
      <span><b>步骤 ① 已就绪</b>：当前待处置整件报废均已按箱入批（残料已在台账按损耗直接清零，不走报废批次流程）。</span>
    </div>

    <!-- 步骤 ②：左右分栏工作台（批次核销 + 报废单内嵌实物收货确认） -->
    <div class="workbench" v-loading="loading">
      <!-- 左侧队列 -->
      <aside class="queue-pane">
        <div class="q-tabs">
          <button
            type="button"
            class="q-tab"
            :class="{ on: queueTab === 'open' }"
            @click="switchQueue('open')"
          >待核销批次 <span class="q-cnt" :class="{ warn: openBatches.length > 0 }">{{ openBatches.length }}</span></button>
          <button
            type="button"
            class="q-tab"
            :class="{ on: queueTab === 'bound' }"
            @click="switchQueue('bound')"
          >已核销批次 <span class="q-cnt">{{ boundBatches.length }}</span></button>
          <button
            type="button"
            class="q-tab"
            :class="{ on: queueTab === 'docs' }"
            @click="switchQueue('docs')"
          >报废单 <span class="q-cnt" :class="{ warn: pendingReceiveBfDocs.length > 0 }">{{ pendingReceiveBfDocs.length || bfDocs.length }}</span></button>
        </div>

        <el-input
          v-model="q"
          size="small"
          clearable
          :placeholder="queueTab === 'docs' ? '搜报废单号 / 源领料单 / 物料' : '搜批次号 / 箱号 / 物料 / 报废单'"
          class="q-search"
        >
          <template #prefix><el-icon><Search /></el-icon></template>
        </el-input>

        <!-- 报废单页签子筛选 + 历史源单开关 + 批量确认实物 -->
        <template v-if="queueTab === 'docs'">
          <div class="q-sub-filters">
            <button type="button" class="qf-btn" :class="{ on: bfDocFilter === 'receive' }" @click="setBfDocFilter('receive')">
              待收实物 {{ pendingReceiveBfDocs.length }}
            </button>
            <button type="button" class="qf-btn" :class="{ on: bfDocFilter === 'unalloc' }" @click="setBfDocFilter('unalloc')">
              待核销 {{ unallocBfDocs.length }}
            </button>
            <button type="button" class="qf-btn" :class="{ on: bfDocFilter === 'all' }" @click="setBfDocFilter('all')">
              全部 {{ bfDocs.length }}
            </button>
          </div>

          <div class="q-meta-row">
            <el-checkbox v-model="hideHistorySrc" size="small" @change="load">隐藏历史源单</el-checkbox>
            <span class="grow" />
            <span class="muted num">{{ filteredBfDocs.length }} 单</span>
          </div>

          <div v-if="bfDocFilter === 'receive' && hasPerm('wh:receive') && receivableBfInView.length" class="q-batch-bar">
            <el-checkbox
              :model-value="allBatchRecvChecked"
              :indeterminate="someBatchRecvChecked"
              size="small"
              @change="toggleAllBatchRecv"
            >全选 ({{ batchRecvIds.length }}/{{ receivableBfInView.length }})</el-checkbox>
            <el-button
              size="small"
              type="primary"
              :loading="batchRecving"
              :disabled="!batchRecvIds.length"
              @click="confirmReceiveBatch"
            >批量确认实物</el-button>
          </div>
        </template>

        <!-- 队列列表 -->
        <div class="q-list">
          <!-- 批次列表（待核销批次 / 已核销批次） -->
          <template v-if="queueTab !== 'docs'">
            <div
              v-for="b in filteredBatches"
              :key="b.id"
              class="q-item"
              :class="{ active: viewMode === 'batch' && selectedBatchId === b.id }"
              @click="selectBatch(b.id)"
            >
              <div class="qi-row1">
                <span class="mono qi-no">{{ b.no }}</span>
                <span class="grow" />
                <span v-if="b.status === 'BOUND' && b.all_received" class="st-dot ok"><i />已完结·已收</span>
                <span v-else-if="b.status === 'BOUND'" class="st-dot amber"><i />已核销·待收</span>
                <span v-else-if="Number(b.allocated_qty) > 0" class="st-dot warn"><i />部分核销</span>
                <span v-else class="st-dot idle"><i />待核销</span>
              </div>

              <div class="qi-row2">
                <span>箱 <b>{{ b.box }}</b></span>
                <span class="qi-sep">·</span>
                <span class="num">{{ b.week }}</span>
                <span class="qi-sep">·</span>
                <span>{{ b.active_item_count }} 项</span>
                <span v-if="b.suggested_docs?.length && b.status !== 'BOUND'" class="match-chip ok">
                  推荐 {{ b.suggested_docs.length }}
                </span>
              </div>

              <div class="qi-row3">
                <div class="prog-track">
                  <div
                    class="prog-fill"
                    :class="{ done: b.status === 'BOUND', partial: b.status !== 'BOUND' && Number(b.allocated_qty) > 0 }"
                    :style="{ width: `${batchPct(b)}%` }"
                  />
                </div>
                <span class="qi-prog num">{{ b.allocated_qty }}/{{ b.total_qty }}</span>
                <span v-if="b.erp_docs?.length" class="qi-doc-cnt num">{{ b.erp_docs.length }} 单</span>
              </div>
            </div>

            <el-empty
              v-if="!filteredBatches.length"
              :description="queueTab === 'open' ? '暂无待核销的报废批次' : '暂无已核销批次'"
              :image-size="46"
              class="q-empty"
            >
              <el-button
                v-if="queueTab === 'open' && pendingReceiveBfDocs.length"
                size="small"
                link
                type="primary"
                @click="openReceiveQueue"
              >查看待收实物报废单 ({{ pendingReceiveBfDocs.length }})</el-button>
            </el-empty>
          </template>

          <!-- 金蝶报废单列表（含实物收货确认） -->
          <template v-else>
            <div
              v-for="d in filteredBfDocs"
              :key="d.id"
              class="q-item"
              :class="{ active: viewMode === 'doc' && selectedBfDocId === d.id }"
              @click="selectBfDoc(d.id)"
            >
              <div class="qi-row1">
                <el-checkbox
                  v-if="bfDocFilter === 'receive' && hasPerm('wh:receive') && d.erp_approved && !d.received"
                  :model-value="batchRecvIds.includes(d.id)"
                  size="small"
                  class="qi-chk"
                  @click.stop
                  @change="val => toggleBatchRecv(d.id, val)"
                />
                <span class="mono qi-no" :title="d.no">{{ d.no }}</span>
                <span class="grow" />
                <span v-if="d.erp_cancel_status === 'B'" class="st-dot bad"><i />已作废</span>
                <span v-else-if="!d.erp_approved" class="st-dot warn"><i />{{ d.erp_doc_status_name || '未审' }}</span>
                <span v-else-if="d.received" class="st-dot ok"><i />已收实物</span>
                <span v-else class="st-dot amber"><i />待收实物</span>
              </div>

              <div class="qi-row2">
                <span class="num">{{ d.doc_date }}</span>
                <template v-if="d.src_bill_nos?.length">
                  <span class="qi-sep">·</span>
                  <span class="mono qi-src">源 {{ d.src_bill_nos[0] }}</span>
                </template>
                <span v-if="d.history_source_only" class="mini-tag info">历史源单</span>
              </div>

              <div class="qi-row3">
                <div class="prog-track">
                  <div
                    class="prog-fill"
                    :class="{ done: bfStatsMap[d.id]?.allocState === 'DONE', partial: bfStatsMap[d.id]?.allocState === 'PARTIAL' }"
                    :style="{ width: `${bfStatsMap[d.id]?.pct || 0}%` }"
                  />
                </div>
                <span class="qi-prog num">{{ bfStatsMap[d.id]?.allocatedQty ?? 0 }}/{{ bfStatsMap[d.id]?.totalQty ?? 0 }}</span>
              </div>
            </div>

            <el-empty
              v-if="!filteredBfDocs.length"
              :description="bfDocFilter === 'receive' ? '当前报废单均已确认实物收货' : '暂无匹配的报废单'"
              :image-size="46"
              class="q-empty"
            >
              <el-button v-if="hasPerm('erp:manage')" size="small" link type="primary" @click="emit('open-fetch')">
                按单号从金蝶取报废单
              </el-button>
            </el-empty>
          </template>
        </div>
      </aside>

      <!-- 右侧工作区 -->
      <section class="workspace-card">
        <!-- 模式 A：报废批次详情 + 挂单核销 + 内嵌关联报废单实物收货 -->
        <template v-if="viewMode === 'batch' && selectedBatch">
          <div class="ws-head">
            <div class="ws-title">
              <span class="mono ws-no">{{ selectedBatch.no }}</span>
              <el-tooltip content="复制批次号">
                <el-button link class="copy-ic-btn" @click="doCopy(selectedBatch.no, '批次号')">
                  <el-icon><CopyDocument /></el-icon>
                </el-button>
              </el-tooltip>

              <span class="status-pill" :class="batchPill(selectedBatch).cls">
                {{ batchPill(selectedBatch).label }}
              </span>
              <span class="meta-chip">报废箱 {{ selectedBatch.box }}</span>
              <span class="meta-chip num">{{ selectedBatch.week }}</span>
              <span v-if="selectedBatch.all_received" class="status-pill ok">实物已全部交仓</span>
              <span v-else-if="selectedBatch.unreceived_doc_count" class="status-pill warn">
                {{ selectedBatch.unreceived_doc_count }} 张报废单待收实物
              </span>
            </div>

            <div class="ws-actions">
              <el-button
                v-if="selectedBatch.unreceived_doc_count > 0 && hasPerm('wh:receive')"
                size="small"
                type="success"
                :loading="receivingBatchDocs"
                @click="confirmBatchDocsReceive(selectedBatch)"
              >
                <el-icon><Checked /></el-icon>
                {{ selectedBatch.unreceived_doc_count > 1 ? `一键确认全部关联单实物 (${selectedBatch.unreceived_doc_count})` : '确认关联报废单实物' }}
              </el-button>
            </div>
          </div>

          <!-- 核销完成后的闭环衔接回执条 -->
          <div
            v-if="lastBind && lastBind.batchId === selectedBatch.id"
            class="ws-receipt"
            :class="lastBind.batchRest > 0 || lastBind.leftover.length ? 'warn' : 'ok'"
          >
            <div class="rc-text">
              <b>挂单核销完成（{{ lastBind.docNo }}）</b>：
              <template v-if="lastBind.batchRest > 0">
                报废单数量不够摊完，本批次仍余 <b>{{ lastBind.batchRest }}</b> 待核销，请继续挂下一张金蝶报废单；
              </template>
              <template v-else>
                本批次整件报废已全部核销结案；
              </template>
              <template v-if="lastBind.leftover.length">
                报废单有未摊完余量（{{ lastBind.leftover.map(x => `第${x.line_no}行余 ${x.unallocated}`).join('，') }}），已进对账差异
              </template>
            </div>
            <div class="rc-acts">
              <el-button
                v-if="lastBindDocObj && !lastBindDocObj.received && lastBindDocObj.erp_approved && hasPerm('wh:receive')"
                size="small"
                type="success"
                :loading="receivingId === lastBindDocObj.id"
                @click="confirmReceive(lastBindDocObj)"
              >立即确认 {{ lastBindDocObj.no }} 实物收货</el-button>
              <el-button
                v-if="lastBind.leftover.length && hasPerm('recon:view')"
                size="small"
                type="warning"
                plain
                @click="router.push('/recon?tab=diffs')"
              >前往对账关账 ›</el-button>
              <el-button
                v-if="selectedBatch.status === 'BOUND' && nextOpenBatch"
                size="small"
                type="primary"
                plain
                @click="selectBatch(nextOpenBatch.id)"
              >下一待核销批次 ({{ nextOpenBatch.no }}) ›</el-button>
              <el-button size="small" link @click="lastBind = null">关闭</el-button>
            </div>
          </div>

          <!-- 区 1：批次明细表（含逐项余量与冲销状态） -->
          <div class="ws-section">
            <div class="sec-head">
              <span class="sec-title">
                批次整件明细
                <span class="count-pill">{{ selectedBatch.active_item_count }} 有效项</span>
                <span v-if="selectedBatch.reversed_item_count" class="count-pill">已冲销 {{ selectedBatch.reversed_item_count }}</span>
              </span>
              <span class="muted num">
                核销进度：已核销 <b>{{ selectedBatch.allocated_qty }}</b> / {{ selectedBatch.total_qty }}
                <template v-if="Number(selectedBatch.rest_qty) > 0">（剩余待核销 <b style="color: var(--brand)">{{ selectedBatch.rest_qty }}</b>）</template>
              </span>
            </div>

            <el-table :data="selectedBatch.items" size="small" border :row-class-name="batchItemRowClass">
              <el-table-column label="物料与码" min-width="200">
                <template #default="{ row: it }">
                  <div class="cell-stack">
                    <span class="cell-main" :title="it.material">{{ it.material }}</span>
                    <div class="cell-sub">
                      <router-link :to="`/line/${it.line_id}`" class="mono">{{ it.code }}</router-link>
                      <span class="sep">·</span>
                      <span class="mono">{{ it.material_code }}</span>
                    </div>
                  </div>
                </template>
              </el-table-column>
              <el-table-column label="来源领料单" width="160" show-overflow-tooltip>
                <template #default="{ row: it }">
                  <el-button
                    v-if="it.source_doc && hasPerm('erp:view')"
                    size="small"
                    link
                    type="primary"
                    class="mono"
                    @click="router.push({ path: '/erp', query: { tab: 'issue', q: it.source_doc } })"
                  >{{ it.source_doc }}</el-button>
                  <span v-else class="mono muted">{{ it.source_doc || '—' }}</span>
                </template>
              </el-table-column>
              <el-table-column label="报废原因" width="130" show-overflow-tooltip>
                <template #default="{ row: it }">
                  {{ dictName('SCRAP_REASON', it.reason) || it.reason || '—' }}
                </template>
              </el-table-column>
              <el-table-column label="已核 / 数量" width="105" align="right">
                <template #default="{ row: it }">
                  <span class="num">{{ it.allocated_qty }} / {{ it.qty }} {{ it.unit || '' }}</span>
                </template>
              </el-table-column>
              <el-table-column label="待核余量" width="90" align="right">
                <template #default="{ row: it }">
                  <span v-if="it.reversed" class="muted">—</span>
                  <b v-else class="num" :style="{ color: Number(it.rest) > 0 ? 'var(--brand)' : 'var(--ok)' }">{{ it.rest }}</b>
                </template>
              </el-table-column>
              <el-table-column v-if="selectedBatch.status !== 'BOUND' && pickedBfDoc" label="本次预估" width="95" align="right">
                <template #default="{ row: it }">
                  <template v-if="!it.reversed && scrapSim.eventPreviews[it.event_id]?.willAlloc > 0">
                    <b class="num sim-alloc">-{{ scrapSim.eventPreviews[it.event_id].willAlloc }}</b>
                  </template>
                  <span v-else class="muted">—</span>
                </template>
              </el-table-column>
              <el-table-column label="状态" width="84" align="center">
                <template #default="{ row: it }">
                  <el-tag v-if="it.reversed" size="small" type="info" effect="plain">已冲销</el-tag>
                  <el-tag v-else-if="Number(it.rest) <= 0" size="small" type="success" effect="plain">已核销</el-tag>
                  <el-tag v-else-if="Number(it.allocated_qty) > 0" size="small" type="warning" effect="plain">部分</el-tag>
                  <el-tag v-else size="small" type="info">待核销</el-tag>
                </template>
              </el-table-column>
            </el-table>
          </div>

          <!-- 区 2：挂单核销面板（仅未核销完结批次展示；支持同源推荐 + 报废单明细与试算预览） -->
          <div v-if="selectedBatch.status !== 'BOUND' && hasPerm('disposal:allocate')" class="ws-section">
            <div class="sec-head">
              <span class="sec-title">
                <span class="step-tag sm">步骤 ②</span>
                选择金蝶报废单核销
              </span>
              <div class="sec-tools">
                <el-checkbox v-model="hideHistorySrc" size="small" @change="load">隐藏历史源单</el-checkbox>
                <el-checkbox v-model="showDoneBfInPicker" size="small">含已摊完单</el-checkbox>
                <el-button v-if="hasPerm('erp:manage')" size="small" link type="primary" @click="emit('open-fetch')">
                  按单号取报废单
                </el-button>
              </div>
            </div>

            <!-- 同源推荐快捷卡片 -->
            <div v-if="selectedBatch.suggested_docs?.length" class="sug-bar">
              <span class="sug-label">同源推荐：</span>
              <button
                v-for="sd in selectedBatch.suggested_docs"
                :key="sd.id"
                type="button"
                class="sug-chip"
                :class="{ active: pickedBfId === sd.id }"
                @click="pickBfDoc(sd.id)"
              >
                <span class="mono">{{ sd.no }}</span>
                <span class="sug-sub">待摊 {{ sd.unallocated_qty }}</span>
                <span v-if="!sd.erp_approved" class="sug-warn">未审</span>
              </button>
            </div>

            <div class="picker-row">
              <el-select
                v-model="pickedBfId"
                filterable
                clearable
                placeholder="选择有待摊余量的金蝶报废单（BF）"
                style="flex: 1; min-width: 260px"
              >
                <el-option
                  v-for="d in pickerBfDocs"
                  :key="d.id"
                  :value="d.id"
                  :label="`${d.no} · ${d.doc_date}（待摊 ${bfStatsMap[d.id]?.unallocatedQty ?? 0} / 总 ${bfStatsMap[d.id]?.totalQty ?? 0}）`"
                >
                  <div class="opt-row">
                    <span class="mono">{{ d.no }}</span>
                    <span class="muted">
                      {{ d.doc_date }} · 待摊 <b>{{ bfStatsMap[d.id]?.unallocatedQty ?? 0 }}</b>/{{ bfStatsMap[d.id]?.totalQty ?? 0 }}
                      <template v-if="d.src_bill_nos?.length"> · 源:{{ d.src_bill_nos[0] }}</template>
                    </span>
                    <el-tag v-if="d.history_source_only" size="small" type="info" effect="plain">历史</el-tag>
                    <el-tag v-else-if="!d.erp_approved" size="small" type="warning" effect="plain">未审</el-tag>
                  </div>
                </el-option>
              </el-select>

              <el-tooltip :disabled="canBindBatch" :content="bindBlockedReason" placement="top-end">
                <span>
                  <el-button
                    type="primary"
                    :loading="binding"
                    :disabled="!canBindBatch"
                    @click="bindSelectedBatch"
                  >确认挂单核销</el-button>
                </span>
              </el-tooltip>
            </div>

            <!-- 所选报废单明细与实时核销试算 -->
            <div v-if="pickedBfDoc" class="bf-preview">
              <div class="bfp-head">
                <span class="mono"><b>{{ pickedBfDoc.no }}</b></span>
                <el-tag :type="pickedBfDoc.erp_approved ? 'success' : 'warning'" size="small" effect="plain">
                  {{ pickedBfDoc.erp_approved ? '金蝶已审核' : (pickedBfDoc.erp_doc_status_name || '未审核') }}
                </el-tag>
                <el-tag :type="pickedBfDoc.received ? 'success' : 'info'" size="small" effect="plain">
                  {{ pickedBfDoc.received ? '实物已收货' : '待收实物' }}
                </el-tag>
                <span class="grow" />
                <span class="muted">{{ pickedBfDoc.doc_date }}</span>
              </div>

              <el-table :data="pickedBfDoc.lines" size="small" border style="margin-top: 8px">
                <el-table-column prop="line_no" label="行" width="44" align="center" />
                <el-table-column label="物料" min-width="175" show-overflow-tooltip>
                  <template #default="{ row: l }">
                    <div class="cell-stack">
                      <span class="cell-main">{{ l.material }}</span>
                      <span class="cell-sub mono">{{ l.material_code }}</span>
                    </div>
                  </template>
                </el-table-column>
                <el-table-column label="源领料单" width="150" show-overflow-tooltip>
                  <template #default="{ row: l }">
                    <span v-if="l.src_bill_no" class="mono">{{ l.src_bill_no }}<template v-if="l.src_line_no"> #{{ l.src_line_no }}</template></span>
                    <span v-else class="muted">—</span>
                  </template>
                </el-table-column>
                <el-table-column label="当前待摊 / 总量" width="115" align="right">
                  <template #default="{ row: l }">
                    <b class="num">{{ l.unallocated_qty ?? l.qty }}</b> / {{ l.qty }}
                  </template>
                </el-table-column>
                <el-table-column label="本次预估" width="90" align="right">
                  <template #default="{ row: l }">
                    <span v-if="scrapSim.linePreviews[l.id]?.willAlloc > 0" class="num sim-alloc">
                      +{{ scrapSim.linePreviews[l.id].willAlloc }}
                    </span>
                    <span v-else class="muted">—</span>
                  </template>
                </el-table-column>
                <el-table-column label="核销后余量" width="95" align="right">
                  <template #default="{ row: l }">
                    <span v-if="scrapSim.linePreviews[l.id]?.after <= 0" class="sim-zero">已摊平</span>
                    <span v-else class="num sim-left">{{ scrapSim.linePreviews[l.id]?.after }}</span>
                  </template>
                </el-table-column>
              </el-table>

              <div class="bfp-summary">
                <template v-if="scrapSim.allocCount > 0">
                  本次预估核销 <b class="num" style="color: var(--ok)">{{ scrapSim.totalAllocQty }}</b>（{{ scrapSim.allocCount }} 笔分摊）；
                  <span v-if="scrapSim.eventRemains.length" style="color: var(--warn)">
                    批次仍有 {{ scrapSim.eventRemains.length }} 项未摊满，核销后保持「部分核销」可继续挂单
                  </span>
                  <span v-else style="color: var(--ok)">本批次将一次性全部核销完结</span>
                  <span v-if="scrapSim.leftoverLines.length" style="color: var(--warn)">
                    ；报废单将余 {{ scrapSim.leftoverLines.length }} 行未摊完（进对账差异）
                  </span>
                </template>
                <span v-else style="color: var(--bad)">
                  所选报废单的待摊物料与当前批次剩余整件物料不匹配，无法产生有效分摊。
                </span>
              </div>
            </div>
          </div>

          <!-- 区 3：已关联金蝶报废单 & 内嵌实物收货确认卡片 -->
          <div class="ws-section">
            <div class="sec-head">
              <span class="sec-title">
                已关联报废单与实物交仓确认
                <span class="count-pill">{{ selectedBatch.erp_docs?.length || 0 }}</span>
              </span>
              <span class="muted">核销后可直接在下方单据卡片确认实物交仓；多次挂单将全部列出</span>
            </div>

            <div v-if="selectedBatch.erp_docs?.length" class="linked-docs">
              <div v-for="ed in selectedBatch.erp_docs" :key="ed.id" class="ld-card">
                <div class="ld-main">
                  <div class="ld-top">
                    <span class="mono ld-no">{{ ed.no }}</span>
                    <el-tag :type="ed.erp_approved ? 'success' : 'warning'" size="small" effect="plain">
                      {{ ed.erp_approved ? '金蝶已审核' : (ed.erp_doc_status_name || '未审核') }}
                    </el-tag>
                    <span class="muted num">{{ ed.doc_date }}</span>
                    <span class="ld-alloc num">本批核销 <b>{{ ed.allocated_qty }}</b></span>
                  </div>
                  <div v-if="ed.received" class="ld-sub">
                    实物已由 <b>{{ ed.received_by || '专员' }}</b> 于 {{ ed.received_at || '—' }} 确认交仓收货
                  </div>
                  <div v-else class="ld-sub">
                    尚未确认实物交仓（须金蝶审核生效后确认，不阻断月末关账）
                  </div>
                </div>

                <div class="ld-acts">
                  <span v-if="ed.received" class="recv-done-chip">
                    <el-icon><CircleCheck /></el-icon>实物已收货
                  </span>
                  <el-tooltip
                    v-else-if="hasPerm('wh:receive')"
                    :disabled="!!ed.erp_approved"
                    content="单据在金蝶审核生效后才可确认实物"
                    placement="top"
                  >
                    <span>
                      <el-button
                        size="small"
                        type="success"
                        :loading="receivingId === ed.id"
                        :disabled="!ed.erp_approved"
                        @click="confirmReceive(ed)"
                      >确认实物收货</el-button>
                    </span>
                  </el-tooltip>
                  <el-button size="small" link type="primary" @click="openBfDocDetail(ed.id)">查看单据 ›</el-button>
                </div>
              </div>
            </div>

            <div v-else class="muted" style="padding: 6px 0">
              该批次尚未关联任何金蝶报废单，请在上方选择或取回金蝶报废单完成核销。
            </div>
          </div>
        </template>

        <!-- 模式 B：选中单张金蝶报废单（核销进度 + 实物收货确认 + 反查关联批次） -->
        <template v-else-if="viewMode === 'doc' && selectedBfDoc">
          <div class="ws-head">
            <div class="ws-title">
              <span class="mono ws-no">{{ selectedBfDoc.no }}</span>
              <el-tooltip content="复制报废单号">
                <el-button link class="copy-ic-btn" @click="doCopy(selectedBfDoc.no, '报废单号')">
                  <el-icon><CopyDocument /></el-icon>
                </el-button>
              </el-tooltip>

              <span class="status-pill" :class="selectedBfAllocPill.cls">{{ selectedBfAllocPill.label }}</span>
              <span
                class="status-pill"
                :class="selectedBfDoc.erp_cancel_status === 'B' ? 'bad' : selectedBfDoc.erp_approved ? 'ok' : 'warn'"
              >
                {{ selectedBfDoc.erp_cancel_status === 'B' ? '金蝶已作废' : (selectedBfDoc.erp_approved ? '金蝶已审核' : `金蝶${selectedBfDoc.erp_doc_status_name || '未审核'}`) }}
              </span>
              <el-tag size="small" effect="plain" :type="srcScopeMeta(selectedBfDoc).type">
                {{ srcScopeMeta(selectedBfDoc).label }}
              </el-tag>
            </div>

            <div class="ws-actions">
              <template v-if="selectedBfDoc.received">
                <span class="recv-done-chip">
                  <el-icon><CircleCheck /></el-icon>
                  实物已收货
                  <span v-if="selectedBfDoc.received_by" class="recv-meta">· {{ selectedBfDoc.received_by }}</span>
                  <span v-if="selectedBfDoc.received_at" class="recv-meta num">{{ shortTime(selectedBfDoc.received_at) }}</span>
                </span>
              </template>
              <template v-else-if="hasPerm('wh:receive')">
                <el-tooltip
                  :disabled="!!selectedBfDoc.erp_approved"
                  content="单据在金蝶审核生效后才可确认实物收货"
                  placement="bottom"
                >
                  <span>
                    <el-button
                      size="small"
                      type="success"
                      :loading="receivingId === selectedBfDoc.id"
                      :disabled="!selectedBfDoc.erp_approved"
                      @click="confirmReceive(selectedBfDoc)"
                    >
                      <el-icon><Checked /></el-icon>确认实物收货
                    </el-button>
                  </span>
                </el-tooltip>
              </template>

              <el-button
                v-if="bfStatsMap[selectedBfDoc.id]?.unallocM > 0 && openBatches.length"
                size="small"
                type="primary"
                plain
                @click="jumpDocToBatch(selectedBfDoc)"
              >去匹配批次核销 ›</el-button>

              <el-button
                v-if="hasPerm('erp:view')"
                size="small"
                @click="router.push({ path: '/erp', query: { tab: 'dispose', q: selectedBfDoc.no } })"
              >单据镜像</el-button>
            </div>
          </div>

          <div v-if="!selectedBfDoc.erp_approved" class="ws-banner warn">
            <el-icon><WarningFilled /></el-icon>
            <span>该报废单在金蝶尚未审核或已作废，审核生效后才可挂批次核销与确认实物收货。</span>
          </div>
          <div v-else-if="selectedBfDoc.history_source_only" class="ws-banner info">
            <el-icon><InfoFilled /></el-icon>
            <span>该报废单为历史源单，默认免计新台账对账差异；如需留痕交仓，可直接点击右上角「确认实物收货」。</span>
          </div>

          <div class="meta-band">
            <div class="kv">
              <div class="kv-k">单据日期</div>
              <div class="kv-v num">{{ selectedBfDoc.doc_date || '—' }}</div>
            </div>
            <div class="kv">
              <div class="kv-k">金蝶单据类型</div>
              <div class="kv-v">{{ selectedBfDoc.erp_bill_type || '报废出库单' }}</div>
            </div>
            <div class="kv">
              <div class="kv-k">核销总进度</div>
              <div class="kv-v num">
                <b>{{ bfStatsMap[selectedBfDoc.id]?.allocatedQty ?? 0 }}</b> / {{ bfStatsMap[selectedBfDoc.id]?.totalQty ?? 0 }}
              </div>
            </div>
            <div class="kv">
              <div class="kv-k">源领料单</div>
              <div class="kv-v mono">{{ selectedBfDoc.src_bill_nos?.join('、') || '—' }}</div>
            </div>
            <div class="kv kv-wide">
              <div class="kv-k">单据备注</div>
              <div class="kv-v">{{ selectedBfDoc.remark || '—' }}</div>
            </div>
          </div>

          <div class="ws-section">
            <div class="sec-head">
              <span class="sec-title">报废单明细 <span class="count-pill">{{ selectedBfDoc.lines.length }}</span></span>
            </div>
            <el-table :data="selectedBfDoc.lines" size="small" border>
              <el-table-column prop="line_no" label="行" width="46" align="center" />
              <el-table-column label="物料" min-width="190">
                <template #default="{ row: l }">
                  <div class="cell-stack">
                    <span class="cell-main">{{ l.material }}</span>
                    <span class="cell-sub mono">{{ l.material_code }}<template v-if="l.spec"> · {{ l.spec }}</template></span>
                  </div>
                </template>
              </el-table-column>
              <el-table-column label="源领料单" width="160" show-overflow-tooltip>
                <template #default="{ row: l }">
                  <el-button
                    v-if="l.src_bill_no && hasPerm('erp:view')"
                    size="small"
                    link
                    type="primary"
                    class="mono"
                    @click="router.push({ path: '/erp', query: { tab: 'issue', q: l.src_bill_no } })"
                  >{{ l.src_bill_no }}</el-button>
                  <span v-else class="mono muted">{{ l.src_bill_no || '—' }}</span>
                </template>
              </el-table-column>
              <el-table-column label="关联领用行" min-width="140">
                <template #default="{ row: l }">
                  <div v-if="l.src_ledger_lines?.length" class="tag-group">
                    <router-link
                      v-for="ll in l.src_ledger_lines"
                      :key="ll.id"
                      :to="`/line/${ll.id}`"
                      class="mono"
                      style="font-size: 12px"
                    >{{ ll.code }}</router-link>
                  </div>
                  <span v-else class="muted">—</span>
                </template>
              </el-table-column>
              <el-table-column label="已核 / 总量" width="115" align="right">
                <template #default="{ row: l }">
                  <span class="num">{{ l.allocated_qty ?? 0 }} / {{ l.qty }} {{ l.unit }}</span>
                </template>
              </el-table-column>
              <el-table-column label="待摊余量" width="92" align="right">
                <template #default="{ row: l }">
                  <b class="num" :style="{ color: Number(l.unallocated_qty ?? l.qty) > 0 ? 'var(--brand)' : 'var(--ok)' }">
                    {{ l.unallocated_qty ?? l.qty }}
                  </b>
                </template>
              </el-table-column>
            </el-table>
          </div>

          <div class="ws-section">
            <div class="sec-head">
              <span class="sec-title">关联报废批次 <span class="count-pill">{{ batchesLinkedToSelectedBf.length }}</span></span>
            </div>
            <div v-if="batchesLinkedToSelectedBf.length" class="linked-docs">
              <div v-for="b in batchesLinkedToSelectedBf" :key="b.id" class="ld-card">
                <div class="ld-main">
                  <div class="ld-top">
                    <span class="mono ld-no">{{ b.no }}</span>
                    <span class="meta-chip">箱 {{ b.box }}</span>
                    <span class="muted num">{{ b.week }}</span>
                    <span class="status-pill" :class="batchPill(b).cls">{{ batchPill(b).label }}</span>
                  </div>
                  <div class="ld-sub">共 {{ b.active_item_count }} 有效项 · 已核销 {{ b.allocated_qty }} / {{ b.total_qty }}</div>
                </div>
                <div class="ld-acts">
                  <el-button size="small" type="primary" plain @click="openBatchFromDoc(b.id)">进入该批次 ›</el-button>
                </div>
              </div>
            </div>
            <div v-else class="muted">
              暂未关联报废批次。
              <el-button
                v-if="bfStatsMap[selectedBfDoc.id]?.unallocM > 0 && openBatches.length"
                size="small"
                link
                type="primary"
                @click="jumpDocToBatch(selectedBfDoc)"
              >去匹配待核销批次 ›</el-button>
            </div>
          </div>
        </template>

        <div v-else class="ws-empty">
          <el-empty description="在左侧选择一条报废批次或报废单开始核销与实物确认" :image-size="60" />
        </div>
      </section>
    </div>
  </div>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { api } from '../api'
import { docQtyStats, fromMilli, simulateAllocation, srcScopeMeta, toMilli } from '../disposalFlow'
import { hasPerm } from '../store'
import { useRefresh } from '../useRefresh'
import { copyText, dictName } from '../utils'

defineProps({ embedded: Boolean })
const emit = defineEmits(['changed', 'open-fetch'])
const router = useRouter()

const loading = ref(false)
const building = ref(false)
const binding = ref(false)
const receivingId = ref(null)
const receivingBatchDocs = ref(false)
const batchRecving = ref(false)

const unbatched = ref([])
const unbatchedExpanded = ref(true)
let unbatchedInit = false
const batches = ref([])
const bfDocs = ref([])

const queueTab = ref('open') // open | bound | docs
const bfDocFilter = ref('receive') // receive | unalloc | all
const hideHistorySrc = ref(true)
const showDoneBfInPicker = ref(false)
const q = ref('')

const viewMode = ref('batch') // batch | doc
const selectedBatchId = ref(null)
const selectedBfDocId = ref(null)
const pickedBfId = ref(null)
const batchRecvIds = ref([])
const lastBind = ref(null)

const unbatchedGroups = computed(() => {
  const map = new Map()
  for (const r of unbatched.value) {
    const box = r.box || '未指定'
    if (!map.has(box)) map.set(box, { box, items: [], qtyM: 0 })
    const g = map.get(box)
    g.items.push(r)
    g.qtyM += toMilli(r.rest)
  }
  return [...map.values()].map(g => ({ ...g, totalQty: fromMilli(g.qtyM) }))
})

const bfStatsMap = computed(() => {
  const m = {}
  for (const d of bfDocs.value) m[d.id] = docQtyStats(d)
  return m
})

const openBatches = computed(() => batches.value.filter(b => b.status !== 'BOUND'))
const boundBatches = computed(() => batches.value.filter(b => b.status === 'BOUND'))
const pendingReceiveBfDocs = computed(() => bfDocs.value.filter(d => d.erp_approved && !d.received))
const unallocBfDocs = computed(() => bfDocs.value.filter(d => (bfStatsMap.value[d.id]?.unallocM || 0) > 0))

const filteredBatches = computed(() => {
  const base = queueTab.value === 'bound' ? boundBatches.value : openBatches.value
  const kw = q.value.trim().toLowerCase()
  if (!kw) return base
  return base.filter(b => {
    if ((b.no || '').toLowerCase().includes(kw)) return true
    if ((b.box || '').toLowerCase().includes(kw)) return true
    if ((b.week || '').toLowerCase().includes(kw)) return true
    if ((b.erp_docs || []).some(d => (d.no || '').toLowerCase().includes(kw))) return true
    return (b.items || []).some(it =>
      (it.material || '').toLowerCase().includes(kw) ||
      (it.material_code || '').toLowerCase().includes(kw) ||
      (it.code || '').toLowerCase().includes(kw) ||
      (it.source_doc || '').toLowerCase().includes(kw)
    )
  })
})

const filteredBfDocs = computed(() => {
  const base = bfDocFilter.value === 'receive'
    ? pendingReceiveBfDocs.value
    : bfDocFilter.value === 'unalloc'
      ? unallocBfDocs.value
      : bfDocs.value
  const kw = q.value.trim().toLowerCase()
  if (!kw) return base
  return base.filter(d => {
    if ((d.no || '').toLowerCase().includes(kw)) return true
    if ((d.remark || '').toLowerCase().includes(kw)) return true
    if ((d.src_bill_nos || []).some(s => s.toLowerCase().includes(kw))) return true
    return (d.lines || []).some(l =>
      (l.material || '').toLowerCase().includes(kw) || (l.material_code || '').toLowerCase().includes(kw)
    )
  })
})

const receivableBfInView = computed(() => filteredBfDocs.value.filter(d => d.erp_approved && !d.received))
const allBatchRecvChecked = computed(() =>
  receivableBfInView.value.length > 0 && receivableBfInView.value.every(d => batchRecvIds.value.includes(d.id))
)
const someBatchRecvChecked = computed(() =>
  batchRecvIds.value.length > 0 && !allBatchRecvChecked.value
)

const selectedBatch = computed(() => batches.value.find(b => b.id === selectedBatchId.value) || null)
const selectedBfDoc = computed(() => bfDocs.value.find(d => d.id === selectedBfDocId.value) || null)
const nextOpenBatch = computed(() => openBatches.value.find(b => b.id !== selectedBatchId.value) || null)

const pickerBfDocs = computed(() =>
  showDoneBfInPicker.value
    ? bfDocs.value
    : bfDocs.value.filter(d => (bfStatsMap.value[d.id]?.unallocM || 0) > 0)
)
const pickedBfDoc = computed(() => bfDocs.value.find(d => d.id === pickedBfId.value) || null)

const scrapSim = computed(() => {
  if (!selectedBatch.value || !pickedBfDoc.value) {
    return simulateAllocation(null, [])
  }
  return simulateAllocation(pickedBfDoc.value, selectedBatch.value.items || [])
})

const canBindBatch = computed(() =>
  Boolean(
    hasPerm('disposal:allocate') &&
    selectedBatch.value &&
    selectedBatch.value.status !== 'BOUND' &&
    pickedBfDoc.value &&
    pickedBfDoc.value.erp_approved &&
    scrapSim.value.allocCount > 0
  )
)

const bindBlockedReason = computed(() => {
  if (!selectedBatch.value) return '请先选择报废批次'
  if (selectedBatch.value.status === 'BOUND') return '该批次已核销完结'
  if (!pickedBfDoc.value) return '请先选择一张金蝶报废单'
  if (!pickedBfDoc.value.erp_approved) return '所选报废单在金蝶尚未审核或已作废，审核生效后才能核销'
  if (scrapSim.value.allocCount <= 0) return '所选报废单待摊物料与批次剩余物料不匹配'
  return ''
})

const lastBindDocObj = computed(() => {
  if (!lastBind.value || !selectedBatch.value) return null
  return (selectedBatch.value.erp_docs || []).find(d => d.id === lastBind.value.docId) || null
})

const selectedBfAllocPill = computed(() => {
  const st = bfStatsMap.value[selectedBfDoc.value?.id]?.allocState
  if (st === 'DONE') return { label: '已核销完结', cls: 'ok' }
  if (st === 'PARTIAL') return { label: '部分核销', cls: 'warn' }
  return { label: '待核销', cls: 'brand' }
})

const batchesLinkedToSelectedBf = computed(() => {
  if (!selectedBfDoc.value) return []
  const id = selectedBfDoc.value.id
  return batches.value.filter(b =>
    b.erp_doc_id === id || (b.erp_docs || []).some(d => d.id === id)
  )
})

function shortTime(ts) {
  if (!ts) return ''
  return String(ts).slice(5, 16)
}

function batchPct(b) {
  const t = toMilli(b.total_qty)
  if (t <= 0) return b.status === 'BOUND' ? 100 : 0
  return Math.min(100, Math.round((toMilli(b.allocated_qty) / t) * 100))
}

function batchPill(b) {
  if (b.status === 'BOUND') return { label: '已核销', cls: 'ok' }
  if (Number(b.allocated_qty) > 0 || b.erp_doc_no) return { label: '部分核销', cls: 'warn' }
  return { label: '待开单', cls: 'brand' }
}

function batchItemRowClass({ row }) {
  if (row.reversed) return 'row-dim'
  return ''
}

async function doCopy(text, label) {
  const ok = await copyText(text)
  if (ok) ElMessage.success(`已复制${label}`)
}

function selectBatch(id) {
  viewMode.value = 'batch'
  if (selectedBatchId.value !== id) {
    selectedBatchId.value = id
    const b = batches.value.find(x => x.id === id)
    // 自动预选首条已审核的同源推荐报废单，降低手动查找成本
    const sug = (b?.suggested_docs || []).find(sd => sd.erp_approved && bfDocs.value.some(d => d.id === sd.id))
    pickedBfId.value = sug ? sug.id : null
  }
}

function selectBfDoc(id) {
  viewMode.value = 'doc'
  selectedBfDocId.value = id
}

function pickBfDoc(id) {
  pickedBfId.value = id
  if (!bfDocs.value.some(d => d.id === id) && hideHistorySrc.value) {
    hideHistorySrc.value = false
    load()
  }
}

function switchQueue(next) {
  queueTab.value = next
  batchRecvIds.value = []
  if (next === 'docs') {
    if (filteredBfDocs.value.length) selectBfDoc(filteredBfDocs.value[0].id)
    else if (bfDocs.value.length) {
      bfDocFilter.value = 'all'
      selectBfDoc(bfDocs.value[0].id)
    }
  } else {
    const list = next === 'bound' ? boundBatches.value : openBatches.value
    if (list.length) selectBatch(list[0].id)
  }
}

function setBfDocFilter(f) {
  bfDocFilter.value = f
  batchRecvIds.value = []
  if (filteredBfDocs.value.length && !filteredBfDocs.value.some(d => d.id === selectedBfDocId.value)) {
    selectBfDoc(filteredBfDocs.value[0].id)
  }
}

function toggleBatchRecv(id, checked) {
  const set = new Set(batchRecvIds.value)
  if (checked) set.add(id)
  else set.delete(id)
  batchRecvIds.value = [...set]
}

function toggleAllBatchRecv(checked) {
  batchRecvIds.value = checked ? receivableBfInView.value.map(d => d.id) : []
}

function openBfDocDetail(docId) {
  queueTab.value = 'docs'
  bfDocFilter.value = 'all'
  selectBfDoc(docId)
}

function openBatchFromDoc(batchId) {
  const b = batches.value.find(x => x.id === batchId)
  if (!b) return
  queueTab.value = b.status === 'BOUND' ? 'bound' : 'open'
  selectBatch(b.id)
}

function jumpDocToBatch(doc) {
  // 优先找到同源推荐命中或同物料匹配的待核销批次
  const match =
    openBatches.value.find(b => (b.suggested_docs || []).some(sd => sd.id === doc.id)) ||
    openBatches.value.find(b => simulateAllocation(doc, b.items || []).allocCount > 0) ||
    openBatches.value[0]
  if (!match) return
  queueTab.value = 'open'
  viewMode.value = 'batch'
  selectedBatchId.value = match.id
  pickedBfId.value = doc.id
}

async function load() {
  loading.value = true
  try {
    const docParams = new URLSearchParams({ doc_type: 'BF' })
    if (hideHistorySrc.value) docParams.set('exclude_history_src', 'true')
    const [unbatchedList, batchList, docList] = await Promise.all([
      api.get('/api/scrap/pending?unbatched_only=true'),
      api.get('/api/scrap/batches'),
      api.get(`/api/erp/docs?${docParams.toString()}`)
    ])
    unbatched.value = unbatchedList
    if (!unbatchedInit) {
      unbatchedInit = true
      if (unbatchedList.length > 6) unbatchedExpanded.value = false
    }
    batches.value = batchList
    bfDocs.value = docList

    const validRecvIds = new Set(docList.filter(d => d.erp_approved && !d.received).map(d => d.id))
    batchRecvIds.value = batchRecvIds.value.filter(id => validRecvIds.has(id))

    if (viewMode.value === 'doc') {
      if (selectedBfDocId.value && docList.some(d => d.id === selectedBfDocId.value)) {
        // keep
      } else if (filteredBfDocs.value.length) {
        selectedBfDocId.value = filteredBfDocs.value[0].id
      } else if (openBatches.value.length) {
        queueTab.value = 'open'
        selectBatch(openBatches.value[0].id)
      } else {
        selectedBfDocId.value = null
      }
    } else {
      if (selectedBatchId.value && batchList.some(b => b.id === selectedBatchId.value)) {
        // keep
      } else if (openBatches.value.length) {
        queueTab.value = 'open'
        selectBatch(openBatches.value[0].id)
      } else if (boundBatches.value.length) {
        queueTab.value = 'bound'
        selectBatch(boundBatches.value[0].id)
      } else if (docList.length) {
        queueTab.value = 'docs'
        bfDocFilter.value = pendingReceiveBfDocs.value.length ? 'receive' : 'all'
        selectBfDoc((pendingReceiveBfDocs.value[0] || docList[0]).id)
      } else {
        selectedBatchId.value = null
      }
    }
  } finally {
    loading.value = false
  }
}

async function buildBatches() {
  building.value = true
  try {
    const r = await api.post('/api/scrap/batches/build')
    if (r.created?.length) {
      ElMessage.success(`已按箱生成批次：${r.created.join('、')}`)
    } else {
      ElMessage.info('没有新的待入批整件报废')
    }
    await load()
    if (r.created?.length) {
      const newly = batches.value.find(b => b.no === r.created[0])
      if (newly) {
        queueTab.value = 'open'
        selectBatch(newly.id)
      }
    }
    emit('changed')
  } finally {
    building.value = false
  }
}

async function bindSelectedBatch() {
  if (!canBindBatch.value) return
  const bId = selectedBatch.value.id
  const dId = pickedBfDoc.value.id
  const dNo = pickedBfDoc.value.no
  binding.value = true
  try {
    const r = await api.post(`/api/scrap/batches/${bId}/bind?erp_doc_id=${dId}`)
    const rest = Number(r.batch_rest || 0)
    lastBind.value = {
      batchId: bId,
      docId: dId,
      docNo: dNo,
      batchRest: rest,
      leftover: r.leftover || []
    }
    if (rest > 0) {
      ElMessage.warning(`报废单不够摊，批次还剩 ${r.batch_rest} 未核销，请再挂下一张报废单`)
    } else if (r.leftover?.length) {
      ElMessage.warning('批次已核销完结，报废单未摊完余量已进入对账差异')
    } else {
      ElMessage.success('批次挂单核销完成')
    }
    pickedBfId.value = null
    await load()
    // 保留在当前批次便于直接点击「立即确认实物收货」
    viewMode.value = 'batch'
    selectedBatchId.value = bId
    emit('changed')
  } finally {
    binding.value = false
  }
}

async function confirmReceive(doc) {
  receivingId.value = doc.id
  try {
    await api.post(`/api/erp/docs/${doc.id}/receive`)
    ElMessage.success(`已确认 ${doc.no} 实物收货`)
    await load()
    emit('changed')
  } finally {
    receivingId.value = null
  }
}

async function confirmBatchDocsReceive(batch) {
  const ids = (batch.erp_docs || []).filter(d => d.erp_approved && !d.received).map(d => d.id)
  if (!ids.length) return
  receivingBatchDocs.value = true
  try {
    if (ids.length === 1) {
      await api.post(`/api/erp/docs/${ids[0]}/receive`)
      ElMessage.success('已确认关联报废单实物收货')
    } else {
      const r = await api.post('/api/erp/docs/receive-batch', { doc_ids: ids })
      ElMessage.success(`已批量确认 ${r.count} 张关联报废单实物收货`)
    }
    await load()
    emit('changed')
  } finally {
    receivingBatchDocs.value = false
  }
}

async function confirmReceiveBatch() {
  if (!batchRecvIds.value.length) return
  try {
    await ElMessageBox.confirm(
      `确认将已勾选的 ${batchRecvIds.value.length} 张已审核报废单统一标记为「实物已收货」？`,
      '批量确认实物收货',
      { type: 'info', confirmButtonText: '确认收货', cancelButtonText: '取消' }
    )
  } catch {
    return
  }
  batchRecving.value = true
  try {
    const r = await api.post('/api/erp/docs/receive-batch', { doc_ids: batchRecvIds.value })
    ElMessage.success(`已批量确认 ${r.count} 张报废单实物收货`)
    batchRecvIds.value = []
    await load()
    emit('changed')
  } finally {
    batchRecving.value = false
  }
}

async function focusDoc(docId) {
  if (!bfDocs.value.some(d => d.id === docId)) {
    await load()
    if (!bfDocs.value.some(d => d.id === docId) && hideHistorySrc.value) {
      hideHistorySrc.value = false
      await load()
    }
  }
  const target = bfDocs.value.find(d => d.id === docId)
  if (!target) return
  // 如果当前有待核销批次且该单可匹配，直接跳到批次并预选该报废单；否则打开该单详情
  const st = docQtyStats(target)
  if (st.unallocM > 0 && openBatches.value.length) {
    jumpDocToBatch(target)
  } else {
    queueTab.value = 'docs'
    bfDocFilter.value = !target.received && target.erp_approved ? 'receive' : 'all'
    selectBfDoc(target.id)
  }
}

function openPendingQueue() {
  switchQueue('open')
}

function openReceiveQueue() {
  queueTab.value = 'docs'
  bfDocFilter.value = 'receive'
  viewMode.value = 'doc'
  if (pendingReceiveBfDocs.value.length) selectBfDoc(pendingReceiveBfDocs.value[0].id)
}

watch(selectedBatchId, id => {
  if (!id) return
  const b = batches.value.find(x => x.id === id)
  if (b && !pickedBfId.value) {
    const sug = (b.suggested_docs || []).find(sd => sd.erp_approved && bfDocs.value.some(d => d.id === sd.id))
    if (sug) pickedBfId.value = sug.id
  }
})

defineExpose({ load, focusDoc, openPendingQueue, openReceiveQueue })
useRefresh(load)
</script>

<style scoped>
/* 步骤 ① 卡片 / 简洁状态条 */
.step1-card {
  background: #fffdf7;
  border: 1px solid #f2dfb1;
  border-radius: var(--radius);
  padding: 12px 14px;
  margin-bottom: 12px;
}
.s1-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px 14px;
  flex-wrap: wrap;
}
.s1-left {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  min-width: 0;
}
.s1-title { font-size: 14px; font-weight: 700; color: var(--ink); }
.s1-acts { display: flex; align-items: center; gap: 8px; flex-shrink: 0; }

.step-tag {
  display: inline-flex;
  align-items: center;
  padding: 1px 7px;
  border-radius: 5px;
  background: #fef3c7;
  color: var(--warn);
  font-size: 11.5px;
  font-weight: 700;
}
.step-tag.sm { background: #e8f1ff; color: var(--brand); }

.box-chips { display: inline-flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.box-chip {
  font-size: 12px;
  padding: 2px 8px;
  border-radius: 999px;
  background: #fff;
  border: 1px solid #ecd69c;
  color: #7c4d00;
  font-variant-numeric: tabular-nums;
}

.step1-done-strip {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 8px 14px;
  margin-bottom: 12px;
  border-radius: var(--radius);
  background: #f5fbf7;
  border: 1px solid #cde9d7;
  font-size: 12.5px;
  color: #215e3b;
}

/* 步骤 ② 左右工作台（与退库核销完全同构） */
.workbench {
  display: grid;
  grid-template-columns: 350px minmax(0, 1fr);
  gap: 14px;
  align-items: start;
}

.queue-pane {
  background: var(--surface);
  border: 1px solid var(--line);
  border-radius: var(--radius);
  display: flex;
  flex-direction: column;
  overflow: hidden;
}

.q-tabs {
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  border-bottom: 1px solid var(--line-soft);
  background: var(--surface-sub);
}
.q-tab {
  border: none;
  background: transparent;
  padding: 10px 4px;
  font-size: 12px;
  font-weight: 600;
  color: var(--ink2);
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 4px;
  border-bottom: 2px solid transparent;
}
.q-tab:hover { color: var(--ink); }
.q-tab.on { color: var(--brand); background: var(--surface); border-bottom-color: var(--brand); }
.q-cnt {
  font-size: 11px;
  padding: 0 5px;
  min-width: 17px;
  height: 17px;
  line-height: 17px;
  border-radius: 9px;
  background: #edf2f7;
  color: var(--ink2);
  font-variant-numeric: tabular-nums;
}
.q-tab.on .q-cnt { background: #e8f1ff; color: var(--brand); }
.q-cnt.warn { background: #fef3c7; color: var(--warn); }

.q-search { padding: 10px 10px 6px; }
.q-sub-filters {
  display: flex;
  gap: 6px;
  padding: 0 10px 8px;
}
.qf-btn {
  flex: 1;
  border: 1px solid var(--line);
  background: var(--surface);
  color: var(--ink2);
  font-size: 11.5px;
  font-weight: 600;
  padding: 4px 6px;
  border-radius: 6px;
  cursor: pointer;
}
.qf-btn.on { background: #eff6ff; border-color: #b7d2fa; color: var(--brand); }

.q-meta-row {
  display: flex;
  align-items: center;
  padding: 0 12px 8px;
  border-bottom: 1px solid var(--line-soft);
}
.q-meta-row .grow { flex: 1; }

.q-batch-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 8px 12px;
  background: #f0f6ff;
  border-bottom: 1px solid #d5e5fb;
}

.q-list {
  max-height: calc(100vh - 380px);
  min-height: 220px;
  overflow-y: auto;
}
.q-item {
  padding: 10px 12px;
  border-bottom: 1px solid var(--line-soft);
  cursor: pointer;
  transition: background 0.12s;
}
.q-item:hover { background: #f8fbff; }
.q-item.active { background: #eff6ff; box-shadow: inset 3px 0 0 var(--brand); }
.qi-row1 { display: flex; align-items: center; gap: 6px; min-width: 0; }
.qi-row1 .grow { flex: 1; }
.qi-chk { margin-right: 2px; }
.qi-no {
  font-size: 13px;
  font-weight: 700;
  color: var(--ink);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.qi-row2 {
  display: flex;
  align-items: center;
  gap: 5px;
  margin-top: 4px;
  font-size: 12px;
  color: var(--ink2);
  min-width: 0;
}
.qi-sep { color: var(--ink3); }
.qi-src { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.mini-tag.info {
  flex-shrink: 0;
  font-size: 10.5px;
  padding: 0 5px;
  height: 17px;
  line-height: 17px;
  border-radius: 4px;
  background: #f1f5f9;
  color: var(--ink2);
}
.qi-row3 { display: flex; align-items: center; gap: 8px; margin-top: 6px; }
.prog-track { flex: 1; height: 5px; border-radius: 3px; background: #eaf0f7; overflow: hidden; }
.prog-fill { height: 100%; background: var(--brand); border-radius: 3px; transition: width 0.2s; }
.prog-fill.done { background: var(--ok); }
.prog-fill.partial { background: #d9820b; }
.qi-prog, .qi-doc-cnt { font-size: 11.5px; color: var(--ink2); white-space: nowrap; }

.match-chip.ok {
  flex-shrink: 0;
  font-size: 11px;
  font-weight: 600;
  padding: 0 6px;
  height: 18px;
  line-height: 18px;
  border-radius: 9px;
  background: #e7f6ee;
  color: var(--ok);
}

.st-dot {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: 11.5px;
  font-weight: 600;
  white-space: nowrap;
}
.st-dot i { width: 6px; height: 6px; border-radius: 50%; display: inline-block; }
.st-dot.ok { color: var(--ok); }
.st-dot.ok i { background: var(--ok); }
.st-dot.warn, .st-dot.amber { color: var(--warn); }
.st-dot.warn i, .st-dot.amber i { background: #d9820b; }
.st-dot.bad { color: var(--bad); }
.st-dot.bad i { background: var(--bad); }
.st-dot.idle { color: var(--ink2); }
.st-dot.idle i { background: var(--ink3); }

.q-empty { padding: 24px 12px; }

/* 右侧工作区 */
.workspace-card {
  background: var(--surface);
  border: 1px solid var(--line);
  border-radius: var(--radius);
  overflow: hidden;
  min-width: 0;
}
.ws-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px 14px;
  flex-wrap: wrap;
  padding: 13px 16px;
  border-bottom: 1px solid var(--line-soft);
}
.ws-title { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; min-width: 0; }
.ws-no { font-size: 16px; font-weight: 700; color: var(--ink); }
.ws-actions { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }

.status-pill {
  font-size: 11.5px;
  font-weight: 600;
  padding: 2px 8px;
  border-radius: 999px;
}
.status-pill.brand { background: #e8f1ff; color: var(--brand); }
.status-pill.ok { background: #e7f6ee; color: var(--ok); }
.status-pill.warn { background: #fef3c7; color: var(--warn); }
.status-pill.bad { background: #fee2e2; color: var(--bad); }

.meta-chip {
  font-size: 12px;
  padding: 2px 8px;
  border-radius: 6px;
  background: var(--surface-sub);
  border: 1px solid var(--line);
  color: var(--ink2);
}

.recv-done-chip {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 4px 10px;
  border-radius: 6px;
  background: #edf9f2;
  border: 1px solid #bce4cc;
  color: var(--ok);
  font-size: 12.5px;
  font-weight: 600;
}
.recv-meta { font-weight: 400; color: #3d7a59; font-size: 12px; }

.ws-banner {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 9px 16px;
  font-size: 12.5px;
  border-bottom: 1px solid var(--line-soft);
}
.ws-banner.warn { background: #fff9eb; color: #9a5b00; }
.ws-banner.info { background: #f4f8ff; color: #274c77; }

.ws-receipt {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px 14px;
  flex-wrap: wrap;
  padding: 10px 16px;
  border-bottom: 1px solid var(--line-soft);
  font-size: 12.5px;
}
.ws-receipt.ok { background: #eefaf3; color: #165c34; }
.ws-receipt.warn { background: #fff8e6; color: #8c5200; }
.rc-text { line-height: 1.5; }
.rc-acts { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }

.meta-band {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 10px 14px;
  padding: 11px 16px;
  background: var(--surface-sub);
  border-bottom: 1px solid var(--line-soft);
}
.kv { min-width: 0; }
.kv-wide { grid-column: 1 / -1; }
.kv-k { font-size: 11.5px; color: var(--ink2); margin-bottom: 2px; }
.kv-v { font-size: 13px; color: var(--ink); font-weight: 500; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }

.ws-section { padding: 14px 16px; border-bottom: 1px solid var(--line-soft); }
.ws-section:last-child { border-bottom: none; }
.sec-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px 12px;
  flex-wrap: wrap;
  margin-bottom: 10px;
}
.sec-title { display: inline-flex; align-items: center; gap: 7px; font-size: 14px; font-weight: 700; color: var(--ink); }
.sec-tools { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }

.sug-bar {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
  margin-bottom: 10px;
  padding: 8px 10px;
  border-radius: 8px;
  background: #f5fbf7;
  border: 1px solid #d1ebd9;
}
.sug-label { font-size: 12px; font-weight: 600; color: #1f6b40; }
.sug-chip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 3px 9px;
  border-radius: 6px;
  border: 1px solid #b9e2c7;
  background: #fff;
  color: var(--ink);
  font-size: 12px;
  cursor: pointer;
}
.sug-chip:hover { border-color: var(--ok); }
.sug-chip.active { background: var(--ok); color: #fff; border-color: var(--ok); }
.sug-chip.active .sug-sub { color: #e2f7ea; }
.sug-sub { font-size: 11px; color: var(--ink2); }
.sug-warn { font-size: 11px; color: var(--warn); font-weight: 600; }

.picker-row { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
.opt-row { display: flex; align-items: center; justify-content: space-between; gap: 8px; width: 100%; }

.bf-preview {
  margin-top: 10px;
  padding: 10px 12px;
  border-radius: 8px;
  background: var(--surface-sub);
  border: 1px solid var(--line);
}
.bfp-head { display: flex; align-items: center; gap: 8px; font-size: 13px; }
.bfp-head .grow { flex: 1; }
.bfp-summary { margin-top: 9px; font-size: 12.5px; color: var(--ink); line-height: 1.5; }

.linked-docs { display: flex; flex-direction: column; gap: 8px; }
.ld-card {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px 14px;
  flex-wrap: wrap;
  padding: 10px 12px;
  border-radius: 8px;
  background: var(--surface-sub);
  border: 1px solid var(--line);
}
.ld-main { display: flex; flex-direction: column; gap: 4px; min-width: 0; }
.ld-top { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.ld-no { font-size: 13.5px; font-weight: 700; color: var(--ink); }
.ld-alloc { font-size: 12px; color: var(--brand); }
.ld-sub { font-size: 12px; color: var(--ink2); }
.ld-acts { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }

.mat-top { display: flex; align-items: center; gap: 6px; min-width: 0; }
.sep { margin: 0 4px; color: var(--ink3); }
.sim-alloc { color: var(--ok); font-weight: 700; }
.sim-zero { color: var(--ok); font-size: 12px; font-weight: 600; }
.sim-left { color: var(--warn); font-weight: 700; }
:deep(.row-dim) { opacity: 0.52; }
.ws-empty { padding: 48px 16px; }

@media (max-width: 1024px) {
  .workbench { grid-template-columns: 1fr; }
  .q-list { max-height: 280px; }
  .meta-band { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
</style>
