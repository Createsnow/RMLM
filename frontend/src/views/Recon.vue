<template>
  <el-result v-if="targetUnavailable" icon="warning" title="当前账号无法查看该待办">
    <template #extra>
      <el-button type="primary" @click="router.push('/todos')">返回我的待办</el-button>
    </template>
  </el-result>
  <Reversals v-else-if="!canViewRecon && canViewReversals" />
  <div v-else-if="canViewRecon" class="recon-page">
    <!-- 顶栏：角色感知标题 + 流程速查 + 立即对账 -->
    <header class="page-head">
      <div class="head-title">
        <div class="head-row">
          <h2>对账关账</h2>
          <el-tag v-if="canViewAll" size="small" type="primary" effect="plain">全量复核与关账视图</el-tag>
          <el-tag v-else size="small" type="success" effect="plain">我的经手单据对账</el-tag>
          <el-popover placement="bottom-start" :width="620" trigger="click" popper-class="recon-guide-pop">
            <template #reference>
              <button type="button" class="guide-trigger">
                <el-icon :size="14"><QuestionFilled /></el-icon>
                <span>对账与关账流程速查</span>
              </button>
            </template>
            <div class="rg-wrap">
              <div class="rg-head">
                <b>单据对账、逐单关账与月末总关账三步闭环</b>
                <span class="muted">核心核对：单对单（退库单源单 ↔ 绑定出库单）+ 单下物料编码对物料编码 + 数量三方对照（出库 / 耗用 / 退库 / 结存）</span>
              </div>
              <div class="rg-list">
                <div v-for="step in RECON_STEPS" :key="step.step" class="rg-item">
                  <div class="rg-top">
                    <span class="rg-badge" :class="`tone-${step.tone}`">{{ step.step }}</span>
                    <span class="rg-title">{{ step.title }}</span>
                  </div>
                  <div class="rg-desc">{{ step.desc }}</div>
                </div>
              </div>
            </div>
          </el-popover>
        </div>
        <span class="sub">
          <template v-if="canViewAll">
            查看全部单据的时间链、单对单源单关联、物料编码与数量对照，逐单决定是否关账；当月单据全部关账后执行月末总关账
          </template>
          <template v-else>
            查看本人经手的出库与退库单，核对退库单（其他入库单）源单号、物料编码及数量是否与绑定的其他出库单一致，确认后流转关账复核员关账
          </template>
        </span>
      </div>
      <div class="head-actions">
        <el-button v-if="hasPerm('recon:run')" size="small" type="primary" :loading="running" @click="run">
          <el-icon v-if="!running"><Refresh /></el-icon>立即对账
        </el-button>
        <el-button v-if="hasPerm('erp:view')" size="small" @click="router.push('/erp')">
          <el-icon><Files /></el-icon>金蝶单据
        </el-button>
      </div>
    </header>

    <!-- 态势总览条 -->
    <div v-if="sum" class="stat-bar">
      <button
        type="button"
        class="stat-item"
        :class="{ active: tab === 'docs' && recordId === null && !onlyIssues && !stateFilter }"
        @click="focusDocs({ state: '', onlyIssues: false })"
      >
        <span class="st-label">在管对账单据</span>
        <span class="st-val num b">{{ sum.docs ?? 0 }}</span>
        <span class="st-note">已对平 {{ sum.matched_docs ?? 0 }} · 在制 {{ sum.in_use_docs ?? 0 }}</span>
      </button>

      <div class="stat-divider" />

      <button
        type="button"
        class="stat-item"
        :class="{ active: tab === 'docs' && onlyIssues, danger: issueCount > 0 }"
        @click="focusDocs({ state: showUnclosedIssues ? 'UNCLOSED' : '', onlyIssues: true })"
      >
        <span class="st-label">{{ showUnclosedIssues ? '未关账异常单据' : '核对异常单据' }}</span>
        <span class="st-val num" :class="issueCount ? 'bad' : 'g'">{{ issueCount }}</span>
        <span v-if="showUnclosedIssues" class="st-note">待对账或待财务关账</span>
        <span v-else class="st-note">
          {{ sum.diff_rate != null ? `异常率 ${sum.diff_rate}%（目标 < ${sum.target}%）` : '源单 / 物料 / 数量核对' }}
        </span>
      </button>

      <div class="stat-divider" />

      <button
        type="button"
        class="stat-item"
        :class="{ active: tab === 'docs' && stateFilter === 'PENDING', warn: (sum.pending_confirm ?? 0) > 0 }"
        @click="focusDocs({ state: 'PENDING', onlyIssues: false })"
      >
        <span class="st-label">① 待对账确认</span>
        <span class="st-val num" :class="sum.pending_confirm ? 'a' : 'g'">{{ sum.pending_confirm ?? 0 }}</span>
        <span class="st-note">
          领料对账员核对确认<template v-if="sum.unclaimed_docs"> · 待认领 {{ sum.unclaimed_docs }}</template>
        </span>
      </button>

      <div class="stat-divider" />

      <button
        type="button"
        class="stat-item"
        :class="{ active: tab === 'docs' && stateFilter === 'CONFIRMED', warn: (sum.pending_close ?? 0) > 0 }"
        @click="focusDocs({ state: 'CONFIRMED', onlyIssues: false })"
      >
        <span class="st-label">② 待财务关账</span>
        <span class="st-val num" :class="sum.pending_close ? 'b' : 'muted-v'">{{ sum.pending_close ?? 0 }}</span>
        <span class="st-note">关账复核员审阅并决定关账</span>
      </button>

      <div class="stat-divider" />

      <button
        type="button"
        class="stat-item"
        :class="{ active: tab === 'docs' && stateFilter === 'CLOSED' }"
        @click="focusDocs({ state: 'CLOSED', onlyIssues: false })"
      >
        <span class="st-label">已关账单据</span>
        <span class="st-val num g">{{ sum.closed_docs ?? 0 }}</span>
        <span class="st-note">单据已由财务确认关账</span>
      </button>

      <template v-if="canViewReversals">
        <div class="stat-divider" />
        <button
          type="button"
          class="stat-item"
          :class="{ active: tab === 'reversals', warn: (sum.pending_reversals ?? 0) > 0 }"
          @click="tab = 'reversals'"
        >
          <span class="st-label">待复核冲销</span>
          <span class="st-val num" :class="sum.pending_reversals ? 'a' : 'g'">{{ sum.pending_reversals ?? 0 }}</span>
          <span class="st-note" title="月结前须由其他具有关账复核权限的人员处理">需关账复核权限</span>
        </button>
      </template>
    </div>

    <!-- 3 个聚焦页签 -->
    <el-tabs v-model="tab" class="page-tabs">
      <!-- 1. 单据对账与关账 -->
      <el-tab-pane name="docs">
        <template #label>
          <span class="tab-lbl">
            单据对账与关账
            <span v-if="docsTabBadge" class="tab-badge" :class="canClose ? 'warn' : 'bad'">{{ docsTabBadge }}</span>
          </span>
        </template>

        <div v-if="recordId !== null" class="filter-bar">
          <el-tag size="small">待办定位</el-tag>
          <b v-if="docs.length">{{ docs[0].erp_doc_no }}</b>
          <span v-if="docs.length">{{ docs[0].state_name }}</span>
          <span class="grow" />
          <el-button size="small" @click="router.replace({ path: '/recon', query: { tab: 'docs', scope } })">查看列表</el-button>
          <el-button size="small" link type="primary" @click="router.push('/todos')">返回我的待办</el-button>
        </div>
        <div v-else class="filter-bar">
          <el-radio-group v-model="scope" size="small" @change="onScopeChange">
            <el-radio-button v-if="canViewAll" value="all">全部单据</el-radio-button>
            <el-radio-button value="mine">我经手的单据</el-radio-button>
            <el-radio-button value="unclaimed">
              公共待认领池<template v-if="sum?.unclaimed_docs"> ({{ sum.unclaimed_docs }})</template>
            </el-radio-button>
          </el-radio-group>

          <el-radio-group v-model="stateFilter" size="small" @change="onFilterChange">
            <el-radio-button value="">全部流转</el-radio-button>
            <el-radio-button value="UNCLOSED">未关账</el-radio-button>
            <el-radio-button value="PENDING">待对账</el-radio-button>
            <el-radio-button value="CONFIRMED">待财务关账</el-radio-button>
            <el-radio-button value="CLOSED">已关账</el-radio-button>
          </el-radio-group>

          <el-date-picker
            v-model="periodFilter"
            type="month"
            value-format="YYYY-MM"
            clearable
            size="small"
            placeholder="全部账期"
            style="width: 126px"
            @change="onPeriodChange"
          />

          <el-select
            v-model="checkStatusFilter"
            clearable
            size="small"
            placeholder="核对结论"
            style="width: 146px"
            @change="onFilterChange"
          >
            <el-option v-for="(lbl, code) in CHECK_STATUS_LABELS" :key="code" :value="code" :label="lbl" />
          </el-select>

          <RemoteSelect
            v-if="canViewAll && scope === 'all'"
            v-model="ownerIdFilter"
            kind="user"
            placeholder="按经手人筛选"
            style="width: 148px"
            @update:model-value="onFilterChange"
          />

          <el-checkbox v-model="onlyIssues" size="small" @change="onFilterChange">仅看异常</el-checkbox>

          <el-input
            v-model="searchQ"
            size="small"
            clearable
            placeholder="搜单号 / 源单 / 物料编码 / 名称 / 项目 / 领用人"
            style="width: 245px"
            @keyup.enter="onFilterChange"
            @clear="onFilterChange"
          >
            <template #prefix><el-icon><Search /></el-icon></template>
          </el-input>

          <el-button v-if="hasFilters" size="small" link type="primary" @click="resetFilters">重置</el-button>
          <span class="grow" />
          <el-button v-if="docs.length" size="small" link @click="toggleExpandAll">
            {{ allExpanded ? '收起全部明细' : '展开全部明细' }}
          </el-button>
          <span class="count-hint">共 <b>{{ pager.total }}</b> 张单据</span>
        </div>

        <!-- 财务批量关账操作条 -->
        <div v-if="canClose && selectedDocs.length" class="batch-bar">
          <span>已勾选 <b>{{ selectedDocs.length }}</b> 张待关账单据</span>
          <span v-if="selectedIssueCount" class="muted" style="color: #c0392b">
            （其中 {{ selectedIssueCount }} 张存在核对异常，可由关账复核员自主决定是否关账）
          </span>
          <span class="grow" />
          <el-button size="small" @click="clearSelection">取消勾选</el-button>
          <el-button size="small" type="primary" @click="openBatchClose">
            批量关账（{{ selectedDocs.length }} 张）
          </el-button>
        </div>

        <!-- 公共待认领池提示 -->
        <el-alert
          v-if="scope === 'unclaimed'"
          type="info"
          :closable="false"
          show-icon
          style="margin-bottom: 10px"
          title="公共待认领池：收录系统按备注自动绑定或尚无人工经手记录的单据；领料对账员点击「认领」后归入本人名下对账。"
        />

        <!-- 单据主表（支持展开查看完整时间链、单对单、物料编码对物料编码、数量对数量） -->
        <div class="table-card" v-loading="loading">
          <el-table
            ref="tableRef"
            :data="docs"
            :row-class-name="({ row }) => row.id === recordId ? 'todo-focus' : ''"
            row-key="id"
            :expand-row-keys="expandedKeys"
            size="small"
            :empty-text="emptyDocsText"
            @expand-change="onExpandChange"
            @selection-change="onSelectionChange"
          >
            <el-table-column v-if="canClose" type="selection" width="40" :selectable="r => r.can_close" />

            <!-- 展开明细：时间链 + 单对单 + 物料编码与数量三方对照 -->
            <el-table-column type="expand" width="38">
              <template #default="{ row }">
                <div class="exp-wrap">
                  <!-- 基础上下文条 -->
                  <div class="exp-meta">
                    <span v-if="row.req_nos?.length">
                      <b>领料申请：</b>
                      <template v-for="(rno, idx) in row.req_nos" :key="rno">
                        <router-link :to="`/req/${row.req_ids[idx]}`" class="mono">{{ rno }}</router-link>
                        <span v-if="idx < row.req_nos.length - 1">、</span>
                      </template>
                    </span>
                    <span v-if="row.projects?.length"><b>项目：</b><span class="mono">{{ row.projects.join('、') }}</span></span>
                    <span v-if="row.applicants?.length"><b>领用人：</b>{{ row.applicants.join('、') }}</span>
                    <span v-if="row.holders?.length"><b>当前持有人：</b>{{ row.holders.join('、') }}</span>
                    <span v-if="row.handlers?.length"><b>经手领料对账员：</b>{{ row.handlers.join('、') }}</span>
                    <span v-if="row.remark" class="muted"><b>单据备注：</b>{{ row.remark }}</span>
                  </div>

                  <!-- A. 完整时间信息链 -->
                  <div class="exp-sec">
                    <div class="exp-sec-head">
                      <span class="sec-badge">时间信息</span>
                      <span class="muted">全链路关键节点时间留痕</span>
                    </div>
                    <div class="time-grid">
                      <div v-for="node in timeNodesOf(row)" :key="node.label" class="time-cell" :class="{ filled: !!node.val }">
                        <span class="tc-lbl">{{ node.label }}</span>
                        <span class="tc-val num">{{ node.val || '—' }}</span>
                      </div>
                    </div>
                  </div>

                  <!-- B. 单对单（其他入库单源单 vs 绑定的其他出库单） -->
                  <div class="exp-sec">
                    <div class="exp-sec-head">
                      <span class="sec-badge">单对单核对</span>
                      <span class="muted">核对其他入库单（退库单）的源单号是否与本其他出库单一致</span>
                      <span class="grow" />
                      <el-tag :type="row.src_ok ? 'success' : 'danger'" size="small" effect="plain">
                        {{ row.src_ok ? '源单关系一致' : '存在源单异常' }}
                      </el-tag>
                    </div>
                    <div v-if="row.in_docs?.length" class="sub-table-wrap">
                      <el-table :data="row.in_docs" size="small" border>
                        <el-table-column label="绑定主出库单" width="165">
                          <template #default>
                            <span v-if="row.doc_type !== 'TL'" class="mono">{{ row.erp_doc_no }}</span>
                            <el-tag v-else size="small" type="danger" effect="plain">无对应出库单</el-tag>
                          </template>
                        </el-table-column>
                        <el-table-column label="退库单（其他入库单）" width="175">
                          <template #default="{ row: ind }">
                            <el-button
                              v-if="hasPerm('erp:view')"
                              size="small"
                              link
                              type="primary"
                              class="mono"
                              style="padding: 0; height: auto"
                              @click="router.push({ path: '/erp', query: { q: ind.doc_no } })"
                            >{{ ind.doc_no }}</el-button>
                            <span v-else class="mono">{{ ind.doc_no }}</span>
                          </template>
                        </el-table-column>
                        <el-table-column prop="doc_date" label="退库单日期" width="102" />
                        <el-table-column label="金蝶状态" width="94">
                          <template #default="{ row: ind }">
                            <el-tag :type="ind.erp_approved ? 'success' : 'danger'" size="small" effect="plain">
                              {{ ind.erp_approved ? '已审核' : (ind.erp_doc_status_name || '未审核') }}
                            </el-tag>
                          </template>
                        </el-table-column>
                        <el-table-column label="退库单源单号" min-width="165">
                          <template #default="{ row: ind }">
                            <template v-if="ind.src_bill_nos?.length">
                              <span
                                v-for="sn in ind.src_bill_nos"
                                :key="sn"
                                class="mono src-pill"
                                :class="{ ok: sn === row.erp_doc_no && row.doc_type !== 'TL', bad: sn !== row.erp_doc_no || row.doc_type === 'TL' }"
                              >{{ sn }}</span>
                            </template>
                            <span v-else class="bad-txt">未填源单号</span>
                          </template>
                        </el-table-column>
                        <el-table-column label="单对单结论" width="120">
                          <template #default="{ row: ind }">
                            <el-tag :type="linkTagType(ind.link_status)" size="small" effect="plain">
                              {{ ind.link_status_name }}
                            </el-tag>
                          </template>
                        </el-table-column>
                        <el-table-column label="退库量 / 已核销 / 待核销" width="160" align="right">
                          <template #default="{ row: ind }">
                            <span class="num">
                              <b>{{ ind.qty }}</b> / {{ ind.allocated_qty }} /
                              <b :style="{ color: +ind.unallocated_qty > 0 ? '#b46a00' : '#1c7f47' }">{{ ind.unallocated_qty }}</b>
                            </span>
                          </template>
                        </el-table-column>
                        <el-table-column label="核销人 / 时间" min-width="160">
                          <template #default="{ row: ind }">
                            <span v-if="ind.allocated_at" class="muted num">{{ ind.allocated_by || '—' }} · {{ fmtShortTime(ind.allocated_at) }}</span>
                            <span v-else class="muted">尚未核销</span>
                          </template>
                        </el-table-column>
                      </el-table>
                    </div>
                    <div v-else class="exp-empty-line">
                      本出库单暂无关联退库单（若物料已全额耗用或仍在研发使用中属正常；若中台已登记退库/报废则须尽快匹配退库单）。
                    </div>
                  </div>

                  <!-- C. 单下物料编码对物料编码、数量对数量（三方对照） -->
                  <div class="exp-sec">
                    <div class="exp-sec-head">
                      <span class="sec-badge">物料编码与数量对照</span>
                      <span class="muted">逐物料比对：出库单量 vs 中台已耗用 vs 中台登记退库（良品+报废）vs 退库单入库量 vs 结存</span>
                      <span class="grow" />
                      <div class="tag-group">
                        <el-tag :type="row.mat_ok ? 'success' : 'danger'" size="small" effect="plain">
                          物料编码：{{ row.mat_ok ? '一致' : '有不符' }}
                        </el-tag>
                        <el-tag :type="row.qty_ok ? 'success' : 'danger'" size="small" effect="plain">
                          数量核对：{{ row.qty_ok ? '已对平' : '有差异' }}
                        </el-tag>
                      </div>
                    </div>
                    <div class="sub-table-wrap">
                      <el-table :data="row.materials" size="small" border>
                        <el-table-column label="物料编码" width="140">
                          <template #default="{ row: m }">
                            <div class="cell-stack">
                              <span class="mono" :class="{ 'bad-txt': !m.in_out_doc }">{{ m.material_code }}</span>
                              <el-tag v-if="!m.in_out_doc" size="small" type="danger" effect="dark" style="width: fit-content">不在出库单内</el-tag>
                            </div>
                          </template>
                        </el-table-column>
                        <el-table-column label="物料名称 / 规格" min-width="155" show-overflow-tooltip>
                          <template #default="{ row: m }">
                            <div class="cell-stack">
                              <span>{{ m.material_name }}</span>
                              <span v-if="m.spec" class="cell-sub">{{ m.spec }}</span>
                            </div>
                          </template>
                        </el-table-column>
                        <el-table-column label="出库量" width="92" align="right">
                          <template #default="{ row: m }">
                            <div class="cell-stack" style="align-items: flex-end">
                              <b class="num">{{ m.out_qty }} {{ m.unit }}</b>
                              <span v-if="m.out_line_nos?.length" class="cell-sub mono">行 {{ m.out_line_nos.map(n => `#${n}`).join(',') }}</span>
                            </div>
                          </template>
                        </el-table-column>
                        <el-table-column label="中台已耗用" width="104" align="right">
                          <template #default="{ row: m }">
                            <div class="cell-stack" style="align-items: flex-end">
                              <span class="num">{{ m.consumed_qty }} {{ m.unit }}</span>
                              <span v-if="+m.loss_qty > 0" class="cell-sub">含损耗 {{ m.loss_qty }}</span>
                            </div>
                          </template>
                        </el-table-column>
                        <el-table-column label="中台登记退库" width="122" align="right">
                          <template #default="{ row: m }">
                            <div class="cell-stack" style="align-items: flex-end">
                              <span class="num">{{ m.reg_return_qty }} {{ m.unit }}</span>
                              <span v-if="+m.reg_return_qty > 0" class="cell-sub">
                                <template v-if="+m.reg_good_return_qty > 0">良 {{ m.reg_good_return_qty }}</template>
                                <template v-if="+m.reg_good_return_qty > 0 && +m.reg_scrap_return_qty > 0"> · </template>
                                <template v-if="+m.reg_scrap_return_qty > 0">废 {{ m.reg_scrap_return_qty }}</template>
                              </span>
                            </div>
                          </template>
                        </el-table-column>
                        <el-table-column label="退库单量（对应单号）" min-width="180">
                          <template #default="{ row: m }">
                            <div class="cell-stack">
                              <b class="num" :style="{ color: +m.in_qty > +m.out_qty ? '#c0392b' : '' }">{{ m.in_qty }} {{ m.unit }}</b>
                              <div v-if="m.in_refs?.length" class="ref-list">
                                <span
                                  v-for="rf in m.in_refs"
                                  :key="`${rf.doc_id}-${rf.line_no}`"
                                  class="ref-chip mono"
                                  :class="{ bad: !rf.src_matched || !rf.erp_approved }"
                                  :title="rf.src_bill_no ? `源单号：${rf.src_bill_no}` : '未填源单号'"
                                >
                                  {{ rf.doc_no }}#{{ rf.line_no }} ({{ rf.qty }})
                                </span>
                              </div>
                            </div>
                          </template>
                        </el-table-column>
                        <el-table-column label="出库 − 退库" width="96" align="right">
                          <template #default="{ row: m }">
                            <span class="num" :style="{ color: +m.out_minus_in < 0 ? '#c0392b' : '' }">{{ m.out_minus_in }}</span>
                          </template>
                        </el-table-column>
                        <el-table-column label="中台结存" width="88" align="right">
                          <template #default="{ row: m }">
                            <b class="num" :style="{ color: +m.balance_qty > 0 ? 'var(--brand)' : '#1c7f47' }">{{ m.balance_qty }}</b>
                          </template>
                        </el-table-column>
                        <el-table-column label="核对结论" width="132">
                          <template #default="{ row: m }">
                            <el-tag :type="checkTagType(m.status)" size="small" :effect="m.status === 'MATCHED' ? 'light' : 'plain'">
                              {{ m.status_name }}
                            </el-tag>
                          </template>
                        </el-table-column>
                        <el-table-column label="去向处理" width="106" align="center">
                          <template #default="{ row: m }">
                            <el-button
                              v-if="matFixAction(row, m)"
                              size="small"
                              link
                              type="primary"
                              @click="goMatFix(row, m)"
                            >{{ matFixAction(row, m).label }}</el-button>
                            <span v-else class="muted">—</span>
                          </template>
                        </el-table-column>
                      </el-table>
                    </div>
                  </div>

                  <!-- D. 确认与关账意见留痕 -->
                  <div v-if="row.confirm_note || row.close_note" class="exp-notes">
                    <span v-if="row.confirm_note">
                      <b>对账说明（{{ row.confirmed_by || '领料对账员' }}）：</b>{{ row.confirm_note }}
                    </span>
                    <span v-if="row.close_note">
                      <b>关账/退回备注（{{ row.closed_by || '关账复核员' }}）：</b>{{ row.close_note }}
                    </span>
                  </div>
                </div>
              </template>
            </el-table-column>

            <el-table-column prop="period" label="账期" width="78">
              <template #default="{ row }"><span class="mono">{{ row.period }}</span></template>
            </el-table-column>

            <el-table-column label="其他出库单（主单）" min-width="185">
              <template #default="{ row }">
                <div class="cell-stack">
                  <div class="doc-head-line">
                    <el-button
                      v-if="hasPerm('erp:view')"
                      size="small"
                      link
                      type="primary"
                      class="mono"
                      style="padding: 0; height: auto; font-weight: 700"
                      @click="router.push({ path: '/erp', query: { q: row.erp_doc_no } })"
                    >{{ row.erp_doc_no }}</el-button>
                    <b v-else class="mono">{{ row.erp_doc_no }}</b>
                    <el-tag size="small" effect="plain" :type="row.doc_type === 'TL' ? 'danger' : row.doc_type === 'AB' ? 'info' : 'primary'">
                      {{ row.doc_type === 'TL' ? '孤立退库单' : (DOC_TYPES[row.doc_type] || row.doc_type) }}
                    </el-tag>
                    <el-tag v-if="!row.erp_approved" size="small" type="danger" effect="dark">未审/作废</el-tag>
                  </div>
                  <span class="cell-sub">
                    <span v-if="row.projects?.length" class="mono">{{ row.projects.join('、') }}</span>
                    <template v-if="row.projects?.length && row.applicants?.length"> · </template>
                    <span v-if="row.applicants?.length">{{ row.applicants.join('、') }}</span>
                    <span v-if="!row.projects?.length && !row.applicants?.length" class="muted">{{ row.erp_bill_type || '—' }}</span>
                  </span>
                </div>
              </template>
            </el-table-column>

            <el-table-column label="关联退库单（单对单）" min-width="215">
              <template #default="{ row }">
                <div v-if="row.in_docs?.length" class="indoc-list">
                  <div v-for="ind in row.in_docs" :key="ind.doc_id" class="indoc-item">
                    <span class="mono">{{ ind.doc_no }}</span>
                    <el-tag size="small" :type="linkTagType(ind.link_status)" effect="plain">{{ ind.link_status_name }}</el-tag>
                  </div>
                </div>
                <span v-else class="muted">无关联退库单</span>
              </template>
            </el-table-column>

            <el-table-column label="物料与数量汇总" min-width="210">
              <template #default="{ row }">
                <div class="cell-stack">
                  <span class="num">
                    <b>{{ row.material_count }}</b> 种 · 出 <b>{{ row.totals.out_qty }}</b> / 退 <b>{{ row.totals.in_qty }}</b>
                  </span>
                  <span class="cell-sub num">
                    耗 {{ row.totals.consumed_qty }} · 登退 {{ row.totals.reg_return_qty }} · 结存
                    <b :style="{ color: +row.totals.balance_qty > 0 ? 'var(--brand)' : '#1c7f47' }">{{ row.totals.balance_qty }}</b>
                  </span>
                </div>
              </template>
            </el-table-column>

            <el-table-column label="时间信息" width="155">
              <template #default="{ row }">
                <div class="cell-stack num">
                  <span>出库：{{ row.times.out_doc_date || '—' }}</span>
                  <span v-if="row.times.latest_in_doc_date" class="cell-sub">退库：{{ row.times.latest_in_doc_date }}</span>
                  <span v-else-if="row.times.bound_at" class="cell-sub">绑定：{{ row.times.bound_at.slice(0, 10) }}</span>
                  <span v-if="row.closed_at" class="cell-sub" style="color: #1c7f47">关账：{{ row.closed_at.slice(0, 10) }}</span>
                  <span v-else-if="row.confirmed_at" class="cell-sub" style="color: var(--brand)">确认：{{ row.confirmed_at.slice(0, 10) }}</span>
                </div>
              </template>
            </el-table-column>

            <el-table-column label="领料对账员" width="110">
              <template #default="{ row }">
                <span v-if="row.handlers?.length">{{ row.handlers.join('、') }}</span>
                <el-tag v-else size="small" type="warning" effect="plain">待认领</el-tag>
              </template>
            </el-table-column>

            <el-table-column label="核对结论" width="150">
              <template #default="{ row }">
                <div class="cell-stack">
                  <el-tag :type="checkTagType(row.check_status)" size="small" :effect="row.check_status === 'MATCHED' ? 'light' : 'plain'">
                    {{ row.check_status_name }}
                  </el-tag>
                  <div class="tri-dots">
                    <span class="tdot" :class="row.src_ok ? 'ok' : 'bad'">源{{ row.src_ok ? '✓' : '✗' }}</span>
                    <span class="tdot" :class="row.mat_ok ? 'ok' : 'bad'">料{{ row.mat_ok ? '✓' : '✗' }}</span>
                    <span class="tdot" :class="row.qty_ok ? 'ok' : 'bad'">量{{ row.qty_ok ? '✓' : '✗' }}</span>
                  </div>
                </div>
              </template>
            </el-table-column>

            <el-table-column label="关账流转" width="118">
              <template #default="{ row }">
                <div class="cell-stack">
                  <el-tag v-if="row.state === 'CLOSED'" type="success" size="small">已关账</el-tag>
                  <el-tag v-else-if="row.state === 'CONFIRMED'" type="warning" size="small">待财务关账</el-tag>
                  <el-tag v-else type="info" size="small" effect="plain">待对账</el-tag>
                  <span v-if="row.state === 'CLOSED' && row.closed_by" class="cell-sub">{{ row.closed_by }}</span>
                  <span v-else-if="row.state === 'CONFIRMED' && row.confirmed_by" class="cell-sub">{{ row.confirmed_by }} 已对</span>
                  <span v-else-if="row.period_closed" class="cell-sub">月度已锁</span>
                </div>
              </template>
            </el-table-column>

            <el-table-column label="操作" width="210" fixed="right">
              <template #default="{ row }">
                <div class="op-row">
                  <el-button size="small" link type="primary" @click="toggleRowExpand(row)">
                    {{ expandedKeys.includes(row.id) ? '收起' : '明细' }}
                  </el-button>

                  <!-- 领料对账员动作 -->
                  <el-button
                    v-if="row.can_claim"
                    size="small"
                    type="primary"
                    plain
                    @click="claimDoc(row)"
                  >认领</el-button>
                  <el-button
                    v-if="row.can_confirm"
                    size="small"
                    :type="canClose ? 'default' : 'primary'"
                    plain
                    @click="openConfirm(row)"
                  >确认对账</el-button>
                  <el-button
                    v-if="row.can_unconfirm && !canClose"
                    size="small"
                    link
                    type="warning"
                    @click="unconfirmDoc(row)"
                  >撤回</el-button>

                  <!-- 关账复核员决定是否关账 -->
                  <el-button
                    v-if="row.can_close"
                    size="small"
                    type="primary"
                    @click="openCloseSingle(row)"
                  >关账</el-button>
                  <el-button
                    v-if="row.can_reopen"
                    size="small"
                    link
                    type="warning"
                    @click="openReopen(row)"
                  >{{ row.state === 'CLOSED' ? '撤销关账' : '退回重对' }}</el-button>
                </div>
              </template>
            </el-table-column>
          </el-table>
          <div v-if="pager.total > pager.pageSize" class="pager-bar">
            <el-pagination
              v-model:current-page="pager.page"
              v-model:page-size="pager.pageSize"
              :total="pager.total"
              :page-sizes="[30, 50, 100, 200]"
              layout="total, sizes, prev, pager, next"
              size="small"
              @current-change="onPageChange"
              @size-change="onPageSizeChange"
            />
          </div>
        </div>
      </el-tab-pane>

      <!-- 2. 冲销复核 -->
      <el-tab-pane v-if="canViewReversals" name="reversals">
        <template #label>
          <span class="tab-lbl">
            冲销复核
            <span v-if="sum?.pending_reversals" class="tab-badge warn">{{ sum.pending_reversals }}</span>
          </span>
        </template>
        <Reversals embedded :refresh-key="refreshKey" @changed="afterChange" />
      </el-tab-pane>

      <!-- 3. 月末总关账 -->
      <el-tab-pane label="月末总关账" name="close">
        <div v-if="focusPeriod !== null" class="filter-bar">
          <el-tag size="small">待办定位</el-tag>
          <b>{{ focusPeriod }}</b>
          <span class="grow" />
          <el-button size="small" @click="router.replace('/recon?tab=close')">查看全部月份</el-button>
          <el-button size="small" link type="primary" @click="router.push('/todos')">返回我的待办</el-button>
        </div>
        <div class="hint-foot" style="margin: 0 2px 10px">
          月末总关账强校验两道门禁（当月及之前累计）：① 全部在管单据已由关账复核员逐单关账、② 待复核冲销为 0；仅可关闭已结束月份，月结后该月单据与流转全面锁定。
        </div>
        <div class="table-card">
          <el-table
            v-loading="loadingPeriods"
            :data="visiblePeriods"
            :row-class-name="({ row }) => row.period === focusPeriod ? 'todo-focus' : ''"
            size="small"
            :empty-text="focusPeriod !== null ? '未找到待办对应的会计月份，请返回我的待办刷新' : '暂无会计月份记录'"
          >
            <el-table-column prop="period" label="会计月份" width="115">
              <template #default="{ row }">
                <b class="mono">{{ row.period }}</b>
                <el-tag v-if="row.is_current_or_future" size="small" type="info" effect="plain" style="margin-left: 6px">当月</el-tag>
              </template>
            </el-table-column>
            <el-table-column label="单据总数" width="110" align="right">
              <template #default="{ row }">
                <span class="num">{{ row.total_docs }} 张</span>
              </template>
            </el-table-column>
            <el-table-column label="含异常单" width="95" align="right">
              <template #default="{ row }">
                <span class="num" :style="{ color: row.issue_docs ? '#c0392b' : '#1c7f47', fontWeight: 600 }">{{ row.issue_docs }}</span>
              </template>
            </el-table-column>
            <el-table-column label="待对账 / 待关账" width="135" align="right">
              <template #default="{ row }">
                <span class="num">{{ row.pending_confirm_docs }} / {{ row.pending_close_docs }}</span>
              </template>
            </el-table-column>
            <el-table-column label="门禁① 未关账单据" width="150" align="right">
              <template #default="{ row }">
                <el-button
                  v-if="row.unclosed_docs"
                  size="small"
                  link
                  type="danger"
                  @click="jumpDocsByPeriod(row.period)"
                ><b>{{ row.unclosed_docs }}</b> 张（去关账）</el-button>
                <b v-else class="num" style="color: #1c7f47">0</b>
              </template>
            </el-table-column>
            <el-table-column label="门禁② 待复核冲销" width="145" align="right">
              <template #default="{ row }">
                <el-button
                  v-if="row.pending_reversals && canViewReversals"
                  size="small"
                  link
                  type="warning"
                  @click="tab = 'reversals'"
                ><b>{{ row.pending_reversals }}</b> 笔（{{ canClose ? '去复核' : '查看' }}）</el-button>
                <b v-else-if="row.pending_reversals" class="num">{{ row.pending_reversals }}</b>
                <b v-else class="num" style="color: #1c7f47">0</b>
              </template>
            </el-table-column>
            <el-table-column label="月结状态" width="105">
              <template #default="{ row }">
                <el-tag v-if="row.closed" type="success" size="small">已月结</el-tag>
                <el-tag v-else-if="row.is_current_or_future" type="info" size="small" effect="plain">进行中</el-tag>
                <el-tag v-else-if="periodReady(row)" type="primary" size="small" effect="plain">可月结</el-tag>
                <el-tag v-else type="warning" size="small" effect="plain">待清障</el-tag>
              </template>
            </el-table-column>
            <el-table-column label="月结时间" min-width="155">
              <template #default="{ row }"><span class="muted num">{{ row.closed_at || '—' }}</span></template>
            </el-table-column>
            <el-table-column label="操作" width="115" fixed="right" align="center">
              <template #default="{ row }">
                <el-tooltip
                  v-if="!row.closed && canClose"
                  :disabled="periodReady(row)"
                  :content="closeBlockedTip(row)"
                  placement="left"
                >
                  <span>
                    <el-button
                      size="small"
                      type="primary"
                      :disabled="!periodReady(row)"
                      @click="closePeriod(row.period)"
                    >月度关账</el-button>
                  </span>
                </el-tooltip>
                <span v-else class="muted">—</span>
              </template>
            </el-table-column>
          </el-table>
        </div>
      </el-tab-pane>
    </el-tabs>

    <!-- 对话框 1：领料对账员「确认对账」 -->
    <el-dialog v-model="confirmDlg.open" title="确认单据对账" width="520px" destroy-on-close>
      <template v-if="confirmDlg.row">
        <el-alert
          v-if="confirmDlg.row.issue_count > 0"
          type="warning"
          show-icon
          :closable="false"
          style="margin-bottom: 12px"
          :title="`单据 ${confirmDlg.row.erp_doc_no} 当前核对结论为「${confirmDlg.row.check_status_name}」`"
          description="如属合理业务情况（如在制未退完、跨月退库等）可在下方写明原因并提交财务关账复核；如属误绑或漏核销，建议先处理后再确认。"
        />
        <el-alert
          v-else
          type="success"
          show-icon
          :closable="false"
          style="margin-bottom: 12px"
          :title="`单据 ${confirmDlg.row.erp_doc_no} 核对结论：${confirmDlg.row.check_status_name}`"
          description="确认后单据将推送给关账复核员（财务）审阅并决定是否关账。"
        />
        <el-form label-width="88px">
          <el-form-item label="对账说明">
            <el-input
              v-model="confirmDlg.note"
              type="textarea"
              :rows="3"
              maxlength="255"
              show-word-limit
              placeholder="选填：如存在源单/数量差异说明，方便关账复核员决策"
            />
          </el-form-item>
        </el-form>
      </template>
      <template #footer>
        <el-button @click="confirmDlg.open = false">取消</el-button>
        <el-button type="primary" :loading="confirmDlg.saving" @click="submitConfirm">确认对账并流转财务</el-button>
      </template>
    </el-dialog>

    <!-- 对话框 2：关账复核员「单据关账」（支持单张与批量） -->
    <el-dialog v-model="closeDlg.open" :title="closeDlg.rows.length > 1 ? `批量单据关账（${closeDlg.rows.length} 张）` : '单据关账确认'" width="540px" destroy-on-close>
      <div class="dlg-doc-list">
        <el-tag v-for="r in closeDlg.rows.slice(0, 8)" :key="r.id" size="small" :type="r.issue_count ? 'warning' : 'success'" effect="plain">
          <span class="mono">{{ r.erp_doc_no }}</span> · {{ r.check_status_name }}
        </el-tag>
        <span v-if="closeDlg.rows.length > 8" class="muted">等共 {{ closeDlg.rows.length }} 张单据</span>
      </div>

      <el-alert
        v-if="closeDlgHasWarn"
        type="warning"
        show-icon
        :closable="false"
        style="margin: 12px 0"
        title="提示：所选单据中包含核对异常或领料对账员尚未确认对账的单据"
        description="系统不作硬拦截，关账复核员可在核实时间、单对单及物料数量明细后自主决定是否关账，并建议在下方留存复核备注。"
      />
      <el-alert
        v-else
        type="info"
        show-icon
        :closable="false"
        style="margin: 12px 0"
        title="确认关账后，单据状态置为「已关账」（月末总关账前仍可撤销关账并退回重对）。"
      />

      <el-form label-width="88px">
        <el-form-item label="关账备注">
          <el-input
            v-model="closeDlg.note"
            type="textarea"
            :rows="3"
            maxlength="255"
            show-word-limit
            placeholder="选填：财务复核意见或合理差异说明"
          />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="closeDlg.open = false">取消</el-button>
        <el-button type="primary" :loading="closeDlg.saving" @click="submitClose">确认关账</el-button>
      </template>
    </el-dialog>

    <!-- 对话框 3：关账复核员「退回重对 / 撤销关账」 -->
    <el-dialog
      v-model="reopenDlg.open"
      :title="reopenDlg.row?.state === 'CLOSED' ? '撤销单据关账并退回重对' : '退回领料对账员重新对账'"
      width="480px"
      destroy-on-close
    >
      <div v-if="reopenDlg.row" class="muted" style="margin-bottom: 12px">
        单据 <b class="mono" style="color: var(--ink)">{{ reopenDlg.row.erp_doc_no }}</b> 将退回至「待对账」状态，并站内通知经手领料对账员重新核对。
      </div>
      <el-form label-width="82px">
        <el-form-item label="退回原因">
          <el-input
            v-model="reopenDlg.note"
            type="textarea"
            :rows="3"
            maxlength="255"
            show-word-limit
            placeholder="请写明需要核查的源单、物料编码或数量问题（选填）"
          />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="reopenDlg.open = false">取消</el-button>
        <el-button type="warning" :loading="reopenDlg.saving" @click="submitReopen">确认退回</el-button>
      </template>
    </el-dialog>
  </div>
  <el-empty v-else description="当前账号没有查看对账或冲销记录的权限" />
</template>

<script setup>
import { computed, inject, reactive, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { api } from '../api'
import RemoteSelect from '../components/RemoteSelect.vue'
import { hasPerm } from '../store'
import { businessId } from '../todoLink'
import { DOC_TYPES } from '../utils'
import { useRefresh } from '../useRefresh'
import Reversals from './Reversals.vue'

const route = useRoute()
const router = useRouter()
const refreshCounts = inject('refreshTodoCounts', () => {})

const canViewRecon = computed(() => hasPerm('recon:view'))
const canViewReversals = computed(() => hasPerm('reversal:view', 'recon:close'))
const canViewAll = computed(() => hasPerm('recon:view_all'))
const canClose = computed(() => hasPerm('recon:close'))

const RECON_STEPS = [
  {
    step: '步骤 ①',
    tone: 'primary',
    title: '领料对账员核对本人经手单据并确认',
    desc: '领料对账员仅查看自己处理的出库/退库单（自动绑定单可从公共待认领池认领），重点核对：① 其他入库单（退库单）源单是否对得上绑定的其他出库单；② 单下物料编码、数量是否与出库单及中台耗用/退库一致。核对完成后点击「确认对账」。'
  },
  {
    step: '步骤 ②',
    tone: 'warn',
    title: '关账复核员审阅全量对账明细并决定关账',
    desc: '关账复核员（财务）查看全部单据的时间链、单对单源单关系、单下物料编码对物料编码及数量对数量明细，自主决定逐单或批量「关账」，或「退回重对」。'
  },
  {
    step: '步骤 ③',
    tone: 'ok',
    title: '冲销复核与月末总关账',
    desc: '如有误登，可在「物料详情 → 事件流水」发起冲销。其他具有关账复核权限的人员可在「冲销复核」中通过或驳回。当月及之前全部单据已逐单关账且没有待复核冲销时，方可执行「月末总关账」。关账后当月单据与流转全面锁定。'
  }
]

const CHECK_STATUS_LABELS = {
  MATCHED: '已对平',
  IN_USE: '在制使用中',
  SRC_MISMATCH: '源单不符',
  MAT_MISMATCH: '物料编码不符',
  OVER_RETURN: '退库超量',
  QTY_MISMATCH: '数量未平',
  UNBOUND: '出库未绑定',
  RETURN_NO_DOC: '退库未核销单据',
  UNALLOCATED: '退库单待核销',
  ERP_INVALID: '金蝶未审/已作废'
}

function pickTab(raw) {
  if (raw === 'reversals' && canViewReversals.value) return 'reversals'
  if (raw === 'close') return 'close'
  return 'docs'
}

// 同一页签切回时重用组件，保留该页签的入口参数，避免其他页面的 query 干扰定位。
const entry = route.query
const targetUnavailable = computed(() => entry.tab === 'reversals'
  ? entry.event !== undefined && !canViewReversals.value
  : (entry.record !== undefined || entry.period !== undefined || entry.issues === '1') && !canViewRecon.value)
const tab = ref(pickTab(entry.tab))
const recordId = ref(null)
const focusPeriod = ref(null)
const scope = ref('mine')
const stateFilter = ref('')
const periodFilter = ref('')
const checkStatusFilter = ref('')
const ownerIdFilter = ref(null)
const onlyIssues = ref(false)
const searchQ = ref('')

const loading = ref(false)
const running = ref(false)
const sum = ref(null)
const docs = ref([])
const periods = ref([])
const loadingPeriods = ref(false)
// 月结门禁仍需校验全部历史月份，筛选仅应用于表格。
const visiblePeriods = computed(() => focusPeriod.value === null
  ? periods.value
  : periods.value.filter(p => p.period === focusPeriod.value))
const showUnclosedIssues = computed(() => onlyIssues.value && stateFilter.value === 'UNCLOSED')
const issueCount = computed(() => (showUnclosedIssues.value ? sum.value?.unclosed_issue_docs : sum.value?.issue_docs) ?? 0)
const refreshKey = ref(0)
const pager = reactive({ page: 1, pageSize: 50, total: 0 })
let docsSeq = 0

const tableRef = ref(null)
const expandedKeys = ref([])
const selectedDocs = ref([])

const confirmDlg = reactive({ open: false, row: null, note: '', saving: false })
const closeDlg = reactive({ open: false, rows: [], note: '', saving: false })
const reopenDlg = reactive({ open: false, row: null, note: '', saving: false })

const hasFilters = computed(() =>
  Boolean(stateFilter.value || periodFilter.value || checkStatusFilter.value || ownerIdFilter.value || onlyIssues.value || searchQ.value.trim())
)
const allExpanded = computed(() => docs.value.length > 0 && expandedKeys.value.length >= docs.value.length)
const selectedIssueCount = computed(() => selectedDocs.value.filter(r => r.issue_count > 0).length)
const closeDlgHasWarn = computed(() => closeDlg.rows.some(r => r.issue_count > 0 || r.state !== 'CONFIRMED'))
const docsTabBadge = computed(() => {
  if (!sum.value) return 0
  return canClose.value ? (sum.value.pending_close || 0) : (sum.value.pending_confirm || 0)
})
const emptyDocsText = computed(() => {
  if (recordId.value !== null) return '未找到待办对应的单据或当前账号无权查看，请返回我的待办刷新'
  if (scope.value === 'unclaimed') return '公共待认领池当前为空，所有单据均已有明确经手人'
  if (scope.value === 'mine') return '当前筛选条件下暂无您经手的对账单据'
  return '当前筛选条件下暂无对账单据'
})

function fmtShortTime(v) {
  return v ? String(v).slice(0, 16) : '—'
}

function checkTagType(st) {
  if (st === 'MATCHED') return 'success'
  if (st === 'IN_USE') return 'primary'
  if (st === 'UNBOUND' || st === 'RETURN_NO_DOC' || st === 'UNALLOCATED') return 'warning'
  return 'danger'
}

function linkTagType(st) {
  if (st === 'MATCH') return 'success'
  if (st === 'UNALLOCATED') return 'warning'
  return 'danger'
}

function timeNodesOf(row) {
  const t = row.times || {}
  return [
    { label: '提交申请', val: fmtShortTime(t.req_created_at) !== '—' ? fmtShortTime(t.req_created_at) : null },
    { label: '审核通过', val: fmtShortTime(t.req_approved_at) !== '—' ? fmtShortTime(t.req_approved_at) : null },
    { label: '出库单日期', val: t.out_doc_date || null },
    { label: '出库绑定', val: fmtShortTime(t.bound_at) !== '—' ? fmtShortTime(t.bound_at) : null },
    { label: '使用人签收', val: fmtShortTime(t.signed_at) !== '—' ? fmtShortTime(t.signed_at) : null },
    { label: '退库登记', val: fmtShortTime(t.return_event_at) !== '—' ? fmtShortTime(t.return_event_at) : null },
    { label: '退库单日期', val: t.in_doc_dates?.length ? t.in_doc_dates.join(' / ') : null },
    { label: '退库核销', val: fmtShortTime(t.allocated_at) !== '—' ? fmtShortTime(t.allocated_at) : null },
    { label: '确认对账', val: fmtShortTime(t.confirmed_at) !== '—' ? fmtShortTime(t.confirmed_at) : null },
    { label: '财务关账', val: fmtShortTime(t.closed_at) !== '—' ? fmtShortTime(t.closed_at) : null }
  ]
}

function matFixAction(doc, mat) {
  if (mat.status === 'UNBOUND' && hasPerm('issue:view')) {
    return { label: '去出库配单 ›', kind: 'issue' }
  }
  if ((mat.status === 'RETURN_NO_DOC' || mat.status === 'UNALLOCATED') && hasPerm('disposal:view')) {
    return { label: '去退库核销 ›', kind: 'return' }
  }
  if (mat.status === 'ERP_INVALID' && hasPerm('erp:view')) {
    return { label: '查金蝶单 ›', kind: 'erp' }
  }
  if (mat.ledger_line_ids?.length) {
    return { label: '物料详情 ›', kind: 'line', lineId: mat.ledger_line_ids[0] }
  }
  if (hasPerm('erp:view')) {
    return { label: '查金蝶单 ›', kind: 'erp' }
  }
  return null
}

function goMatFix(doc, mat) {
  const act = matFixAction(doc, mat)
  if (!act) return
  if (act.kind === 'issue') {
    router.push({ path: '/issue', query: { view: 'unbound', q: doc.erp_doc_no } })
  } else if (act.kind === 'return') {
    const query = doc.doc_type === 'TL' && doc.erp_doc_id ? { doc: doc.erp_doc_id } : { view: 'pending' }
    router.push({ path: '/returns', query })
  } else if (act.kind === 'line' && act.lineId) {
    router.push(`/line/${act.lineId}`)
  } else if (act.kind === 'erp') {
    router.push({ path: '/erp', query: { q: doc.erp_doc_no } })
  }
}

function onExpandChange(_row, expandedRows) {
  expandedKeys.value = expandedRows.map(r => r.id)
}

function toggleRowExpand(row) {
  const idx = expandedKeys.value.indexOf(row.id)
  if (idx >= 0) {
    expandedKeys.value = expandedKeys.value.filter(id => id !== row.id)
  } else {
    expandedKeys.value = [...expandedKeys.value, row.id]
  }
}

function toggleExpandAll() {
  if (allExpanded.value) {
    expandedKeys.value = []
  } else {
    expandedKeys.value = docs.value.map(r => r.id)
  }
}

function onSelectionChange(list) {
  selectedDocs.value = list
}

function clearSelection() {
  tableRef.value?.clearSelection?.()
  selectedDocs.value = []
}

function focusDocs({ state, onlyIssues: oi }) {
  tab.value = 'docs'
  recordId.value = null
  stateFilter.value = state
  onlyIssues.value = oi
  pager.page = 1
  loadDocs({ skipSync: true })
}

function jumpDocsByPeriod(period) {
  tab.value = 'docs'
  if (canViewAll.value) scope.value = 'all'
  clearFilters()
  periodFilter.value = period
  stateFilter.value = 'UNCLOSED'
  loadSummaryAndDocs()
}

function onScopeChange() {
  if (scope.value !== 'all') ownerIdFilter.value = null
  pager.page = 1
  loadSummaryAndDocs()
}

function onPeriodChange() {
  pager.page = 1
  loadSummaryAndDocs()
}

function onFilterChange() {
  pager.page = 1
  loadDocs({ skipSync: true })
}

function onPageChange() {
  loadDocs({ skipSync: true })
}

function onPageSizeChange() {
  pager.page = 1
  loadDocs({ skipSync: true })
}

function clearFilters() {
  recordId.value = null
  stateFilter.value = ''
  periodFilter.value = ''
  checkStatusFilter.value = ''
  ownerIdFilter.value = null
  onlyIssues.value = false
  searchQ.value = ''
  pager.page = 1
}

function resetFilters() {
  clearFilters()
  loadSummaryAndDocs()
}

async function loadDocs({ skipSync = false, includeSummary = false } = {}) {
  const seq = ++docsSeq
  loading.value = true
  try {
    const params = new URLSearchParams()
    if (recordId.value !== null) params.set('record_id', String(recordId.value))
    else if (scope.value) params.set('scope', scope.value)
    if (periodFilter.value) params.set('period', periodFilter.value)
    if (stateFilter.value === 'UNCLOSED') params.set('unclosed', 'true')
    else if (stateFilter.value) params.set('state', stateFilter.value)
    if (checkStatusFilter.value) params.set('check_status', checkStatusFilter.value)
    if (canViewAll.value && scope.value === 'all' && ownerIdFilter.value) params.set('owner_id', String(ownerIdFilter.value))
    if (onlyIssues.value) params.set('only_issues', 'true')
    if (searchQ.value.trim()) params.set('q', searchQ.value.trim())
    if (skipSync) params.set('skip_sync', 'true')
    if (includeSummary) params.set('include_summary', 'true')
    params.set('page', String(pager.page))
    params.set('page_size', String(pager.pageSize))

    const res = await api.get(`/api/recon/docs?${params.toString()}`)
    if (seq !== docsSeq) return
    const items = Array.isArray(res) ? res : (res.items || [])
    if (res.summary) sum.value = res.summary
    if (recordId.value !== null) {
      const target = items.find(r => r.id === recordId.value)
      scope.value = canViewAll.value ? 'all' : (target?.is_unclaimed ? 'unclaimed' : 'mine')
      docs.value = target ? [target] : []
      pager.total = docs.value.length
      expandedKeys.value = target ? [target.id] : []
      clearSelection()
      return
    }
    const total = Array.isArray(res) ? items.length : Number(res.total || 0)
    pager.total = total
    if (!items.length && total > 0 && pager.page > 1) {
      pager.page = Math.max(1, Math.ceil(total / pager.pageSize))
      return await loadDocs({ skipSync: true, includeSummary })
    }
    docs.value = items
    const validIds = new Set(docs.value.map(r => r.id))
    expandedKeys.value = expandedKeys.value.filter(id => validIds.has(id))
    selectedDocs.value = []
  } finally {
    if (seq === docsSeq) loading.value = false
  }
}

async function loadSummaryAndDocs({ skipSync = true } = {}) {
  await loadDocs({ skipSync, includeSummary: true })
}

async function load() {
  if (!canViewRecon.value || targetUnavailable.value) return
  // 先由 docs 触发一次同步并同时带回 summary，随后 skip_sync 读取月度关账状态，避免 3 次并发全量对账
  loadingPeriods.value = true
  try {
    await loadDocs({ skipSync: false, includeSummary: true })
    periods.value = await api.get('/api/recon/periods?skip_sync=true')
    refreshKey.value += 1
  } finally {
    loadingPeriods.value = false
  }
}

function afterChange() {
  refreshCounts()
  return load()
}

async function run() {
  running.value = true
  try {
    const r = await api.post('/api/recon/run')
    ElMessage.success(`已刷新 ${r.checked} 张单据对账结果，其中 ${r.issues} 张存在异常`)
    await afterChange()
  } finally {
    running.value = false
  }
}

async function claimDoc(row) {
  await api.post(`/api/recon/docs/${row.id}/claim`)
  ElMessage.success(`已认领单据 ${row.erp_doc_no}，归入「我经手的单据」`)
  if (!canViewAll.value) scope.value = 'mine'
  await afterChange()
}

function openConfirm(row) {
  confirmDlg.row = row
  confirmDlg.note = row.confirm_note || ''
  confirmDlg.open = true
}

async function submitConfirm() {
  if (!confirmDlg.row) return
  confirmDlg.saving = true
  try {
    await api.post(`/api/recon/docs/${confirmDlg.row.id}/confirm`, { note: confirmDlg.note || null })
    ElMessage.success(`单据 ${confirmDlg.row.erp_doc_no} 已确认对账，流转财务关账`)
    confirmDlg.open = false
    await afterChange()
  } finally {
    confirmDlg.saving = false
  }
}

async function unconfirmDoc(row) {
  await ElMessageBox.confirm(`确认撤回单据 ${row.erp_doc_no} 的对账确认？`, '撤回对账确认', { type: 'warning' })
  await api.post(`/api/recon/docs/${row.id}/unconfirm`)
  ElMessage.success('已撤回对账确认')
  await afterChange()
}

function openCloseSingle(row) {
  closeDlg.rows = [row]
  closeDlg.note = ''
  closeDlg.open = true
}

function openBatchClose() {
  if (!selectedDocs.value.length) return
  closeDlg.rows = [...selectedDocs.value]
  closeDlg.note = ''
  closeDlg.open = true
}

async function submitClose() {
  if (!closeDlg.rows.length) return
  closeDlg.saving = true
  try {
    if (closeDlg.rows.length === 1) {
      await api.post(`/api/recon/docs/${closeDlg.rows[0].id}/close`, { note: closeDlg.note || null })
      ElMessage.success(`单据 ${closeDlg.rows[0].erp_doc_no} 已关账`)
    } else {
      const r = await api.post('/api/recon/docs/close-batch', {
        ids: closeDlg.rows.map(x => x.id),
        note: closeDlg.note || null
      })
      ElMessage.success(`已批量关账 ${r.count} 张单据`)
    }
    closeDlg.open = false
    clearSelection()
    await afterChange()
  } finally {
    closeDlg.saving = false
  }
}

function openReopen(row) {
  reopenDlg.row = row
  reopenDlg.note = ''
  reopenDlg.open = true
}

async function submitReopen() {
  if (!reopenDlg.row) return
  reopenDlg.saving = true
  try {
    await api.post(`/api/recon/docs/${reopenDlg.row.id}/reopen`, { note: reopenDlg.note || null })
    ElMessage.success(`单据 ${reopenDlg.row.erp_doc_no} 已退回重对`)
    reopenDlg.open = false
    await afterChange()
  } finally {
    reopenDlg.saving = false
  }
}

function periodReady(row) {
  if (row.closed || row.is_current_or_future) return false
  const upto = periods.value.filter(p => p.period <= row.period)
  return upto.every(p => !p.unclosed_docs && !p.pending_reversals)
}

function closeBlockedTip(row) {
  if (row.is_current_or_future) return '只能关闭已结束的会计月份'
  const upto = periods.value.filter(p => p.period <= row.period)
  const unclosed = upto.reduce((a, p) => a + (p.unclosed_docs || 0), 0)
  const revs = upto.reduce((a, p) => a + (p.pending_reversals || 0), 0)
  const parts = []
  if (unclosed) parts.push(`${unclosed} 张单据未逐单关账`)
  if (revs) parts.push(`${revs} 笔待复核冲销`)
  return parts.length ? `${row.period} 及之前尚有 ${parts.join('、')}，请先完成再执行月度关账` : ''
}

async function closePeriod(p) {
  await ElMessageBox.confirm(`确认对 ${p} 执行月末总关账？关账后该月单据、核销与冲销将全面锁定。`, '月末总关账', { type: 'warning' })
  await api.post(`/api/recon/close/${p}`)
  ElMessage.success(`${p} 已完成月末总关账`)
  await afterChange()
}

function openEntry() {
  tab.value = pickTab(entry.tab)
  scope.value = ['mine', 'unclaimed'].includes(entry.scope) ? entry.scope : (canViewAll.value ? 'all' : 'mine')
  clearFilters()
  clearSelection()
  expandedKeys.value = []
  docs.value = []
  pager.total = 0
  if (tab.value === 'docs' && entry.record !== undefined) {
    // 参数缺失与参数无效分开处理，损坏的链接不能回退到列表中的其他单据。
    recordId.value = businessId(entry.record) ?? 0
  } else if (tab.value === 'close' && entry.period !== undefined) {
    focusPeriod.value = typeof entry.period === 'string' && /^\d{4}-(0[1-9]|1[0-2])$/.test(entry.period) ? entry.period : ''
    periods.value = []
  } else {
    stateFilter.value = entry.unclosed === '1' ? 'UNCLOSED' : (typeof entry.state === 'string' ? entry.state : '')
    periodFilter.value = typeof entry.period === 'string' ? entry.period : ''
    onlyIssues.value = entry.issues === '1'
    searchQ.value = typeof entry.q === 'string' ? entry.q : ''
  }
  return load()
}

useRefresh(() => {
  if (entry.record !== undefined || entry.event !== undefined || entry.issues === '1' ||
      (entry.tab === 'close' && entry.period !== undefined)) return openEntry()
  return load()
}, openEntry)
</script>

<style scoped>
:deep(.el-table .todo-focus > .el-table__cell) {
  background: var(--brand-soft);
}

.guide-trigger {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 3px 10px;
  border-radius: 999px;
  border: 1px solid #d5e4fa;
  background: var(--brand-soft);
  color: var(--brand);
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
}
.guide-trigger:hover { background: #e1eeff; }

.rg-wrap { display: flex; flex-direction: column; gap: 10px; }
.rg-head { display: flex; flex-direction: column; gap: 3px; padding-bottom: 8px; border-bottom: 1px solid var(--line-soft); }
.rg-head b { font-size: 14px; color: var(--ink); }
.rg-list { display: flex; flex-direction: column; gap: 8px; }
.rg-item { padding: 8px 10px; border-radius: 8px; background: var(--surface-sub); border: 1px solid var(--line-soft); }
.rg-top { display: flex; align-items: center; gap: 8px; }
.rg-badge { font-size: 11.5px; font-weight: 700; padding: 1px 7px; border-radius: 5px; }
.rg-badge.tone-warn { background: #fef3c7; color: var(--warn); }
.rg-badge.tone-primary { background: #e8f1ff; color: var(--brand); }
.rg-badge.tone-ok { background: #e7f6ee; color: var(--ok); }
.rg-title { font-size: 13px; font-weight: 700; color: var(--ink); }
.rg-desc { font-size: 12px; color: var(--ink2); margin-top: 4px; line-height: 1.5; }

.stat-bar {
  display: flex;
  align-items: stretch;
  background: var(--surface);
  border: 1px solid var(--line);
  border-radius: var(--radius);
  margin-bottom: 12px;
  overflow: hidden;
}
.stat-item {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 2px;
  padding: 10px 14px;
  background: transparent;
  border: none;
  cursor: pointer;
  text-align: left;
  transition: background 0.14s;
}
.stat-item:hover { background: var(--surface-sub); }
.stat-item.active { background: #f4f8ff; box-shadow: inset 0 -2px 0 var(--brand); }
.stat-item.danger { background: #fff9f8; }
.stat-item.warn { background: #fffcf5; }
.stat-divider { width: 1px; background: var(--line-soft); margin: 10px 0; }
.st-label { font-size: 12px; color: var(--ink2); font-weight: 500; }
.st-val { font-size: 21px; font-weight: 700; line-height: 1.25; }
.st-val.b { color: var(--brand); }
.st-val.a { color: var(--warn); }
.st-val.g { color: var(--ok); }
.st-val.bad { color: var(--bad); }
.st-val.muted-v { color: var(--ink3); }
.st-note { font-size: 11.5px; color: var(--ink2); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; max-width: 100%; }

.tab-lbl { display: inline-flex; align-items: center; gap: 6px; }
.tab-badge {
  display: inline-flex; align-items: center; justify-content: center;
  min-width: 18px; height: 18px; padding: 0 5px; border-radius: 9px;
  font-size: 11px; font-weight: 700;
}
.tab-badge.bad { background: #fee2e2; color: #c0392b; }
.tab-badge.warn { background: #fef3c7; color: #b46a00; }

.batch-bar {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 8px 14px;
  margin-bottom: 10px;
  border-radius: 8px;
  background: #edf4ff;
  border: 1px solid #c6dcfb;
  font-size: 13px;
}

.doc-head-line { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.indoc-list { display: flex; flex-direction: column; gap: 4px; }
.indoc-item { display: inline-flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.tri-dots { display: inline-flex; gap: 5px; margin-top: 3px; }
.tdot {
  font-size: 11px;
  padding: 0 5px;
  border-radius: 4px;
  font-weight: 600;
}
.tdot.ok { background: #e8f7ee; color: #1c7f47; }
.tdot.bad { background: #fdecea; color: #c0392b; }
.op-row { display: inline-flex; align-items: center; gap: 6px; flex-wrap: nowrap; }

/* 展开详情区 */
.exp-wrap {
  padding: 12px 16px 14px;
  background: #f8fafd;
  border-radius: 8px;
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.exp-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 18px;
  font-size: 12.5px;
  color: var(--ink2);
  padding-bottom: 8px;
  border-bottom: 1px dashed var(--line);
}
.exp-meta b { color: var(--ink); font-weight: 600; }
.exp-sec { display: flex; flex-direction: column; gap: 6px; }
.exp-sec-head { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; font-size: 12px; }
.sec-badge {
  display: inline-block;
  padding: 2px 8px;
  border-radius: 5px;
  background: #e8f1ff;
  color: var(--brand);
  font-weight: 700;
  font-size: 12px;
}
.sub-table-wrap { background: #fff; border-radius: 6px; overflow: hidden; }
.exp-empty-line {
  padding: 8px 12px;
  background: #fff;
  border: 1px dashed var(--line);
  border-radius: 6px;
  font-size: 12px;
  color: var(--ink2);
}

.time-grid {
  display: grid;
  grid-template-columns: repeat(5, minmax(0, 1fr));
  gap: 8px;
}
.time-cell {
  background: #fff;
  border: 1px solid var(--line-soft);
  border-radius: 6px;
  padding: 6px 10px;
  display: flex;
  flex-direction: column;
  gap: 2px;
}
.time-cell.filled { border-color: #d6e4f7; }
.tc-lbl { font-size: 11px; color: var(--ink3); }
.tc-val { font-size: 12px; color: var(--ink); font-weight: 600; }
.time-cell:not(.filled) .tc-val { color: var(--ink3); font-weight: 400; }

.src-pill {
  display: inline-block;
  padding: 1px 6px;
  border-radius: 4px;
  margin-right: 4px;
  font-size: 12px;
}
.src-pill.ok { background: #e8f7ee; color: #1c7f47; }
.src-pill.bad { background: #fdecea; color: #c0392b; font-weight: 600; }
.bad-txt { color: #c0392b; font-weight: 600; }

.ref-list { display: flex; flex-wrap: wrap; gap: 4px; margin-top: 2px; }
.ref-chip {
  font-size: 11px;
  padding: 1px 5px;
  border-radius: 4px;
  background: #eef4fc;
  color: #24579b;
}
.ref-chip.bad { background: #fdecea; color: #c0392b; }

.exp-notes {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 20px;
  padding: 8px 12px;
  background: #fff;
  border-left: 3px solid var(--brand);
  border-radius: 4px;
  font-size: 12.5px;
  color: var(--ink2);
}
.exp-notes b { color: var(--ink); }

.dlg-doc-list { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; }
.pager-bar { display: flex; justify-content: flex-end; padding: 10px 14px; border-top: 1px solid var(--line-soft); background: #fff; }

@media (max-width: 1100px) {
  .time-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
@media (max-width: 960px) {
  .stat-bar { flex-wrap: wrap; }
  .stat-item { flex: 1 1 48%; border-bottom: 1px solid var(--line-soft); }
  .stat-divider { display: none; }
}
</style>
