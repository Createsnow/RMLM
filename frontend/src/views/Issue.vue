<template>
  <div class="issue-page">
    <!-- 顶栏 -->
    <div class="page-head">
      <div class="head-title">
        <h2>出库开单</h2>
        <span class="sub">
          一条多物料申请可绑定多张 ERP 领料单（支持同物料分批跨单补齐）；接单锁定防撞车，支持按单批量绑定与错绑撤绑
        </span>
      </div>
      <div class="head-actions">
        <el-tooltip
          v-if="hasPerm('erp:manage') && syncStatus.configured"
          :content="`最近同步：${syncStatus.last_run_at || '尚未同步'}`"
          placement="bottom"
        >
          <el-button size="small" :loading="syncing" @click="doSyncK3">
            <el-icon v-if="!syncing"><Download /></el-icon>同步金蝶领料单
          </el-button>
        </el-tooltip>
        <el-button v-if="hasPerm('erp:view')" size="small" @click="router.push('/erp?tab=issue')">
          <el-icon><Document /></el-icon>ERP 开单数据
        </el-button>
        <el-button size="small" :loading="loading" @click="load">
          <el-icon v-if="!loading"><Refresh /></el-icon>刷新
        </el-button>
      </div>
    </div>

    <!-- 紧凑指标概览条（点击直达对应队列/面板） -->
    <div class="kpi-strip">
      <button type="button" class="kpi-pill" :class="{ on: queueTab === 'pending' }" @click="switchQueue('pending')">
        <div class="kp-v b">{{ pendingReqs.length }}</div>
        <div class="kp-meta">
          <div class="kp-l">待开单申请</div>
          <div class="kp-s">待接 {{ unclaimedPendingCount }} · 部分已开 {{ partialPendingCount }}</div>
        </div>
      </button>
      <button type="button" class="kpi-pill" @click="switchQueue('pending')">
        <div class="kp-v a">{{ pendingItemCount }}</div>
        <div class="kp-meta">
          <div class="kp-l">待开物料项</div>
          <div class="kp-s">未绑 ERP 单 {{ unboundDocsCount }} 张</div>
        </div>
      </button>
      <button
        type="button"
        class="kpi-pill"
        :class="{ highlight: sug.length > 0 }"
        @click="sugExpanded = !sugExpanded"
      >
        <div class="kp-v" :class="sug.length ? 'b' : ''">{{ sug.length }}</div>
        <div class="kp-meta">
          <div class="kp-l">自动匹配建议</div>
          <div class="kp-s">{{ sug.length ? `可一键绑定 ${safeAllSugs.length} 条` : '备注写申请号自动匹配' }}</div>
        </div>
      </button>
      <button type="button" class="kpi-pill" :class="{ on: queueTab === 'unsigned' }" @click="switchQueue('unsigned')">
        <div class="kp-v g">{{ totalUnsignedLines }}</div>
        <div class="kp-meta">
          <div class="kp-l">已绑待签收行</div>
          <div class="kp-s">涉及 {{ unsignedReqs.length }} 条申请（错绑可撤）</div>
        </div>
      </button>
    </div>

    <!-- 外部受让待认领（仅存在时展示，可折叠） -->
    <div v-if="ext.length" class="card compact-card warn-card">
      <div class="sec-head" @click="extExpanded = !extExpanded">
        <el-tag type="warning" size="small">外部受让待认领 {{ ext.length }}</el-tag>
        <span class="muted">受让人不在通讯录；指派到系统账号后由受让人确认，确认前持有人不变</span>
        <span class="grow" />
        <el-button link size="small" type="primary">{{ extExpanded ? '收起' : '展开处理' }}</el-button>
      </div>
      <el-table v-show="extExpanded" :data="ext" size="small" border style="margin-top: 10px">
        <el-table-column label="物料码" width="135">
          <template #default="{ row }">
            <router-link :to="`/line/${row.line.id}`" class="mono">{{ row.line.code }}</router-link>
          </template>
        </el-table-column>
        <el-table-column label="物料名称" min-width="140" show-overflow-tooltip>
          <template #default="{ row }">{{ row.line.material }}</template>
        </el-table-column>
        <el-table-column label="当前结存" width="95" align="right">
          <template #default="{ row }"><span class="num">{{ row.line.balance }} {{ row.line.unit }}</span></template>
        </el-table-column>
        <el-table-column label="持有人" width="84">
          <template #default="{ row }">{{ row.line.holder }}</template>
        </el-table-column>
        <el-table-column prop="external" label="外部受让人" width="130" />
        <el-table-column prop="reason" label="原因" min-width="120" show-overflow-tooltip />
        <el-table-column prop="created_at" label="登记时间" width="145" />
        <el-table-column label="指派到账号" width="275" fixed="right">
          <template #default="{ row }">
            <div style="display: flex; gap: 6px">
              <RemoteSelect v-model="assign[row.event_id]" kind="user" :exclude="[row.line.holder_id]" />
              <el-button size="small" type="primary" :disabled="!assign[row.event_id]" @click="doAssign(row)">指派</el-button>
            </div>
          </template>
        </el-table-column>
      </el-table>
    </div>

    <!-- 自动匹配建议面板（仅存在时展示，支持一键批量应用） -->
    <div v-if="sug.length" class="card compact-card sug-card">
      <div class="sec-head">
        <el-tag type="primary" size="small">自动匹配建议 {{ sug.length }}</el-tag>
        <span class="muted">金蝶单据备注命中申请号且物料匹配，可一键批量绑定或逐条确认</span>
        <span class="grow" />
        <el-button
          v-if="hasPerm('issue:bind') && safeAllSugs.length"
          size="small"
          type="primary"
          :loading="batchSugBusy"
          @click.stop="bindSuggestions(safeAllSugs)"
        >一键绑定全部建议 ({{ safeAllSugs.length }})</el-button>
        <el-button link size="small" type="primary" @click="sugExpanded = !sugExpanded">
          {{ sugExpanded ? '收起' : '展开明细' }}
        </el-button>
      </div>
      <el-table v-show="sugExpanded" :data="sug" size="small" border style="margin-top: 10px" max-height="260">
        <el-table-column label="申请号" width="165">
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
        <el-table-column label="申请 / 待开" width="105" align="right">
          <template #default="{ row }">
            <span class="num">{{ row.req_qty }} / <b>{{ row.remaining_qty }}</b></span>
          </template>
        </el-table-column>
        <el-table-column label="ERP 单据" width="185">
          <template #default="{ row }">
            <div class="cell-stack">
              <span class="mono cell-main">{{ row.erp_doc_no }} <span class="muted">#{{ row.erp_line_no }}</span></span>
              <span v-if="row.erp_doc_date" class="cell-sub num">{{ row.erp_doc_date }}</span>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="金蝶状态" width="95">
          <template #default="{ row }">
            <el-tag v-if="row.erp_cancel_status === 'B'" size="small" type="danger">已作废</el-tag>
            <el-tag
              v-else-if="row.erp_doc_status_name"
              size="small"
              :type="row.erp_doc_status === 'C' ? 'success' : 'warning'"
              effect="plain"
            >{{ row.erp_doc_status_name }}</el-tag>
            <span v-else class="muted">—</span>
          </template>
        </el-table-column>
        <el-table-column label="ERP 数量" width="95" align="right">
          <template #default="{ row }"><b class="num">{{ row.qty }}</b> {{ row.unit || '' }}</template>
        </el-table-column>
        <el-table-column label="操作" width="105" align="center" fixed="right">
          <template #default="{ row }">
            <el-button
              v-if="hasPerm('issue:bind')"
              size="small"
              type="primary"
              :disabled="isSugLocked(row)"
              @click="bindSingle(row.req_item_id, row.erp_line_id)"
            >绑定</el-button>
            <div v-if="ambiguousErpLineIds.has(row.erp_line_id)" class="muted" style="font-size: 11px">多候选</div>
          </template>
        </el-table-column>
      </el-table>
    </div>

    <!-- 主从分栏工作台：左侧申请队列 + 右侧当前申请多单绑定工作区 -->
    <div class="workbench" v-loading="loading">
      <!-- 左侧：申请队列 -->
      <aside class="queue-pane card">
        <div class="q-tabs">
          <button
            type="button"
            class="q-tab"
            :class="{ on: queueTab === 'pending' }"
            @click="switchQueue('pending')"
          >待开单 <b>{{ pendingReqs.length }}</b></button>
          <button
            type="button"
            class="q-tab"
            :class="{ on: queueTab === 'unsigned' }"
            @click="switchQueue('unsigned')"
          >已开待签 <b>{{ unsignedReqs.length }}</b></button>
          <button
            type="button"
            class="q-tab"
            :class="{ on: queueTab === 'all' }"
            @click="switchQueue('all')"
          >全部 <b>{{ reqs.length }}</b></button>
        </div>

        <div v-if="queueTab === 'pending'" class="q-subfilters">
          <button type="button" class="sf-pill" :class="{ on: subFilter === 'all' }" @click="subFilter = 'all'">全部</button>
          <button type="button" class="sf-pill" :class="{ on: subFilter === 'unclaimed' }" @click="subFilter = 'unclaimed'">
            待接单 {{ unclaimedPendingCount }}
          </button>
          <button type="button" class="sf-pill" :class="{ on: subFilter === 'mine' }" @click="subFilter = 'mine'">
            我接单 {{ myClaimedPendingCount }}
          </button>
          <button type="button" class="sf-pill" :class="{ on: subFilter === 'partial' }" @click="subFilter = 'partial'">
            部分已开 {{ partialPendingCount }}
          </button>
        </div>

        <el-input
          v-model="q"
          size="small"
          clearable
          placeholder="搜申请号 / 使用人 / 项目 / 物料 / ERP单号"
          class="q-search"
        >
          <template #prefix><el-icon><Search /></el-icon></template>
        </el-input>

        <div class="q-list">
          <div
            v-for="r in filteredQueue"
            :key="r.id"
            class="q-item"
            :class="{ active: selectedReq?.id === r.id }"
            @click="selectReq(r.id)"
          >
            <div class="qi-top">
              <span class="mono qi-no">{{ r.no }}</span>
              <el-tag
                v-if="r.issue_claimed_by && !r.issue_done"
                size="small"
                :type="r.issue_claimed_by_id === store.user?.id ? 'success' : 'warning'"
                effect="light"
              >{{ r.issue_claimed_by_id === store.user?.id ? '我处理中' : `${r.issue_claimed_by} 处理中` }}</el-tag>
              <span v-else-if="!r.issue_done" class="tag-idle">待接单</span>
              <el-tag v-else size="small" type="success" effect="plain">已开齐</el-tag>
              <span v-if="sugCountByReq[r.id]" class="sug-dot" :title="`有 ${sugCountByReq[r.id]} 条自动匹配建议`">
                建议 {{ sugCountByReq[r.id] }}
              </span>
            </div>

            <div class="qi-meta">
              <b>{{ r.user }}</b> · <span class="mono">{{ r.project }}</span>
              <span v-if="r.project_name" class="muted"> {{ r.project_name }}</span>
              <span v-if="r.customer_code" class="muted"> · 客 {{ r.customer_code }}</span>
            </div>

            <!-- 进度与已绑 ERP 单数量 -->
            <div class="qi-prog">
              <div class="prog-bar">
                <div
                  class="prog-fill"
                  :class="{ done: r.issue_done, partial: !r.issue_done && r.has_lines }"
                  :style="{ width: `${reqProgressPct(r)}%` }"
                />
              </div>
              <span class="prog-txt num">
                {{ r.issued_item_count ?? 0 }}/{{ r.total_item_count ?? r.items.length }} 项
              </span>
              <span v-if="r.bound_docs?.length" class="doc-cnt-badge">
                已绑 {{ r.bound_docs.length }} 单
              </span>
            </div>

            <div v-if="r.bound_docs?.length" class="qi-docs mono">
              {{ r.bound_docs.map(d => d.no).join(' · ') }}
            </div>
            <div v-else class="qi-mats muted">
              {{ r.items.map(it => `${it.material}×${it.qty}${it.unit}`).join('，') }}
            </div>
          </div>

          <el-empty
            v-if="!filteredQueue.length"
            :description="queueTab === 'pending' && !q ? '当前没有待开单的领料申请' : '没有符合条件的领料申请'"
            :image-size="56"
          >
            <el-button v-if="queueTab === 'pending' && !q && unsignedReqs.length" size="small" @click="switchQueue('unsigned')">
              查看已开待签 ({{ unsignedReqs.length }})
            </el-button>
          </el-empty>
        </div>
      </aside>

      <!-- 右侧：选中申请的多单开单与绑定详情 -->
      <section class="detail-pane">
        <template v-if="selectedReq">
          <!-- 1. 申请头信息与快捷操作 -->
          <div class="card req-head-card">
            <div class="rh-top">
              <div class="rh-title">
                <router-link :to="`/req/${selectedReq.id}`" class="mono rh-no">{{ selectedReq.no }}</router-link>
                <el-button link type="primary" size="small" class="copy-btn" @click="doCopy(selectedReq.no, '申请号')">
                  <el-icon><CopyDocument /></el-icon>复制单号
                </el-button>
                <el-tag :type="reqIssueTag(selectedReq).type" size="small">
                  {{ reqIssueTag(selectedReq).label }}
                </el-tag>
                <el-tag v-if="selectedReq.long_cycle" size="small" effect="plain">
                  长周期 {{ selectedReq.long_cycle_months }} 月
                </el-tag>
                <el-tag
                  v-if="selectedReq.issue_claimed_by && !selectedReq.issue_done"
                  size="small"
                  :type="selectedReq.issue_claimed_by_id === store.user?.id ? 'success' : 'warning'"
                  effect="plain"
                >{{ selectedReq.issue_claimed_by }} 处理中</el-tag>
              </div>
              <div class="rh-actions">
                <el-button v-if="selectedReq.can_claim_issue" size="small" @click="doClaim(selectedReq)">接单</el-button>
                <el-button v-if="selectedReq.can_release_issue" size="small" type="warning" plain @click="doRelease(selectedReq)">
                  释放接单
                </el-button>
                <el-button
                  v-if="hasPerm('issue:bind') && !selectedReq.issue_done"
                  size="small"
                  type="primary"
                  :disabled="lockedByOther(selectedReq)"
                  @click="batchDlg = true"
                >
                  <el-icon><Connection /></el-icon>按 ERP 订单批量绑定
                </el-button>
                <el-button v-if="selectedReq.can_return_req" size="small" type="danger" plain @click="doReturn(selectedReq)">
                  退单打回
                </el-button>
              </div>
            </div>

            <el-alert
              v-if="lockedByOther(selectedReq)"
              type="warning"
              show-icon
              :closable="false"
              style="margin-top: 10px"
              :title="`该申请已由 ${selectedReq.issue_claimed_by} 接单处理中，当前无法绑定或退单；如需协助请联系其释放接单。`"
            />

            <div class="meta-grid">
              <div class="mg-cell">
                <span class="mg-k">使用人</span>
                <span class="mg-v">
                  <b>{{ selectedReq.user }}</b>
                  <span v-if="selectedReq.created_by && selectedReq.created_by !== selectedReq.user" class="muted">
                    （{{ selectedReq.created_by }} 代提）
                  </span>
                </span>
              </div>
              <div class="mg-cell">
                <span class="mg-k">项目</span>
                <span class="mg-v copy-cell">
                  <span class="mono">{{ selectedReq.project }}</span>
                  <el-button link type="primary" size="small" class="copy-btn" title="复制项目编码" @click="doCopy(selectedReq.project, '项目编码')">
                    <el-icon><CopyDocument /></el-icon>
                  </el-button>
                  <span v-if="selectedReq.project_name" class="muted">{{ selectedReq.project_name }}</span>
                </span>
              </div>
              <div class="mg-cell">
                <span class="mg-k">客户代码</span>
                <span class="mg-v copy-cell">
                  <span class="mono">{{ selectedReq.customer_code || '—' }}</span>
                  <el-button
                    v-if="selectedReq.customer_code"
                    link
                    type="primary"
                    size="small"
                    class="copy-btn"
                    title="复制客户代码"
                    @click="doCopy(selectedReq.customer_code, '客户代码')"
                  ><el-icon><CopyDocument /></el-icon></el-button>
                </span>
              </div>
              <div class="mg-cell">
                <span class="mg-k">领料原因</span>
                <span class="mg-v">{{ dictName('REASON', selectedReq.reason_code) }}</span>
              </div>
              <div class="mg-cell">
                <span class="mg-k">预计归还</span>
                <span class="mg-v num">{{ selectedReq.expected_return }}</span>
              </div>
              <div class="mg-cell">
                <span class="mg-k">审核通过</span>
                <span class="mg-v muted">{{ selectedReq.decided_by || '—' }}<template v-if="selectedReq.decided_at"> · {{ selectedReq.decided_at }}</template></span>
              </div>
              <div class="mg-cell span-all">
                <span class="mg-k">明细备注</span>
                <span class="mg-v">
                  {{ selectedReq.remark || '—' }}
                  <el-button
                    v-if="selectedReq.remark"
                    link
                    type="primary"
                    size="small"
                    class="copy-btn"
                    style="margin-left: 4px"
                    @click="doCopy(selectedReq.remark, '领料备注')"
                  ><el-icon><CopyDocument /></el-icon>复制</el-button>
                </span>
              </div>
            </div>

            <!-- 本申请自动匹配建议快捷条 -->
            <div v-if="selectedReqSugs.length" class="req-sug-bar">
              <el-icon color="#1b65d4"><MagicStick /></el-icon>
              <span>
                检测到 <b>{{ selectedReqSugs.length }}</b> 条备注命中本申请的未绑定 ERP 单据行（来自
                <b>{{ selectedReqSugDocNos.length }}</b> 张单：<span class="mono">{{ selectedReqSugDocNos.join('、') }}</span>）
              </span>
              <span class="grow" />
              <el-button
                v-if="hasPerm('issue:bind') && safeSelectedReqSugs.length"
                size="small"
                type="primary"
                :loading="batchSugBusy"
                :disabled="lockedByOther(selectedReq)"
                @click="bindSuggestions(safeSelectedReqSugs)"
              >一键绑定 ({{ safeSelectedReqSugs.length }} 条)</el-button>
            </div>
          </div>

          <!-- 2. 已绑定 ERP 订单汇总区（多单关联清晰可见） -->
          <div class="card">
            <div class="sec-title-row">
              <h3>
                已绑定 ERP 订单
                <span class="muted">
                  （共 {{ selectedReq.bound_docs?.length || 0 }} 张单 · {{ selectedReqTotalLines }} 条领用行）
                </span>
              </h3>
              <span class="grow" />
              <span v-if="!selectedReq.issue_done" class="muted">可继续绑定更多 ERP 领料单补齐剩余物料</span>
            </div>

            <div v-if="selectedReq.bound_docs?.length" class="bound-doc-grid">
              <div v-for="doc in selectedReq.bound_docs" :key="doc.id" class="bdoc-card">
                <div class="bdoc-head">
                  <span class="copy-cell">
                    <span class="mono bdoc-no">{{ doc.no }}</span>
                    <el-button link type="primary" size="small" class="copy-btn" title="复制 ERP 单号" @click="doCopy(doc.no, 'ERP 单号')">
                      <el-icon><CopyDocument /></el-icon>
                    </el-button>
                  </span>
                  <el-tag size="small" effect="plain" type="info">{{ doc.doc_type === 'AB' ? 'A转B' : '领料单' }}</el-tag>
                  <el-tag v-if="doc.erp_cancel_status === 'B'" size="small" type="danger">已作废</el-tag>
                  <el-tag
                    v-else-if="doc.erp_doc_status_name"
                    size="small"
                    :type="doc.erp_doc_status === 'C' ? 'success' : 'warning'"
                    effect="plain"
                  >{{ doc.erp_doc_status_name }}</el-tag>
                  <el-tag v-else size="small" :type="doc.erp_approved ? 'success' : 'info'" effect="plain">
                    {{ doc.erp_approved ? '已审核' : '未审核' }}
                  </el-tag>
                  <span class="grow" />
                  <span class="muted num">{{ doc.doc_date }}</span>
                </div>
                <div class="bdoc-sub muted">
                  对应 {{ doc.erp_line_count }} 单据行 · 签收 {{ doc.signed_count }}/{{ doc.line_count }}
                </div>
                <div class="bdoc-lines">
                  <div v-for="bi in doc.items" :key="bi.line_id" class="bdoc-ln">
                    <span class="muted mono">#{{ bi.erp_line_no || '?' }}</span>
                    <span class="bdoc-mat" :title="`${bi.material_code} ${bi.material}`">{{ bi.material }}</span>
                    <b class="num">{{ bi.qty }} {{ bi.unit }}</b>
                    <router-link :to="`/line/${bi.line_id}`" class="mono bdoc-code">{{ bi.line_code }}</router-link>
                    <el-tag size="small" :type="bi.signed ? 'success' : 'info'" effect="plain">
                      {{ bi.signed ? '已签' : '待签' }}
                    </el-tag>
                  </div>
                </div>
                <div v-if="doc.unbindable_line_ids?.length" class="bdoc-foot">
                  <el-button
                    size="small"
                    link
                    type="danger"
                    @click="doUnbindDoc(doc)"
                  >撤销此单未签绑定 ({{ doc.unbindable_line_ids.length }} 行)</el-button>
                </div>
              </div>
            </div>

            <div v-else class="empty-bound muted">
              尚未绑定任何 ERP 领料单。在金蝶开单（可按仓库/批次拆成多张单）时备注填写
              <b class="mono">{{ selectedReq.no }}</b> 可自动匹配，或点击右上角「按 ERP 订单批量绑定」/ 下方物料行「绑定单行」。
            </div>
          </div>

          <!-- 3. 物料明细与多单绑定进度表 -->
          <div class="card">
            <div class="sec-title-row">
              <h3>
                物料明细与开单进度
                <span class="muted">
                  （共 {{ selectedReq.items.length }} 项 · 已开齐 {{ selectedReq.issued_item_count ?? 0 }} 项 · 待开
                  {{ selectedReq.items.length - (selectedReq.issued_item_count ?? 0) }} 项）
                </span>
              </h3>
              <span class="grow" />
              <el-checkbox v-if="selectedReq.items.length > 3 && !selectedReq.issue_done" v-model="onlyUnfinishedItems" size="small">
                仅看待开完物料
              </el-checkbox>
            </div>

            <el-table :data="visibleReqItems" size="small" border row-key="id">
              <el-table-column label="物料编码" width="155">
                <template #default="{ row }">
                  <span class="copy-cell">
                    <span class="mono">{{ row.material_code }}</span>
                    <el-button
                      v-if="row.material_code"
                      link
                      type="primary"
                      size="small"
                      class="copy-btn"
                      title="复制物料编码"
                      @click="doCopy(row.material_code, '物料编码')"
                    ><el-icon><CopyDocument /></el-icon></el-button>
                  </span>
                </template>
              </el-table-column>

              <el-table-column label="物料名称 / 规格型号" min-width="180">
                <template #default="{ row }">
                  <div class="mat-title">{{ row.material }}</div>
                  <div class="muted">{{ row.spec || '—' }}</div>
                </template>
              </el-table-column>

              <el-table-column label="开单进度（已开 / 申请）" width="170">
                <template #default="{ row }">
                  <div class="it-prog-num num">
                    <b>{{ row.issued_qty ?? 0 }}</b> / {{ row.qty }} {{ row.unit }}
                    <el-tag v-if="row.issue_done" size="small" type="success" effect="plain">已开齐</el-tag>
                    <el-tag v-else-if="+(row.issued_qty || 0) > 0" size="small" type="warning" effect="plain">
                      待开 {{ row.remaining_qty }}
                    </el-tag>
                    <el-tag v-else size="small" type="info" effect="plain">未开单</el-tag>
                  </div>
                  <div class="prog-bar sm">
                    <div
                      class="prog-fill"
                      :class="{ done: row.issue_done, partial: !row.issue_done && +(row.issued_qty || 0) > 0 }"
                      :style="{ width: `${itemProgressPct(row)}%` }"
                    />
                  </div>
                </template>
              </el-table-column>

              <el-table-column label="已绑 ERP 订单与领用行" min-width="280">
                <template #default="{ row }">
                  <div v-if="row.lines?.length" class="line-chips">
                    <div v-for="l in row.lines" :key="l.id" class="line-chip">
                      <span class="mono lc-doc">
                        {{ l.erp_doc_no || '—' }}<template v-if="l.erp_line_no"> #{{ l.erp_line_no }}</template>
                      </span>
                      <span class="num lc-qty">{{ l.qty }} {{ row.unit }}</span>
                      <router-link :to="`/line/${l.id}`" class="mono lc-code">{{ l.code }}</router-link>
                      <el-tag v-if="l.erp_cancel_status === 'B'" size="small" type="danger">已作废</el-tag>
                      <el-tag v-else-if="l.erp_approved === false" size="small" type="warning" effect="plain">
                        {{ l.erp_doc_status_name || '未审核' }}
                      </el-tag>
                      <el-tag size="small" :type="l.signed ? 'success' : 'info'" effect="plain">
                        {{ l.signed ? '已签收' : '待签收' }}
                      </el-tag>
                      <el-button
                        v-if="l.can_unbind"
                        size="small"
                        link
                        type="danger"
                        @click="doUnbindLine(l)"
                      >撤绑</el-button>
                    </div>
                  </div>
                  <span v-else class="muted">未绑定</span>
                </template>
              </el-table-column>

              <el-table-column label="操作" width="110" align="center" fixed="right">
                <template #default="{ row }">
                  <el-button
                    v-if="!row.issue_done && hasPerm('issue:bind')"
                    size="small"
                    type="primary"
                    :plain="+(row.issued_qty || 0) > 0"
                    :disabled="lockedByOther(selectedReq)"
                    @click="openItemBind(row)"
                  >{{ +(row.issued_qty || 0) > 0 ? '继续绑定' : '绑定单行' }}</el-button>
                  <span v-else-if="row.issue_done" class="ok-txt">已完成</span>
                  <span v-else class="muted">—</span>
                </template>
              </el-table-column>
            </el-table>
          </div>
        </template>

        <div v-else class="card empty-detail">
          <el-empty description="请在左侧选择一条领料申请查看开单进度与绑定 ERP 单据" :image-size="72" />
        </div>
      </section>
    </div>

    <!-- 弹窗 1：按 ERP 订单批量绑定（支持一次多单绑定） -->
    <BatchBindDialog
      v-model="batchDlg"
      :req="selectedReq"
      :docs="docs"
      @bound="load"
    />

    <!-- 弹窗 2：单物料绑定 ERP 单行（支持跨多单勾选） -->
    <ItemBindDialog
      v-model="itemDlg"
      :req="selectedReq"
      :item="activeItem"
      :docs="docs"
      @bound="load"
    />
  </div>
</template>

<script setup>
import { computed, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { api } from '../api'
import {
  bindErpBatch,
  bindErpLine,
  claimIssueRequisition,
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
import RemoteSelect from '../components/RemoteSelect.vue'
import { hasPerm, isAdmin, store } from '../store'
import { useRefresh } from '../useRefresh'
import { copyText, dictName } from '../utils'

const route = useRoute()
const router = useRouter()

const toMilli = v => Math.round((Number(v) || 0) * 1000)

const loading = ref(false)
const syncing = ref(false)
const batchSugBusy = ref(false)
const syncStatus = ref({ configured: false })

const reqs = ref([])
const ext = ref([])
const assign = reactive({})
const sug = ref([])
const docs = ref([])

const queueTab = ref('pending') // pending | unsigned | all
const subFilter = ref('all') // all | unclaimed | mine | partial
const q = ref('')
const selectedReqId = ref(null)
const onlyUnfinishedItems = ref(false)
const sugExpanded = ref(false)
const extExpanded = ref(true)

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
const unboundDocsCount = computed(() => docs.value.length)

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
  return !!(row.issue_claimed_by_id && row.issue_claimed_by_id !== store.user?.id && !isAdmin())
}

function buildSafeSuggestions(list) {
  // 过滤：被他人锁单、金蝶已作废、同一 erp_line_id 存在多候选冲突、以及累计超过上限的建议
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
const selectedReqTotalLines = computed(() =>
  (selectedReq.value?.items || []).reduce((s, it) => s + (it.lines?.length || 0), 0)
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

function switchQueue(tab) {
  queueTab.value = tab
  if (tab !== 'pending') subFilter.value = 'all'
}

function selectReq(id) {
  selectedReqId.value = id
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
}

function lockedByOther(req) {
  return !!(req?.issue_claimed_by_id && req.issue_claimed_by_id !== store.user?.id && !isAdmin())
}

function reqProgressPct(r) {
  const total = r.total_item_count ?? r.items?.length ?? 0
  if (!total) return 0
  let sum = 0
  for (const it of r.items || []) {
    sum += itemProgressPct(it)
  }
  return Math.round(sum / total)
}

function itemProgressPct(it) {
  const qty = Number(it.qty) || 0
  if (qty <= 0) return 0
  const issued = Number(it.issued_qty) || 0
  return Math.min(100, Math.round((issued / qty) * 100))
}

function reqIssueTag(r) {
  if (r.issue_done) return { type: 'success', label: '已全部开单' }
  if (r.has_lines) {
    return { type: 'warning', label: `部分已开（${r.issued_item_count ?? 0}/${r.total_item_count ?? r.items.length} 项）` }
  }
  return { type: 'primary', label: '待开单' }
}

async function load() {
  loading.value = true
  try {
    const reqListPromise = listRequisitions({ scope: 'issue' })
    const sugPromise = listErpSuggestions()
    const extPromise = hasPerm('transfer:assign') ? api.get('/api/transfers/external') : Promise.resolve([])
    const docsPromise = hasPerm('erp:view')
      ? Promise.all([
          listErpDocs({ doc_type: 'LL', unbound_only: true }),
          listErpDocs({ doc_type: 'AB', unbound_only: true })
        ]).then(([ll, ab]) => [...ll, ...ab])
      : Promise.resolve([])
    const syncPromise = hasPerm('erp:manage')
      ? getErpDocSyncStatus().catch(() => ({ configured: false }))
      : Promise.resolve({ configured: false })

    const [reqRows, sugRows, extRows, docRows, syncRes] = await Promise.all([
      reqListPromise, sugPromise, extPromise, docsPromise, syncPromise
    ])
    reqs.value = reqRows || []
    sug.value = sugRows || []
    ext.value = extRows || []
    docs.value = docRows || []
    syncStatus.value = syncRes || { configured: false }

    if (sug.value.length > 0 && sug.value.length <= 6) {
      sugExpanded.value = true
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
    await load()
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
  await load()
}

async function bindSuggestions(list) {
  if (!list.length || batchSugBusy.value) return
  batchSugBusy.value = true
  try {
    const pairs = list.map(x => ({ req_item_id: x.req_item_id, erp_line_id: x.erp_line_id }))
    const res = await bindErpBatch(pairs)
    ElMessage.success(`已一键绑定 ${res.count} 条匹配建议`)
    await load()
  } finally {
    batchSugBusy.value = false
  }
}

async function doClaim(req) {
  await claimIssueRequisition(req.id)
  ElMessage.success(`已接单 ${req.no}`)
  await load()
}

async function doRelease(req) {
  await releaseIssueRequisition(req.id)
  ElMessage.success(`已释放 ${req.no}`)
  await load()
}

async function doReturn(req) {
  let reason = ''
  try {
    const res = await ElMessageBox.prompt(
      `请填写申请 ${req.no} 的退单原因（如仓库无库存、物料停用、数量或项目有误），退单后将通知申请人修改重提。`,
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
  await load()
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
  await load()
}

async function doUnbindDoc(doc) {
  const ids = doc.unbindable_line_ids || []
  if (!ids.length) return
  let reason = ''
  try {
    const res = await ElMessageBox.prompt(
      `确认撤销 ERP 单 ${doc.no} 在本申请下全部 ${ids.length} 条未签收领用行的绑定？撤销后这些 ERP 单据行可重新绑定。`,
      '撤销整单未签绑定',
      { confirmButtonText: '确认撤销', inputPlaceholder: '选填：撤销原因（如绑错订单）' }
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
  await load()
}

async function doAssign(row) {
  await api.post(`/api/transfers/${row.event_id}/assign?to_user_id=${assign[row.event_id]}`)
  ElMessage.success('已指派，等待受让人确认')
  delete assign[row.event_id]
  ext.value = await api.get('/api/transfers/external')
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

useRefresh(load)
</script>

<style scoped>
.issue-page { display: flex; flex-direction: column; gap: 12px; }
.issue-page > .page-head { margin-bottom: 0; align-items: flex-start; }
.head-ops { display: flex; gap: 8px; flex-wrap: wrap; align-items: center; }

/* 顶部指标条 */
.kpi-strip {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 10px;
}
.kpi-pill {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 11px 14px;
  background: #fff;
  border: 1px solid var(--line);
  border-radius: 10px;
  cursor: pointer;
  text-align: left;
  transition: border-color 0.15s, box-shadow 0.15s;
}
.kpi-pill:hover { border-color: #b7cef4; }
.kpi-pill.on { border-color: var(--brand); box-shadow: 0 0 0 2px rgba(27, 101, 212, 0.1); }
.kpi-pill.highlight { border-color: #9ec5fe; background: #f6faff; }
.kp-v { font-size: 24px; font-weight: 800; font-variant-numeric: tabular-nums; line-height: 1; min-width: 34px; color: var(--ink); }
.kp-v.b { color: var(--brand); }
.kp-v.a { color: #b46a00; }
.kp-v.g { color: #1c7f47; }
.kp-meta { min-width: 0; }
.kp-l { font-size: 13px; font-weight: 700; color: var(--ink); }
.kp-s { font-size: 11.5px; color: var(--ink2); margin-top: 2px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }

/* 提示卡片 */
.compact-card { margin-bottom: 0; padding: 12px 14px; }
.warn-card { border-color: #f4d29c; background: #fffdf8; }
.sug-card { border-color: #bdd6fb; background: #f8fbff; }
.sec-head { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; cursor: pointer; }
.sec-head .grow { flex: 1; }
.req-link { font-weight: 700; }

/* 主从分栏工作台 */
.workbench {
  display: grid;
  grid-template-columns: 360px minmax(0, 1fr);
  gap: 14px;
  align-items: start;
}

/* 左侧队列 */
.queue-pane {
  padding: 12px;
  margin-bottom: 0;
  position: sticky;
  top: 12px;
  display: flex;
  flex-direction: column;
  gap: 10px;
  max-height: calc(100vh - 140px);
}
.q-tabs {
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  background: #f1f5fb;
  border-radius: 8px;
  padding: 3px;
  gap: 3px;
}
.q-tab {
  border: none;
  background: transparent;
  padding: 6px 4px;
  border-radius: 6px;
  font-size: 12.5px;
  color: var(--ink2);
  cursor: pointer;
  font-weight: 600;
  transition: background 0.15s, color 0.15s;
}
.q-tab.on { background: #fff; color: var(--brand); box-shadow: 0 1px 2px rgba(15, 23, 42, 0.08); }
.q-tab b { font-variant-numeric: tabular-nums; margin-left: 2px; }

.q-subfilters { display: flex; gap: 6px; flex-wrap: wrap; }
.sf-pill {
  border: 1px solid var(--line);
  background: #fff;
  color: var(--ink2);
  border-radius: 999px;
  padding: 2px 9px;
  font-size: 11.5px;
  cursor: pointer;
}
.sf-pill.on { border-color: var(--brand); color: var(--brand); background: #eef5ff; font-weight: 600; }

.q-list {
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding-right: 2px;
  min-height: 220px;
}
.q-item {
  border: 1px solid var(--line);
  border-radius: 8px;
  padding: 10px 11px;
  cursor: pointer;
  background: #fff;
  transition: border-color 0.15s, background 0.15s;
}
.q-item:hover { border-color: #b7cef4; background: #fbfdff; }
.q-item.active {
  border-color: var(--brand);
  background: #f2f7ff;
  box-shadow: 0 0 0 1px rgba(27, 101, 212, 0.16);
}
.qi-top { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.qi-no { font-weight: 700; font-size: 13px; color: var(--ink); }
.tag-idle { font-size: 11px; color: var(--ink2); background: #f1f5f9; padding: 1px 6px; border-radius: 4px; }
.sug-dot {
  margin-left: auto;
  font-size: 11px;
  font-weight: 600;
  color: var(--brand);
  background: #e5f0ff;
  padding: 1px 6px;
  border-radius: 999px;
}
.qi-meta { font-size: 12.5px; margin-top: 5px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.qi-prog { display: flex; align-items: center; gap: 8px; margin-top: 7px; }
.prog-bar { flex: 1; height: 6px; background: #e8eef6; border-radius: 999px; overflow: hidden; }
.prog-bar.sm { height: 5px; margin-top: 5px; }
.prog-fill { height: 100%; background: var(--brand); border-radius: 999px; transition: width 0.2s; }
.prog-fill.partial { background: #e09128; }
.prog-fill.done { background: #1c7f47; }
.prog-txt { font-size: 11.5px; color: var(--ink2); flex: none; }
.doc-cnt-badge {
  font-size: 11px;
  font-weight: 600;
  color: #1c7f47;
  background: #eaf8ef;
  border: 1px solid #c5e7d2;
  padding: 0 6px;
  border-radius: 999px;
  flex: none;
}
.qi-docs {
  margin-top: 5px;
  font-size: 11.5px;
  color: var(--brand);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.qi-mats {
  margin-top: 5px;
  font-size: 11.5px;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

/* 右侧详情 */
.detail-pane { display: flex; flex-direction: column; gap: 12px; min-width: 0; }
.detail-pane .card { margin-bottom: 0; }
.req-head-card { padding: 14px 16px; }
.rh-top { display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap; }
.rh-title { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.rh-no { font-size: 17px; font-weight: 800; color: var(--ink); }
.rh-no:hover { color: var(--brand); }
.rh-actions { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }

.meta-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 8px 14px;
  margin-top: 12px;
  padding-top: 12px;
  border-top: 1px solid var(--line);
  font-size: 13px;
}
.mg-cell { display: flex; align-items: baseline; gap: 8px; min-width: 0; }
.mg-cell.span-all { grid-column: 1 / -1; }
.mg-k { color: var(--ink2); font-size: 12px; flex: none; width: 54px; }
.mg-v { min-width: 0; word-break: break-word; }

.req-sug-bar {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  margin-top: 12px;
  padding: 9px 12px;
  background: #f0f6ff;
  border: 1px solid #c6defc;
  border-radius: 8px;
  font-size: 13px;
}
.req-sug-bar .grow { flex: 1; }

.sec-title-row { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; margin-bottom: 10px; }
.sec-title-row h3 { margin: 0; }
.sec-title-row .grow { flex: 1; }

/* 已绑 ERP 订单卡片网格 */
.bound-doc-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(300px, 1fr));
  gap: 10px;
}
.bdoc-card {
  border: 1px solid #dce6f5;
  background: #fafcff;
  border-radius: 8px;
  padding: 10px 12px;
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.bdoc-head { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.bdoc-head .grow { flex: 1; }
.bdoc-no { font-weight: 700; font-size: 13.5px; color: var(--ink); }
.bdoc-sub { font-size: 12px; }
.bdoc-lines { display: flex; flex-direction: column; gap: 4px; padding-top: 4px; border-top: 1px dashed var(--line); }
.bdoc-ln {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  flex-wrap: wrap;
}
.bdoc-mat { flex: 1; min-width: 70px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.bdoc-code { font-size: 11.5px; }
.bdoc-foot { display: flex; justify-content: flex-end; padding-top: 4px; border-top: 1px solid #edf2f8; }
.empty-bound {
  padding: 12px 14px;
  background: #f8fafc;
  border: 1px dashed #d5dfec;
  border-radius: 8px;
  line-height: 1.6;
}

/* 物料明细表 */
.mat-title { font-weight: 600; }
.it-prog-num { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.line-chips { display: flex; flex-direction: column; gap: 5px; }
.line-chip {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
  padding: 4px 8px;
  background: #f7f9fc;
  border: 1px solid #e6edf7;
  border-radius: 6px;
  font-size: 12px;
}
.lc-doc { font-weight: 700; color: var(--ink); }
.lc-qty { font-weight: 600; color: var(--brand); }
.lc-code { font-size: 11.5px; }
.ok-txt { color: #1c7f47; font-size: 12px; font-weight: 600; }

.empty-detail { padding: 48px 16px; }
.copy-cell { display: inline-flex; align-items: center; gap: 4px; flex-wrap: wrap; }
.copy-btn { padding: 0 2px; height: auto; font-size: 12px; flex: none; }

@media (max-width: 1120px) {
  .kpi-strip { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .workbench { grid-template-columns: 1fr; }
  .queue-pane { position: static; max-height: 380px; }
  .meta-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
@media (max-width: 640px) {
  .kpi-strip { grid-template-columns: 1fr; }
  .meta-grid { grid-template-columns: 1fr; }
}
</style>
