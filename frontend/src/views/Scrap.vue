<template>
  <div class="scrap-wb">
    <div v-if="!embedded" class="page-head">
      <div class="head-title">
        <h2>报废核销</h2>
        <span class="sub">步骤① 整件报废按箱归批 → 步骤② 选批次配金蝶报废单（BF）一步核销并确认实物交仓</span>
      </div>
    </div>

    <!-- 步骤 ①：待入批次整件报废（有待入批时置顶顺流；无待入批时收为单行就绪条） -->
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

      <el-table v-show="unbatchedExpanded" :data="unbatched" size="small" style="margin-top: 10px" max-height="220">
        <el-table-column label="物料与码" min-width="200">
          <template #default="{ row }">
            <div class="cell-stack">
              <div class="mat-top">
                <span class="cell-main" :title="row.material">{{ row.material }}</span>
                <el-tag v-if="row.overdue_diff" size="small" type="danger" effect="plain">超期·进差异</el-tag>
              </div>
              <div class="cell-sub">
                <router-link :to="`/line/${row.line_id}`" class="mono">{{ row.code }}</router-link>
                <span> · </span>
                <span class="mono">{{ row.material_code }}</span>
              </div>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="报废箱号" width="100">
          <template #default="{ row }">{{ row.box || '未指定' }}</template>
        </el-table-column>
        <el-table-column label="报废原因" width="130" show-overflow-tooltip>
          <template #default="{ row }">{{ dictName('SCRAP_REASON', row.reason) || row.reason || '—' }}</template>
        </el-table-column>
        <el-table-column label="待核数量" width="100" align="right">
          <template #default="{ row }"><b class="num">{{ row.rest }}</b> {{ row.unit }}</template>
        </el-table-column>
        <el-table-column prop="holder" label="判废人" width="84" />
        <el-table-column label="来源领料单" width="155" show-overflow-tooltip>
          <template #default="{ row }"><span class="mono muted">{{ row.source_doc || '—' }}</span></template>
        </el-table-column>
      </el-table>
    </div>

    <div v-else class="step1-done-strip">
      <el-icon color="#1c7f47"><CircleCheck /></el-icon>
      <span><b>步骤 ① 已就绪</b>：待处置整件报废均已按箱入批（残料已在台账按损耗直接清零，不走报废批次）。</span>
    </div>

    <!-- 步骤 ②：左批次任务 / 待收实物 → 右配金蝶报废单核销与确认实物 -->
    <div class="workbench" v-loading="loading">
      <aside class="queue-pane">
        <div class="q-tabs">
          <button type="button" class="q-tab" :class="{ on: queueTab === 'open' }" @click="switchQueue('open')">
            待核批次 <span class="q-cnt" :class="{ warn: openBatches.length > 0 }">{{ openBatches.length }}</span>
          </button>
          <button type="button" class="q-tab" :class="{ on: queueTab === 'bound' }" @click="switchQueue('bound')">
            已核批次 <span class="q-cnt">{{ boundBatches.length }}</span>
          </button>
          <button type="button" class="q-tab" :class="{ on: queueTab === 'receive' }" @click="switchQueue('receive')">
            待收实物 <span class="q-cnt" :class="{ warn: pendingReceiveBfDocs.length > 0 }">{{ pendingReceiveBfDocs.length }}</span>
          </button>
        </div>

        <el-input
          v-model="q"
          size="small"
          clearable
          :placeholder="queueTab === 'receive' ? '搜报废单号 / 源领料单 / 备注' : '搜批次号 / 箱号 / 物料 / 报废单'"
          class="q-search"
        >
          <template #prefix><el-icon><Search /></el-icon></template>
        </el-input>

        <template v-if="queueTab === 'receive'">
          <div class="q-meta-row">
            <el-checkbox v-model="hideHistorySrc" size="small" @change="load">隐藏历史源单</el-checkbox>
            <span class="grow" />
            <span class="muted num">{{ filteredReceiveDocs.length }} 单</span>
          </div>

          <div v-if="hasPerm('wh:receive') && filteredReceiveDocs.length" class="q-batch-bar">
            <el-checkbox
              :model-value="allBatchRecvChecked"
              :indeterminate="someBatchRecvChecked"
              size="small"
              @change="toggleAllBatchRecv"
            >全选 ({{ batchRecvIds.length }}/{{ filteredReceiveDocs.length }})</el-checkbox>
            <el-button
              size="small"
              type="success"
              :loading="batchRecving"
              :disabled="!batchRecvIds.length"
              @click="confirmReceiveBatch"
            >批量确认实物</el-button>
          </div>
        </template>

        <div class="q-list">
          <!-- 批次队列（待核销 / 已核销） -->
          <template v-if="queueTab !== 'receive'">
            <div
              v-for="b in filteredBatches"
              :key="b.id"
              class="q-item"
              :class="{ active: selectedBatch?.id === b.id }"
              @click="selectBatch(b.id)"
            >
              <div class="qi-row1">
                <span class="mono qi-no">{{ b.no }}</span>
                <span class="grow" />
                <span v-if="b.status === 'BOUND' && b.all_received" class="mini-pill ok">已完结</span>
                <span v-else-if="b.status === 'BOUND'" class="mini-pill warn">待收实物</span>
                <span v-else-if="Number(b.allocated_qty) > 0" class="mini-pill warn">部分核销</span>
                <span v-else class="mini-pill brand">待核销</span>
              </div>
              <div class="qi-row2">
                <span>箱 <b>{{ b.box }}</b></span>
                <span class="qi-sep">·</span>
                <span class="num">{{ b.week }}</span>
                <span class="qi-sep">·</span>
                <span>{{ b.active_item_count }} 项</span>
                <span v-if="b.suggested_docs?.length && b.status !== 'BOUND'" class="mini-pill ok">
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
                @click="switchQueue('receive')"
              >查看待收实物报废单 ({{ pendingReceiveBfDocs.length }})</el-button>
            </el-empty>
          </template>

          <!-- 待收实物报废单队列 -->
          <template v-else>
            <div
              v-for="d in filteredReceiveDocs"
              :key="d.id"
              class="q-item"
              :class="{ active: selectedRecvDoc?.id === d.id }"
              @click="selectedRecvDocId = d.id"
            >
              <div class="qi-row1">
                <el-checkbox
                  v-if="hasPerm('wh:receive')"
                  :model-value="batchRecvIds.includes(d.id)"
                  size="small"
                  class="qi-chk"
                  @click.stop
                  @change="val => toggleBatchRecv(d.id, val)"
                />
                <span class="mono qi-no">{{ d.no }}</span>
                <span class="grow" />
                <span class="mini-pill warn">待收实物</span>
              </div>
              <div class="qi-row2">
                <span class="num">{{ d.doc_date }}</span>
                <template v-if="d.src_bill_nos?.length">
                  <span class="qi-sep">·</span>
                  <span class="mono">源 {{ d.src_bill_nos[0] }}</span>
                </template>
                <span v-if="d.history_source_only" class="mini-pill muted">历史</span>
              </div>
              <div class="qi-row3">
                <span class="muted num">核销 {{ bfStatsMap[d.id]?.allocatedQty ?? 0 }}/{{ bfStatsMap[d.id]?.totalQty ?? 0 }}</span>
                <span class="grow" />
                <span class="muted num">{{ d.lines.length }} 行</span>
              </div>
            </div>

            <el-empty
              v-if="!filteredReceiveDocs.length"
              description="当前已审核报废单均已确认实物交仓"
              :image-size="46"
              class="q-empty"
            />
          </template>
        </div>
      </aside>

      <!-- 右侧工作区 -->
      <section class="workspace-card">
        <!-- 模式 A：选中报废批次 → 匹配金蝶报废单核销与确认交仓 -->
        <template v-if="queueTab !== 'receive' && selectedBatch">
          <div class="ws-head">
            <div class="ws-title">
              <span class="mono ws-no">{{ selectedBatch.no }}</span>
              <el-tooltip content="复制批次号">
                <el-button link class="copy-ic-btn" @click="doCopy(selectedBatch.no, '批次号')">
                  <el-icon><CopyDocument /></el-icon>
                </el-button>
              </el-tooltip>
              <el-tag size="small" :type="selectedBatch.status === 'BOUND' ? 'success' : 'warning'" effect="plain">
                {{ selectedBatch.status === 'BOUND' ? '已核销' : (Number(selectedBatch.allocated_qty) > 0 ? '部分核销' : '待核销') }}
              </el-tag>
              <span class="meta-chip">报废箱 {{ selectedBatch.box }}</span>
              <span class="meta-chip num">{{ selectedBatch.week }}</span>
              <el-tag v-if="selectedBatch.all_received" size="small" type="success" effect="plain">实物已交仓</el-tag>
              <el-tag v-else-if="selectedBatch.unreceived_doc_count" size="small" type="warning" effect="plain">
                {{ selectedBatch.unreceived_doc_count }} 单待收实物
              </el-tag>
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

          <!-- 核销完成回执条 -->
          <div
            v-if="lastBind && lastBind.batchId === selectedBatch.id"
            class="ws-receipt"
            :class="lastBind.batchRest > 0 || lastBind.leftover.length ? 'warn' : 'ok'"
          >
            <div class="rc-text">
              <b>挂单核销完成（{{ lastBind.docNo }}）</b>：
              <template v-if="lastBind.batchRest > 0">
                报废单量不足，批次仍余 <b>{{ lastBind.batchRest }}</b>，可继续挂下一张报废单；
              </template>
              <template v-else>本批次整件报废已全部核销结案；</template>
              <template v-if="lastBind.receivedNow">已同步确认实物交仓；</template>
              <template v-if="lastBind.leftover.length">
                报废单余未摊量（{{ lastBind.leftover.map(x => `第${x.line_no}行余 ${x.unallocated}`).join('，') }}）已进对账差异
              </template>
            </div>
            <div class="rc-acts">
              <el-button
                v-if="lastBind.leftover.length && hasPerm('recon:view')"
                size="small"
                type="warning"
                plain
                @click="router.push('/recon?tab=diffs')"
              >查看差异 ›</el-button>
              <el-button
                v-if="selectedBatch.status === 'BOUND' && nextOpenBatch"
                size="small"
                type="primary"
                plain
                @click="selectBatch(nextOpenBatch.id)"
              >下一待核批次 ›</el-button>
              <el-button size="small" link @click="lastBind = null">关闭</el-button>
            </div>
          </div>

          <!-- 区 1：批次整件明细 -->
          <div class="ws-section">
            <div class="sec-head">
              <span class="sec-title">
                批次整件明细
                <span class="count-pill">{{ selectedBatch.active_item_count }} 有效项</span>
                <span v-if="selectedBatch.reversed_item_count" class="count-pill">已冲销 {{ selectedBatch.reversed_item_count }}</span>
              </span>
              <span class="muted num">
                已核 <b>{{ selectedBatch.allocated_qty }}</b> / {{ selectedBatch.total_qty }}
                <template v-if="Number(selectedBatch.rest_qty) > 0">（待核 <b style="color: var(--brand)">{{ selectedBatch.rest_qty }}</b>）</template>
              </span>
            </div>

            <el-table :data="selectedBatch.items" size="small" border>
              <el-table-column label="物料与码" min-width="195">
                <template #default="{ row: it }">
                  <div class="cell-stack">
                    <span class="cell-main" :title="it.material">{{ it.material }}</span>
                    <div class="cell-sub">
                      <router-link :to="`/line/${it.line_id}`" class="mono">{{ it.code }}</router-link>
                      <span> · </span>
                      <span class="mono">{{ it.material_code }}</span>
                    </div>
                  </div>
                </template>
              </el-table-column>
              <el-table-column label="来源领料单" width="155" show-overflow-tooltip>
                <template #default="{ row: it }">
                  <el-button
                    v-if="it.source_doc && hasPerm('erp:view')"
                    size="small"
                    link
                    type="primary"
                    class="mono"
                    @click="router.push({ path: '/erp', query: { q: it.source_doc } })"
                  >{{ it.source_doc }}</el-button>
                  <span v-else class="mono muted">{{ it.source_doc || '—' }}</span>
                </template>
              </el-table-column>
              <el-table-column label="报废原因" width="125" show-overflow-tooltip>
                <template #default="{ row: it }">{{ dictName('SCRAP_REASON', it.reason) || it.reason || '—' }}</template>
              </el-table-column>
              <el-table-column label="已核 / 数量" width="102" align="right">
                <template #default="{ row: it }"><span class="num">{{ it.allocated_qty }} / {{ it.qty }} {{ it.unit || '' }}</span></template>
              </el-table-column>
              <el-table-column label="待核余量" width="85" align="right">
                <template #default="{ row: it }">
                  <span v-if="it.reversed" class="muted">—</span>
                  <b v-else class="num" :style="{ color: Number(it.rest) > 0 ? 'var(--brand)' : 'var(--ok)' }">{{ it.rest }}</b>
                </template>
              </el-table-column>
              <el-table-column v-if="selectedBatch.status !== 'BOUND' && pickedBfDoc" label="本次预估" width="88" align="right">
                <template #default="{ row: it }">
                  <b v-if="!it.reversed && scrapSim.eventPreviews[it.event_id]?.willAlloc > 0" class="num sim-alloc">
                    -{{ scrapSim.eventPreviews[it.event_id].willAlloc }}
                  </b>
                  <span v-else class="muted">—</span>
                </template>
              </el-table-column>
              <el-table-column label="状态" width="80" align="center">
                <template #default="{ row: it }">
                  <el-tag v-if="it.reversed" size="small" type="info" effect="plain">已冲销</el-tag>
                  <el-tag v-else-if="Number(it.rest) <= 0" size="small" type="success" effect="plain">已核销</el-tag>
                  <el-tag v-else-if="Number(it.allocated_qty) > 0" size="small" type="warning" effect="plain">部分</el-tag>
                  <el-tag v-else size="small" type="info">待核销</el-tag>
                </template>
              </el-table-column>
            </el-table>
          </div>

          <!-- 区 2：匹配金蝶报废单核销（仅未核销完结批次展示） -->
          <div v-if="selectedBatch.status !== 'BOUND' && hasPerm('disposal:allocate')" class="ws-section">
            <div class="sec-head">
              <span class="sec-title">
                <span class="step-tag sm">步骤 ②</span>
                选择金蝶报废单（BF）核销
              </span>
              <div class="sec-tools">
                <el-checkbox v-model="hideHistorySrc" size="small" @change="load">隐藏历史源单</el-checkbox>
                <el-button v-if="hasPerm('erp:manage')" size="small" link type="primary" @click="emit('open-fetch')">
                  按单号取报废单
                </el-button>
              </div>
            </div>

            <!-- 同源推荐快捷选择 -->
            <div v-if="selectedBatch.suggested_docs?.length" class="sug-bar">
              <span class="sug-label">同源推荐：</span>
              <button
                v-for="sd in selectedBatch.suggested_docs"
                :key="sd.id"
                type="button"
                class="sug-chip"
                :class="{ active: pickedBfId === sd.id }"
                @click="pickedBfId = sd.id"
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
                />
              </el-select>
            </div>

            <!-- 报废单明细与实时试算 + 一步确认交仓 -->
            <div v-if="pickedBfDoc" class="bf-preview">
              <div class="bfp-head">
                <span class="mono"><b>{{ pickedBfDoc.no }}</b></span>
                <el-tag :type="pickedBfDoc.erp_approved ? 'success' : 'warning'" size="small" effect="plain">
                  {{ pickedBfDoc.erp_approved ? '金蝶已审核' : (pickedBfDoc.erp_doc_status_name || '未审核') }}
                </el-tag>
                <el-tag :type="pickedBfDoc.received ? 'success' : 'info'" size="small" effect="plain">
                  {{ pickedBfDoc.received ? '已收实物' : '待收实物' }}
                </el-tag>
                <span class="grow" />
                <el-button
                  v-if="hasPerm('erp:view')"
                  size="small"
                  link
                  type="primary"
                  @click="router.push({ path: '/erp', query: { q: pickedBfDoc.no } })"
                >单据底账 ›</el-button>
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
                <el-table-column label="源领料单" width="145" show-overflow-tooltip>
                  <template #default="{ row: l }">
                    <span class="mono muted">{{ l.src_bill_no || '—' }}</span>
                  </template>
                </el-table-column>
                <el-table-column label="待摊 / 总量" width="110" align="right">
                  <template #default="{ row: l }"><b class="num">{{ l.unallocated_qty ?? l.qty }}</b> / {{ l.qty }}</template>
                </el-table-column>
                <el-table-column label="本次预估" width="88" align="right">
                  <template #default="{ row: l }">
                    <span v-if="scrapSim.linePreviews[l.id]?.willAlloc > 0" class="num sim-alloc">
                      +{{ scrapSim.linePreviews[l.id].willAlloc }}
                    </span>
                    <span v-else class="muted">—</span>
                  </template>
                </el-table-column>
                <el-table-column label="核销后余量" width="90" align="right">
                  <template #default="{ row: l }">
                    <span v-if="scrapSim.linePreviews[l.id]?.after <= 0" class="sim-zero">已摊平</span>
                    <span v-else class="num sim-left">{{ scrapSim.linePreviews[l.id]?.after }}</span>
                  </template>
                </el-table-column>
              </el-table>

              <div class="alloc-footer">
                <div class="af-info">
                  <template v-if="scrapSim.allocCount > 0">
                    <div>
                      预估核销 <b class="num" style="color: var(--ok)">{{ scrapSim.totalAllocQty }}</b>（{{ scrapSim.allocCount }} 笔）
                      <span v-if="scrapSim.eventRemains.length" style="color: var(--warn)"> · 批次余 {{ scrapSim.eventRemains.length }} 项待续挂</span>
                      <span v-else style="color: var(--ok)"> · 本批将全部完结</span>
                    </div>
                  </template>
                  <span v-else class="bad-txt">所选报废单待摊物料与本批次剩余整件不匹配。</span>
                </div>
                <div class="af-actions">
                  <el-checkbox v-if="canAlsoReceiveBf" v-model="alsoConfirmReceive" size="small">
                    同时确认实物交仓
                  </el-checkbox>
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
              </div>
            </div>
          </div>

          <!-- 区 3：已关联报废单与实物交仓记录 -->
          <div class="ws-section">
            <div class="sec-head">
              <span class="sec-title">
                已关联报废单
                <span class="count-pill">{{ selectedBatch.erp_docs?.length || 0 }}</span>
              </span>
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
                    <span class="num">本批核销 <b>{{ ed.allocated_qty }}</b></span>
                  </div>
                  <div class="ld-sub">
                    {{ ed.received ? `实物已由 ${ed.received_by || '专员'} 于 ${ed.received_at || '—'} 确认交仓` : '待确认实物交仓' }}
                  </div>
                </div>
                <div class="ld-acts">
                  <el-tag v-if="ed.received" size="small" type="success" effect="plain">已收实物</el-tag>
                  <el-button
                    v-else-if="hasPerm('wh:receive')"
                    size="small"
                    type="success"
                    plain
                    :disabled="!ed.erp_approved"
                    :loading="receivingId === ed.id"
                    @click="confirmReceive(ed)"
                  >确认实物</el-button>
                  <el-button
                    v-if="hasPerm('erp:view')"
                    size="small"
                    link
                    type="primary"
                    @click="router.push({ path: '/erp', query: { q: ed.no } })"
                  >单据底账 ›</el-button>
                </div>
              </div>
            </div>
            <div v-else class="muted" style="font-size: 12.5px">尚未关联金蝶报废单。</div>
          </div>
        </template>

        <!-- 模式 B：待收实物报废单确认卡片 -->
        <template v-else-if="queueTab === 'receive' && selectedRecvDoc">
          <div class="ws-head">
            <div class="ws-title">
              <span class="mono ws-no">{{ selectedRecvDoc.no }}</span>
              <el-tag size="small" type="success" effect="plain">金蝶已审核</el-tag>
              <el-tag size="small" effect="plain" :type="srcScopeMeta(selectedRecvDoc).type">
                {{ srcScopeMeta(selectedRecvDoc).label }}
              </el-tag>
            </div>
            <div class="ws-actions">
              <el-button
                v-if="hasPerm('wh:receive') && !selectedRecvDoc.received"
                size="small"
                type="success"
                :loading="receivingId === selectedRecvDoc.id"
                @click="confirmReceive(selectedRecvDoc)"
              ><el-icon><Checked /></el-icon>确认实物交仓</el-button>
              <el-button
                v-if="hasPerm('erp:view')"
                size="small"
                @click="router.push({ path: '/erp', query: { q: selectedRecvDoc.no } })"
              >单据底账</el-button>
            </div>
          </div>

          <div class="meta-band">
            <div class="kv"><div class="kv-k">单据日期</div><div class="kv-v num">{{ selectedRecvDoc.doc_date }}</div></div>
            <div class="kv"><div class="kv-k">核销进度</div><div class="kv-v num">{{ bfStatsMap[selectedRecvDoc.id]?.allocatedQty ?? 0 }} / {{ bfStatsMap[selectedRecvDoc.id]?.totalQty ?? 0 }}</div></div>
            <div class="kv"><div class="kv-k">源领料单</div><div class="kv-v mono">{{ selectedRecvDoc.src_bill_nos?.join('、') || '—' }}</div></div>
            <div class="kv"><div class="kv-k">单据备注</div><div class="kv-v">{{ selectedRecvDoc.remark || '—' }}</div></div>
          </div>

          <div class="ws-section">
            <div class="sec-head"><span class="sec-title">报废单明细（{{ selectedRecvDoc.lines.length }} 行）</span></div>
            <el-table :data="selectedRecvDoc.lines" size="small" border>
              <el-table-column prop="line_no" label="行" width="48" align="center" />
              <el-table-column label="物料" min-width="200">
                <template #default="{ row: l }">
                  <div class="cell-stack">
                    <span class="cell-main">{{ l.material }}</span>
                    <span class="cell-sub mono">{{ l.material_code }}<template v-if="l.spec"> · {{ l.spec }}</template></span>
                  </div>
                </template>
              </el-table-column>
              <el-table-column label="数量" width="105" align="right">
                <template #default="{ row: l }"><b class="num">{{ l.qty }}</b> {{ l.unit }}</template>
              </el-table-column>
              <el-table-column label="核销进度" width="110" align="right">
                <template #default="{ row: l }"><span class="num">{{ l.allocated_qty ?? 0 }} / {{ l.qty }}</span></template>
              </el-table-column>
              <el-table-column label="源领料单" width="160">
                <template #default="{ row: l }"><span class="mono muted">{{ l.src_bill_no || '—' }}</span></template>
              </el-table-column>
            </el-table>
          </div>
        </template>

        <div v-else class="ws-empty">
          <el-empty
            :description="queueTab === 'receive' ? '当前已审核报废单均已确认实物交仓' : '请在左侧选择报废批次'"
            :image-size="60"
          />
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
import { docQtyStats, fmtQty, fromMilli, simulateAllocation, srcScopeMeta, toMilli } from '../disposalFlow'
import { hasPerm } from '../store'
import { useRefresh } from '../useRefresh'
import { copyText, dictName } from '../utils'

const props = defineProps({ embedded: { type: Boolean, default: false } })
const emit = defineEmits(['changed', 'open-fetch'])
const router = useRouter()

const loading = ref(false)
const building = ref(false)
const binding = ref(false)
const receivingId = ref(null)
const receivingBatchDocs = ref(false)
const batchRecving = ref(false)

const unbatched = ref([])
const batches = ref([])
const bfDocs = ref([])

const unbatchedExpanded = ref(false)
const queueTab = ref('open') // open | bound | receive
const q = ref('')
const hideHistorySrc = ref(true)

const selectedBatchId = ref(null)
const selectedRecvDocId = ref(null)
const pickedBfId = ref(null)
const batchRecvIds = ref([])
const alsoConfirmReceive = ref(true)
const lastBind = ref(null)

const unbatchedGroups = computed(() => {
  const m = new Map()
  for (const it of unbatched.value) {
    const box = it.box || '未指定'
    if (!m.has(box)) m.set(box, { box, items: [], totalM: 0 })
    const g = m.get(box)
    g.items.push(it)
    g.totalM += toMilli(it.rest)
  }
  return [...m.values()].map(g => ({ ...g, totalQty: fmtQty(fromMilli(g.totalM)) }))
})

const bfStatsMap = computed(() => {
  const out = {}
  for (const d of bfDocs.value) out[d.id] = docQtyStats(d)
  return out
})

const openBatches = computed(() => batches.value.filter(b => b.status !== 'BOUND'))
const boundBatches = computed(() => batches.value.filter(b => b.status === 'BOUND'))
const pendingReceiveBfDocs = computed(() => bfDocs.value.filter(d => d.erp_approved && !d.received))

const filteredBatches = computed(() => {
  const list = queueTab.value === 'bound' ? boundBatches.value : openBatches.value
  const kw = q.value.trim().toLowerCase()
  if (!kw) return list
  return list.filter(b => {
    const hay = [
      b.no, b.box, b.week,
      ...(b.erp_docs || []).map(d => d.no),
      ...(b.items || []).flatMap(it => [it.material, it.material_code, it.code, it.source_doc])
    ]
    return hay.some(v => String(v || '').toLowerCase().includes(kw))
  })
})

const selectedBatch = computed(() => {
  if (selectedBatchId.value) {
    const f = filteredBatches.value.find(b => b.id === selectedBatchId.value)
    if (f) return f
  }
  return filteredBatches.value[0] || null
})

const nextOpenBatch = computed(() =>
  openBatches.value.find(b => b.id !== selectedBatch.value?.id) || null
)

const pickerBfDocs = computed(() =>
  bfDocs.value.filter(d => !d.history_source_only && (bfStatsMap.value[d.id]?.unallocM || 0) > 0)
)
const pickedBfDoc = computed(() => bfDocs.value.find(d => d.id === pickedBfId.value) || null)

const scrapSim = computed(() => {
  if (!pickedBfDoc.value || !selectedBatch.value) {
    return { linePreviews: {}, eventPreviews: {}, allocCount: 0, totalAllocQty: 0, leftoverLines: [], eventRemains: [] }
  }
  return simulateAllocation(pickedBfDoc.value, selectedBatch.value.items || [])
})

const canAlsoReceiveBf = computed(() =>
  Boolean(hasPerm('wh:receive') && pickedBfDoc.value?.erp_approved && !pickedBfDoc.value?.received)
)
const canBindBatch = computed(() =>
  Boolean(
    hasPerm('disposal:allocate')
    && selectedBatch.value
    && selectedBatch.value.status !== 'BOUND'
    && pickedBfDoc.value?.erp_approved
    && scrapSim.value.allocCount > 0
  )
)
const bindBlockedReason = computed(() => {
  if (!pickedBfDoc.value) return '请先选择金蝶报废单'
  if (!pickedBfDoc.value.erp_approved) return '该报废单在金蝶尚未审核或已作废'
  if (scrapSim.value.allocCount <= 0) return '报废单物料与本批次剩余整件不匹配'
  return ''
})

// 待收实物单队列
const filteredReceiveDocs = computed(() => {
  const kw = q.value.trim().toLowerCase()
  if (!kw) return pendingReceiveBfDocs.value
  return pendingReceiveBfDocs.value.filter(d =>
    [d.no, d.remark, ...(d.src_bill_nos || []), ...(d.lines || []).flatMap(l => [l.material_code, l.material])]
      .some(v => String(v || '').toLowerCase().includes(kw))
  )
})
const selectedRecvDoc = computed(() => {
  if (selectedRecvDocId.value) {
    const f = filteredReceiveDocs.value.find(d => d.id === selectedRecvDocId.value)
    if (f) return f
  }
  return filteredReceiveDocs.value[0] || null
})
const allBatchRecvChecked = computed(() =>
  filteredReceiveDocs.value.length > 0 && filteredReceiveDocs.value.every(d => batchRecvIds.value.includes(d.id))
)
const someBatchRecvChecked = computed(() =>
  batchRecvIds.value.length > 0 && !allBatchRecvChecked.value
)

watch(filteredReceiveDocs, list => {
  const valid = new Set(list.map(d => d.id))
  batchRecvIds.value = batchRecvIds.value.filter(id => valid.has(id))
})

watch(selectedBatch, b => {
  if (!b || b.status === 'BOUND') {
    pickedBfId.value = null
    return
  }
  const bestSug = (b.suggested_docs || []).find(s => s.erp_approved) || (b.suggested_docs || [])[0]
  if (bestSug && bfDocs.value.some(d => d.id === bestSug.id)) {
    pickedBfId.value = bestSug.id
  } else if (!pickerBfDocs.value.some(d => d.id === pickedBfId.value)) {
    pickedBfId.value = pickerBfDocs.value[0]?.id ?? null
  }
})

function batchPct(b) {
  const tot = toMilli(b.total_qty)
  if (tot <= 0) return 100
  return Math.min(100, Math.round((toMilli(b.allocated_qty) / tot) * 100))
}

function switchQueue(tab) {
  queueTab.value = tab
  batchRecvIds.value = []
}

function selectBatch(id) {
  selectedBatchId.value = id
}

function toggleBatchRecv(id, checked) {
  if (checked) {
    if (!batchRecvIds.value.includes(id)) batchRecvIds.value = [...batchRecvIds.value, id]
  } else {
    batchRecvIds.value = batchRecvIds.value.filter(x => x !== id)
  }
}
function toggleAllBatchRecv(checked) {
  batchRecvIds.value = checked ? filteredReceiveDocs.value.map(d => d.id) : []
}

async function doCopy(val, label) {
  const ok = await copyText(val)
  ElMessage[ok ? 'success' : 'warning'](ok ? `已复制${label}：${val}` : '复制失败')
}

async function load() {
  loading.value = true
  try {
    const docParams = new URLSearchParams({ doc_type: 'BF' })
    if (hideHistorySrc.value) docParams.set('exclude_history_src', 'true')
    const [uRows, bRows, dRows] = await Promise.all([
      api.get('/api/scrap/pending?unbatched_only=true'),
      api.get('/api/scrap/batches'),
      api.get(`/api/erp/docs?${docParams.toString()}`)
    ])
    unbatched.value = uRows || []
    batches.value = bRows || []
    bfDocs.value = dRows || []
    if (!openBatches.value.length && boundBatches.value.length && queueTab.value === 'open') {
      selectedBatchId.value = null
    }
  } finally {
    loading.value = false
  }
}

async function buildBatches() {
  building.value = true
  try {
    const r = await api.post('/api/scrap/batches/build')
    const created = r.created || []
    if (created.length) {
      ElMessage.success(`已按箱生成 ${created.length} 个报废批次：${created.join('、')}`)
      queueTab.value = 'open'
    } else {
      ElMessage.info('没有需要生成批次的整件报废')
    }
    await load()
    emit('changed')
  } finally {
    building.value = false
  }
}

async function bindSelectedBatch() {
  if (!canBindBatch.value || binding.value) return
  const batch = selectedBatch.value
  const doc = pickedBfDoc.value
  const wantReceive = canAlsoReceiveBf.value && alsoConfirmReceive.value
  binding.value = true
  try {
    const r = await api.post(`/api/scrap/batches/${batch.id}/bind?erp_doc_id=${doc.id}`)
    let receivedNow = false
    if (wantReceive) {
      try {
        await api.post(`/api/erp/docs/${doc.id}/receive`)
        receivedNow = true
      } catch {
        ElMessage.warning('报废核销已成功，但自动确认实物交仓未完成，请手动确认')
      }
    }
    const batchRest = Number(r.batch_rest || 0)
    lastBind.value = {
      batchId: batch.id,
      docNo: doc.no,
      batchRest,
      leftover: r.leftover || [],
      receivedNow
    }
    ElMessage.success(
      batchRest > 0
        ? `已部分核销，批次仍余 ${r.batch_rest}`
        : (receivedNow ? `批次 ${batch.no} 已核销完结并确认实物交仓` : `批次 ${batch.no} 已核销完结`)
    )
    await load()
    emit('changed')
  } finally {
    binding.value = false
  }
}

async function confirmReceive(doc) {
  receivingId.value = doc.id
  try {
    await api.post(`/api/erp/docs/${doc.id}/receive`)
    ElMessage.success(`已确认 ${doc.no} 实物交仓`)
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
    if (ids.length === 1) await api.post(`/api/erp/docs/${ids[0]}/receive`)
    else await api.post('/api/erp/docs/receive-batch', { doc_ids: ids })
    ElMessage.success(`已确认 ${ids.length} 张关联报废单实物交仓`)
    await load()
    emit('changed')
  } finally {
    receivingBatchDocs.value = false
  }
}

async function confirmReceiveBatch() {
  if (!batchRecvIds.value.length || batchRecving.value) return
  try {
    await ElMessageBox.confirm(
      `确认批量标记已选 ${batchRecvIds.value.length} 张已审核报废单为「实物已交仓」？`,
      '批量确认实物交仓',
      { type: 'info', confirmButtonText: '确认交仓' }
    )
  } catch { return }
  batchRecving.value = true
  try {
    const r = await api.post('/api/erp/docs/receive-batch', { doc_ids: batchRecvIds.value })
    ElMessage.success(`已批量确认 ${r.count} 张报废单实物交仓`)
    batchRecvIds.value = []
    await load()
    emit('changed')
  } finally {
    batchRecving.value = false
  }
}

function openPendingQueue() {
  queueTab.value = 'open'
}

async function openReceiveQueue(targetDocId = null) {
  queueTab.value = 'receive'
  if (targetDocId && !bfDocs.value.some(d => d.id === targetDocId) && hideHistorySrc.value) {
    hideHistorySrc.value = false
    await load()
  }
  if (targetDocId) selectedRecvDocId.value = targetDocId
}

async function focusDoc(docId) {
  let target = bfDocs.value.find(d => d.id === docId)
  if (!target && hideHistorySrc.value) {
    hideHistorySrc.value = false
    await load()
    target = bfDocs.value.find(d => d.id === docId)
  } else if (!target) {
    await load()
    target = bfDocs.value.find(d => d.id === docId)
  }
  if (!target) return
  const st = docQtyStats(target)
  if (!target.history_source_only && st.unallocM > 0 && openBatches.value.length) {
    queueTab.value = 'open'
    const matchedBatch = openBatches.value.find(b => (b.suggested_docs || []).some(sd => sd.id === target.id)) || openBatches.value[0]
    selectedBatchId.value = matchedBatch.id
    pickedBfId.value = target.id
  } else if (target.erp_approved && !target.received) {
    queueTab.value = 'receive'
    selectedRecvDocId.value = target.id
  }
}

defineExpose({ load, openPendingQueue, openReceiveQueue, focusDoc })
useRefresh(load)
</script>

<style scoped>
.scrap-wb { min-width: 0; display: flex; flex-direction: column; gap: 12px; }

.step1-card {
  background: #fffdf7;
  border: 1px solid #f4daa4;
  border-radius: 10px;
  padding: 10px 14px;
}
.s1-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
}
.s1-left, .s1-acts { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.s1-title { font-size: 13.5px; font-weight: 600; color: var(--ink); }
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
.box-chips { display: flex; gap: 6px; flex-wrap: wrap; }
.box-chip {
  font-size: 12px;
  padding: 2px 8px;
  border-radius: 6px;
  background: #fff;
  border: 1px solid #eed69f;
  color: var(--ink2);
}
.step1-done-strip {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 8px 12px;
  border-radius: 8px;
  background: #f5fbf7;
  border: 1px solid #d4ebd9;
  font-size: 12.5px;
  color: var(--ink2);
}

.workbench {
  display: grid;
  grid-template-columns: 300px minmax(0, 1fr);
  gap: 16px;
  align-items: start;
}

.queue-pane {
  background: var(--surface);
  border: 1px solid var(--line);
  border-radius: 10px;
  padding: 12px;
  position: sticky;
  top: 12px;
  display: flex;
  flex-direction: column;
  gap: 10px;
  max-height: calc(100vh - 190px);
}
.q-tabs {
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  background: #f3f6fb;
  border-radius: 8px;
  padding: 3px;
  gap: 2px;
}
.q-tab {
  border: none;
  background: transparent;
  padding: 6px 4px;
  border-radius: 6px;
  font-size: 12px;
  color: var(--ink2);
  cursor: pointer;
  font-weight: 500;
}
.q-tab.on {
  background: #fff;
  color: var(--brand);
  font-weight: 600;
  box-shadow: 0 1px 2px rgba(15, 23, 42, 0.06);
}
.q-cnt { font-variant-numeric: tabular-nums; margin-left: 2px; }
.q-cnt.warn { color: var(--warn); font-weight: 700; }

.q-meta-row { display: flex; align-items: center; gap: 6px; font-size: 12px; }
.q-meta-row .grow { flex: 1; }
.q-batch-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 6px 8px;
  border-radius: 7px;
  background: #f4faf6;
  border: 1px solid #cdebd7;
}
.q-list {
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 6px;
  min-height: 200px;
  padding-right: 2px;
}
.q-item {
  border: 1px solid var(--line-soft);
  border-radius: 8px;
  padding: 9px 10px;
  cursor: pointer;
  display: flex;
  flex-direction: column;
  gap: 5px;
}
.q-item:hover { background: #fafcff; border-color: #c8dcf7; }
.q-item.active { background: #f2f7ff; border-color: var(--brand); }

.qi-row1, .qi-row2, .qi-row3 { display: flex; align-items: center; gap: 6px; min-width: 0; }
.qi-row1 .grow, .qi-row3 .grow { flex: 1; }
.qi-no { font-size: 13px; font-weight: 700; color: var(--ink); }
.qi-row2 { font-size: 11.5px; color: var(--ink2); }
.qi-sep { color: #cbd5e1; }
.qi-prog { font-size: 11.5px; color: var(--ink2); white-space: nowrap; }
.prog-track { flex: 1; height: 5px; background: #edf2f7; border-radius: 3px; overflow: hidden; }
.prog-fill { height: 100%; background: var(--brand); border-radius: 3px; }
.prog-fill.done { background: var(--ok); }
.prog-fill.partial { background: var(--warn); }

.mini-pill { font-size: 11px; padding: 1px 6px; border-radius: 999px; font-weight: 600; white-space: nowrap; }
.mini-pill.ok { background: #e7f6ee; color: var(--ok); }
.mini-pill.brand { background: #e8f1ff; color: var(--brand); }
.mini-pill.warn { background: #fef3c7; color: var(--warn); }
.mini-pill.muted { background: #f1f5f9; color: var(--ink3); font-weight: 500; }

.workspace-card {
  background: var(--surface);
  border: 1px solid var(--line);
  border-radius: 10px;
  overflow: hidden;
  min-height: 440px;
}
.ws-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 14px 18px;
  border-bottom: 1px solid var(--line-soft);
  flex-wrap: wrap;
}
.ws-title { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.ws-no { font-size: 16px; font-weight: 700; color: var(--ink); }
.meta-chip { font-size: 12px; padding: 2px 8px; border-radius: 6px; background: var(--surface-sub); color: var(--ink2); border: 1px solid var(--line-soft); }

.ws-receipt {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 10px 18px;
  font-size: 12.5px;
  border-bottom: 1px solid var(--line-soft);
  flex-wrap: wrap;
}
.ws-receipt.ok { background: #effbf3; color: #166534; }
.ws-receipt.warn { background: #fff9eb; color: #92400e; }
.rc-acts { display: flex; align-items: center; gap: 6px; }

.meta-band {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 12px;
  padding: 12px 18px;
  background: var(--surface-sub);
  border-bottom: 1px solid var(--line-soft);
}
.kv-k { font-size: 11.5px; color: var(--ink3); margin-bottom: 2px; }
.kv-v { font-size: 13px; color: var(--ink); font-weight: 500; word-break: break-all; }

.ws-section { padding: 14px 18px; border-bottom: 1px solid var(--line-soft); }
.ws-section:last-child { border-bottom: none; }
.sec-head { display: flex; align-items: center; justify-content: space-between; gap: 10px; margin-bottom: 10px; flex-wrap: wrap; }
.sec-title { display: inline-flex; align-items: center; gap: 8px; font-size: 13.5px; font-weight: 600; color: var(--ink); }
.sec-tools { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }

.sug-bar { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; margin-bottom: 10px; }
.sug-label { font-size: 12px; color: var(--ink2); font-weight: 600; }
.sug-chip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 4px 10px;
  border-radius: 999px;
  border: 1px solid #c9dff9;
  background: #f5f9ff;
  color: var(--ink);
  font-size: 12px;
  cursor: pointer;
}
.sug-chip.active { background: var(--brand); border-color: var(--brand); color: #fff; }
.sug-sub { opacity: 0.8; }
.sug-warn { padding: 0 4px; border-radius: 4px; background: #fef3c7; color: var(--warn); font-size: 11px; }

.picker-row { display: flex; gap: 10px; align-items: center; }

.bf-preview {
  margin-top: 12px;
  padding: 12px;
  border-radius: 8px;
  border: 1px solid var(--line);
  background: var(--surface-sub);
}
.bfp-head { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.bfp-head .grow { flex: 1; }

.sim-alloc { color: var(--ok); font-weight: 700; }
.sim-zero { color: var(--ok); font-size: 12px; font-weight: 600; }
.sim-left { color: var(--warn); font-weight: 600; }
.bad-txt { color: var(--bad); font-size: 12.5px; font-weight: 500; }

.alloc-footer {
  margin-top: 10px;
  padding: 10px 12px;
  border-radius: 8px;
  background: #fff;
  border: 1px solid #d9e6fa;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}
.af-info { font-size: 13px; }
.af-actions { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; }

.linked-docs { display: flex; flex-direction: column; gap: 8px; }
.ld-card {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 10px 12px;
  border: 1px solid var(--line);
  border-radius: 8px;
  background: var(--surface-sub);
  flex-wrap: wrap;
}
.ld-top { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; font-size: 13px; }
.ld-no { font-weight: 700; color: var(--ink); }
.ld-sub { font-size: 12px; color: var(--ink2); margin-top: 3px; }
.ld-acts { display: flex; align-items: center; gap: 8px; }

.ws-empty { padding: 48px 16px; }

@media (max-width: 980px) {
  .workbench { grid-template-columns: 1fr; }
  .queue-pane { position: static; max-height: none; }
  .meta-band { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
</style>
