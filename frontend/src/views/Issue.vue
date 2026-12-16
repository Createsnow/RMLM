<template>
  <div class="issue-page">
    <!-- 独立访问时的极简顶栏（嵌入出入库作业台时由父页统一承载） -->
    <header v-if="!embedded" class="page-head">
      <div class="head-left">
        <h2>出库配单</h2>
        <el-tooltip
          placement="bottom-start"
          content="须先接单锁定后再绑定 ERP 领料单；支持多单分批绑定补齐与错绑撤绑；金蝶备注写申请号可自动匹配"
        >
          <el-icon class="help-ic"><QuestionFilled /></el-icon>
        </el-tooltip>
      </div>
      <div class="head-actions">
        <el-tooltip
          v-if="hasPerm('erp:manage') && syncStatus.configured"
          :content="`最近同步：${syncStatus.last_run_at || '尚未同步'}`"
          placement="bottom"
        >
          <el-button size="small" :loading="syncing" @click="doSyncK3">
            <el-icon v-if="!syncing"><Download /></el-icon>同步金蝶
          </el-button>
        </el-tooltip>
        <el-button v-if="hasPerm('erp:view')" size="small" @click="router.push('/erp?doc_type=LL')">
          <el-icon><Document /></el-icon>金蝶单据
        </el-button>
        <el-tooltip content="刷新数据" placement="bottom">
          <el-button size="small" :loading="loading" @click="load">
            <el-icon v-if="!loading"><Refresh /></el-icon>
          </el-button>
        </el-tooltip>
      </div>
    </header>

    <!-- 轻量单行概览条（仅独立访问时显示） -->
    <div v-if="!embedded" class="stat-bar">
      <button type="button" class="stat-item" :class="{ active: queueTab === 'pending' }" @click="switchQueue('pending')">
        <span class="st-label">待开单申请</span>
        <span class="st-val b num">{{ pendingReqs.length }}</span>
        <span class="st-note">待接 {{ unclaimedPendingCount }} · 部分 {{ partialPendingCount }}</span>
      </button>
      <div class="stat-divider" />
      <button type="button" class="stat-item" :class="{ active: queueTab === 'unbound' }" @click="switchQueue('unbound')">
        <span class="st-label">未绑金蝶单</span>
        <span class="st-val a num">{{ unboundDocsCount }}</span>
        <span class="st-note">待开物料 {{ pendingItemCount }} 项</span>
      </button>
      <div class="stat-divider" />
      <button
        type="button"
        class="stat-item"
        :class="{ highlight: sug.length > 0 }"
        @click="sugExpanded = !sugExpanded"
      >
        <span class="st-label">自动匹配</span>
        <span class="st-val num" :class="sug.length ? 'b' : 'muted-v'">{{ sug.length }}</span>
        <span class="st-note">{{ sug.length ? `可一键绑 ${safeAllSugs.length} 条` : '暂无建议' }}</span>
      </button>
      <div class="stat-divider" />
      <button type="button" class="stat-item" :class="{ active: queueTab === 'unsigned' }" @click="switchQueue('unsigned')">
        <span class="st-label">已绑待签</span>
        <span class="st-val num" :class="totalUnsignedLines ? 'g' : 'muted-v'">{{ totalUnsignedLines }}</span>
        <span class="st-note">{{ unsignedReqs.length }} 条申请</span>
      </button>
    </div>

    <!-- 自动匹配建议（仅存在时展示） -->
    <div v-if="sug.length" class="card banner-card sug-card">
      <div class="banner-head" @click="sugExpanded = !sugExpanded">
        <span class="banner-dot primary" />
        <span class="banner-title">自动匹配建议</span>
        <span class="count-pill">{{ sug.length }}</span>
        <span class="banner-desc">备注命中申请号且物料一致</span>
        <span class="grow" />
        <el-button
          v-if="hasPerm('issue:bind') && safeAllSugs.length"
          size="small"
          type="primary"
          :loading="batchSugBusy"
          @click.stop="bindSuggestions(safeAllSugs)"
        >一键绑定全部 ({{ safeAllSugs.length }})</el-button>
        <el-button link size="small" type="primary" @click.stop="sugExpanded = !sugExpanded">
          {{ sugExpanded ? '收起' : '展开' }}
        </el-button>
      </div>
      <el-table v-show="sugExpanded" :data="sug" size="small" style="margin-top: 10px" max-height="240">
        <el-table-column label="申请号" width="160">
          <template #default="{ row }">
            <a href="#" class="mono req-link" @click.prevent="focusReq(row.req_id)">{{ row.req_no }}</a>
          </template>
        </el-table-column>
        <el-table-column label="使用人 / 项目" width="145" show-overflow-tooltip>
          <template #default="{ row }">
            <div class="cell-stack">
              <span class="cell-main">{{ row.req_user || '—' }}</span>
              <span class="cell-sub mono">{{ row.req_project || '—' }}</span>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="物料" min-width="170" show-overflow-tooltip>
          <template #default="{ row }">
            <div class="cell-stack">
              <span class="cell-main">{{ row.material }}</span>
              <span class="cell-sub mono">{{ row.material_code }}</span>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="待开 / 申请" width="115" align="right">
          <template #default="{ row }">
            <span class="num"><b>{{ row.remaining_qty }}</b> / {{ row.req_qty }}</span>
          </template>
        </el-table-column>
        <el-table-column label="ERP 单据" width="185">
          <template #default="{ row }">
            <div class="cell-stack">
              <span class="mono cell-main">{{ row.erp_doc_no }} #{{ row.erp_line_no }}</span>
              <span v-if="row.erp_doc_date" class="cell-sub num">{{ row.erp_doc_date }}</span>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="ERP 数量" width="95" align="right">
          <template #default="{ row }"><b class="num">{{ row.qty }}</b> {{ row.unit || '' }}</template>
        </el-table-column>
        <el-table-column label="操作" width="90" align="center">
          <template #default="{ row }">
            <el-button
              v-if="row.issue_claimed_by_id === store.user?.id && hasPerm('issue:bind')"
              size="small"
              type="primary"
              link
              @click="bindSingle(row.req_item_id, row.erp_line_id)"
            >绑定</el-button>
            <el-button
              v-else-if="!row.issue_claimed_by_id && hasPerm('issue:claim')"
              size="small"
              type="primary"
              link
              :disabled="claimBusy"
              @click="doClaimById(row.req_id, row.req_no)"
            >先接单</el-button>
            <span v-else class="muted">{{ row.issue_claimed_by ? '他人处理' : '待接单' }}</span>
          </template>
        </el-table-column>
      </el-table>
    </div>

    <!-- 经典左右分栏主工作台：左侧清爽队列 + 右侧通透统一作业卡 -->
    <div class="workbench" v-loading="loading">
      <!-- 左侧：轻量申请队列 / 未绑金蝶单兜底 -->
      <aside class="queue-pane">
        <div class="q-tabs q-tabs-4">
          <button
            type="button"
            class="q-tab"
            :class="{ on: queueTab === 'pending' }"
            @click="switchQueue('pending')"
          >待开单 <span class="q-cnt">{{ pendingReqs.length }}</span></button>
          <button
            type="button"
            class="q-tab"
            :class="{ on: queueTab === 'unsigned' }"
            @click="switchQueue('unsigned')"
          >待签收 <span class="q-cnt">{{ unsignedReqs.length }}</span></button>
          <button
            type="button"
            class="q-tab"
            :class="{ on: queueTab === 'unbound' }"
            @click="switchQueue('unbound')"
          >未绑单 <span class="q-cnt" :class="{ 'cnt-warn': unboundDocsCount > 0 }">{{ unboundDocsCount }}</span></button>
          <button
            type="button"
            class="q-tab"
            :class="{ on: queueTab === 'all' }"
            @click="switchQueue('all')"
          >全部 <span class="q-cnt">{{ reqs.length }}</span></button>
        </div>

        <el-input
          v-model="q"
          size="small"
          clearable
          :placeholder="queueTab === 'unbound' ? '搜单据号、备注、物料编码/名称' : '搜索单号、使用人、项目、物料'"
          class="q-search"
        >
          <template #prefix><el-icon><Search /></el-icon></template>
        </el-input>

        <div v-if="queueTab === 'pending'" class="q-filters">
          <button type="button" class="qf-btn" :class="{ on: subFilter === 'all' }" @click="subFilter = 'all'">全部</button>
          <button type="button" class="qf-btn" :class="{ on: subFilter === 'unclaimed' }" @click="subFilter = 'unclaimed'">
            待接 {{ unclaimedPendingCount }}
          </button>
          <button type="button" class="qf-btn" :class="{ on: subFilter === 'mine' }" @click="subFilter = 'mine'">
            我的 {{ myClaimedPendingCount }}
          </button>
          <button type="button" class="qf-btn" :class="{ on: subFilter === 'partial' }" @click="subFilter = 'partial'">
            部分 {{ partialPendingCount }}
          </button>
        </div>

        <div v-if="queueTab === 'unbound'" class="q-filters">
          <button type="button" class="qf-btn" :class="{ on: !unboundIncludeBound }" @click="unboundIncludeBound = false">
            仅未绑完
          </button>
          <button type="button" class="qf-btn" :class="{ on: unboundIncludeBound }" @click="unboundIncludeBound = true">
            全部出库单（含已绑）
          </button>
        </div>

        <div class="q-list">
          <!-- 未绑金蝶领料单队列（补登兜底 / 处理有单无明细） -->
          <template v-if="queueTab === 'unbound'">
            <div
              v-for="d in filteredUnboundDocs"
              :key="d.id"
              class="q-item"
              :class="{ active: selectedUnboundDoc?.id === d.id }"
              @click="selectedUnboundDocId = d.id"
            >
              <div class="qi-row1">
                <span class="mono qi-no">{{ d.no }}</span>
                <span v-if="d.erp_cancel_status === 'B'" class="st-dot-txt bad"><i />已作废</span>
                <span v-else class="st-dot-txt" :class="d.erp_approved ? 'ok' : 'warn'">
                  <i />{{ d.erp_doc_status_name || (d.erp_approved ? '已审核' : '未审核') }}
                </span>
              </div>
              <div class="qi-row2">
                <span class="num">{{ d.doc_date }}</span>
                <span class="qi-sep">·</span>
                <span>{{ d.erp_bill_type || (d.doc_type === 'AB' ? 'A转B' : '领料单') }}</span>
                <span class="qi-sep">·</span>
                <span class="num">未绑 {{ unboundLinesOf(d).length }}/{{ d.lines.length }} 行</span>
              </div>
              <div v-if="d.remark" class="qi-remark" :title="d.remark">{{ d.remark }}</div>
            </div>
            <div v-if="docs.length < unboundMatchTotal" class="q-more">
              <el-button size="small" link type="primary" :loading="unboundLoadingMore" @click="loadMoreUnboundDocs">
                加载更多（已显示 {{ docs.length }} / {{ unboundMatchTotal }} 张）
              </el-button>
            </div>
            <el-empty
              v-if="!filteredUnboundDocs.length && !unboundSearching"
              :description="q.trim() ? '无匹配的未绑定金蝶领料单' : '当前没有未绑定完的金蝶领料单'"
              :image-size="48"
              class="q-empty"
            />
          </template>

          <!-- 申请队列 -->
          <template v-else>
          <div
            v-for="r in filteredQueue"
            :key="r.id"
            class="q-item"
            :class="{ active: selectedReq?.id === r.id }"
            @click="selectReq(r.id)"
          >
            <!-- 第 1 行：申请号 + 轻量状态点 -->
            <div class="qi-row1">
              <span class="mono qi-no">{{ r.no }}</span>
              <span
                v-if="r.issue_claimed_by && !r.issue_done"
                class="st-dot-txt"
                :class="r.issue_claimed_by_id === store.user?.id ? 'ok' : 'warn'"
              >
                <i />{{ r.issue_claimed_by_id === store.user?.id ? '我处理中' : r.issue_claimed_by }}
              </span>
              <span v-else-if="!r.issue_done" class="st-dot-txt idle">
                <i />待接单
              </span>
              <span v-else class="st-dot-txt ok">
                <i />已开齐
              </span>
            </div>

            <!-- 第 2 行：使用人 · 项目编码（干净留白，绝不粘连） -->
            <div class="qi-row2">
              <span class="qi-user">{{ r.user }}</span>
              <span class="qi-sep">·</span>
              <span class="mono qi-proj">{{ r.project || '—' }}</span>
              <span v-if="sugCountByReq[r.id]" class="sug-dot">建议 {{ sugCountByReq[r.id] }}</span>
            </div>

            <!-- 第 3 行：极简进度条 + 项数 -->
            <div class="qi-row3">
              <div class="prog-track">
                <div
                  class="prog-fill"
                  :class="{ done: r.issue_done, partial: !r.issue_done && r.has_lines }"
                  :style="{ width: `${reqProgressPct(r)}%` }"
                />
              </div>
              <span class="qi-prog-num num">
                {{ r.issued_item_count ?? 0 }}/{{ r.total_item_count ?? r.items.length }} 项
              </span>
              <span v-if="r.bound_docs?.length" class="qi-doc-cnt num">
                {{ r.bound_docs.length }} 单
              </span>
            </div>
          </div>

          <el-empty
            v-if="!filteredQueue.length"
            :description="queueTab === 'pending' && !q ? '暂无待开单申请' : '无匹配申请'"
            :image-size="48"
            class="q-empty"
          >
            <el-button v-if="queueTab === 'pending' && !q && unsignedReqs.length" size="small" link type="primary" @click="switchQueue('unsigned')">
              查看待签收 ({{ unsignedReqs.length }})
            </el-button>
          </el-empty>
          </template>
        </div>
      </aside>

      <!-- 右侧：通透统一开单工作区 -->
      <section class="workspace-card">
        <!-- 视图 B：未绑金蝶领料单反查配单（处理 ERP 有单无明细） -->
        <template v-if="queueTab === 'unbound'">
          <template v-if="selectedUnboundDoc">
            <div class="ws-head">
              <div class="ws-title">
                <span class="mono ws-no">{{ selectedUnboundDoc.no }}</span>
                <el-tooltip content="复制单据号">
                  <el-button link class="copy-ic-btn" @click="doCopy(selectedUnboundDoc.no, 'ERP 单号')">
                    <el-icon><CopyDocument /></el-icon>
                  </el-button>
                </el-tooltip>
                <span class="status-pill primary">{{ selectedUnboundDoc.doc_type === 'AB' ? 'A转B单' : '领料出库单' }}</span>
                <span
                  class="status-pill"
                  :class="selectedUnboundDoc.erp_cancel_status === 'B' ? 'bad' : selectedUnboundDoc.erp_approved ? 'ok' : 'warn'"
                >
                  {{ selectedUnboundDoc.erp_cancel_status === 'B' ? '金蝶已作废' : (selectedUnboundDoc.erp_doc_status_name || (selectedUnboundDoc.erp_approved ? '金蝶已审核' : '金蝶未审核')) }}
                </span>
              </div>
              <div class="ws-actions">
                <el-button
                  v-if="hasPerm('erp:view')"
                  size="small"
                  @click="router.push({ path: '/erp', query: { q: selectedUnboundDoc.no } })"
                >查看单据底账</el-button>
              </div>
            </div>

            <div class="meta-band">
              <div class="kv">
                <div class="kv-k">单据日期</div>
                <div class="kv-v num">{{ selectedUnboundDoc.doc_date || '—' }}</div>
              </div>
              <div class="kv">
                <div class="kv-k">金蝶类型</div>
                <div class="kv-v">{{ selectedUnboundDoc.erp_bill_type || '—' }}</div>
              </div>
              <div class="kv">
                <div class="kv-k">未绑明细</div>
                <div class="kv-v num"><b>{{ unboundLinesOf(selectedUnboundDoc).length }}</b> / {{ selectedUnboundDoc.lines.length }} 行</div>
              </div>
              <div class="kv">
                <div class="kv-k">单据备注</div>
                <div class="kv-v">{{ selectedUnboundDoc.remark || '—' }}</div>
              </div>
            </div>

            <div class="ub-sec">
              <div class="ub-sec-head">
                <b>单据明细行（未绑 {{ unboundLinesOf(selectedUnboundDoc).length }}/{{ selectedUnboundDoc.lines.length }} 行）</b>
                <span class="muted">先选定下方匹配的待开单申请，接单后即可批量或单行绑定</span>
              </div>
              <el-table :data="selectedUnboundDoc.lines" size="small" border>
                <el-table-column prop="line_no" label="行" width="54" align="center" />
                <el-table-column label="物料编码" width="145">
                  <template #default="{ row: l }"><span class="mono">{{ l.material_code }}</span></template>
                </el-table-column>
                <el-table-column prop="material" label="物料名称" min-width="150" show-overflow-tooltip />
                <el-table-column label="规格型号" min-width="140" show-overflow-tooltip>
                  <template #default="{ row: l }"><span class="muted">{{ l.spec || '—' }}</span></template>
                </el-table-column>
                <el-table-column label="数量" width="100" align="right">
                  <template #default="{ row: l }"><b class="num">{{ l.qty }}</b> {{ l.unit }}</template>
                </el-table-column>
                <el-table-column label="项目号" width="110" show-overflow-tooltip>
                  <template #default="{ row: l }"><span class="mono">{{ l.project_code || '—' }}</span></template>
                </el-table-column>
                <el-table-column label="绑定状态" width="130">
                  <template #default="{ row: l }">
                    <el-tag v-if="l.bound_line" size="small" type="success" effect="plain">{{ l.bound_line }}</el-tag>
                    <el-tag v-else-if="toMilli(l.qty) <= 0" size="small" type="danger" effect="plain">数量为 0</el-tag>
                    <span v-else class="muted">未绑定</span>
                  </template>
                </el-table-column>
              </el-table>
            </div>

            <div class="ub-sec">
              <div class="ub-sec-head">
                <b>可匹配的待开单申请（{{ matchedReqsForUnboundDoc.length }}）</b>
                <span class="muted">优先展示备注命中或含同物料待开项的已审申请</span>
              </div>
              <div v-if="matchedReqsForUnboundDoc.length" class="ub-req-list">
                <div v-for="m in matchedReqsForUnboundDoc" :key="m.req.id" class="ub-req-card">
                  <div class="ub-req-info">
                    <div class="ub-req-top">
                      <span class="mono ub-req-no">{{ m.req.no }}</span>
                      <el-tag v-if="m.remarkHit" size="small" type="primary">备注命中</el-tag>
                      <el-tag size="small" type="success" effect="plain">命中 {{ m.matchedItems }} 项物料</el-tag>
                      <span class="muted">{{ m.req.user }} · <span class="mono">{{ m.req.project }}</span></span>
                    </div>
                    <div class="muted" style="font-size: 12px; margin-top: 3px">
                      待开 {{ m.req.items.filter(it => !it.issue_done).length }} 项
                      <template v-if="m.req.issue_claimed_by"> · {{ m.req.issue_claimed_by }} 处理中</template>
                      <template v-else> · 待接单</template>
                    </div>
                  </div>
                  <el-button size="small" type="primary" plain @click="jumpToReqFromUnbound(m.req)">
                    前往该申请配单 ›
                  </el-button>
                </div>
              </div>
              <el-empty v-else description="暂无匹配该单物料的待开单申请（请核对是否漏提申请或已超量）" :image-size="46" />
            </div>
          </template>
          <div v-else class="ws-empty">
            <el-empty description="当前所有金蝶领料单均已绑定完结" :image-size="64" />
          </div>
        </template>

        <!-- 视图 A：选中领料申请的配单工作区 -->
        <template v-else-if="selectedReq">
          <!-- 区 1：简洁单号头 + 聚焦主操作 + 更多菜单 -->
          <div class="ws-head">
            <div class="ws-title">
              <router-link :to="`/req/${selectedReq.id}`" class="mono ws-no">{{ selectedReq.no }}</router-link>
              <el-tooltip content="复制申请号">
                <el-button link class="copy-ic-btn" @click="doCopy(selectedReq.no, '申请号')">
                  <el-icon><CopyDocument /></el-icon>
                </el-button>
              </el-tooltip>

              <span class="status-pill" :class="reqIssuePill(selectedReq).cls">
                {{ reqIssuePill(selectedReq).label }}
              </span>

              <span
                v-if="selectedReq.issue_claimed_by && !selectedReq.issue_done"
                class="handler-chip"
                :class="selectedReq.issue_claimed_by_id === store.user?.id ? 'mine' : 'other'"
              >
                <i />{{ selectedReq.issue_claimed_by }} 处理中
              </span>

              <span v-if="selectedReq.long_cycle" class="cycle-chip">
                长周期 {{ selectedReq.long_cycle_months }}月
              </span>
            </div>

            <div class="ws-actions">
              <el-button
                v-if="!selectedReq.issue_done && !selectedReq.issue_claimed_by && selectedReq.can_claim_issue"
                size="small"
                type="primary"
                :loading="claimBusy"
                :disabled="claimBusy"
                @click="doClaim(selectedReq)"
              >接单开单</el-button>

              <el-button
                v-else-if="!selectedReq.issue_done && claimedByOther(selectedReq) && selectedReq.can_claim_issue"
                size="small"
                type="primary"
                plain
                :loading="claimBusy"
                :disabled="claimBusy"
                @click="doClaim(selectedReq)"
              >接管此单</el-button>

              <el-button
                v-else-if="canBindReq(selectedReq)"
                size="small"
                type="primary"
                @click="batchDlg = true"
              >
                <el-icon><Connection /></el-icon>按单批量绑定
              </el-button>

              <el-dropdown trigger="click" placement="bottom-end" @command="onMoreAction">
                <el-button size="small" class="more-btn">
                  <el-icon><MoreFilled /></el-icon>
                </el-button>
                <template #dropdown>
                  <el-dropdown-menu>
                    <el-dropdown-item command="detail">查看申请详情</el-dropdown-item>
                    <el-dropdown-item v-if="selectedReq.can_release_issue" command="release">
                      释放接单
                    </el-dropdown-item>
                    <el-dropdown-item v-if="selectedReq.can_return_req" command="return" divided class="danger-item">
                      退单打回
                    </el-dropdown-item>
                    <el-dropdown-item v-if="selectedReq.can_delete" command="delete" :divided="!selectedReq.can_return_req" class="danger-item">
                      删除申请
                    </el-dropdown-item>
                  </el-dropdown-menu>
                </template>
              </el-dropdown>
            </div>
          </div>

          <!-- 先接单再绑定提示（未接单或他人处理中时显示单行轻量提醒） -->
          <div v-if="!selectedReq.issue_done && !selectedReq.issue_claimed_by" class="ws-gate-bar">
            <el-icon><InfoFilled /></el-icon>
            <span>请先接单锁定后再绑定 ERP 领料单。</span>
          </div>
          <div v-else-if="!selectedReq.issue_done && claimedByOther(selectedReq)" class="ws-alert">
            <el-icon><WarningFilled /></el-icon>
            <span v-if="selectedReq.can_claim_issue">
              该申请由 {{ selectedReq.issue_claimed_by }} 处理中，须先「接管此单」后方可绑定。
            </span>
            <span v-else>
              该申请已由 {{ selectedReq.issue_claimed_by }} 接单锁定，当前仅 {{ selectedReq.issue_claimed_by }}（或系统管理员）可绑单、退单或释放；如需由您处理，请联系 {{ selectedReq.issue_claimed_by }} 点击「释放接单」。
            </span>
          </div>

          <!-- 本申请命中自动匹配建议（仅存在时显示） -->
          <div v-if="selectedReqSugs.length" class="ws-sug-bar">
            <el-icon color="#1b65d4"><MagicStick /></el-icon>
            <span>
              命中 <b>{{ selectedReqSugs.length }}</b> 条未绑定 ERP 单据行（<span class="mono">{{ selectedReqSugDocNos.join('、') }}</span>）
            </span>
            <span class="grow" />
            <el-button
              v-if="canBindReq(selectedReq) && safeSelectedReqSugs.length"
              size="small"
              type="primary"
              :loading="batchSugBusy"
              @click="bindSuggestions(safeSelectedReqSugs)"
            >一键绑定 ({{ safeSelectedReqSugs.length }})</el-button>
            <el-button
              v-else-if="!selectedReq.issue_done && selectedReq.can_claim_issue"
              size="small"
              type="primary"
              plain
              :loading="claimBusy"
              :disabled="claimBusy"
              @click="doClaim(selectedReq)"
            >{{ selectedReq.issue_claimed_by ? '先接管' : '先接单' }}</el-button>
          </div>

          <!-- 区 2：无格线宽松 4 列基础信息（按字段长度分配列宽，项目名称与备注放宽不截断） -->
          <div class="meta-band">
            <div class="kv">
              <div class="kv-k">使用人</div>
              <div class="kv-v">
                <b>{{ selectedReq.user }}</b>
                <span v-if="selectedReq.created_by && selectedReq.created_by !== selectedReq.user" class="kv-sub">
                  {{ selectedReq.created_by }}代提
                </span>
              </div>
            </div>

            <div class="kv">
              <div class="kv-k">客户代码</div>
              <div class="kv-v kv-copy">
                <span class="mono">{{ selectedReq.customer_code || '—' }}</span>
                <el-button
                  v-if="selectedReq.customer_code"
                  link
                  class="copy-ic-btn hover-copy"
                  title="复制客户代码"
                  @click="doCopy(selectedReq.customer_code, '客户代码')"
                ><el-icon><CopyDocument /></el-icon></el-button>
              </div>
            </div>

            <div class="kv">
              <div class="kv-k">项目编码</div>
              <div class="kv-v kv-copy">
                <span class="mono">{{ selectedReq.project || '—' }}</span>
                <el-button
                  v-if="selectedReq.project"
                  link
                  class="copy-ic-btn hover-copy"
                  title="复制项目编码"
                  @click="doCopy(selectedReq.project, '项目编码')"
                ><el-icon><CopyDocument /></el-icon></el-button>
              </div>
            </div>

            <div class="kv">
              <div class="kv-k">项目名称</div>
              <div class="kv-v kv-copy">
                <el-tooltip v-if="selectedReq.project_name" :content="selectedReq.project_name" placement="top" :show-after="400">
                  <span class="kv-ellipsis">{{ selectedReq.project_name }}</span>
                </el-tooltip>
                <span v-else class="muted">—</span>
                <el-button
                  v-if="selectedReq.project_name"
                  link
                  class="copy-ic-btn hover-copy"
                  title="复制项目名称"
                  @click="doCopy(selectedReq.project_name, '项目名称')"
                ><el-icon><CopyDocument /></el-icon></el-button>
              </div>
            </div>

            <div class="kv">
              <div class="kv-k">领料原因</div>
              <div class="kv-v">{{ dictName('REASON', selectedReq.reason_code) }}</div>
            </div>

            <div class="kv">
              <div class="kv-k">预计归还</div>
              <div class="kv-v num nowrap">{{ selectedReq.expected_return || '—' }}</div>
            </div>

            <div class="kv">
              <div class="kv-k">审核通过</div>
              <div class="kv-v">
                <span class="nowrap">{{ selectedReq.decided_by || '—' }}</span>
                <el-tooltip v-if="selectedReq.decided_at" :content="selectedReq.decided_at" placement="top">
                  <span class="kv-sub num nowrap">{{ shortTime(selectedReq.decided_at) }}</span>
                </el-tooltip>
              </div>
            </div>

            <div class="kv">
              <div class="kv-k">领料备注</div>
              <div class="kv-v kv-copy">
                <el-tooltip v-if="selectedReq.remark" :content="selectedReq.remark" placement="top" :show-after="400">
                  <span class="kv-ellipsis">{{ selectedReq.remark }}</span>
                </el-tooltip>
                <span v-else class="muted">—</span>
                <el-button
                  v-if="selectedReq.remark"
                  link
                  class="copy-ic-btn hover-copy"
                  title="复制领料备注"
                  @click="doCopy(selectedReq.remark, '领料备注')"
                ><el-icon><CopyDocument /></el-icon></el-button>
              </div>
            </div>
          </div>

          <!-- 区 3：轻量页签（物料明细 / 已绑 ERP 单），消除双份重复堆叠 -->
          <div class="ws-body">
            <div class="ws-tabs-bar">
              <div class="ws-tabs">
                <button
                  type="button"
                  class="ws-tab"
                  :class="{ on: detailTab === 'items' }"
                  @click="detailTab = 'items'"
                >
                  物料明细
                  <span class="ws-tab-cnt">{{ selectedReq.items.length }}</span>
                </button>
                <button
                  type="button"
                  class="ws-tab"
                  :class="{ on: detailTab === 'docs' }"
                  @click="detailTab = 'docs'"
                >
                  已绑 ERP 单
                  <span class="ws-tab-cnt" :class="{ ok: (selectedReq.bound_docs?.length || 0) > 0 }">
                    {{ selectedReq.bound_docs?.length || 0 }}
                  </span>
                </button>
              </div>

              <div class="ws-tab-extra">
                <span v-if="detailTab === 'items'" class="summary-hint num">
                  已开齐 {{ selectedReq.issued_item_count ?? 0 }} / {{ selectedReq.items.length }} 项
                </span>
                <el-checkbox
                  v-if="detailTab === 'items' && selectedReq.items.length > 3 && !selectedReq.issue_done"
                  v-model="onlyUnfinishedItems"
                  size="small"
                >仅看待开</el-checkbox>
                <el-tooltip
                  v-if="!selectedReq.bound_docs?.length"
                  placement="top-end"
                  :content="`在金蝶开单时备注填写 ${selectedReq.no} 可自动匹配，也可点击「按单批量绑定」或下方「绑定单行」`"
                >
                  <span class="tip-trigger">
                    <el-icon><QuestionFilled /></el-icon>开单提示
                  </span>
                </el-tooltip>
              </div>
            </div>

            <!-- 页签 1：清爽物料列表（零横向滚动、单行规格省略、已绑行缩进整齐呈现） -->
            <div v-if="detailTab === 'items'" class="mat-list">
              <div class="mat-list-head">
                <span class="ml-col-info">物料信息</span>
                <span class="ml-col-prog">开单进度</span>
                <span class="ml-col-op">操作</span>
              </div>

              <div v-for="row in visibleReqItems" :key="row.id" class="mat-row">
                <div class="mat-row-main">
                  <!-- 物料编码 + 名称 + 单行规格 -->
                  <div class="ml-col-info">
                    <div class="mat-name-line">
                      <span class="mat-name">{{ row.material }}</span>
                      <span class="mat-code-wrap">
                        <span class="mono mat-code">{{ row.material_code }}</span>
                        <el-button
                          v-if="row.material_code"
                          link
                          class="copy-ic-btn hover-copy"
                          title="复制物料编码"
                          @click="doCopy(row.material_code, '物料编码')"
                        ><el-icon><CopyDocument /></el-icon></el-button>
                      </span>
                    </div>
                    <el-tooltip v-if="row.spec" :content="row.spec" placement="top-start" :show-after="350">
                      <div class="mat-spec">{{ row.spec }}</div>
                    </el-tooltip>
                  </div>

                  <!-- 开单进度 -->
                  <div class="ml-col-prog">
                    <div class="mp-top">
                      <span class="num mp-num"><b>{{ row.issued_qty ?? 0 }}</b> / {{ row.qty }} {{ row.unit }}</span>
                      <span v-if="row.issue_done" class="mp-st ok">已开齐</span>
                      <span v-else-if="+(row.issued_qty || 0) > 0" class="mp-st warn">待开 {{ row.remaining_qty }}</span>
                      <span v-else class="mp-st idle">未开单</span>
                    </div>
                    <div class="prog-track">
                      <div
                        class="prog-fill"
                        :class="{ done: row.issue_done, partial: !row.issue_done && +(row.issued_qty || 0) > 0 }"
                        :style="{ width: `${itemProgressPct(row)}%` }"
                      />
                    </div>
                  </div>

                  <!-- 操作 -->
                  <div class="ml-col-op">
                    <template v-if="!row.issue_done && hasPerm('issue:bind')">
                      <el-button
                        v-if="canBindReq(selectedReq)"
                        size="small"
                        type="primary"
                        plain
                        @click="openItemBind(row)"
                      >{{ +(row.issued_qty || 0) > 0 ? '继续绑定' : '绑定单行' }}</el-button>
                      <el-tooltip v-else :content="bindBlockedTip(selectedReq)" placement="top-end">
                        <span class="disabled-btn-wrap">
                          <el-button size="small" plain disabled>
                            {{ +(row.issued_qty || 0) > 0 ? '继续绑定' : '绑定单行' }}
                          </el-button>
                        </span>
                      </el-tooltip>
                    </template>
                    <span v-else-if="row.issue_done" class="done-mark">
                      <el-icon><CircleCheck /></el-icon>已完成
                    </span>
                    <span v-else class="muted">—</span>
                  </div>
                </div>

                <!-- 已绑 ERP 领用行（仅存在时缩进呈现，右侧与主行操作列齐边对齐） -->
                <div v-if="row.lines?.length" class="bound-rail">
                  <div v-for="l in row.lines" :key="l.id" class="rail-row">
                    <div class="rr-erp">
                      <span class="mono rr-doc">{{ l.erp_doc_no || '—' }}</span>
                      <span v-if="l.erp_line_no" class="mono rr-ln">#{{ l.erp_line_no }}</span>
                    </div>
                    <span class="num rr-qty">{{ l.qty }} {{ row.unit }}</span>
                    <router-link :to="`/line/${l.id}`" class="mono rr-code">{{ l.code }}</router-link>
                    <div class="rr-right">
                      <span v-if="l.erp_cancel_status === 'B'" class="st-dot-txt bad"><i />已作废</span>
                      <span v-else-if="l.erp_approved === false" class="st-dot-txt warn">
                        <i />{{ l.erp_doc_status_name || '未审核' }}
                      </span>
                      <span class="st-dot-txt" :class="l.signed ? 'ok' : 'idle'">
                        <i />{{ l.signed ? '已签收' : '待签收' }}
                      </span>
                      <el-button
                        v-if="l.can_unbind"
                        size="small"
                        link
                        type="danger"
                        @click="doUnbindLine(l)"
                      >撤绑</el-button>
                    </div>
                  </div>
                </div>
              </div>
            </div>

            <!-- 页签 2：已绑 ERP 订单（按单汇总与整单撤绑） -->
            <div v-else class="docs-panel">
              <div v-if="selectedReq.bound_docs?.length" class="doc-list">
                <div v-for="doc in selectedReq.bound_docs" :key="doc.id" class="bdoc-card">
                  <div class="bdoc-head">
                    <div class="bdoc-title">
                      <span class="mono bdoc-no">{{ doc.no }}</span>
                      <el-button link class="copy-ic-btn" title="复制 ERP 单号" @click="doCopy(doc.no, 'ERP 单号')">
                        <el-icon><CopyDocument /></el-icon>
                      </el-button>
                      <span class="bdoc-type">{{ doc.doc_type === 'AB' ? 'A转B' : '领料单' }}</span>
                      <span v-if="doc.erp_cancel_status === 'B'" class="st-dot-txt bad"><i />已作废</span>
                      <span
                        v-else
                        class="st-dot-txt"
                        :class="doc.erp_doc_status === 'C' || doc.erp_approved ? 'ok' : 'warn'"
                      >
                        <i />{{ doc.erp_doc_status_name || (doc.erp_approved ? '已审核' : '未审核') }}
                      </span>
                    </div>
                    <div class="bdoc-meta">
                      <span class="muted num">{{ doc.doc_date }}</span>
                      <span class="muted num">签收 {{ doc.signed_count }}/{{ doc.line_count }}</span>
                      <el-button
                        v-if="doc.unbindable_line_ids?.length"
                        size="small"
                        link
                        type="danger"
                        @click="doUnbindDoc(doc)"
                      >撤销未签 ({{ doc.unbindable_line_ids.length }})</el-button>
                    </div>
                  </div>

                  <div class="bdoc-lines">
                    <div v-for="bi in doc.items" :key="bi.line_id" class="bdoc-ln">
                      <span class="muted mono">#{{ bi.erp_line_no || '?' }}</span>
                      <span class="bdoc-mat" :title="`${bi.material_code} ${bi.material}`">{{ bi.material }}</span>
                      <span class="num bdoc-qty">{{ bi.qty }} {{ bi.unit }}</span>
                      <router-link :to="`/line/${bi.line_id}`" class="mono bdoc-code">{{ bi.line_code }}</router-link>
                      <span class="st-dot-txt align-right" :class="bi.signed ? 'ok' : 'idle'">
                        <i />{{ bi.signed ? '已签收' : '待签收' }}
                      </span>
                    </div>
                  </div>
                </div>
              </div>

              <div v-else class="docs-empty">
                <div class="de-title">尚未绑定 ERP 领料单</div>
                <div class="de-sub">
                  金蝶开单备注填写 <span class="mono">{{ selectedReq.no }}</span> 可自动匹配
                </div>
                <el-button
                  v-if="canBindReq(selectedReq)"
                  size="small"
                  type="primary"
                  plain
                  style="margin-top: 10px"
                  @click="batchDlg = true"
                >按单批量绑定</el-button>
                <el-button
                  v-else-if="!selectedReq.issue_done && selectedReq.can_claim_issue"
                  size="small"
                  type="primary"
                  plain
                  style="margin-top: 10px"
                  :loading="claimBusy"
                  :disabled="claimBusy"
                  @click="doClaim(selectedReq)"
                >{{ selectedReq.issue_claimed_by ? '接管此单' : '接单开单' }}</el-button>
              </div>
            </div>
          </div>
        </template>

        <div v-else class="ws-empty">
          <el-empty description="在左侧选择一条领料申请开始开单" :image-size="64" />
        </div>
      </section>
    </div>

    <!-- 弹窗 1：按 ERP 订单批量绑定 -->
    <BatchBindDialog
      v-model="batchDlg"
      :req="selectedReq"
      :docs="docs"
      :docs-total="unboundAllTotal"
      @bound="afterWrite"
    />

    <!-- 弹窗 2：单物料绑定 ERP 单行 -->
    <ItemBindDialog
      v-model="itemDlg"
      :req="selectedReq"
      :item="activeItem"
      :docs="docs"
      @bound="afterWrite"
    />
  </div>
</template>

<script setup>
import { computed, onUnmounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import {
  bindErpBatch,
  bindErpLine,
  claimIssueRequisition,
  deleteRequisition,
  formatCascadeHint,
  getErpDocSyncStatus,
  listErpDocs,
  listErpSuggestions,
  listRequisitions,
  releaseIssueRequisition,
  returnRequisition,
  syncErpDocs,
  unbindErpBatch,
  unbindErpLine
} from '../apis/requisitions'
import BatchBindDialog from '../components/issue/BatchBindDialog.vue'
import ItemBindDialog from '../components/issue/ItemBindDialog.vue'
import { hasPerm, store } from '../store'
import { useRefresh } from '../useRefresh'
import { copyText, dictName } from '../utils'

const props = defineProps({
  embedded: { type: Boolean, default: false }
})
const emit = defineEmits(['stats', 'changed'])

const route = useRoute()
const router = useRouter()

const toMilli = v => Math.round((Number(v) || 0) * 1000)

const loading = ref(false)
const syncing = ref(false)
const claimBusy = ref(false)
const batchSugBusy = ref(false)
const unboundSearching = ref(false)
const unboundLoadingMore = ref(false)
const syncStatus = ref({ configured: false })

const UNBOUND_PAGE_SIZE = 300
const reqs = ref([])
const sug = ref([])
const docs = ref([])
const unboundAllTotal = ref(0)
const unboundMatchTotal = ref(0)
const unboundPage = ref(1)
let unboundSeq = 0
let unboundTimer = null

const queueTab = ref('pending') // pending | unsigned | unbound | all
const subFilter = ref('all') // all | unclaimed | mine | partial
const unboundIncludeBound = ref(false)
const q = ref('')
const selectedReqId = ref(null)
const selectedUnboundDocId = ref(null)
const detailTab = ref('items') // items | docs
const onlyUnfinishedItems = ref(false)
const sugExpanded = ref(false)

const batchDlg = ref(false)
const itemDlg = ref(false)
const activeItemId = ref(null)

// 队列分组与计数
const pendingReqs = computed(() => reqs.value.filter(r => !r.issue_done))
const unsignedReqs = computed(() => reqs.value.filter(r => (r.unsigned_line_count || 0) > 0))
const unclaimedPendingCount = computed(() => pendingReqs.value.filter(r => !r.issue_claimed_by).length)
const myClaimedPendingCount = computed(() =>
  pendingReqs.value.filter(r => r.issue_claimed_by_id === store.user?.id).length
)
const partialPendingCount = computed(() => pendingReqs.value.filter(r => r.has_lines).length)
const pendingItemCount = computed(() =>
  pendingReqs.value.reduce((s, r) => s + r.items.filter(it => !it.issue_done).length, 0)
)
const totalUnsignedLines = computed(() =>
  reqs.value.reduce((s, r) => s + (r.unsigned_line_count || 0), 0)
)
const unboundDocsCount = computed(() => unboundAllTotal.value || docs.value.length)

const reqById = computed(() => {
  const m = new Map()
  for (const r of reqs.value) m.set(r.id, r)
  return m
})

// 建议统计与防冲突筛选
const sugCountByReq = computed(() => {
  const out = {}
  for (const x of sug.value) {
    if (x.req_id) out[x.req_id] = (out[x.req_id] || 0) + 1
  }
  return out
})

const ambiguousErpLineIds = computed(() => {
  const counts = new Map()
  for (const x of sug.value) {
    counts.set(x.erp_line_id, (counts.get(x.erp_line_id) || 0) + 1)
  }
  const set = new Set()
  for (const [id, n] of counts) if (n > 1) set.add(id)
  return set
})

function isSugLocked(row) {
  return !row.issue_claimed_by_id || row.issue_claimed_by_id !== store.user?.id
}

function buildSafeSuggestions(list) {
  const usedErp = new Set()
  const runningByItem = new Map()
  const itemMeta = new Map()
  for (const r of reqs.value) {
    for (const it of r.items || []) {
      const issued = toMilli(it.issued_qty)
      const maxRem = toMilli(it.max_remaining_qty ?? it.remaining_qty ?? it.qty)
      itemMeta.set(it.id, { reqQty: toMilli(it.qty), limit: issued + maxRem })
      runningByItem.set(it.id, issued)
    }
  }
  const safe = []
  for (const x of list) {
    if (isSugLocked(x)) continue
    if (x.erp_cancel_status === 'B') continue
    if (ambiguousErpLineIds.value.has(x.erp_line_id)) continue
    if (usedErp.has(x.erp_line_id)) continue
    const meta = itemMeta.get(x.req_item_id)
    if (!meta) continue
    const run = runningByItem.get(x.req_item_id) ?? 0
    const qty = toMilli(x.qty)
    if (run >= meta.reqQty || run + qty > meta.limit) continue
    usedErp.add(x.erp_line_id)
    runningByItem.set(x.req_item_id, run + qty)
    safe.push(x)
  }
  return safe
}

const safeAllSugs = computed(() => buildSafeSuggestions(sug.value))

// 左侧队列筛选
const filteredQueue = computed(() => {
  let list = queueTab.value === 'pending'
    ? pendingReqs.value
    : queueTab.value === 'unsigned'
      ? unsignedReqs.value
      : reqs.value

  if (queueTab.value === 'pending') {
    if (subFilter.value === 'unclaimed') list = list.filter(r => !r.issue_claimed_by)
    else if (subFilter.value === 'mine') list = list.filter(r => r.issue_claimed_by_id === store.user?.id)
    else if (subFilter.value === 'partial') list = list.filter(r => r.has_lines)
  }

  const kw = q.value.trim().toLowerCase()
  if (!kw) return list
  return list.filter(r => {
    const hay = [
      r.no, r.user, r.project, r.project_name, r.customer_code, r.remark, r.issue_claimed_by,
      ...(r.bound_docs || []).map(d => d.no),
      ...(r.items || []).flatMap(it => [it.material_code, it.material, it.spec])
    ]
    return hay.some(v => String(v || '').toLowerCase().includes(kw))
  })
})

const selectedReq = computed(() => {
  if (selectedReqId.value && reqById.value.has(selectedReqId.value)) {
    return reqById.value.get(selectedReqId.value)
  }
  return filteredQueue.value[0] || null
})

function unboundLinesOf(doc) {
  return (doc?.lines || []).filter(l => !l.bound_line && toMilli(l.qty) > 0)
}

const filteredUnboundDocs = computed(() => docs.value)

const selectedUnboundDoc = computed(() => {
  if (selectedUnboundDocId.value) {
    const found = filteredUnboundDocs.value.find(d => d.id === selectedUnboundDocId.value)
    if (found) return found
  }
  return filteredUnboundDocs.value[0] || null
})

const matchedReqsForUnboundDoc = computed(() => {
  const d = selectedUnboundDoc.value
  if (!d) return []
  const uLines = unboundLinesOf(d)
  const matSet = new Set(uLines.map(l => l.material_code))
  const remark = String(d.remark || '')
  const out = []
  for (const r of pendingReqs.value) {
    const remarkHit = Boolean(r.no && remark.includes(r.no))
    const matchedItems = (r.items || []).filter(it => !it.issue_done && matSet.has(it.material_code)).length
    if (remarkHit || matchedItems > 0) {
      out.push({ req: r, remarkHit, matchedItems })
    }
  }
  out.sort((a, b) => Number(b.remarkHit) - Number(a.remarkHit) || b.matchedItems - a.matchedItems || b.req.id - a.req.id)
  return out
})

async function fetchUnboundDocs({ keyword = '', page = 1, append = false } = {}) {
  if (!hasPerm('erp:view')) {
    docs.value = []
    unboundAllTotal.value = 0
    unboundMatchTotal.value = 0
    return
  }
  const seq = ++unboundSeq
  const kw = String(keyword || '').trim()
  const onlyUnbound = !unboundIncludeBound.value && !kw
  if (append) unboundLoadingMore.value = true
  else unboundSearching.value = true
  try {
    const res = await listErpDocs({
      doc_types: 'LL,AB',
      unbound_only: onlyUnbound,
      q: kw,
      page,
      page_size: UNBOUND_PAGE_SIZE
    })
    if (seq !== unboundSeq) return
    const items = Array.isArray(res) ? res : (res?.items || [])
    const total = Array.isArray(res) ? items.length : Number(res?.total ?? items.length)
    if (append) {
      const seen = new Set(docs.value.map(d => d.id))
      docs.value = [...docs.value, ...items.filter(d => !seen.has(d.id))]
    } else {
      docs.value = items
      if (!items.some(d => d.id === selectedUnboundDocId.value)) {
        selectedUnboundDocId.value = items[0]?.id ?? null
      }
    }
    unboundPage.value = page
    unboundMatchTotal.value = total
    if (!kw && onlyUnbound) {
      unboundAllTotal.value = total
      emitStats()
    }
  } finally {
    if (seq === unboundSeq) {
      unboundSearching.value = false
      unboundLoadingMore.value = false
    }
  }
}

async function loadMoreUnboundDocs() {
  if (unboundLoadingMore.value || docs.value.length >= unboundMatchTotal.value) return
  await fetchUnboundDocs({ keyword: queueTab.value === 'unbound' ? q.value : '', page: unboundPage.value + 1, append: true })
}

watch(
  () => [queueTab.value, q.value, unboundIncludeBound.value],
  ([tab, kw, inc], [prevTab, , prevInc]) => {
    clearTimeout(unboundTimer)
    if (tab === 'unbound') {
      unboundTimer = setTimeout(() => {
        fetchUnboundDocs({ keyword: kw, page: 1, append: false })
      }, prevTab === 'unbound' && inc === prevInc ? 250 : 0)
    } else if (prevTab === 'unbound' && (String(kw || '').trim() || prevInc)) {
      unboundIncludeBound.value = false
      fetchUnboundDocs({ keyword: '', page: 1, append: false })
    }
  }
)

onUnmounted(() => { clearTimeout(unboundTimer) })

function openUnboundDocs(keyword = '') {
  const targetKw = keyword || ''
  const unchanged = queueTab.value === 'unbound' && q.value === targetKw
  queueTab.value = 'unbound'
  subFilter.value = 'all'
  q.value = targetKw
  if (unchanged) fetchUnboundDocs({ keyword: targetKw, page: 1, append: false })
}

function jumpToReqFromUnbound(req) {
  focusReq(req.id)
  if (canBindReq(req)) {
    batchDlg.value = true
  }
}

const activeItem = computed(() =>
  selectedReq.value?.items?.find(it => it.id === activeItemId.value) || null
)

const selectedReqSugs = computed(() =>
  selectedReq.value ? sug.value.filter(x => x.req_id === selectedReq.value.id) : []
)
const safeSelectedReqSugs = computed(() => buildSafeSuggestions(selectedReqSugs.value))
const selectedReqSugDocNos = computed(() =>
  [...new Set(selectedReqSugs.value.map(x => x.erp_doc_no))]
)
const visibleReqItems = computed(() => {
  const list = selectedReq.value?.items || []
  if (onlyUnfinishedItems.value && !selectedReq.value?.issue_done) {
    return list.filter(it => !it.issue_done)
  }
  return list
})

watch(filteredQueue, list => {
  if (!list.length) {
    if (!selectedReqId.value || !reqById.value.has(selectedReqId.value)) {
      selectedReqId.value = null
    }
    return
  }
  if (!selectedReqId.value || !list.some(r => r.id === selectedReqId.value)) {
    selectedReqId.value = list[0].id
  }
})

watch(
  () => route.query.req,
  val => {
    const id = Number(val)
    if (id && reqById.value.has(id)) focusReq(id)
  }
)

function shortTime(ts) {
  if (!ts) return ''
  const s = String(ts)
  return s.length >= 16 ? s.slice(5, 16) : s
}

function switchQueue(tab) {
  queueTab.value = tab
  if (tab !== 'pending') subFilter.value = 'all'
}

function selectReq(id) {
  selectedReqId.value = id
  detailTab.value = 'items'
  onlyUnfinishedItems.value = false
}

function focusReq(id) {
  const r = reqById.value.get(Number(id))
  if (!r) return
  if (!r.issue_done) queueTab.value = 'pending'
  else if (r.unsigned_line_count > 0) queueTab.value = 'unsigned'
  else queueTab.value = 'all'
  subFilter.value = 'all'
  q.value = ''
  selectedReqId.value = r.id
  detailTab.value = 'items'
}

function claimedByMe(req) {
  return !!(req && req.issue_claimed_by_id && req.issue_claimed_by_id === store.user?.id)
}

function claimedByOther(req) {
  return !!(req && req.issue_claimed_by_id && req.issue_claimed_by_id !== store.user?.id)
}

function canBindReq(req) {
  if (!req || req.issue_done || !hasPerm('issue:bind')) return false
  if (typeof req.can_bind_issue === 'boolean') return req.can_bind_issue
  return claimedByMe(req)
}

function bindBlockedTip(req) {
  if (!req) return ''
  if (!req.issue_claimed_by) return '请先点击「接单开单」后再绑定'
  if (claimedByOther(req)) {
    return req.can_claim_issue
      ? `已由 ${req.issue_claimed_by} 接单锁定，请先「接管此单」后再绑定`
      : `已由 ${req.issue_claimed_by} 接单锁定，请联系其「释放接单」后再由您接单绑定`
  }
  return ''
}

function reqProgressPct(r) {
  const total = r.total_item_count ?? r.items?.length ?? 0
  if (!total) return 0
  let sum = 0
  for (const it of r.items || []) sum += itemProgressPct(it)
  return Math.round(sum / total)
}

function itemProgressPct(it) {
  const qty = Number(it.qty) || 0
  if (qty <= 0) return 0
  const issued = Number(it.issued_qty) || 0
  return Math.min(100, Math.round((issued / qty) * 100))
}

function reqIssuePill(r) {
  if (r.issue_done) return { cls: 'ok', label: '已开齐' }
  if (r.has_lines) return { cls: 'warn', label: `部分已开 ${r.issued_item_count ?? 0}/${r.total_item_count ?? r.items.length}` }
  return { cls: 'primary', label: '待开单' }
}

function onMoreAction(cmd) {
  if (!selectedReq.value) return
  if (cmd === 'detail') router.push(`/req/${selectedReq.value.id}`)
  else if (cmd === 'claim') doClaim(selectedReq.value)
  else if (cmd === 'release') doRelease(selectedReq.value)
  else if (cmd === 'return') doReturn(selectedReq.value)
  else if (cmd === 'delete') doDeleteReq(selectedReq.value)
}

function emitStats() {
  emit('stats', {
    pendingReqs: pendingReqs.value.length,
    unclaimed: unclaimedPendingCount.value,
    partial: partialPendingCount.value,
    pendingItems: pendingItemCount.value,
    unboundDocs: unboundDocsCount.value,
    unsignedLines: totalUnsignedLines.value,
    sugCount: sug.value.length
  })
}

async function afterWrite() {
  await load()
  emit('changed')
}

async function load() {
  loading.value = true
  try {
    const reqListPromise = listRequisitions({ scope: 'issue' })
    const sugPromise = listErpSuggestions()
    const docsKw = queueTab.value === 'unbound' ? q.value.trim() : ''
    const docsPromise = hasPerm('erp:view')
      ? listErpDocs({
          doc_types: 'LL,AB',
          unbound_only: true,
          q: docsKw,
          page: 1,
          page_size: UNBOUND_PAGE_SIZE
        })
      : Promise.resolve({ items: [], total: 0 })
    const syncPromise = !props.embedded && hasPerm('erp:manage')
      ? getErpDocSyncStatus().catch(() => ({ configured: false }))
      : Promise.resolve({ configured: false })

    const [reqRows, sugRows, docRes, syncRes] = await Promise.all([
      reqListPromise, sugPromise, docsPromise, syncPromise
    ])
    reqs.value = reqRows || []
    sug.value = sugRows || []
    const docItems = Array.isArray(docRes) ? docRes : (docRes?.items || [])
    const docTotal = Array.isArray(docRes) ? docItems.length : Number(docRes?.total ?? docItems.length)
    docs.value = docItems
    unboundPage.value = 1
    unboundMatchTotal.value = docTotal
    if (!docsKw) unboundAllTotal.value = docTotal
    syncStatus.value = syncRes || { configured: false }
    emitStats()

    if (sug.value.length > 0 && sug.value.length <= 6) {
      sugExpanded.value = true
    }

    if (route.query.view === 'unbound') {
      openUnboundDocs(typeof route.query.q === 'string' ? route.query.q : '')
      return
    }
    const qReq = Number(route.query.req)
    if (qReq && reqById.value.has(qReq) && selectedReqId.value === null) {
      focusReq(qReq)
    } else if (selectedReqId.value && !reqById.value.has(selectedReqId.value)) {
      selectedReqId.value = filteredQueue.value[0]?.id ?? null
    } else if (!selectedReqId.value && filteredQueue.value.length) {
      selectedReqId.value = filteredQueue.value[0].id
    }
  } finally {
    loading.value = false
  }
}

async function doSyncK3() {
  syncing.value = true
  try {
    const r = await syncErpDocs(false)
    ElMessage[r.errors?.length ? 'warning' : 'success'](
      `金蝶同步完成：取回 ${r.fetched}，新增 ${r.created}，更新 ${r.updated}，自动绑定 ${r.auto_bound}`
    )
    await afterWrite()
  } finally {
    syncing.value = false
  }
}

function openItemBind(item) {
  activeItemId.value = item.id
  itemDlg.value = true
}

async function bindSingle(req_item_id, erp_line_id) {
  const l = await bindErpLine(req_item_id, erp_line_id)
  ElMessage.success(`已生成领用行 ${l.code}，已通知使用人签收`)
  await afterWrite()
}

async function bindSuggestions(list) {
  if (!list.length || batchSugBusy.value) return
  batchSugBusy.value = true
  try {
    const pairs = list.map(x => ({ req_item_id: x.req_item_id, erp_line_id: x.erp_line_id }))
    const res = await bindErpBatch(pairs)
    ElMessage.success(`已一键绑定 ${res.count} 条匹配建议`)
    await afterWrite()
  } finally {
    batchSugBusy.value = false
  }
}

async function doClaim(req) {
  if (claimBusy.value) return
  claimBusy.value = true
  try {
    await claimIssueRequisition(req.id)
    ElMessage.success(`已接单 ${req.no}，现在可以绑定 ERP 领料单`)
    await afterWrite()
  } finally {
    claimBusy.value = false
  }
}

async function doClaimById(id, no) {
  if (claimBusy.value) return
  claimBusy.value = true
  try {
    await claimIssueRequisition(id)
    ElMessage.success(`已接单 ${no}`)
    await afterWrite()
  } finally {
    claimBusy.value = false
  }
}

async function doRelease(req) {
  if (claimBusy.value) return
  claimBusy.value = true
  try {
    await releaseIssueRequisition(req.id)
    ElMessage.success(`已释放 ${req.no}，已重新推送给全体领料对账员`)
    await afterWrite()
  } finally {
    claimBusy.value = false
  }
}

async function doReturn(req) {
  let reason = ''
  try {
    const res = await ElMessageBox.prompt(
      `请填写申请 ${req.no} 的退单原因，退单后将通知申请人修改重提或删除。`,
      '退单打回',
      {
        confirmButtonText: '确认退单',
        inputPlaceholder: '必填：退单原因',
        inputValidator: v => ((v || '').trim() ? true : '请填写退单原因')
      }
    )
    reason = res.value
  } catch {
    return
  }
  await returnRequisition(req.id, reason)
  ElMessage.success(`已退单 ${req.no}`)
  await afterWrite()
}

async function doDeleteReq(req) {
  const docNos = (req.bound_docs || []).map(d => d.no).filter(Boolean)
  const docHint = docNos.length ? `（关联金蝶单据：${docNos.join('、')}）` : ''
  const msg = req.has_lines
    ? `申请「${req.no}」已开单生成领用行${docHint}。作为系统管理员强制删除将级联清理其全部领用台账行（含拆分子行）、流转事件、物料码、退库分摊与关联待办且无法恢复！金蝶只读单据镜像将保留并释放原绑定与分摊、自动刷新对账（若关联单据已逐单关账或所在月份已关账，请再次确认风险）。`
    : `申请「${req.no}」已通过审核${req.issue_claimed_by ? `（当前由 ${req.issue_claimed_by} 处理中）` : ''}。确认作为系统管理员直接删除并清理关联待开单待办？删除后无法恢复。`
  try {
    await ElMessageBox.confirm(msg, req.has_lines ? '强制删除已开单申请' : '删除已审核申请', {
      type: 'warning',
      confirmButtonText: '确认删除'
    })
  } catch {
    return
  }
  const res = await deleteRequisition(req.id)
  ElMessage.success(`已删除申请 ${req.no}${formatCascadeHint(res)}`)
  await afterWrite()
}

async function doUnbindLine(line) {
  let reason = ''
  try {
    const res = await ElMessageBox.prompt(
      `确认撤销未签收领用行 ${line.code}${line.erp_doc_no ? `（${line.erp_doc_no} #${line.erp_line_no}）` : ''} 的开单绑定？`,
      '撤销绑定',
      { confirmButtonText: '确认撤销', inputPlaceholder: '选填：撤销原因' }
    )
    reason = res.value || ''
  } catch {
    return
  }
  await unbindErpLine(line.id, reason)
  ElMessage.success(`已撤销 ${line.code} 的开单绑定`)
  await afterWrite()
}

async function doUnbindDoc(doc) {
  const ids = doc.unbindable_line_ids || []
  if (!ids.length) return
  let reason = ''
  try {
    const res = await ElMessageBox.prompt(
      `确认撤销 ERP 单 ${doc.no} 在本申请下全部 ${ids.length} 条未签收领用行的绑定？`,
      '撤销整单未签绑定',
      { confirmButtonText: '确认撤销', inputPlaceholder: '选填：撤销原因' }
    )
    reason = res.value || ''
  } catch {
    return
  }
  if (ids.length === 1) {
    await unbindErpLine(ids[0], reason)
  } else {
    await unbindErpBatch(ids, reason)
  }
  ElMessage.success(`已撤销 ${doc.no} 的 ${ids.length} 条未签收绑定`)
  await afterWrite()
}

async function doCopy(val, label) {
  if (!val) return
  const ok = await copyText(val)
  if (ok) {
    const s = String(val)
    ElMessage.success(`已复制${label}：${s.length > 32 ? `${s.slice(0, 32)}…` : s}`)
  } else {
    ElMessage.warning('复制失败，请手动选中复制')
  }
}

defineExpose({ load, focusReq, openUnboundDocs })
useRefresh(load)
</script>

<style scoped>
.issue-page {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

/* ---- 1. 极简顶栏 ---- */
.issue-page > .page-head {
  margin-bottom: 0;
  align-items: center;
  flex-wrap: nowrap;
}
.head-left {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}
.help-ic {
  color: #94a3b8;
  font-size: 15px;
  cursor: pointer;
  transition: color 0.15s;
}
.help-ic:hover { color: var(--brand); }

/* ---- 2. 轻量单行概览条 ---- */
.stat-bar {
  display: flex;
  align-items: stretch;
  background: var(--surface);
  border: 1px solid var(--line);
  border-radius: 10px;
  overflow: hidden;
}
.stat-item {
  flex: 1;
  min-width: 0;
  display: flex;
  align-items: baseline;
  gap: 10px;
  padding: 12px 18px;
  border: none;
  background: transparent;
  cursor: pointer;
  text-align: left;
  position: relative;
  transition: background 0.15s;
}
.stat-item:hover { background: #fafcff; }
.stat-item.active { background: #f5f9ff; }
.stat-item.active::after {
  content: '';
  position: absolute;
  left: 0;
  right: 0;
  bottom: 0;
  height: 2px;
  background: var(--brand);
}
.stat-item.highlight { background: #f4f8ff; }
.stat-divider {
  width: 1px;
  background: var(--line-soft);
  margin: 10px 0;
  flex: none;
}
.st-label {
  font-size: 13px;
  color: var(--ink2);
  font-weight: 500;
  white-space: nowrap;
}
.st-val {
  font-size: 20px;
  font-weight: 700;
  line-height: 1;
  color: var(--ink);
}
.st-val.b { color: var(--brand); }
.st-val.a { color: var(--warn); }
.st-val.g { color: var(--ok); }
.st-val.muted-v { color: #94a3b8; }
.st-note {
  margin-left: 2px;
  font-size: 12px;
  color: #94a3b8;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

/* ---- 3. 条件提示横幅 ---- */
.banner-card {
  margin-bottom: 0;
  padding: 12px 16px;
}
.warn-card { border-color: #f3d7a8; background: #fffdf9; }
.sug-card { border-color: #c5dcfb; background: #f9fbff; }
.banner-head {
  display: flex;
  align-items: center;
  gap: 8px;
  cursor: pointer;
}
.banner-head .grow { flex: 1; }
.banner-dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  flex: none;
}
.banner-dot.primary { background: var(--brand); }
.banner-dot.warn { background: #d9822b; }
.banner-title { font-size: 13.5px; font-weight: 600; color: var(--ink); }
.banner-desc { font-size: 12px; color: var(--ink2); }
.req-link { font-weight: 600; }

/* ---- 4. 经典左右分栏主工作台 ---- */
.workbench {
  display: grid;
  grid-template-columns: 292px minmax(0, 1fr);
  gap: 16px;
  align-items: start;
}

/* 左侧轻量队列 */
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
  max-height: calc(100vh - 168px);
}
.q-tabs {
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  background: #f3f6fb;
  border-radius: 8px;
  padding: 3px;
  gap: 2px;
}
.q-tabs.q-tabs-4 {
  grid-template-columns: repeat(4, 1fr);
}
.q-cnt.cnt-warn { color: var(--warn); font-weight: 700; }
.qi-remark {
  font-size: 11.5px;
  color: var(--ink2);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.ub-sec {
  padding: 14px 20px;
  border-top: 1px solid var(--line-soft);
}
.ub-sec-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 10px;
  font-size: 13.5px;
}
.ub-req-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.ub-req-card {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 10px 12px;
  border: 1px solid var(--line);
  border-radius: 8px;
  background: var(--surface-sub);
}
.ub-req-top {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}
.ub-req-no { font-weight: 700; color: var(--brand); }
.q-tab {
  border: none;
  background: transparent;
  padding: 6px 4px;
  border-radius: 6px;
  font-size: 12.5px;
  color: var(--ink2);
  cursor: pointer;
  font-weight: 500;
  transition: background 0.15s, color 0.15s;
}
.q-tab.on {
  background: #fff;
  color: var(--brand);
  font-weight: 600;
  box-shadow: 0 1px 2px rgba(15, 23, 42, 0.06);
}
.q-cnt {
  font-variant-numeric: tabular-nums;
  margin-left: 2px;
  opacity: 0.85;
}

.q-filters {
  display: flex;
  align-items: center;
  gap: 4px;
  padding: 0 2px;
}
.qf-btn {
  border: none;
  background: transparent;
  color: var(--ink2);
  padding: 3px 8px;
  border-radius: 6px;
  font-size: 12px;
  cursor: pointer;
  transition: background 0.15s, color 0.15s;
}
.qf-btn:hover { background: #f3f6fa; color: var(--ink); }
.qf-btn.on { background: #eef5ff; color: var(--brand); font-weight: 600; }

.q-list {
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 6px;
  min-height: 220px;
  padding-right: 2px;
}
.q-item {
  position: relative;
  border: 1px solid transparent;
  border-radius: 8px;
  padding: 11px 12px;
  cursor: pointer;
  background: #fafbfd;
  transition: background 0.15s, border-color 0.15s;
}
.q-item:hover {
  background: #f4f8fe;
  border-color: #dce8fa;
}
.q-item.active {
  background: #f0f6ff;
  border-color: #bfd7fb;
  box-shadow: inset 3px 0 0 var(--brand);
}

.qi-row1 {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}
.qi-no {
  font-size: 13px;
  font-weight: 700;
  color: var(--ink);
}
.qi-row2 {
  display: flex;
  align-items: center;
  gap: 6px;
  margin-top: 6px;
  font-size: 12.5px;
  min-width: 0;
}
.qi-user {
  color: var(--ink);
  font-weight: 500;
  white-space: nowrap;
}
.qi-sep { color: #cbd5e1; }
.qi-proj {
  color: var(--ink2);
  font-size: 12px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.sug-dot {
  margin-left: auto;
  font-size: 11px;
  font-weight: 600;
  color: var(--brand);
  background: #e5f0ff;
  padding: 1px 6px;
  border-radius: 999px;
  flex: none;
}

.qi-row3 {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-top: 9px;
}
.prog-track {
  flex: 1;
  height: 4px;
  background: #e6edf6;
  border-radius: 999px;
  overflow: hidden;
}
.prog-fill {
  height: 100%;
  background: var(--brand);
  border-radius: 999px;
  transition: width 0.2s;
}
.prog-fill.partial { background: #e09128; }
.prog-fill.done { background: var(--ok); }
.qi-prog-num {
  font-size: 11.5px;
  color: var(--ink2);
  flex: none;
}
.qi-doc-cnt {
  font-size: 11px;
  color: var(--ok);
  background: #ebf8ef;
  padding: 1px 6px;
  border-radius: 4px;
  font-weight: 600;
  flex: none;
}
.q-empty { padding: 28px 0; }

/* 统一极简状态点（取代满屏重色方框 Tag） */
.st-dot-txt {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-size: 12px;
  font-weight: 500;
  white-space: nowrap;
  flex: none;
}
.st-dot-txt i {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: #94a3b8;
  display: inline-block;
}
.st-dot-txt.idle { color: var(--ink2); }
.st-dot-txt.ok { color: var(--ok); }
.st-dot-txt.ok i { background: var(--ok); }
.st-dot-txt.warn { color: var(--warn); }
.st-dot-txt.warn i { background: #e09128; }
.st-dot-txt.bad { color: var(--bad); }
.st-dot-txt.bad i { background: var(--bad); }

/* ---- 5. 右侧通透统一工作区卡片 ---- */
.workspace-card {
  background: var(--surface);
  border: 1px solid var(--line);
  border-radius: 10px;
  min-width: 0;
  overflow: hidden;
}

.ws-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 16px 22px;
  border-bottom: 1px solid var(--line-soft);
}
.ws-title {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  min-width: 0;
}
.ws-no {
  font-size: 18px;
  font-weight: 700;
  color: var(--ink);
  letter-spacing: -0.2px;
}
.ws-no:hover { color: var(--brand); }

.status-pill {
  font-size: 12px;
  font-weight: 600;
  padding: 2px 9px;
  border-radius: 999px;
  white-space: nowrap;
}
.status-pill.primary { color: var(--brand); background: #edf4ff; }
.status-pill.warn { color: var(--warn); background: #fef5e7; }
.status-pill.ok { color: var(--ok); background: #eaf7ef; }

.handler-chip {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-size: 12px;
  color: var(--ink2);
  padding: 2px 8px;
  border-radius: 6px;
  background: #f8fafc;
}
.handler-chip i {
  width: 6px;
  height: 6px;
  border-radius: 50%;
}
.handler-chip.mine i { background: var(--ok); }
.handler-chip.other i { background: #e09128; }

.cycle-chip {
  font-size: 11.5px;
  color: var(--ink2);
  border: 1px solid var(--line);
  padding: 1px 7px;
  border-radius: 6px;
}

.ws-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-shrink: 0;
}
.more-btn { padding: 5px 8px; }
:deep(.danger-item) { color: var(--bad); }

.ws-gate-bar {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 9px 22px;
  background: #f4f8ff;
  border-bottom: 1px solid #d9e8fc;
  color: #1e4fa3;
  font-size: 12.5px;
}
.ws-alert {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 9px 22px;
  background: #fff9ef;
  border-bottom: 1px solid #f6e0b8;
  color: #9a5b00;
  font-size: 12.5px;
}
.disabled-btn-wrap { display: inline-block; }

.ws-sug-bar {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 10px 22px;
  background: #f3f8ff;
  border-bottom: 1px solid #d5e6fc;
  font-size: 12.5px;
  color: var(--ink);
}
.ws-sug-bar .grow { flex: 1; }

/* 无格线宽松 4 列基础信息带（按短/中/长字段分配比例） */
.meta-band {
  display: grid;
  grid-template-columns: minmax(112px, 1fr) minmax(92px, 0.85fr) minmax(140px, 1.2fr) minmax(185px, 1.75fr);
  gap: 14px 18px;
  padding: 16px 22px;
  background: #fafcfe;
  border-bottom: 1px solid var(--line-soft);
}
.kv {
  display: flex;
  flex-direction: column;
  gap: 4px;
  min-width: 0;
}
.kv-k {
  font-size: 11.5px;
  color: #8a9ab0;
  line-height: 1.2;
}
.kv-v {
  display: flex;
  align-items: center;
  gap: 5px;
  font-size: 13px;
  color: var(--ink);
  line-height: 1.4;
  min-width: 0;
}
.kv-sub {
  font-size: 11.5px;
  color: var(--ink2);
  white-space: nowrap;
}
.kv-ellipsis {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  min-width: 0;
}
.kv-copy .hover-copy,
.mat-code-wrap .hover-copy {
  opacity: 0.45;
  transition: opacity 0.15s;
}
.kv:hover .hover-copy,
.mat-row:hover .hover-copy {
  opacity: 1;
}
.nowrap { white-space: nowrap; }

/* 卡片内轻量页签栏 */
.ws-body {
  padding: 0 22px 20px;
}
.ws-tabs-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  border-bottom: 1px solid var(--line-soft);
}
.ws-tabs {
  display: flex;
  align-items: center;
  gap: 20px;
}
.ws-tab {
  position: relative;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 13px 2px;
  border: none;
  background: transparent;
  font-size: 13.5px;
  font-weight: 500;
  color: var(--ink2);
  cursor: pointer;
  transition: color 0.15s;
}
.ws-tab:hover { color: var(--ink); }
.ws-tab.on { color: var(--brand); font-weight: 600; }
.ws-tab.on::after {
  content: '';
  position: absolute;
  left: 0;
  right: 0;
  bottom: -1px;
  height: 2px;
  background: var(--brand);
  border-radius: 2px;
}
.ws-tab-cnt {
  font-size: 11.5px;
  font-variant-numeric: tabular-nums;
  padding: 0 6px;
  height: 18px;
  line-height: 18px;
  border-radius: 9px;
  background: #f1f5f9;
  color: var(--ink2);
}
.ws-tab.on .ws-tab-cnt { background: #eaf2ff; color: var(--brand); }
.ws-tab-cnt.ok { background: #eaf7ef; color: var(--ok); }

.ws-tab-extra {
  display: flex;
  align-items: center;
  gap: 12px;
}
.summary-hint {
  font-size: 12px;
  color: var(--ink2);
}
.tip-trigger {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: 12px;
  color: #94a3b8;
  cursor: pointer;
}
.tip-trigger:hover { color: var(--brand); }

/* 清爽物料列表（零横向滚动、呼吸感留白） */
.mat-list-head {
  display: flex;
  align-items: center;
  gap: 16px;
  padding: 10px 4px;
  font-size: 12px;
  font-weight: 500;
  color: #8a9ab0;
  border-bottom: 1px solid var(--line-soft);
}
.mat-row {
  padding: 14px 4px;
  border-bottom: 1px solid var(--line-soft);
}
.mat-row:last-child { border-bottom: none; }
.mat-row-main {
  display: flex;
  align-items: center;
  gap: 16px;
}

.ml-col-info {
  flex: 1;
  min-width: 0;
}
.ml-col-prog {
  width: 175px;
  flex: none;
}
.ml-col-op {
  width: 92px;
  flex: none;
  text-align: right;
}

.mat-name-line {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.mat-name {
  font-size: 13.5px;
  font-weight: 600;
  color: var(--ink);
}
.mat-code-wrap {
  display: inline-flex;
  align-items: center;
  gap: 2px;
}
.mat-code {
  font-size: 12px;
  color: var(--ink2);
  background: #f3f6fa;
  padding: 1px 6px;
  border-radius: 4px;
}
.mat-spec {
  margin-top: 4px;
  font-size: 12px;
  color: #7c8da3;
  line-height: 1.45;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
  word-break: break-word;
}

.mp-top {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 6px;
}
.mp-num {
  font-size: 13px;
  color: var(--ink);
  white-space: nowrap;
}
.mp-st {
  font-size: 12px;
  font-weight: 500;
  white-space: nowrap;
}
.mp-st.ok { color: var(--ok); }
.mp-st.warn { color: var(--warn); }
.mp-st.idle { color: #94a3b8; }

.done-mark {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: 12.5px;
  color: var(--ok);
  font-weight: 500;
}

/* 缩进式已绑 ERP 领用行（清爽单行对齐） */
.bound-rail {
  margin-top: 10px;
  padding: 6px 12px;
  background: #f8fafd;
  border-radius: 8px;
  display: flex;
  flex-direction: column;
}
.rail-row {
  display: grid;
  grid-template-columns: minmax(170px, 1fr) 88px 116px minmax(90px, auto);
  align-items: center;
  gap: 16px;
  padding: 6px 0;
  font-size: 12.5px;
  border-top: 1px solid #eef2f8;
}
.rail-row:first-child { border-top: none; }
.rr-erp {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
}
.rr-doc { font-weight: 600; color: var(--ink); }
.rr-ln { font-size: 11.5px; color: var(--ink2); }
.rr-qty { font-weight: 600; color: var(--ink); text-align: right; white-space: nowrap; }
.rr-code { font-size: 12px; }
.rr-right {
  display: inline-flex;
  align-items: center;
  justify-content: flex-end;
  gap: 12px;
}

/* 页签 2：已绑 ERP 订单面板 */
.docs-panel { padding-top: 16px; }
.doc-list {
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.bdoc-card {
  border: 1px solid var(--line);
  border-radius: 8px;
  overflow: hidden;
  background: #fff;
}
.bdoc-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  padding: 10px 14px;
  background: #fafcfe;
  border-bottom: 1px solid var(--line-soft);
}
.bdoc-title {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.bdoc-no { font-size: 13.5px; font-weight: 700; color: var(--ink); }
.bdoc-type {
  font-size: 11.5px;
  color: var(--ink2);
  background: #eef2f7;
  padding: 1px 7px;
  border-radius: 4px;
}
.bdoc-meta {
  display: flex;
  align-items: center;
  gap: 14px;
  font-size: 12px;
}
.bdoc-lines {
  display: flex;
  flex-direction: column;
  padding: 4px 14px;
}
.bdoc-ln {
  display: grid;
  grid-template-columns: 36px minmax(120px, 1fr) 92px 116px 76px;
  column-gap: 16px;
  align-items: center;
  padding: 9px 0;
  font-size: 12.5px;
  border-top: 1px solid var(--line-soft);
}
.bdoc-ln:first-child { border-top: none; }
.bdoc-mat { color: var(--ink); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.bdoc-qty { font-weight: 600; color: var(--ink); text-align: right; white-space: nowrap; }
.bdoc-code { font-size: 12px; }
.align-right { justify-content: flex-end; }

.docs-empty {
  padding: 44px 16px;
  text-align: center;
}
.de-title { font-size: 14px; font-weight: 600; color: var(--ink); }
.de-sub { font-size: 12.5px; color: var(--ink2); margin-top: 6px; }
.ws-empty { padding: 72px 16px; }
.q-more { padding: 8px 0 4px; text-align: center; }

@media (max-width: 1280px) {
  .workbench { grid-template-columns: 268px minmax(0, 1fr); gap: 14px; }
  .st-note { display: none; }
}
@media (max-width: 1080px) {
  .meta-band { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .workbench { grid-template-columns: 1fr; }
  .queue-pane { position: static; max-height: 340px; }
}
@media (max-width: 680px) {
  .stat-bar { flex-wrap: wrap; }
  .stat-item { flex: 1 1 50%; }
  .stat-divider { display: none; }
  .meta-band { grid-template-columns: 1fr; }
  .mat-row-main { flex-wrap: wrap; }
  .rail-row { grid-template-columns: 1fr auto; gap: 6px 10px; }
}
</style>
