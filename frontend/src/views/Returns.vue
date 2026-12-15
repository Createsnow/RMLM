<template>
  <div class="ret-wb">
    <div v-if="!embedded" class="page-head">
      <div class="head-title">
        <h2>退库核销</h2>
        <span class="sub">先选金蝶退料单，再核销同源或同物料退库登记；单据卡片内可直接确认实物收货</span>
      </div>
    </div>

    <div class="workbench" v-loading="loading">
      <!-- 左侧：金蝶退料单（TL）队列 -->
      <aside class="queue-pane">
        <div class="q-tabs">
          <button
            type="button"
            class="q-tab"
            :class="{ on: queueTab === 'pending' }"
            @click="switchQueue('pending')"
          >待核销 <span class="q-cnt">{{ unallocDocs.length }}</span></button>
          <button
            type="button"
            class="q-tab"
            :class="{ on: queueTab === 'receive' }"
            @click="switchQueue('receive')"
          >待收实物 <span class="q-cnt" :class="{ warn: pendingReceiveDocs.length > 0 }">{{ pendingReceiveDocs.length }}</span></button>
          <button
            type="button"
            class="q-tab"
            :class="{ on: queueTab === 'all' }"
            @click="switchQueue('all')"
          >全部 <span class="q-cnt">{{ docs.length }}</span></button>
        </div>

        <el-input
          v-model="docQ"
          size="small"
          clearable
          placeholder="搜退料单号 / 源领料单 / 物料 / 备注"
          class="q-search"
        >
          <template #prefix><el-icon><Search /></el-icon></template>
        </el-input>

        <div class="q-meta-row">
          <el-checkbox v-model="hideHistorySrc" size="small" @change="load">隐藏历史源单</el-checkbox>
          <span class="grow" />
          <span class="muted num">{{ filteredDocs.length }} 单</span>
        </div>

        <!-- 批量实物收货确认条（在待收实物视图且具备权限时展示） -->
        <div v-if="queueTab === 'receive' && hasPerm('wh:receive') && filteredDocs.length" class="q-batch-bar">
          <el-checkbox
            :model-value="allBatchRecvChecked"
            :indeterminate="someBatchRecvChecked"
            size="small"
            @change="toggleAllBatchRecv"
          >全选 ({{ batchRecvIds.length }}/{{ receivableInView.length }})</el-checkbox>
          <el-button
            size="small"
            type="primary"
            :loading="batchRecving"
            :disabled="!batchRecvIds.length"
            @click="confirmReceiveBatch"
          >批量确认实物</el-button>
        </div>

        <div class="q-list">
          <div
            v-for="d in filteredDocs"
            :key="d.id"
            class="q-item"
            :class="{ active: viewMode === 'doc' && selectedDocId === d.id }"
            @click="selectDoc(d.id)"
          >
            <!-- 第 1 行：单据号 + 金蝶状态 + 实物收货状态 -->
            <div class="qi-row1">
              <el-checkbox
                v-if="queueTab === 'receive' && hasPerm('wh:receive') && d.erp_approved && !d.received"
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

            <!-- 第 2 行：日期 · 源单 · 历史标 -->
            <div class="qi-row2">
              <span class="num">{{ d.doc_date }}</span>
              <template v-if="d.src_bill_nos?.length">
                <span class="qi-sep">·</span>
                <span class="mono qi-src" :title="d.src_bill_nos.join('、')">源 {{ d.src_bill_nos[0] }}</span>
              </template>
              <span v-if="d.history_source_only" class="mini-tag info">历史源单</span>
            </div>

            <!-- 第 3 行：核销进度条 + 同源待退命中提示 -->
            <div class="qi-row3">
              <div class="prog-track">
                <div
                  class="prog-fill"
                  :class="{ done: docStatsMap[d.id]?.allocState === 'DONE', partial: docStatsMap[d.id]?.allocState === 'PARTIAL' }"
                  :style="{ width: `${docStatsMap[d.id]?.pct || 0}%` }"
                />
              </div>
              <span class="qi-prog num">
                {{ docStatsMap[d.id]?.allocatedQty ?? 0 }}/{{ docStatsMap[d.id]?.totalQty ?? 0 }}
              </span>
              <span v-if="docStatsMap[d.id]?.unallocM > 0 && docMatchMap[d.id]?.sourceMatched" class="match-chip ok">
                同源 {{ docMatchMap[d.id].sourceMatched }}
              </span>
              <span v-else-if="docStatsMap[d.id]?.unallocM > 0 && docMatchMap[d.id]?.crossDoc" class="match-chip brand">
                同料 {{ docMatchMap[d.id].crossDoc }}
              </span>
            </div>
          </div>

          <el-empty
            v-if="!filteredDocs.length"
            :description="queueEmptyText"
            :image-size="46"
            class="q-empty"
          >
            <el-button
              v-if="queueTab === 'pending' && pendingReceiveDocs.length"
              size="small"
              link
              type="primary"
              @click="switchQueue('receive')"
            >查看待收实物 ({{ pendingReceiveDocs.length }})</el-button>
            <el-button
              v-else-if="hasPerm('erp:manage')"
              size="small"
              link
              type="primary"
              @click="emit('open-fetch')"
            >按单号从金蝶取单</el-button>
          </el-empty>
        </div>

        <!-- 底部固定入口：随时查看全部待分摊退库池 -->
        <button
          type="button"
          class="pool-entry"
          :class="{ active: viewMode === 'pool' }"
          @click="openPoolView"
        >
          <span class="pe-left">
            <span class="pe-title">待分摊退库池总览</span>
            <span class="pe-sub">{{ overdueCount ? `含 ${overdueCount} 条超期预警` : '查看全部未核销退库登记' }}</span>
          </span>
          <span class="count-pill" :class="{ danger: overdueCount > 0, warn: !overdueCount && rows.length > 0 }">
            {{ rows.length }}
          </span>
        </button>
      </aside>

      <!-- 右侧：通透统一核销与收货工作区 -->
      <section class="workspace-card">
        <!-- 视图 A：选中单张退料单的核销与内嵌实物确认工作区 -->
        <template v-if="viewMode === 'doc' && selectedDoc">
          <!-- 区 1：单据头 + 内嵌实物收货确认主操作 -->
          <div class="ws-head">
            <div class="ws-title">
              <span class="mono ws-no">{{ selectedDoc.no }}</span>
              <el-tooltip content="复制退料单号">
                <el-button link class="copy-ic-btn" @click="doCopy(selectedDoc.no, '退料单号')">
                  <el-icon><CopyDocument /></el-icon>
                </el-button>
              </el-tooltip>

              <span class="status-pill" :class="selectedDocAllocPill.cls">
                {{ selectedDocAllocPill.label }}
              </span>

              <span
                class="status-pill"
                :class="selectedDoc.erp_cancel_status === 'B' ? 'bad' : selectedDoc.erp_approved ? 'ok' : 'warn'"
              >
                {{ selectedDoc.erp_cancel_status === 'B' ? '金蝶已作废' : (selectedDoc.erp_approved ? '金蝶已审核' : `金蝶${selectedDoc.erp_doc_status_name || '未审核'}`) }}
              </span>

              <el-tag size="small" effect="plain" :type="srcScopeMeta(selectedDoc).type">
                {{ srcScopeMeta(selectedDoc).label }}
              </el-tag>
            </div>

            <div class="ws-actions">
              <!-- 内嵌实物收货确认 -->
              <template v-if="selectedDoc.received">
                <span class="recv-done-chip">
                  <el-icon><CircleCheck /></el-icon>
                  实物已收货
                  <span v-if="selectedDoc.received_by" class="recv-meta">· {{ selectedDoc.received_by }}</span>
                  <span v-if="selectedDoc.received_at" class="recv-meta num">{{ shortTime(selectedDoc.received_at) }}</span>
                </span>
              </template>
              <template v-else-if="hasPerm('wh:receive')">
                <el-tooltip
                  :disabled="!!selectedDoc.erp_approved"
                  content="单据在金蝶审核生效后才可确认实物收货"
                  placement="bottom"
                >
                  <span>
                    <el-button
                      size="small"
                      type="success"
                      :plain="selectedDocStats.unallocM > 0"
                      :loading="receivingId === selectedDoc.id"
                      :disabled="!selectedDoc.erp_approved"
                      @click="confirmReceive(selectedDoc)"
                    >
                      <el-icon><Checked /></el-icon>确认实物收货
                    </el-button>
                  </span>
                </el-tooltip>
              </template>
              <span v-else class="muted">待实物确认</span>

              <el-button
                v-if="hasPerm('erp:view')"
                size="small"
                @click="router.push({ path: '/erp', query: { tab: 'dispose', q: selectedDoc.no } })"
              >单据镜像</el-button>
            </div>
          </div>

          <!-- 门禁提示条 -->
          <div v-if="!selectedDoc.erp_approved" class="ws-banner warn">
            <el-icon><WarningFilled /></el-icon>
            <span>该退料单在金蝶尚未审核或已作废，仅可预览匹配；审核生效后才可执行分摊核销与实物收货确认。</span>
          </div>
          <div v-else-if="selectedDoc.history_source_only" class="ws-banner info">
            <el-icon><InfoFilled /></el-icon>
            <span>该单源领料单不在本系统新台账中（历史源单），默认免计新台账对账差异；如需留痕交仓，可直接点击右上角「确认实物收货」。</span>
          </div>

          <!-- 核销完成后的闭环衔接回执条 -->
          <div v-if="lastReceipt && lastReceipt.docId === selectedDoc.id" class="ws-receipt" :class="lastReceipt.leftover.length ? 'warn' : 'ok'">
            <div class="rc-text">
              <b>分摊核销完成</b>：已生成 {{ lastReceipt.allocations }} 条分摊
              <template v-if="lastReceipt.source_matched">（同源匹配 {{ lastReceipt.source_matched }} 条）</template>
              <template v-if="lastReceipt.cross_doc"> · 含跨单匹配</template>
              <template v-if="lastReceipt.leftover.length">
                ；单据仍有未摊完余量（{{ lastReceipt.leftover.map(x => `第${x.line_no}行余 ${x.unallocated}`).join('，') }}），已自动计入对账差异
              </template>
            </div>
            <div class="rc-acts">
              <el-button
                v-if="!selectedDoc.received && selectedDoc.erp_approved && hasPerm('wh:receive')"
                size="small"
                type="success"
                :loading="receivingId === selectedDoc.id"
                @click="confirmReceive(selectedDoc)"
              >立即确认该单实物收货</el-button>
              <el-button
                v-if="lastReceipt.leftover.length && hasPerm('recon:view')"
                size="small"
                type="warning"
                plain
                @click="router.push('/recon?tab=diffs')"
              >前往对账关账 ›</el-button>
              <el-button
                v-if="nextUnallocDoc && selectedDocStats.unallocM <= 0"
                size="small"
                type="primary"
                plain
                @click="selectDoc(nextUnallocDoc.id)"
              >下一张待核销单 ({{ nextUnallocDoc.no }}) ›</el-button>
              <el-button size="small" link @click="lastReceipt = null">关闭</el-button>
            </div>
          </div>

          <!-- 区 2：基础信息带 -->
          <div class="meta-band">
            <div class="kv">
              <div class="kv-k">单据日期</div>
              <div class="kv-v num">{{ selectedDoc.doc_date || '—' }}</div>
            </div>
            <div class="kv">
              <div class="kv-k">金蝶单据类型</div>
              <div class="kv-v">{{ selectedDoc.erp_bill_type || '退料入库单' }}</div>
            </div>
            <div class="kv">
              <div class="kv-k">核销总进度</div>
              <div class="kv-v num">
                <b>{{ selectedDocStats.allocatedQty }}</b> / {{ selectedDocStats.totalQty }}
                <span v-if="selectedDocStats.unallocM > 0" class="kv-sub">（待摊 {{ selectedDocStats.unallocatedQty }}）</span>
              </div>
            </div>
            <div class="kv">
              <div class="kv-k">源领料单</div>
              <div class="kv-v">
                <template v-if="selectedDoc.src_bill_nos?.length">
                  <el-button
                    v-if="hasPerm('erp:view')"
                    size="small"
                    link
                    type="primary"
                    class="mono"
                    style="padding: 0; height: auto"
                    @click="router.push({ path: '/erp', query: { tab: 'issue', q: selectedDoc.src_bill_nos[0] } })"
                  >{{ selectedDoc.src_bill_nos[0] }}</el-button>
                  <span v-else class="mono">{{ selectedDoc.src_bill_nos[0] }}</span>
                  <span v-if="selectedDoc.src_bill_nos.length > 1" class="kv-sub"> 等{{ selectedDoc.src_bill_nos.length }}单</span>
                </template>
                <span v-else class="muted">—</span>
              </div>
            </div>
            <div class="kv kv-wide">
              <div class="kv-k">单据备注</div>
              <div class="kv-v" :title="selectedDoc.remark || ''">{{ selectedDoc.remark || '—' }}</div>
            </div>
          </div>

          <!-- 区 3：退料单明细与实时分摊试算 -->
          <div class="ws-section">
            <div class="sec-head">
              <span class="sec-title">
                退料单明细
                <span class="count-pill">{{ selectedDoc.lines.length }}</span>
              </span>
              <span class="muted">
                {{ selIds.size && selectedDocStats.unallocM > 0 ? '右侧两列为根据当前勾选退库记录的实时分摊试算' : '按行展示单据数量、已核销进度与待摊余量' }}
              </span>
            </div>

            <el-table :data="selectedDoc.lines" size="small" border>
              <el-table-column prop="line_no" label="行" width="46" align="center" />
              <el-table-column label="物料" min-width="190">
                <template #default="{ row: l }">
                  <div class="cell-stack">
                    <span class="cell-main" :title="l.material">{{ l.material }}</span>
                    <span class="cell-sub mono" :title="l.spec || ''">{{ l.material_code }}<template v-if="l.spec"> · {{ l.spec }}</template></span>
                  </div>
                </template>
              </el-table-column>
              <el-table-column label="源领料单" width="165" show-overflow-tooltip>
                <template #default="{ row: l }">
                  <template v-if="l.src_bill_no">
                    <el-button
                      v-if="hasPerm('erp:view')"
                      size="small"
                      link
                      type="primary"
                      class="mono"
                      @click="router.push({ path: '/erp', query: { tab: 'issue', q: l.src_bill_no } })"
                    >{{ l.src_bill_no }}</el-button>
                    <span v-else class="mono">{{ l.src_bill_no }}</span>
                    <span v-if="l.src_line_no" class="muted"> #{{ l.src_line_no }}</span>
                  </template>
                  <span v-else class="muted">—</span>
                </template>
              </el-table-column>
              <el-table-column label="已摊 / 总量" width="108" align="right">
                <template #default="{ row: l }">
                  <span class="num">{{ l.allocated_qty ?? 0 }} / {{ l.qty }} {{ l.unit }}</span>
                </template>
              </el-table-column>
              <el-table-column label="当前待摊" width="95" align="right">
                <template #default="{ row: l }">
                  <b class="num" :style="{ color: Number(l.unallocated_qty ?? l.qty) > 0 ? 'var(--brand)' : 'var(--ok)' }">
                    {{ l.unallocated_qty ?? l.qty }}
                  </b>
                </template>
              </el-table-column>
              <el-table-column v-if="selectedDocStats.unallocM > 0" label="本次预估" width="95" align="right">
                <template #default="{ row: l }">
                  <span
                    v-if="sim.linePreviews[l.id]?.willAlloc > 0"
                    class="num sim-alloc"
                  >+{{ sim.linePreviews[l.id].willAlloc }}</span>
                  <span v-else class="muted">—</span>
                </template>
              </el-table-column>
              <el-table-column v-if="selectedDocStats.unallocM > 0" label="核销后余量" width="100" align="right">
                <template #default="{ row: l }">
                  <template v-if="sim.linePreviews[l.id]">
                    <span v-if="sim.linePreviews[l.id].after <= 0" class="sim-zero">已摊平</span>
                    <span v-else class="num sim-left">{{ sim.linePreviews[l.id].after }}</span>
                  </template>
                  <span v-else class="muted">—</span>
                </template>
              </el-table-column>
            </el-table>
          </div>

          <!-- 区 4：关联待分摊退库登记（仅当本单仍有待摊余量时展示核销区；已摊完则展示简洁完结收口卡） -->
          <div v-if="selectedDocStats.unallocM > 0" class="ws-section">
            <div class="sec-head">
              <span class="sec-title">
                勾选待分摊退库登记
                <span class="count-pill">{{ visiblePendingRows.length }}</span>
              </span>

              <div class="sec-tools">
                <div class="seg-mini">
                  <button
                    type="button"
                    class="sm-btn"
                    :class="{ on: pendingScope === 'match' }"
                    @click="pendingScope = 'match'"
                  >同物料 ({{ docCompatibleRows.length }})</button>
                  <button
                    type="button"
                    class="sm-btn"
                    :class="{ on: pendingScope === 'all' }"
                    @click="pendingScope = 'all'"
                  >全部待摊 ({{ rows.length }})</button>
                </div>

                <el-input
                  v-model="evQ"
                  size="small"
                  clearable
                  placeholder="搜物料码 / 持有人 / 源单"
                  style="width: 185px"
                />

                <el-button
                  v-if="hasPerm('disposal:allocate') && docSourceMatchedRows.length"
                  size="small"
                  type="success"
                  plain
                  @click="selectSourceMatched"
                >一键勾选同源 ({{ docSourceMatchedRows.length }})</el-button>
                <el-button
                  v-else-if="hasPerm('disposal:allocate') && docCompatibleRows.length"
                  size="small"
                  type="primary"
                  plain
                  @click="selectCompatible"
                >勾选同物料 ({{ docCompatibleRows.length }})</el-button>
                <el-button v-if="selIds.size" size="small" link @click="clearSelection">清空</el-button>
              </div>
            </div>

            <el-table
              :data="visiblePendingRows"
              size="small"
              row-key="event_id"
              :row-class-name="pendingRowClass"
              empty-text="当前没有匹配本退料单物料的待分摊退库登记"
              @row-click="onPendingRowClick"
            >
              <el-table-column v-if="hasPerm('disposal:allocate')" width="42" align="center">
                <template #header>
                  <el-checkbox
                    :model-value="allSelectableChecked"
                    :indeterminate="someSelectableChecked"
                    :disabled="!selectablePendingRows.length"
                    @change="toggleAllSelectable"
                  />
                </template>
                <template #default="{ row }">
                  <el-checkbox
                    :model-value="selIds.has(row.event_id)"
                    :disabled="bestTierOf(row) === 3"
                    @click.stop
                    @change="val => toggleSelectEvent(row.event_id, val)"
                  />
                </template>
              </el-table-column>

              <el-table-column label="物料与码" min-width="205">
                <template #default="{ row }">
                  <div class="cell-stack">
                    <div class="mat-top">
                      <span class="cell-main" :title="row.material">{{ row.material }}</span>
                      <el-tag v-if="row.overdue_diff" size="small" type="danger" effect="plain">超期·进差异</el-tag>
                    </div>
                    <div class="cell-sub">
                      <router-link :to="`/line/${row.line_id}`" class="mono" @click.stop>{{ row.code }}</router-link>
                      <span class="sep">·</span>
                      <span class="mono">{{ row.material_code }}</span>
                    </div>
                  </div>
                </template>
              </el-table-column>

              <el-table-column label="来源与匹配" min-width="175">
                <template #default="{ row }">
                  <div class="cell-stack">
                    <div>
                      <el-button
                        v-if="row.source_doc && hasPerm('erp:view')"
                        size="small"
                        link
                        type="primary"
                        class="mono"
                        style="padding: 0; height: auto"
                        @click.stop="router.push({ path: '/erp', query: { tab: 'issue', q: row.source_doc } })"
                      >{{ row.source_doc }}</el-button>
                      <span v-else class="mono" style="font-size: 12px">{{ row.source_doc || '无源单' }}</span>
                      <span v-if="row.source_line_no" class="muted"> #{{ row.source_line_no }}</span>
                    </div>
                    <div class="tag-group" style="margin-top: 2px">
                      <el-tag v-if="bestTierOf(row) === 0" size="small" type="success" effect="plain">精确同源</el-tag>
                      <el-tag v-else-if="bestTierOf(row) === 1" size="small" type="success" effect="plain">同源领料单</el-tag>
                      <el-tag v-else-if="bestTierOf(row) === 2" size="small" type="primary" effect="plain">同物料跨单</el-tag>
                      <el-tag v-else size="small" type="info" effect="plain">物料不符</el-tag>
                    </div>
                  </div>
                </template>
              </el-table-column>

              <el-table-column label="持有人 / 登记" width="145">
                <template #default="{ row }">
                  <div class="cell-stack">
                    <span>{{ row.holder || '—' }}</span>
                    <span class="cell-sub num">{{ shortTime(row.created_at) }}</span>
                  </div>
                </template>
              </el-table-column>

              <el-table-column label="待摊 / 登记" width="115" align="right">
                <template #default="{ row }">
                  <div class="cell-stack" style="align-items: flex-end">
                    <b class="num" style="color: var(--brand)">{{ row.rest }} {{ row.unit }}</b>
                    <span class="cell-sub num">原退 {{ row.qty }}</span>
                  </div>
                </template>
              </el-table-column>

              <el-table-column label="本次预估" width="102" align="right">
                <template #default="{ row }">
                  <template v-if="selIds.has(row.event_id) && sim.eventPreviews[row.event_id]">
                    <div class="cell-stack" style="align-items: flex-end">
                      <b class="num sim-alloc">-{{ sim.eventPreviews[row.event_id].willAlloc }}</b>
                      <span v-if="sim.eventPreviews[row.event_id].after > 0" class="cell-sub num">
                        余 {{ sim.eventPreviews[row.event_id].after }}
                      </span>
                      <span v-else class="cell-sub sim-zero">将结案</span>
                    </div>
                  </template>
                  <span v-else class="muted">—</span>
                </template>
              </el-table-column>
            </el-table>

            <!-- 底部试算与提交条 -->
            <div v-if="hasPerm('disposal:allocate')" class="alloc-footer">
              <div class="af-info">
                <template v-if="!selectedRows.length">
                  <span class="muted">
                    先勾选上方待分摊退库登记（推荐点击「一键勾选同源」），系统将按同源优先、先领先退试算并核销。
                  </span>
                </template>
                <template v-else>
                  <div class="af-main">
                    已选 <b>{{ selectedRows.length }}</b> 条退库（合计待摊 <b class="num">{{ selSum }}</b>），
                    预估核销 <b class="num" style="color: var(--ok)">{{ sim.totalAllocQty }}</b>（{{ sim.allocCount }} 笔分摊）
                  </div>
                  <div class="af-tags">
                    <el-tag v-if="sim.sourceMatchedCount" size="small" type="success" effect="plain">
                      同源匹配 {{ sim.sourceMatchedCount }} 笔
                    </el-tag>
                    <el-tag v-if="sim.crossDoc" size="small" type="warning" effect="plain">含跨单匹配</el-tag>
                    <el-tag v-if="sim.leftoverLines.length" size="small" type="warning" effect="plain">
                      单据余 {{ sim.leftoverLines.length }} 行未摊完（将进差异）
                    </el-tag>
                    <el-tag v-if="sim.eventRemains.length" size="small" type="info" effect="plain">
                      {{ sim.eventRemains.length }} 条退库仍有余量待续摊
                    </el-tag>
                  </div>
                </template>
              </div>

              <el-tooltip
                :disabled="canAllocate"
                :content="allocateBlockedReason"
                placement="top-end"
              >
                <span>
                  <el-button
                    type="primary"
                    :loading="allocating"
                    :disabled="!canAllocate"
                    @click="allocate"
                  >确认分摊核销</el-button>
                </span>
              </el-tooltip>
            </div>
          </div>

          <!-- 本单已全部核销完结的收口卡片 -->
          <div v-else class="done-closure">
            <div class="dc-left">
              <el-icon class="dc-ic"><CircleCheckFilled /></el-icon>
              <div>
                <div class="dc-title">该退料单已全部核销完结</div>
                <div class="dc-sub">
                  {{ selectedDoc.received
                    ? `实物已由 ${selectedDoc.received_by || '专员'} 确认收货，本单退库闭环已完成。`
                    : '核销已完成；如仓库已收到退回实物，请点击右侧「确认实物收货」完成交仓留痕。' }}
                </div>
              </div>
            </div>
            <div class="dc-acts">
              <el-button
                v-if="!selectedDoc.received && selectedDoc.erp_approved && hasPerm('wh:receive')"
                size="small"
                type="success"
                :loading="receivingId === selectedDoc.id"
                @click="confirmReceive(selectedDoc)"
              >确认实物收货</el-button>
              <el-button v-if="nextUnallocDoc" size="small" type="primary" plain @click="selectDoc(nextUnallocDoc.id)">
                下一张待核销单 ›
              </el-button>
            </div>
          </div>
        </template>

        <!-- 视图 B：待分摊退库池总览（无单据或主动切换时展示） -->
        <template v-else>
          <div class="ws-head">
            <div class="ws-title">
              <span class="ws-pool-title">待分摊退库登记池</span>
              <span class="count-pill">{{ rows.length }}</span>
              <span v-if="overdueCount" class="status-pill bad">超期预警 {{ overdueCount }}</span>
            </div>
            <div class="ws-actions">
              <el-input
                v-model="poolQ"
                size="small"
                clearable
                placeholder="搜物料码 / 名称 / 持有人 / 源单"
                style="width: 220px"
              />
              <el-button v-if="unallocDocs.length" size="small" type="primary" plain @click="selectDoc(unallocDocs[0].id)">
                去核销首张退料单 ›
              </el-button>
              <el-button v-else-if="hasPerm('erp:manage')" size="small" type="primary" plain @click="emit('open-fetch')">
                按单号取退料单
              </el-button>
            </div>
          </div>

          <div class="ws-banner info">
            <el-icon><InfoFilled /></el-icon>
            <span>
              <template v-if="unallocDocs.length">
                当前有 <b>{{ unallocDocs.length }}</b> 张待核销退料单；在左侧点击任意退料单即可联动高亮同源退库记录并执行分摊试算。
              </template>
              <template v-else>
                当前暂无待核销的金蝶退料单。请先在金蝶合并开具退料入库单并审核，再点击顶栏「同步金蝶」或「按单号取单」取回。
              </template>
            </span>
          </div>

          <div class="ws-section">
            <el-table :data="filteredPoolRows" size="small" empty-text="当前没有待分摊的退库登记">
              <el-table-column label="物料与码" min-width="210">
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
              <el-table-column label="项目 / 来源领料单" min-width="180">
                <template #default="{ row }">
                  <div class="cell-stack">
                    <div>
                      <el-button
                        v-if="row.source_doc && hasPerm('erp:view')"
                        size="small"
                        link
                        type="primary"
                        class="mono"
                        style="padding: 0; height: auto"
                        @click="router.push({ path: '/erp', query: { tab: 'issue', q: row.source_doc } })"
                      >{{ row.source_doc }}</el-button>
                      <span v-else class="mono" style="font-size: 12px">{{ row.source_doc || '—' }}</span>
                      <span v-if="row.source_line_no" class="muted"> #{{ row.source_line_no }}</span>
                    </div>
                    <span v-if="row.project_code" class="cell-sub mono">{{ row.project_code }}</span>
                  </div>
                </template>
              </el-table-column>
              <el-table-column prop="holder" label="持有人" width="90" />
              <el-table-column label="待摊 / 登记" width="120" align="right">
                <template #default="{ row }">
                  <div class="cell-stack" style="align-items: flex-end">
                    <b class="num" style="color: var(--brand)">{{ row.rest }} {{ row.unit }}</b>
                    <span class="cell-sub num">原退 {{ row.qty }}</span>
                  </div>
                </template>
              </el-table-column>
              <el-table-column label="登记时间" width="150">
                <template #default="{ row }">
                  <span class="muted num">{{ row.created_at }}</span>
                </template>
              </el-table-column>
            </el-table>
          </div>
        </template>
      </section>
    </div>
  </div>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { api } from '../api'
import {
  bestEventMatchTier,
  countMatchedEvents,
  docQtyStats,
  simulateAllocation,
  srcScopeMeta
} from '../disposalFlow'
import { hasPerm } from '../store'
import { useRefresh } from '../useRefresh'
import { copyText } from '../utils'

defineProps({ embedded: Boolean })
const emit = defineEmits(['changed', 'open-fetch'])
const router = useRouter()

const loading = ref(false)
const allocating = ref(false)
const receivingId = ref(null)
const batchRecving = ref(false)

const rows = ref([])
const docs = ref([])

const queueTab = ref('pending') // pending | receive | all
const docQ = ref('')
const hideHistorySrc = ref(true)
const viewMode = ref('doc') // doc | pool
const selectedDocId = ref(null)
const batchRecvIds = ref([])

const pendingScope = ref('match') // match | all
const evQ = ref('')
const poolQ = ref('')
const selIds = ref(new Set())
const lastReceipt = ref(null)

const docStatsMap = computed(() => {
  const m = {}
  for (const d of docs.value) m[d.id] = docQtyStats(d)
  return m
})

const docMatchMap = computed(() => {
  const m = {}
  for (const d of docs.value) {
    m[d.id] = docStatsMap.value[d.id]?.unallocM > 0
      ? countMatchedEvents(d, rows.value)
      : { exact: 0, sameDoc: 0, sourceMatched: 0, crossDoc: 0, total: 0 }
  }
  return m
})

const unallocDocs = computed(() =>
  docs.value
    .filter(d => (docStatsMap.value[d.id]?.unallocM || 0) > 0)
    .sort((a, b) => {
      const ma = docMatchMap.value[a.id]?.sourceMatched || 0
      const mb = docMatchMap.value[b.id]?.sourceMatched || 0
      if (Boolean(b.erp_approved) !== Boolean(a.erp_approved)) return b.erp_approved ? 1 : -1
      if (mb !== ma) return mb - ma
      return b.id - a.id
    })
)

const pendingReceiveDocs = computed(() =>
  docs.value.filter(d => d.erp_approved && !d.received)
)

const filteredDocs = computed(() => {
  const base = queueTab.value === 'pending'
    ? unallocDocs.value
    : queueTab.value === 'receive'
      ? pendingReceiveDocs.value
      : docs.value
  const kw = docQ.value.trim().toLowerCase()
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

const receivableInView = computed(() => filteredDocs.value.filter(d => d.erp_approved && !d.received))
const allBatchRecvChecked = computed(() =>
  receivableInView.value.length > 0 && receivableInView.value.every(d => batchRecvIds.value.includes(d.id))
)
const someBatchRecvChecked = computed(() =>
  batchRecvIds.value.length > 0 && !allBatchRecvChecked.value
)

const queueEmptyText = computed(() => {
  if (docQ.value.trim()) return '无匹配的退料单'
  if (queueTab.value === 'pending') return '暂无待核销的退料单'
  if (queueTab.value === 'receive') return '当前退料单均已确认实物收货'
  return '暂无退料入库单'
})

const selectedDoc = computed(() => docs.value.find(d => d.id === selectedDocId.value) || null)
const selectedDocStats = computed(() => docQtyStats(selectedDoc.value))
const selectedDocAllocPill = computed(() => {
  const st = selectedDocStats.value.allocState
  if (st === 'DONE') return { label: '已核销完结', cls: 'ok' }
  if (st === 'PARTIAL') return { label: '部分核销', cls: 'warn' }
  return { label: '待核销', cls: 'brand' }
})

const nextUnallocDoc = computed(() =>
  unallocDocs.value.find(d => d.id !== selectedDocId.value) || null
)

const overdueCount = computed(() => rows.value.filter(r => r.overdue_diff).length)

function bestTierOf(row) {
  return bestEventMatchTier(selectedDoc.value, row)
}

const docCompatibleRows = computed(() => {
  if (!selectedDoc.value) return []
  return rows.value
    .filter(r => bestTierOf(r) < 3)
    .sort((a, b) => bestTierOf(a) - bestTierOf(b) || String(a.created_at).localeCompare(String(b.created_at)))
})

const docSourceMatchedRows = computed(() =>
  docCompatibleRows.value.filter(r => bestTierOf(r) < 2)
)

const visiblePendingRows = computed(() => {
  const base = pendingScope.value === 'match'
    ? docCompatibleRows.value
    : [...rows.value].sort((a, b) => bestTierOf(a) - bestTierOf(b) || String(a.created_at).localeCompare(String(b.created_at)))
  const kw = evQ.value.trim().toLowerCase()
  if (!kw) return base
  return base.filter(r =>
    (r.code || '').toLowerCase().includes(kw) ||
    (r.material || '').toLowerCase().includes(kw) ||
    (r.material_code || '').toLowerCase().includes(kw) ||
    (r.holder || '').toLowerCase().includes(kw) ||
    (r.source_doc || '').toLowerCase().includes(kw)
  )
})

const selectablePendingRows = computed(() => visiblePendingRows.value.filter(r => bestTierOf(r) < 3))
const allSelectableChecked = computed(() =>
  selectablePendingRows.value.length > 0 && selectablePendingRows.value.every(r => selIds.value.has(r.event_id))
)
const someSelectableChecked = computed(() =>
  selectablePendingRows.value.some(r => selIds.value.has(r.event_id)) && !allSelectableChecked.value
)

const selectedRows = computed(() => rows.value.filter(r => selIds.value.has(r.event_id)))
const selSum = computed(() => +selectedRows.value.reduce((a, r) => a + Number(r.rest || 0), 0).toFixed(3))
const sim = computed(() => simulateAllocation(selectedDoc.value, selectedRows.value))

const canAllocate = computed(() =>
  Boolean(
    hasPerm('disposal:allocate') &&
    selectedDoc.value &&
    selectedDoc.value.erp_approved &&
    selectedDocStats.value.unallocM > 0 &&
    selectedRows.value.length > 0 &&
    sim.value.allocCount > 0
  )
)

const allocateBlockedReason = computed(() => {
  if (!selectedDoc.value) return '请先选择金蝶退料单'
  if (!selectedDoc.value.erp_approved) return '单据在金蝶尚未审核或已作废，审核生效后才可核销'
  if (selectedDocStats.value.unallocM <= 0) return '该退料单已全部核销完结'
  if (!selectedRows.value.length) return '请先勾选至少一条待分摊退库登记'
  if (sim.value.allocCount <= 0) return '所选退库记录与本退料单待摊物料不匹配'
  return ''
})

const filteredPoolRows = computed(() => {
  const kw = poolQ.value.trim().toLowerCase()
  if (!kw) return rows.value
  return rows.value.filter(r =>
    (r.code || '').toLowerCase().includes(kw) ||
    (r.material || '').toLowerCase().includes(kw) ||
    (r.material_code || '').toLowerCase().includes(kw) ||
    (r.holder || '').toLowerCase().includes(kw) ||
    (r.source_doc || '').toLowerCase().includes(kw) ||
    (r.project_code || '').toLowerCase().includes(kw)
  )
})

function shortTime(ts) {
  if (!ts) return ''
  return String(ts).slice(5, 16)
}

async function doCopy(text, label) {
  const ok = await copyText(text)
  if (ok) ElMessage.success(`已复制${label}`)
}

function pendingRowClass({ row }) {
  const tier = bestTierOf(row)
  if (selIds.value.has(row.event_id)) return 'row-selected'
  if (tier < 2) return 'row-matched'
  if (tier === 3) return 'row-dim'
  return ''
}

function selectDoc(id) {
  viewMode.value = 'doc'
  if (selectedDocId.value !== id) {
    selectedDocId.value = id
    selIds.value = new Set()
    pendingScope.value = docCompatibleRows.value.length > 0 ? 'match' : 'all'
  }
}

function openPoolView() {
  viewMode.value = 'pool'
}

function switchQueue(next) {
  queueTab.value = next
  batchRecvIds.value = []
  const list = filteredDocs.value
  if (list.length) {
    if (!list.some(d => d.id === selectedDocId.value)) {
      selectDoc(list[0].id)
    } else {
      viewMode.value = 'doc'
    }
  } else if (rows.value.length && next === 'pending') {
    viewMode.value = 'pool'
  }
}

function toggleSelectEvent(eid, checked) {
  const next = new Set(selIds.value)
  if (checked) next.add(eid)
  else next.delete(eid)
  selIds.value = next
}

function onPendingRowClick(row) {
  if (!hasPerm('disposal:allocate') || bestTierOf(row) === 3) return
  toggleSelectEvent(row.event_id, !selIds.value.has(row.event_id))
}

function toggleAllSelectable(checked) {
  const next = new Set(selIds.value)
  for (const r of selectablePendingRows.value) {
    if (checked) next.add(r.event_id)
    else next.delete(r.event_id)
  }
  selIds.value = next
}

function selectSourceMatched() {
  selIds.value = new Set(docSourceMatchedRows.value.map(r => r.event_id))
}

function selectCompatible() {
  selIds.value = new Set(docCompatibleRows.value.map(r => r.event_id))
}

function clearSelection() {
  selIds.value = new Set()
}

function toggleBatchRecv(id, checked) {
  const set = new Set(batchRecvIds.value)
  if (checked) set.add(id)
  else set.delete(id)
  batchRecvIds.value = [...set]
}

function toggleAllBatchRecv(checked) {
  batchRecvIds.value = checked ? receivableInView.value.map(d => d.id) : []
}

async function load() {
  loading.value = true
  try {
    const docParams = new URLSearchParams({ doc_type: 'TL' })
    if (hideHistorySrc.value) docParams.set('exclude_history_src', 'true')
    const [pendingList, docList] = await Promise.all([
      api.get('/api/returns/pending'),
      api.get(`/api/erp/docs?${docParams.toString()}`)
    ])
    rows.value = pendingList
    docs.value = docList

    // 清理已消失的勾选 ID
    const validEvIds = new Set(pendingList.map(r => r.event_id))
    selIds.value = new Set([...selIds.value].filter(id => validEvIds.has(id)))
    const validRecvIds = new Set(docList.filter(d => d.erp_approved && !d.received).map(d => d.id))
    batchRecvIds.value = batchRecvIds.value.filter(id => validRecvIds.has(id))

    // 保持或智能选中当前单据
    if (selectedDocId.value && docs.value.some(d => d.id === selectedDocId.value)) {
      if (viewMode.value === 'doc' && docCompatibleRows.value.length === 0 && pendingScope.value === 'match') {
        pendingScope.value = 'all'
      }
    } else if (filteredDocs.value.length) {
      selectDoc(filteredDocs.value[0].id)
    } else if (unallocDocs.value.length) {
      queueTab.value = 'pending'
      selectDoc(unallocDocs.value[0].id)
    } else {
      selectedDocId.value = null
      viewMode.value = 'pool'
    }
  } finally {
    loading.value = false
  }
}

async function allocate() {
  if (!canAllocate.value) return
  allocating.value = true
  const curId = selectedDoc.value.id
  try {
    const res = await api.post('/api/returns/allocate', {
      erp_doc_id: curId,
      event_ids: selectedRows.value.map(r => r.event_id)
    })
    lastReceipt.value = { ...res, docId: curId }
    selIds.value = new Set()
    ElMessage.success('退料分摊核销完成')
    await load()
    // 留在当前单据便于直接点击「立即确认该单实物收货」
    if (docs.value.some(d => d.id === curId)) {
      viewMode.value = 'doc'
      selectedDocId.value = curId
    }
    emit('changed')
  } finally {
    allocating.value = false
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

async function confirmReceiveBatch() {
  if (!batchRecvIds.value.length) return
  try {
    await ElMessageBox.confirm(
      `确认将已勾选的 ${batchRecvIds.value.length} 张已审核退料单统一标记为「实物已收货」？`,
      '批量确认实物收货',
      { type: 'info', confirmButtonText: '确认收货', cancelButtonText: '取消' }
    )
  } catch {
    return
  }
  batchRecving.value = true
  try {
    const r = await api.post('/api/erp/docs/receive-batch', { doc_ids: batchRecvIds.value })
    ElMessage.success(`已批量确认 ${r.count} 张退料单实物收货`)
    batchRecvIds.value = []
    await load()
    emit('changed')
  } finally {
    batchRecving.value = false
  }
}

async function focusDoc(docId) {
  if (!docs.value.some(d => d.id === docId)) {
    await load()
    if (!docs.value.some(d => d.id === docId) && hideHistorySrc.value) {
      hideHistorySrc.value = false
      await load()
    }
  }
  const target = docs.value.find(d => d.id === docId)
  if (!target) return
  const st = docQtyStats(target)
  queueTab.value = st.unallocM > 0 ? 'pending' : (!target.received && target.erp_approved ? 'receive' : 'all')
  selectDoc(target.id)
}

function openPendingQueue() {
  switchQueue('pending')
}

function openReceiveQueue() {
  switchQueue('receive')
}

watch(selectedDocId, () => {
  if (selectedDoc.value) {
    pendingScope.value = docCompatibleRows.value.length > 0 ? 'match' : 'all'
  }
})

defineExpose({ load, focusDoc, openPendingQueue, openReceiveQueue })
useRefresh(load)
</script>

<style scoped>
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
  padding: 10px 6px;
  font-size: 12.5px;
  font-weight: 600;
  color: var(--ink2);
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 5px;
  border-bottom: 2px solid transparent;
  transition: color 0.14s, border-color 0.14s, background 0.14s;
}
.q-tab:hover { color: var(--ink); }
.q-tab.on {
  color: var(--brand);
  background: var(--surface);
  border-bottom-color: var(--brand);
}
.q-cnt {
  font-size: 11px;
  padding: 0 5px;
  min-width: 18px;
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
  max-height: calc(100vh - 350px);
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
.q-item.active {
  background: #eff6ff;
  box-shadow: inset 3px 0 0 var(--brand);
}
.qi-row1 {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
}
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
.qi-src {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.mini-tag {
  flex-shrink: 0;
  font-size: 10.5px;
  padding: 0 5px;
  height: 17px;
  line-height: 17px;
  border-radius: 4px;
}
.mini-tag.info { background: #f1f5f9; color: var(--ink2); }

.qi-row3 {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-top: 6px;
}
.prog-track {
  flex: 1;
  height: 5px;
  border-radius: 3px;
  background: #eaf0f7;
  overflow: hidden;
}
.prog-fill {
  height: 100%;
  background: var(--brand);
  border-radius: 3px;
  transition: width 0.2s;
}
.prog-fill.done { background: var(--ok); }
.prog-fill.partial { background: #d9820b; }
.qi-prog { font-size: 11.5px; color: var(--ink2); white-space: nowrap; }

.match-chip {
  flex-shrink: 0;
  font-size: 11px;
  font-weight: 600;
  padding: 0 6px;
  height: 18px;
  line-height: 18px;
  border-radius: 9px;
}
.match-chip.ok { background: #e7f6ee; color: var(--ok); }
.match-chip.brand { background: #e8f1ff; color: var(--brand); }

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

.q-empty { padding: 24px 12px; }

.pool-entry {
  width: 100%;
  border: none;
  border-top: 1px solid var(--line);
  background: var(--surface-sub);
  padding: 10px 12px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  cursor: pointer;
  text-align: left;
  transition: background 0.14s;
}
.pool-entry:hover { background: #eef4fc; }
.pool-entry.active { background: #e8f1ff; box-shadow: inset 3px 0 0 var(--brand); }
.pe-left { display: flex; flex-direction: column; gap: 2px; min-width: 0; }
.pe-title { font-size: 12.5px; font-weight: 700; color: var(--ink); }
.pe-sub { font-size: 11.5px; color: var(--ink2); }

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
.ws-title {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  min-width: 0;
}
.ws-no { font-size: 16px; font-weight: 700; color: var(--ink); }
.ws-pool-title { font-size: 15.5px; font-weight: 700; color: var(--ink); }
.ws-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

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
  line-height: 1.45;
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
.kv-v {
  font-size: 13px;
  color: var(--ink);
  font-weight: 500;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.kv-sub { font-size: 12px; color: var(--ink2); font-weight: 400; }

.ws-section {
  padding: 14px 16px;
  border-bottom: 1px solid var(--line-soft);
}
.ws-section:last-child { border-bottom: none; }

.sec-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px 12px;
  flex-wrap: wrap;
  margin-bottom: 10px;
}
.sec-title {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  font-size: 14px;
  font-weight: 700;
  color: var(--ink);
}
.sec-tools {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.seg-mini {
  display: inline-flex;
  background: #edf2f7;
  padding: 2px;
  border-radius: 6px;
}
.sm-btn {
  border: none;
  background: transparent;
  padding: 3px 9px;
  font-size: 12px;
  font-weight: 600;
  color: var(--ink2);
  border-radius: 5px;
  cursor: pointer;
}
.sm-btn.on {
  background: var(--surface);
  color: var(--brand);
  box-shadow: 0 1px 2px rgba(15, 23, 42, 0.08);
}

.mat-top {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
}
.sep { margin: 0 4px; color: var(--ink3); }

.sim-alloc { color: var(--ok); font-weight: 700; }
.sim-zero { color: var(--ok); font-size: 12px; font-weight: 600; }
.sim-left { color: var(--warn); font-weight: 700; }

:deep(.row-selected) td { background: #f0f7ff !important; }
:deep(.row-matched) td { background: #f7fcf9; }
:deep(.row-dim) { opacity: 0.56; }

.alloc-footer {
  margin-top: 12px;
  padding: 11px 14px;
  border-radius: 8px;
  background: #f6f9fe;
  border: 1px solid #d7e5fb;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}
.af-info { display: flex; flex-direction: column; gap: 5px; min-width: 0; }
.af-main { font-size: 13px; color: var(--ink); }
.af-tags { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }

.done-closure {
  padding: 16px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  background: #f6fbf8;
}
.dc-left { display: flex; align-items: center; gap: 10px; }
.dc-ic { font-size: 26px; color: var(--ok); flex-shrink: 0; }
.dc-title { font-size: 14px; font-weight: 700; color: var(--ink); }
.dc-sub { font-size: 12.5px; color: var(--ink2); margin-top: 2px; }
.dc-acts { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }

@media (max-width: 1024px) {
  .workbench { grid-template-columns: 1fr; }
  .q-list { max-height: 280px; }
  .meta-band { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
</style>
