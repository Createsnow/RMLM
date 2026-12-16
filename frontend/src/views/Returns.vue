<template>
  <div class="ret-wb">
    <div v-if="!embedded" class="page-head">
      <div class="head-title">
        <h2>退库核销</h2>
        <span class="sub">退库与报废统一开具退库单（其他入库单 TL）：左选待核销记录（含良品退库与报废退库），右配退库单试算分摊并确认实物</span>
      </div>
    </div>

    <div class="workbench" v-loading="loading">
      <!-- 左侧：统一任务视角（默认「待核销退库」，切换「待收实物单」做批量实物确认） -->
      <aside class="queue-pane">
        <div class="q-tabs">
          <button
            type="button"
            class="q-tab"
            :class="{ on: mode === 'pending' }"
            @click="switchMode('pending')"
          >待核销退库 <span class="q-cnt">{{ rows.length }}</span></button>
          <button
            type="button"
            class="q-tab"
            :class="{ on: mode === 'receive' }"
            @click="switchMode('receive')"
          >待收实物单 <span class="q-cnt" :class="{ warn: pendingReceiveDocs.length > 0 }">{{ pendingReceiveDocs.length }}</span></button>
        </div>

        <!-- 模式 1：待核销退库记录队列 -->
        <template v-if="mode === 'pending'">
          <el-input
            v-model="evQ"
            size="small"
            clearable
            placeholder="搜物料 / 持有人 / 源领料单 / 码"
            class="q-search"
          >
            <template #prefix><el-icon><Search /></el-icon></template>
          </el-input>

          <div class="q-meta-row">
            <div class="mini-seg">
              <button type="button" class="ms-btn" :class="{ on: kindFilter === 'ALL' && !onlyOverdue }" @click="kindFilter = 'ALL'; onlyOverdue = false">
                全部 {{ rows.length }}
              </button>
              <button type="button" class="ms-btn" :class="{ on: kindFilter === 'GOOD' && !onlyOverdue }" @click="kindFilter = 'GOOD'; onlyOverdue = false">
                良品 {{ goodCount }}
              </button>
              <button type="button" class="ms-btn" :class="{ on: kindFilter === 'SCRAP' && !onlyOverdue }" @click="kindFilter = 'SCRAP'; onlyOverdue = false">
                报废 {{ scrapCount }}
              </button>
              <button
                type="button"
                class="ms-btn"
                :class="{ on: onlyOverdue, bad: overdueCount > 0 }"
                @click="kindFilter = 'ALL'; onlyOverdue = true"
              >超期 {{ overdueCount }}</button>
            </div>
            <span class="grow" />
            <el-button v-if="filteredEvents.length" size="small" link type="primary" @click="toggleSelectAllVisible">
              {{ allVisibleEventsChecked ? '取消全选' : '全选' }}
            </el-button>
            <el-button v-if="selIds.size" size="small" link @click="clearSelection">清空</el-button>
          </div>

          <div class="q-list">
            <div
              v-for="ev in filteredEvents"
              :key="ev.event_id"
              class="q-item"
              :class="{ active: selIds.has(ev.event_id), overdue: ev.overdue_diff }"
              @click="toggleEvent(ev.event_id)"
            >
              <div class="qi-row1">
                <el-checkbox
                  :model-value="selIds.has(ev.event_id)"
                  size="small"
                  class="qi-chk"
                  @click.stop
                  @change="val => setEventSelected(ev.event_id, val)"
                />
                <span class="qi-mat" :title="ev.material">{{ ev.material }}</span>
                <span class="mini-pill" :class="ev.return_kind === 'SCRAP' ? 'bad' : 'ok'">
                  {{ ev.return_kind === 'SCRAP' ? '报废退库' : '良品退库' }}
                </span>
                <span class="grow" />
                <b class="num qi-qty">{{ ev.rest }} {{ ev.unit }}</b>
              </div>

              <div class="qi-row2">
                <span class="mono">{{ ev.material_code }}</span>
                <span class="qi-sep">·</span>
                <span>{{ ev.holder || '—' }}</span>
                <template v-if="ev.return_kind === 'SCRAP' && ev.scrap_reason">
                  <span class="qi-sep">·</span>
                  <span>{{ dictName('SCRAP_REASON', ev.scrap_reason) }}</span>
                </template>
                <span class="qi-sep">·</span>
                <span class="num">{{ shortTime(ev.created_at) }}</span>
              </div>

              <div class="qi-row3">
                <span v-if="ev.source_doc" class="mono qi-src" :title="`源领料单：${ev.source_doc}`">
                  源 {{ ev.source_doc }}<template v-if="ev.source_line_no"> #{{ ev.source_line_no }}</template>
                </span>
                <span v-else class="muted">无源单</span>
                <span class="grow" />
                <span v-if="ev.overdue_diff" class="mini-pill bad">超期</span>
                <span v-if="eventMatchSummary[ev.event_id]?.source > 0" class="mini-pill ok">
                  同源单 {{ eventMatchSummary[ev.event_id].source }}
                </span>
                <span v-else-if="eventMatchSummary[ev.event_id]?.mat > 0" class="mini-pill brand">
                  可配单 {{ eventMatchSummary[ev.event_id].mat }}
                </span>
                <span v-else class="mini-pill muted">待开单</span>
              </div>
            </div>

            <el-empty
              v-if="!filteredEvents.length"
              :description="rows.length ? '无匹配的待核销退库' : '当前所有退库登记均已核销完结'"
              :image-size="46"
              class="q-empty"
            >
              <el-button
                v-if="!rows.length && pendingReceiveDocs.length"
                size="small"
                link
                type="primary"
                @click="switchMode('receive')"
              >查看待收实物单 ({{ pendingReceiveDocs.length }})</el-button>
            </el-empty>
          </div>
        </template>

        <!-- 模式 2：待收实物退料单队列（支持勾选批量确认） -->
        <template v-else>
          <el-input
            v-model="recvQ"
            size="small"
            clearable
            placeholder="搜退料单号 / 源领料单 / 备注"
            class="q-search"
          >
            <template #prefix><el-icon><Search /></el-icon></template>
          </el-input>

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

          <div class="q-list">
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
                <span class="muted num">核销 {{ docStatsMap[d.id]?.allocatedQty ?? 0 }} / {{ docStatsMap[d.id]?.totalQty ?? 0 }}</span>
                <span class="grow" />
                <span class="muted num">{{ d.lines.length }} 行</span>
              </div>
            </div>

            <el-empty
              v-if="!filteredReceiveDocs.length"
              description="当前已审核退料单均已确认实物收货"
              :image-size="46"
              class="q-empty"
            />
          </div>
        </template>
      </aside>

      <!-- 右侧：匹配金蝶退料单 + 实时试算 + 一步确认核销与收货 -->
      <section class="workspace-card">
        <!-- 视图 A：待核销退库 → 匹配金蝶退料单核销 -->
        <template v-if="mode === 'pending'">
          <!-- 核销完成回执条 -->
          <div v-if="lastReceipt" class="ws-receipt" :class="lastReceipt.leftover.length ? 'warn' : 'ok'">
            <div class="rc-text">
              <b>分摊核销完成（{{ lastReceipt.docNo }}）</b>：生成 {{ lastReceipt.allocations }} 笔分摊
              <template v-if="lastReceipt.source_matched">（同源 {{ lastReceipt.source_matched }} 笔）</template>
              <template v-if="lastReceipt.receivedNow"> · 已同步确认实物收货</template>
              <template v-if="lastReceipt.leftover.length">
                ；单据余未摊量（{{ lastReceipt.leftover.map(x => `第${x.line_no}行余 ${x.unallocated}`).join('，') }}），已计入对账差异
              </template>
            </div>
            <div class="rc-acts">
              <el-button
                v-if="lastReceipt.leftover.length && hasPerm('recon:view')"
                size="small"
                type="warning"
                plain
                @click="router.push('/recon')"
              >前往对账关账 ›</el-button>
              <el-button size="small" link @click="lastReceipt = null">关闭</el-button>
            </div>
          </div>

          <template v-if="selectedEvents.length || selectedDoc">
            <!-- 区 1：当前已勾选的待核销退库清单 -->
            <div class="ws-section">
              <div class="sec-head">
                <span class="sec-title">
                  已选待核销退库
                  <span class="count-pill primary">{{ selectedEvents.length }} 条</span>
                  <span v-if="selectedEvents.length" class="muted num">合计待摊 <b>{{ selSum }}</b></span>
                </span>
                <div class="sec-tools">
                  <el-button
                    v-if="selectedEvents.length"
                    size="small"
                    plain
                    @click="copyOpenDocHint"
                  >
                    <el-icon><CopyDocument /></el-icon>复制开单要点
                  </el-button>
                  <el-button
                    v-if="selectedDoc && docSourceMatchedEvents.length"
                    size="small"
                    type="success"
                    plain
                    @click="selectDocSourceMatched"
                  >勾选本单同源 ({{ docSourceMatchedEvents.length }})</el-button>
                  <el-button
                    v-else-if="selectedDoc && docCompatibleEvents.length"
                    size="small"
                    type="primary"
                    plain
                    @click="selectDocCompatible"
                  >勾选本单同物料 ({{ docCompatibleEvents.length }})</el-button>
                </div>
              </div>

              <div v-if="selectedEvents.length" class="sel-ev-chips">
                <div v-for="ev in selectedEvents" :key="ev.event_id" class="ev-chip" :class="{ bad: ev.overdue_diff }">
                  <div class="ev-chip-top">
                    <span class="ev-chip-name">{{ ev.material }}</span>
                    <span class="mini-pill" :class="ev.return_kind === 'SCRAP' ? 'bad' : 'ok'">
                      {{ ev.return_kind === 'SCRAP' ? '报废' : '良品' }}
                    </span>
                    <span class="mono muted">{{ ev.material_code }}</span>
                    <b class="num" style="color: var(--brand)">{{ ev.rest }} {{ ev.unit }}</b>
                    <template v-if="selectedDoc && sim.eventPreviews[ev.event_id]">
                      <span v-if="sim.eventPreviews[ev.event_id].willAlloc > 0" class="sim-alloc num">
                        -{{ sim.eventPreviews[ev.event_id].willAlloc }}
                      </span>
                      <span v-if="sim.eventPreviews[ev.event_id].after <= 0" class="sim-zero">将结案</span>
                      <span v-else-if="sim.eventPreviews[ev.event_id].willAlloc > 0" class="muted num">
                        余 {{ sim.eventPreviews[ev.event_id].after }}
                      </span>
                    </template>
                    <button type="button" class="chip-x" title="移出本次勾选" @click="setEventSelected(ev.event_id, false)">×</button>
                  </div>
                  <div class="ev-chip-sub">
                    <router-link :to="`/line/${ev.line_id}`" class="mono">{{ ev.code }}</router-link>
                    <span>· {{ ev.holder || '—' }}</span>
                    <span v-if="ev.source_doc" class="mono">· 源 {{ ev.source_doc }}</span>
                  </div>
                </div>
              </div>
              <div v-else class="muted" style="font-size: 12.5px">
                请在左侧勾选至少一条待核销退库记录，或点击右上角快捷勾选与下方退料单匹配的记录。
              </div>
            </div>

            <!-- 区 2：匹配金蝶退料单（TL）选择器 -->
            <div class="ws-section">
              <div class="sec-head">
                <span class="sec-title">
                  匹配金蝶退库单（其他入库单 TL）
                  <span class="count-pill">{{ candidateDocs.length }} 张待摊</span>
                </span>
                <div class="sec-tools">
                  <el-input
                    v-model="docQ"
                    size="small"
                    clearable
                    placeholder="搜退料单号 / 源单 / 备注"
                    style="width: 195px"
                  />
                  <el-checkbox v-model="hideHistorySrc" size="small" @change="load">隐藏历史源单</el-checkbox>
                  <el-button v-if="hasPerm('erp:manage')" size="small" link type="primary" @click="emit('open-fetch')">
                    按单号取单
                  </el-button>
                </div>
              </div>

              <div v-if="candidateDocs.length" class="doc-pick-grid">
                <div
                  v-for="item in candidateDocs"
                  :key="item.doc.id"
                  class="doc-pick-card"
                  :class="{ on: selectedDoc?.id === item.doc.id, warn: !item.doc.erp_approved }"
                  @click="selectCandidateDoc(item.doc.id)"
                >
                  <div class="dp-top">
                    <span class="mono dp-no">{{ item.doc.no }}</span>
                    <el-tag v-if="item.sourceMatched > 0" size="small" type="success" effect="plain">
                      同源 {{ item.sourceMatched }}
                    </el-tag>
                    <el-tag v-else-if="item.matMatched > 0" size="small" type="primary" effect="plain">
                      同料 {{ item.matMatched }}
                    </el-tag>
                    <span class="grow" />
                    <el-tag
                      size="small"
                      :type="item.doc.erp_cancel_status === 'B' ? 'danger' : item.doc.erp_approved ? 'success' : 'warning'"
                      effect="plain"
                    >
                      {{ item.doc.erp_cancel_status === 'B' ? '已作废' : (item.doc.erp_approved ? '已审核' : (item.doc.erp_doc_status_name || '未审核')) }}
                    </el-tag>
                  </div>
                  <div class="dp-meta">
                    <span class="num">{{ item.doc.doc_date }}</span>
                    <span>· 待摊 <b class="num">{{ docStatsMap[item.doc.id]?.unallocatedQty ?? 0 }}</b>/{{ docStatsMap[item.doc.id]?.totalQty ?? 0 }}</span>
                    <template v-if="item.doc.src_bill_nos?.length">
                      <span class="mono">· 源 {{ item.doc.src_bill_nos[0] }}</span>
                    </template>
                    <span class="grow" />
                    <span :class="item.doc.received ? 'ok-txt' : 'muted'">{{ item.doc.received ? '已收实物' : '待收实物' }}</span>
                  </div>
                </div>
              </div>

              <div v-else class="empty-doc-box">
                <div class="ed-title">暂无匹配的待摊金蝶退料单</div>
                <div class="ed-sub">
                  请先点击上方「复制开单要点」到金蝶开具退料入库单并审核，随后点击顶栏「同步最新」或按单号取回即可核销。
                </div>
                <div class="ed-acts">
                  <el-button v-if="hasPerm('erp:manage')" size="small" type="primary" plain @click="emit('open-fetch')">
                    按单号从金蝶取单
                  </el-button>
                  <el-button v-if="hasPerm('erp:view')" size="small" @click="router.push('/erp?doc_type=TL')">
                    查看金蝶退料单底账
                  </el-button>
                </div>
              </div>
            </div>

            <!-- 区 3：所选退料单明细与实时试算 + 一步核销收货 -->
            <div v-if="selectedDoc" class="ws-section">
              <div class="sec-head">
                <span class="sec-title">
                  单据明细与试算
                  <span class="mono" style="color: var(--brand)">{{ selectedDoc.no }}</span>
                  <el-tag size="small" effect="plain" :type="srcScopeMeta(selectedDoc).type">
                    {{ srcScopeMeta(selectedDoc).label }}
                  </el-tag>
                </span>
                <div class="sec-tools">
                  <el-button
                    v-if="hasPerm('erp:view')"
                    size="small"
                    link
                    type="primary"
                    @click="router.push({ path: '/erp', query: { q: selectedDoc.no } })"
                  >查看单据底账 ›</el-button>
                </div>
              </div>

              <div v-if="!selectedDoc.erp_approved" class="ws-banner warn">
                <el-icon><WarningFilled /></el-icon>
                <span>该退料单在金蝶尚未审核或已作废，仅可预览试算；审核生效后才可执行核销与确认实物。</span>
              </div>

              <el-table :data="selectedDoc.lines" size="small" border>
                <el-table-column prop="line_no" label="行" width="46" align="center" />
                <el-table-column label="物料" min-width="190">
                  <template #default="{ row: l }">
                    <div class="cell-stack">
                      <span class="cell-main" :title="l.material">{{ l.material }}</span>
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
                      @click="router.push({ path: '/erp', query: { q: l.src_bill_no } })"
                    >{{ l.src_bill_no }}<template v-if="l.src_line_no"> #{{ l.src_line_no }}</template></el-button>
                    <span v-else class="mono muted">{{ l.src_bill_no || '—' }}</span>
                  </template>
                </el-table-column>
                <el-table-column label="待摊 / 总量" width="110" align="right">
                  <template #default="{ row: l }">
                    <b class="num" style="color: var(--brand)">{{ l.unallocated_qty ?? l.qty }}</b> / {{ l.qty }} {{ l.unit }}
                  </template>
                </el-table-column>
                <el-table-column label="本次预估" width="90" align="right">
                  <template #default="{ row: l }">
                    <span v-if="sim.linePreviews[l.id]?.willAlloc > 0" class="num sim-alloc">+{{ sim.linePreviews[l.id].willAlloc }}</span>
                    <span v-else class="muted">—</span>
                  </template>
                </el-table-column>
                <el-table-column label="核销后余量" width="95" align="right">
                  <template #default="{ row: l }">
                    <template v-if="sim.linePreviews[l.id]">
                      <span v-if="sim.linePreviews[l.id].after <= 0" class="sim-zero">已摊平</span>
                      <span v-else class="num sim-left">{{ sim.linePreviews[l.id].after }}</span>
                    </template>
                    <span v-else class="muted">—</span>
                  </template>
                </el-table-column>
              </el-table>

              <!-- 底部一步提交条 -->
              <div v-if="hasPerm('disposal:allocate')" class="alloc-footer">
                <div class="af-info">
                  <template v-if="!selectedEvents.length">
                    <span class="muted">请先在左侧勾选待核销的退库记录。</span>
                  </template>
                  <template v-else-if="sim.allocCount > 0">
                    <div class="af-main">
                      预估核销 <b class="num" style="color: var(--ok)">{{ sim.totalAllocQty }}</b>（{{ sim.allocCount }} 笔分摊）
                    </div>
                    <div class="af-tags">
                      <el-tag v-if="sim.sourceMatchedCount" size="small" type="success" effect="plain">同源 {{ sim.sourceMatchedCount }} 笔</el-tag>
                      <el-tag v-if="sim.crossDoc" size="small" type="warning" effect="plain">含跨单</el-tag>
                      <el-tag v-if="sim.leftoverLines.length" size="small" type="warning" effect="plain">单据余 {{ sim.leftoverLines.length }} 行</el-tag>
                      <el-tag v-if="sim.eventRemains.length" size="small" type="info" effect="plain">{{ sim.eventRemains.length }} 条待续摊</el-tag>
                    </div>
                  </template>
                  <span v-else class="bad-txt">当前勾选的退库物料与所选退料单不匹配，请切换退料单或调整勾选。</span>
                </div>

                <div class="af-actions">
                  <el-checkbox
                    v-if="canAlsoReceive"
                    v-model="alsoConfirmReceive"
                    size="small"
                  >同时确认实物已收货</el-checkbox>
                  <span v-else-if="selectedDoc.received" class="ok-txt" style="font-size: 12px">已收实物</span>
                  <el-tooltip :disabled="canAllocate" :content="allocateBlockedReason" placement="top-end">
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
            </div>
          </template>

          <div v-else class="ws-empty">
            <el-empty description="当前没有待核销的退库登记" :image-size="60">
              <el-button
                v-if="pendingReceiveDocs.length"
                size="small"
                type="primary"
                plain
                @click="switchMode('receive')"
              >前往确认待收实物单 ({{ pendingReceiveDocs.length }})</el-button>
            </el-empty>
          </div>
        </template>

        <!-- 视图 B：待收实物退料单确认卡片 -->
        <template v-else>
          <template v-if="selectedRecvDoc">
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
                ><el-icon><Checked /></el-icon>确认实物收货</el-button>
                <el-button
                  v-if="hasPerm('erp:view')"
                  size="small"
                  @click="router.push({ path: '/erp', query: { q: selectedRecvDoc.no } })"
                >单据底账</el-button>
              </div>
            </div>

            <div class="meta-band">
              <div class="kv"><div class="kv-k">单据日期</div><div class="kv-v num">{{ selectedRecvDoc.doc_date }}</div></div>
              <div class="kv"><div class="kv-k">核销进度</div><div class="kv-v num">{{ docStatsMap[selectedRecvDoc.id]?.allocatedQty ?? 0 }} / {{ docStatsMap[selectedRecvDoc.id]?.totalQty ?? 0 }}</div></div>
              <div class="kv"><div class="kv-k">源领料单</div><div class="kv-v mono">{{ selectedRecvDoc.src_bill_nos?.join('、') || '—' }}</div></div>
              <div class="kv"><div class="kv-k">单据备注</div><div class="kv-v">{{ selectedRecvDoc.remark || '—' }}</div></div>
            </div>

            <div class="ws-section">
              <div class="sec-head"><span class="sec-title">退料单明细（{{ selectedRecvDoc.lines.length }} 行）</span></div>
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
            <el-empty description="当前已审核退料单均已确认实物收货" :image-size="60" />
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
  docQtyStats,
  fmtQty,
  fromMilli,
  simulateAllocation,
  srcScopeMeta,
  toMilli
} from '../disposalFlow'
import { hasPerm } from '../store'
import { useRefresh } from '../useRefresh'
import { copyText, dictName } from '../utils'

const props = defineProps({ embedded: { type: Boolean, default: false } })
const emit = defineEmits(['changed', 'open-fetch'])
const router = useRouter()

const loading = ref(false)
const allocating = ref(false)
const receivingId = ref(null)
const batchRecving = ref(false)

const rows = ref([]) // pending return events
const docs = ref([]) // TL docs

const mode = ref('pending') // pending | receive
const evQ = ref('')
const kindFilter = ref('ALL') // ALL | GOOD | SCRAP
const onlyOverdue = ref(false)
const docQ = ref('')
const recvQ = ref('')
const hideHistorySrc = ref(false)

const selIds = ref(new Set())
const selectedDocId = ref(null)
const selectedRecvDocId = ref(null)
const batchRecvIds = ref([])
const alsoConfirmReceive = ref(true)
const lastReceipt = ref(null)

function shortTime(ts) {
  if (!ts) return ''
  const s = String(ts)
  return s.length >= 16 ? s.slice(5, 16) : s
}

const docStatsMap = computed(() => {
  const out = {}
  for (const d of docs.value) out[d.id] = docQtyStats(d)
  return out
})

const unallocDocs = computed(() =>
  docs.value.filter(d => (!hideHistorySrc.value || !d.history_source_only) && (docStatsMap.value[d.id]?.unallocM || 0) > 0)
)
const pendingReceiveDocs = computed(() =>
  docs.value.filter(d => d.erp_approved && !d.received)
)
const overdueCount = computed(() => rows.value.filter(r => r.overdue_diff).length)
const goodCount = computed(() => rows.value.filter(r => r.return_kind !== 'SCRAP').length)
const scrapCount = computed(() => rows.value.filter(r => r.return_kind === 'SCRAP').length)

// 每条待退库记录匹配到的可摊退料单数
const eventMatchSummary = computed(() => {
  const out = {}
  for (const ev of rows.value) {
    let source = 0
    let mat = 0
    for (const d of unallocDocs.value) {
      const t = bestEventMatchTier(d, ev)
      if (t <= 1) source++
      else if (t === 2) mat++
    }
    out[ev.event_id] = { source, mat }
  }
  return out
})

const filteredEvents = computed(() => {
  const kw = evQ.value.trim().toLowerCase()
  return rows.value.filter(ev => {
    if (onlyOverdue.value && !ev.overdue_diff) return false
    if (kindFilter.value === 'GOOD' && ev.return_kind === 'SCRAP') return false
    if (kindFilter.value === 'SCRAP' && ev.return_kind !== 'SCRAP') return false
    if (!kw) return true
    return [ev.material, ev.material_code, ev.code, ev.holder, ev.source_doc, ev.project_code, ev.return_kind_name]
      .some(v => String(v || '').toLowerCase().includes(kw))
  })
})

const selectedEvents = computed(() => rows.value.filter(r => selIds.value.has(r.event_id)))
const selSum = computed(() => fmtQty(fromMilli(selectedEvents.value.reduce((s, r) => s + toMilli(r.rest), 0))))

const allVisibleEventsChecked = computed(() =>
  filteredEvents.value.length > 0 && filteredEvents.value.every(e => selIds.value.has(e.event_id))
)

// 候选金蝶退料单（按与当前已选退库的同源匹配度自动排序）
const candidateDocs = computed(() => {
  const kw = docQ.value.trim().toLowerCase()
  const pool = selectedEvents.value.length ? selectedEvents.value : rows.value
  const list = []
  for (const d of unallocDocs.value) {
    if (kw) {
      const hay = [d.no, d.remark, ...(d.src_bill_nos || []), ...(d.lines || []).flatMap(l => [l.material_code, l.material])]
      if (!hay.some(v => String(v || '').toLowerCase().includes(kw))) continue
    }
    let sourceMatched = 0
    let matMatched = 0
    for (const ev of pool) {
      const t = bestEventMatchTier(d, ev)
      if (t <= 1) sourceMatched++
      else if (t === 2) matMatched++
    }
    list.push({ doc: d, sourceMatched, matMatched })
  }
  list.sort((a, b) => {
    if (b.sourceMatched !== a.sourceMatched) return b.sourceMatched - a.sourceMatched
    if (b.matMatched !== a.matMatched) return b.matMatched - a.matMatched
    if (Boolean(b.doc.erp_approved) !== Boolean(a.doc.erp_approved)) return b.doc.erp_approved ? 1 : -1
    return b.doc.id - a.doc.id
  })
  return list
})

const selectedDoc = computed(() => {
  if (selectedDocId.value) {
    const found = docs.value.find(d => d.id === selectedDocId.value)
    if (found) return found
  }
  return candidateDocs.value[0]?.doc || null
})

const docSourceMatchedEvents = computed(() => {
  if (!selectedDoc.value) return []
  return rows.value.filter(ev => bestEventMatchTier(selectedDoc.value, ev) <= 1)
})
const docCompatibleEvents = computed(() => {
  if (!selectedDoc.value) return []
  return rows.value.filter(ev => bestEventMatchTier(selectedDoc.value, ev) <= 2)
})

const sim = computed(() => simulateAllocation(selectedDoc.value, selectedEvents.value))

const canAlsoReceive = computed(() =>
  Boolean(hasPerm('wh:receive') && selectedDoc.value?.erp_approved && !selectedDoc.value?.received)
)
const canAllocate = computed(() =>
  Boolean(hasPerm('disposal:allocate') && selectedDoc.value?.erp_approved && selectedEvents.value.length && sim.value.allocCount > 0)
)
const allocateBlockedReason = computed(() => {
  if (!selectedDoc.value) return '请先选择金蝶退库单'
  if (!selectedDoc.value.erp_approved) return '该退库单在金蝶尚未审核或已作废'
  if (!selectedEvents.value.length) return '请先勾选待核销退库记录'
  if (sim.value.allocCount <= 0) return '所选退库物料与该退库单不匹配'
  return ''
})

// 待收实物队列
const filteredReceiveDocs = computed(() => {
  const kw = recvQ.value.trim().toLowerCase()
  if (!kw) return pendingReceiveDocs.value
  return pendingReceiveDocs.value.filter(d =>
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

function switchMode(m) {
  mode.value = m
  batchRecvIds.value = []
}

function toggleEvent(eid) {
  setEventSelected(eid, !selIds.value.has(eid))
}
function setEventSelected(eid, checked) {
  const next = new Set(selIds.value)
  if (checked) next.add(eid)
  else next.delete(eid)
  selIds.value = next
}
function toggleSelectAllVisible() {
  if (allVisibleEventsChecked.value) {
    const next = new Set(selIds.value)
    for (const ev of filteredEvents.value) next.delete(ev.event_id)
    selIds.value = next
  } else {
    const next = new Set(selIds.value)
    for (const ev of filteredEvents.value) next.add(ev.event_id)
    selIds.value = next
  }
}
function clearSelection() {
  selIds.value = new Set()
}
function selectCandidateDoc(docId) {
  selectedDocId.value = docId
}
function selectDocSourceMatched() {
  selIds.value = new Set(docSourceMatchedEvents.value.map(e => e.event_id))
}
function selectDocCompatible() {
  selIds.value = new Set(docCompatibleEvents.value.map(e => e.event_id))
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

async function copyOpenDocHint() {
  const lines = selectedEvents.value.map(e =>
    `${e.material_code} ${e.material} 数量:${e.rest}${e.unit}${e.source_doc ? ` 源单:${e.source_doc}` : ''}`
  )
  const ok = await copyText(lines.join('\n'))
  ElMessage[ok ? 'success' : 'warning'](ok ? `已复制 ${lines.length} 条退库开单要点` : '复制失败')
}

async function load() {
  loading.value = true
  try {
    const docParams = new URLSearchParams({ doc_type: 'TL', page: '1', page_size: '1000' })
    if (hideHistorySrc.value) docParams.set('exclude_history_src', 'true')
    const [pendingRows, docRes] = await Promise.all([
      api.get('/api/returns/pending'),
      api.get(`/api/erp/docs?${docParams.toString()}`)
    ])
    rows.value = pendingRows || []
    docs.value = Array.isArray(docRes) ? docRes : (docRes?.items || [])

    // 清理失效勾选
    const liveIds = new Set(rows.value.map(r => r.event_id))
    const kept = new Set([...selIds.value].filter(id => liveIds.has(id)))
    if (!kept.size && rows.value.length) {
      // 默认选中首条记录及其同源/同物料项，避免空白等待
      const first = rows.value[0]
      if (first.source_doc) {
        for (const r of rows.value) {
          if (r.source_doc === first.source_doc) kept.add(r.event_id)
        }
      } else {
        kept.add(first.event_id)
      }
    }
    selIds.value = kept

    if (selectedDocId.value && !unallocDocs.value.some(d => d.id === selectedDocId.value)) {
      selectedDocId.value = candidateDocs.value[0]?.doc?.id ?? null
    } else if (!selectedDocId.value && candidateDocs.value.length) {
      selectedDocId.value = candidateDocs.value[0].doc.id
    }
  } finally {
    loading.value = false
  }
}

async function allocate() {
  if (!canAllocate.value || allocating.value) return
  const doc = selectedDoc.value
  const wantReceive = canAlsoReceive.value && alsoConfirmReceive.value
  allocating.value = true
  try {
    const res = await api.post('/api/returns/allocate', {
      erp_doc_id: doc.id,
      event_ids: selectedEvents.value.map(e => e.event_id)
    })
    let receivedNow = false
    if (wantReceive) {
      try {
        await api.post(`/api/erp/docs/${doc.id}/receive`)
        receivedNow = true
      } catch {
        ElMessage.warning('分摊核销已成功，但自动确认实物收货未完成，请手动确认')
      }
    }
    lastReceipt.value = {
      docId: doc.id,
      docNo: doc.no,
      allocations: res.allocations || 0,
      source_matched: res.source_matched || 0,
      leftover: res.leftover || [],
      receivedNow
    }
    ElMessage.success(receivedNow ? `已核销 ${res.allocations} 笔并确认 ${doc.no} 实物收货` : `已分摊核销 ${res.allocations} 笔`)
    selIds.value = new Set()
    await load()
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
  if (!batchRecvIds.value.length || batchRecving.value) return
  try {
    await ElMessageBox.confirm(
      `确认批量标记已选 ${batchRecvIds.value.length} 张已审核退料单为「实物已收货」？`,
      '批量确认实物收货',
      { type: 'info', confirmButtonText: '确认收货' }
    )
  } catch { return }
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

function openPendingQueue() {
  mode.value = 'pending'
}

async function openReceiveQueue(targetDocId = null) {
  mode.value = 'receive'
  if (targetDocId && !docs.value.some(d => d.id === targetDocId) && hideHistorySrc.value) {
    hideHistorySrc.value = false
    await load()
  }
  if (targetDocId) selectedRecvDocId.value = targetDocId
}

async function focusDoc(docId) {
  let target = docs.value.find(d => d.id === docId)
  if (!target && hideHistorySrc.value) {
    hideHistorySrc.value = false
    await load()
    target = docs.value.find(d => d.id === docId)
  } else if (!target) {
    await load()
    target = docs.value.find(d => d.id === docId)
  }
  if (!target) return
  const st = docQtyStats(target)
  if (!target.history_source_only && st.unallocM > 0) {
    mode.value = 'pending'
    selectedDocId.value = target.id
    const matched = rows.value.filter(ev => bestEventMatchTier(target, ev) <= 1)
    const fallback = matched.length ? matched : rows.value.filter(ev => bestEventMatchTier(target, ev) <= 2)
    if (fallback.length) selIds.value = new Set(fallback.map(e => e.event_id))
  } else if (target.erp_approved && !target.received) {
    mode.value = 'receive'
    selectedRecvDocId.value = target.id
  }
}

defineExpose({ load, openPendingQueue, openReceiveQueue, focusDoc })
useRefresh(load)
</script>

<style scoped>
.ret-wb { min-width: 0; }

.workbench {
  display: grid;
  grid-template-columns: 312px minmax(0, 1fr);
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
  max-height: calc(100vh - 180px);
}
.q-tabs {
  display: grid;
  grid-template-columns: repeat(2, 1fr);
  background: #f3f6fb;
  border-radius: 8px;
  padding: 3px;
  gap: 3px;
}
.q-tab {
  border: none;
  background: transparent;
  padding: 6px 6px;
  border-radius: 6px;
  font-size: 12.5px;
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

.q-meta-row {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
}
.q-meta-row .grow { flex: 1; }
.mini-seg { display: inline-flex; gap: 4px; }
.ms-btn {
  border: none;
  background: transparent;
  padding: 2px 7px;
  border-radius: 6px;
  font-size: 12px;
  color: var(--ink2);
  cursor: pointer;
}
.ms-btn.on { background: #eef5ff; color: var(--brand); font-weight: 600; }
.ms-btn.bad { color: var(--bad); }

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
  min-height: 220px;
  padding-right: 2px;
}
.q-item {
  border: 1px solid var(--line-soft);
  border-radius: 8px;
  padding: 9px 10px;
  cursor: pointer;
  display: flex;
  flex-direction: column;
  gap: 4px;
  transition: background 0.14s, border-color 0.14s;
}
.q-item:hover { background: #fafcff; border-color: #c8dcf7; }
.q-item.active { background: #f2f7ff; border-color: var(--brand); }
.q-item.overdue { border-left: 3px solid var(--bad); }

.qi-row1, .qi-row2, .qi-row3 {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
}
.qi-row1 .grow, .qi-row3 .grow { flex: 1; }
.qi-chk { margin-right: 2px; }
.qi-mat { font-size: 13px; font-weight: 600; color: var(--ink); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.qi-no { font-size: 13px; font-weight: 700; color: var(--ink); }
.qi-qty { font-size: 12.5px; color: var(--brand); white-space: nowrap; }
.qi-row2 { font-size: 11.5px; color: var(--ink2); }
.qi-sep { color: #cbd5e1; }
.qi-src { font-size: 11.5px; color: var(--ink2); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }

.mini-pill {
  font-size: 11px;
  padding: 1px 6px;
  border-radius: 999px;
  font-weight: 600;
  white-space: nowrap;
}
.mini-pill.ok { background: #e7f6ee; color: var(--ok); }
.mini-pill.brand { background: #e8f1ff; color: var(--brand); }
.mini-pill.warn { background: #fef3c7; color: var(--warn); }
.mini-pill.bad { background: #fee2e2; color: var(--bad); }
.mini-pill.muted { background: #f1f5f9; color: var(--ink3); font-weight: 500; }

.workspace-card {
  background: var(--surface);
  border: 1px solid var(--line);
  border-radius: 10px;
  overflow: hidden;
  min-height: 460px;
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
.ws-actions { display: flex; align-items: center; gap: 8px; }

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

.ws-banner {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 8px 12px;
  border-radius: 8px;
  margin-bottom: 10px;
  font-size: 12.5px;
}
.ws-banner.warn { background: #fff9eb; border: 1px solid #f7dc9e; color: #92400e; }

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

.ws-section {
  padding: 14px 18px;
  border-bottom: 1px solid var(--line-soft);
}
.ws-section:last-child { border-bottom: none; }
.sec-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  margin-bottom: 10px;
  flex-wrap: wrap;
}
.sec-title { display: inline-flex; align-items: center; gap: 8px; font-size: 13.5px; font-weight: 600; color: var(--ink); }
.sec-tools { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }

.sel-ev-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}
.ev-chip {
  padding: 7px 10px;
  border-radius: 8px;
  border: 1px solid #d5e4fa;
  background: #f7faff;
  display: flex;
  flex-direction: column;
  gap: 3px;
}
.ev-chip.bad { border-color: #f3b2ae; background: #fff7f6; }
.ev-chip-top { display: flex; align-items: center; gap: 7px; font-size: 12.5px; }
.ev-chip-name { font-weight: 600; color: var(--ink); }
.ev-chip-sub { display: flex; align-items: center; gap: 5px; font-size: 11.5px; color: var(--ink2); }
.chip-x {
  border: none;
  background: transparent;
  color: var(--ink3);
  font-size: 15px;
  line-height: 1;
  cursor: pointer;
  padding: 0 2px;
}
.chip-x:hover { color: var(--bad); }

.doc-pick-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(275px, 1fr));
  gap: 8px;
  max-height: 210px;
  overflow-y: auto;
  padding-right: 2px;
}
.doc-pick-card {
  border: 1px solid var(--line);
  border-radius: 8px;
  padding: 9px 11px;
  cursor: pointer;
  background: var(--surface);
  display: flex;
  flex-direction: column;
  gap: 5px;
  transition: border-color 0.14s, background 0.14s;
}
.doc-pick-card:hover { border-color: #a6c8f6; background: #fafcff; }
.doc-pick-card.on { border-color: var(--brand); background: #f2f7ff; box-shadow: 0 0 0 1px rgba(27, 101, 212, 0.14); }
.doc-pick-card.warn { border-style: dashed; }
.dp-top, .dp-meta { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; font-size: 12px; }
.dp-top .grow, .dp-meta .grow { flex: 1; }
.dp-no { font-size: 13px; font-weight: 700; color: var(--ink); }

.empty-doc-box {
  padding: 16px;
  border-radius: 8px;
  background: var(--surface-sub);
  border: 1px dashed var(--line);
  text-align: center;
}
.ed-title { font-size: 13.5px; font-weight: 600; color: var(--ink); }
.ed-sub { font-size: 12.5px; color: var(--ink2); margin-top: 4px; }
.ed-acts { display: flex; justify-content: center; gap: 8px; margin-top: 10px; }

.sim-alloc { color: var(--ok); font-weight: 700; }
.sim-zero { color: var(--ok); font-size: 12px; font-weight: 600; }
.sim-left { color: var(--warn); font-weight: 600; }
.ok-txt { color: var(--ok); font-weight: 600; }
.bad-txt { color: var(--bad); font-size: 12.5px; font-weight: 500; }

.alloc-footer {
  margin-top: 12px;
  padding: 10px 14px;
  border-radius: 8px;
  background: #f6f9fe;
  border: 1px solid #d9e6fa;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}
.af-info { display: flex; flex-direction: column; gap: 4px; font-size: 13px; }
.af-tags { display: flex; gap: 6px; flex-wrap: wrap; }
.af-actions { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; }

.ws-empty { padding: 48px 16px; }

@media (max-width: 980px) {
  .workbench { grid-template-columns: 1fr; }
  .queue-pane { position: static; max-height: none; }
  .meta-band { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
</style>
