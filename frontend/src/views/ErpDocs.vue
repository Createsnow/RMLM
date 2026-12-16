<template>
  <div class="erp-docs-page">
    <!-- 极简顶栏：全系统唯一的金蝶同步与应急维护控制中心 -->
    <header class="page-head">
      <div class="head-title">
        <h2>金蝶单据</h2>
        <span class="sub">
          全系统统一的只读同步单据底账（单页签总表）；出库配单与退库核销请在「出入库作业」，单对单对账与逐单/月度关账请在「对账关账」
        </span>
      </div>

      <div v-if="hasPerm('erp:manage')" class="head-actions">
        <el-dropdown
          split-button
          size="small"
          type="primary"
          :disabled="syncing"
          @click="syncK3(false)"
          @command="onSyncCommand"
        >
          {{ syncing ? '同步中…' : '同步金蝶单据' }}
          <template #dropdown>
            <el-dropdown-menu>
              <el-dropdown-item command="range">按时间范围同步（自定义单据/修改日期）</el-dropdown-item>
              <el-dropdown-item command="bill_nos">按单据号批量同步（支持多单号）</el-dropdown-item>
              <el-dropdown-item command="full" divided>全量重同步（忽略增量水位，默认最近 3 个月）</el-dropdown-item>
            </el-dropdown-menu>
          </template>
        </el-dropdown>

        <el-button v-if="sync.configured" size="small" :disabled="syncing" @click="openSyncDlg('range')">
          <el-icon><Download /></el-icon>按时间 / 单号同步
        </el-button>

        <el-dropdown trigger="click" placement="bottom-end" @command="onMoreCommand">
          <el-button size="small">
            应急录入 / 导入<el-icon class="el-icon--right"><ArrowDown /></el-icon>
          </el-button>
          <template #dropdown>
            <el-dropdown-menu>
              <el-dropdown-item command="new">手工录入单据</el-dropdown-item>
              <el-dropdown-item command="import">Excel 应急导入（.xlsx）</el-dropdown-item>
              <el-dropdown-item command="tpl" divided>查看 Excel 导入列说明</el-dropdown-item>
            </el-dropdown-menu>
          </template>
        </el-dropdown>

        <input
          ref="importInputRef"
          type="file"
          accept=".xlsx"
          style="display: none"
          @change="onImportFilePicked"
        />
      </div>
    </header>

    <!-- 金蝶自动同步状态栏 + 页面内快捷按时间/单号重新同步 -->
    <div v-if="sync.configured && hasPerm('erp:manage')" class="sync-bar">
      <div class="sync-bar-row">
        <span class="sync-label">金蝶自动同步</span>
        <el-tag v-if="!sync.scheduler" type="danger" size="small">定时任务未启动（RMLM_SCHEDULER=0）</el-tag>
        <el-tag v-else-if="sync.auto?.enabled" type="success" size="small">每 {{ intervalText(sync.auto.interval) }}</el-tag>
        <el-tag v-else type="info" size="small">已关闭</el-tag>
        <span class="muted">最近同步：{{ sync.last_run_at || '尚未同步' }}</span>
        <span v-if="sync.scheduler && sync.auto?.next_run_at" class="muted">下次约：{{ sync.auto.next_run_at }}</span>
        <span v-if="sync.start_date" class="muted">默认起点：{{ sync.start_date }}</span>
        <span class="grow" />
        <el-button v-if="hasPerm('sys:sync_settings')" size="small" @click="openAuto">自动同步设置</el-button>
      </div>
      <div class="sync-bar-row sync-quick-row">
        <span class="sync-sub-label">重新同步</span>
        <el-date-picker
          v-model="quickSyncRange"
          type="daterange"
          value-format="YYYY-MM-DD"
          :shortcuts="SYNC_RANGE_SHORTCUTS"
          range-separator="至"
          start-placeholder="开始日期"
          end-placeholder="结束日期"
          size="small"
          style="width: 245px"
        />
        <el-button
          size="small"
          type="primary"
          plain
          :loading="syncing"
          :disabled="!(quickSyncRange?.length === 2)"
          @click="doQuickRangeSync"
        >按时间同步</el-button>
        <span class="sync-sep" />
        <el-input
          v-model="quickBillNo"
          size="small"
          clearable
          placeholder="输入单据号同步（如 QTCK…，支持逗号分隔）"
          style="width: 265px"
          @keyup.enter="doQuickBillNoSync"
        />
        <el-button
          size="small"
          :loading="syncing"
          :disabled="!quickBillNo.trim()"
          @click="doQuickBillNoSync"
        >按单号同步</el-button>
      </div>
    </div>

    <!-- 单页签统一筛选区：顶部类型胶囊 + 精细条件筛选 -->
    <div class="filter-panel">
      <div class="type-pills" role="tablist" aria-label="单据类型筛选">
        <button
          v-for="pill in TYPE_PILLS"
          :key="pill.code || 'ALL'"
          type="button"
          class="type-pill"
          :class="{ on: filter.docType === pill.code }"
          @click="selectDocType(pill.code)"
        >
          <span>{{ pill.label }}</span>
          <span class="pill-cnt num">{{ pillCount(pill.code) }}</span>
        </button>
      </div>

      <div class="filter-row">
        <el-select
          v-model="filter.erpBillType"
          clearable
          filterable
          value-on-clear=""
          placeholder="金蝶单据类型"
          size="small"
          style="width: 170px"
          @change="onFilterChange"
        >
          <el-option v-for="bt in summary.bill_types || []" :key="bt" :value="bt" :label="bt" />
        </el-select>

        <el-select
          v-model="filter.erpStatus"
          clearable
          value-on-clear=""
          placeholder="金蝶状态"
          size="small"
          style="width: 118px"
          @change="onFilterChange"
        >
          <el-option v-for="(n, k) in ERP_STATUS_NAMES" :key="k" :value="k" :label="`${k} ${n}`" />
          <el-option value="CANCELLED" label="已作废" />
        </el-select>

        <el-select
          v-model="filter.bizState"
          clearable
          value-on-clear=""
          placeholder="业务进度"
          size="small"
          style="width: 132px"
          @change="onFilterChange"
        >
          <el-option value="UNBOUND" label="未绑完出库单" />
          <el-option value="UNALLOC" label="待核销退库单" />
          <el-option value="PENDING_RECEIVE" label="待确认实物" />
          <el-option value="RECON_CLOSED" label="对账已关账" />
          <el-option value="HAS_DIFF" label="对账有异常" />
        </el-select>

        <el-select
          v-model="filter.srcScope"
          clearable
          value-on-clear=""
          placeholder="源单归属"
          size="small"
          style="width: 112px"
          @change="onFilterChange"
        >
          <el-option value="MANAGED" label="在管源单" />
          <el-option value="HISTORY" label="历史源单" />
          <el-option value="NONE" label="无源单" />
        </el-select>

        <el-date-picker
          v-model="filter.period"
          type="month"
          value-format="YYYY-MM"
          clearable
          size="small"
          placeholder="单据月份"
          style="width: 128px"
          @change="onFilterChange"
        />

        <el-input
          v-model="filter.q"
          placeholder="搜单据号 / 金蝶类型 / 源单号 / 物料 / 备注"
          clearable
          size="small"
          style="width: 260px"
          @change="onFilterChange"
          @clear="onFilterChange"
        >
          <template #prefix><el-icon><Search /></el-icon></template>
        </el-input>

        <el-button v-if="hasActiveFilter" size="small" link type="primary" @click="resetFilters">重置</el-button>

        <el-button size="small" :loading="loading" @click="loadAll">
          <el-icon v-if="!loading"><Refresh /></el-icon>刷新
        </el-button>

        <span class="grow" />
        <span class="count-hint">
          共 <b>{{ pager.total }}</b> 张<template v-if="rows.length"> · 第 <b>{{ rangeStart }}</b>–<b>{{ rangeEnd }}</b> 条</template>
        </span>
      </div>
    </div>

    <!-- 单页签统一单据数据表（数据层独立上下/左右滑动 + 底部分页） -->
    <div class="table-card erp-table-card" v-loading="loading">
      <div class="erp-table-wrap">
        <el-table
          ref="tableRef"
          :data="rows"
          row-key="id"
          height="100%"
          style="width: 100%"
          scrollbar-always-on
          empty-text="当前筛选条件下暂无金蝶单据"
        >
          <el-table-column type="expand" width="46">
            <template #default="{ row }">
              <div class="expand-wrap">
                <div class="expand-title">
                  <span>单据明细（{{ row.lines.length }} 行）</span>
                  <span v-if="row.erp_modified_at" class="muted">金蝶修改时间：{{ row.erp_modified_at }}</span>
                </div>
                <el-table :data="row.lines" size="small" border>
                  <el-table-column prop="line_no" label="行号" width="60" align="center" />
                  <el-table-column label="物料编码" width="148">
                    <template #default="{ row: l }"><span class="mono">{{ l.material_code }}</span></template>
                  </el-table-column>
                  <el-table-column prop="material" label="物料名称" min-width="150" show-overflow-tooltip />
                  <el-table-column label="规格型号" min-width="155" show-overflow-tooltip>
                    <template #default="{ row: l }"><span class="muted">{{ l.spec || '—' }}</span></template>
                  </el-table-column>
                  <el-table-column label="数量" width="102" align="right">
                    <template #default="{ row: l }"><b class="num">{{ l.qty }}</b> {{ l.unit }}</template>
                  </el-table-column>
                  <el-table-column label="单价" width="90" align="right">
                    <template #default="{ row: l }"><span class="num">{{ l.unit_price ?? '—' }}</span></template>
                  </el-table-column>
                  <el-table-column label="项目号" width="115" show-overflow-tooltip>
                    <template #default="{ row: l }"><span class="mono">{{ l.project_code || '—' }}</span></template>
                  </el-table-column>

                  <!-- 领用单行关联 -->
                  <template v-if="row.doc_type === 'LL' || row.doc_type === 'AB'">
                    <el-table-column label="已绑领用行" min-width="140">
                      <template #default="{ row: l }">
                        <span v-if="l.bound_line" class="mono">{{ l.bound_line }}</span>
                        <span v-else class="muted">未绑定</span>
                      </template>
                    </el-table-column>
                    <el-table-column label="关联退库单" min-width="185">
                      <template #default="{ row: l }">
                        <div v-if="l.downstream_docs?.length" class="tag-group">
                          <el-button
                            v-for="d in l.downstream_docs"
                            :key="`${d.doc_id}-${d.line_no}`"
                            size="small"
                            link
                            type="primary"
                            class="mono"
                            @click="locateDoc(d.doc_no)"
                          >
                            {{ d.doc_no }}（退库 {{ d.qty }}）
                          </el-button>
                        </div>
                        <span v-else class="muted">—</span>
                      </template>
                    </el-table-column>
                  </template>

                  <!-- 退库单行关联 -->
                  <template v-else-if="row.doc_type === 'TL'">
                    <el-table-column label="源领料单" min-width="175">
                      <template #default="{ row: l }">
                        <div v-if="l.src_bill_no" class="cell-stack">
                          <div>
                            <el-button
                              v-if="l.src_doc_synced || l.src_scope === 'MANAGED'"
                              size="small"
                              link
                              type="primary"
                              class="mono"
                              @click="locateDoc(l.src_bill_no)"
                            >{{ l.src_bill_no }}</el-button>
                            <span v-else class="mono">{{ l.src_bill_no }}</span>
                            <span v-if="l.src_line_no" class="muted"> #{{ l.src_line_no }}</span>
                          </div>
                          <div class="tag-group" style="margin-top: 2px">
                            <el-tag v-if="l.src_scope === 'MANAGED'" size="small" type="success" effect="plain">在管源单</el-tag>
                            <el-tag v-else-if="l.src_scope === 'HISTORY'" size="small" type="info" effect="plain">
                              {{ l.in_history_baseline ? '历史基线' : '历史源单' }}
                            </el-tag>
                          </div>
                        </div>
                        <span v-else class="muted">—</span>
                      </template>
                    </el-table-column>
                    <el-table-column label="关联领用行" min-width="150">
                      <template #default="{ row: l }">
                        <div v-if="l.src_ledger_lines?.length" class="tag-group">
                          <router-link
                            v-for="ll in l.src_ledger_lines"
                            :key="ll.id"
                            :to="`/line/${ll.id}`"
                            class="mono"
                            style="color: var(--brand); font-size: 12px"
                          >{{ ll.code }}<span v-if="ll.holder" class="muted">({{ ll.holder }})</span></router-link>
                        </div>
                        <span v-else class="muted">—</span>
                      </template>
                    </el-table-column>
                    <el-table-column label="核销进度" width="110" align="right">
                      <template #default="{ row: l }">
                        <span class="num">{{ l.allocated_qty ?? 0 }} / {{ l.qty }}</span>
                      </template>
                    </el-table-column>
                  </template>
                </el-table>
              </div>
            </template>
          </el-table-column>

          <el-table-column label="单据号" width="205">
            <template #default="{ row }">
              <div class="doc-no-cell">
                <span class="mono">{{ row.no }}</span>
                <el-button link class="copy-ic-btn" title="复制单据号" @click.stop="doCopy(row.no)">
                  <el-icon><CopyDocument /></el-icon>
                </el-button>
              </div>
            </template>
          </el-table-column>

          <el-table-column label="单据类型" width="112">
            <template #default="{ row }">
              <el-tag size="small" effect="plain" :type="docTypeTag(row.doc_type)">
                {{ DOC_TYPES[row.doc_type] || row.doc_type }}
              </el-tag>
            </template>
          </el-table-column>

          <el-table-column label="金蝶单据类型" min-width="165" show-overflow-tooltip>
            <template #default="{ row }">{{ row.erp_bill_type || '—' }}</template>
          </el-table-column>

          <el-table-column prop="doc_date" label="单据日期" width="108" />

          <el-table-column label="明细" width="76" align="center">
            <template #default="{ row }"><span class="num">{{ row.lines.length }} 行</span></template>
          </el-table-column>

          <el-table-column label="金蝶状态" width="102">
            <template #default="{ row }">
              <el-tag v-if="row.erp_cancel_status === 'B'" type="danger" size="small">已作废</el-tag>
              <el-tag v-else-if="row.erp_doc_status" :type="erpStatusTag(row.erp_doc_status)" size="small">
                {{ row.erp_doc_status_name || row.erp_doc_status }}
              </el-tag>
              <span v-else class="muted">—</span>
            </template>
          </el-table-column>

          <!-- 统一上下游追溯列：点击后原地过滤定位，零页签跳转 -->
          <el-table-column label="上下游关联" min-width="195" show-overflow-tooltip>
            <template #default="{ row }">
              <template v-if="row.doc_type === 'LL' || row.doc_type === 'AB'">
                <el-button
                  v-if="row.downstream_count > 0"
                  size="small"
                  link
                  type="primary"
                  @click="locateDoc(row.no)"
                >关联 {{ row.downstream_count }} 张退库单</el-button>
                <span v-else class="muted">—</span>
              </template>
              <template v-else-if="row.doc_type === 'TL'">
                <div v-if="row.src_bill_nos?.length" class="cell-stack">
                  <div>
                    <el-button
                      v-if="row.src_doc_synced || row.src_scope === 'MANAGED' || row.src_scope === 'MIXED'"
                      size="small"
                      link
                      type="primary"
                      class="mono"
                      style="padding: 0; height: auto"
                      @click="locateDoc(row.src_bill_nos[0])"
                    >源 {{ row.src_bill_nos[0] }}</el-button>
                    <span v-else class="mono">源 {{ row.src_bill_nos[0] }}</span>
                    <span v-if="row.src_bill_nos.length > 1" class="muted"> 等{{ row.src_bill_nos.length }}单</span>
                  </div>
                  <div class="tag-group" style="margin-top: 2px">
                    <el-tag v-if="row.src_scope === 'MANAGED'" size="small" type="success" effect="plain">在管源单</el-tag>
                    <el-tag v-else-if="row.src_scope === 'HISTORY'" size="small" type="info" effect="plain">
                      {{ row.in_history_baseline ? '历史基线' : '历史源单' }}
                    </el-tag>
                    <el-tag v-else-if="row.src_scope === 'MIXED'" size="small" type="warning" effect="plain">混合源单</el-tag>
                  </div>
                </div>
                <span v-else class="muted">—</span>
              </template>
              <span v-else class="muted">—</span>
            </template>
          </el-table-column>

          <!-- 统一业务闭环进度列 -->
          <el-table-column label="业务进度" min-width="210">
            <template #default="{ row }">
              <div class="biz-tags">
                <!-- 领料单绑定进度 -->
                <template v-if="row.doc_type === 'LL' || row.doc_type === 'AB'">
                  <el-tag
                    v-if="isFullyBound(row)"
                    size="small"
                    type="success"
                    effect="plain"
                  >已绑齐 {{ row.bound_line_count }}/{{ row.lines.length }}</el-tag>
                  <el-tag
                    v-else
                    size="small"
                    :type="(row.bound_line_count || 0) > 0 ? 'warning' : 'info'"
                    effect="plain"
                  >已绑 {{ row.bound_line_count || 0 }}/{{ row.lines.length }}</el-tag>
                </template>

                <!-- 退库单核销与实物进度 -->
                <template v-else-if="row.doc_type === 'TL'">
                  <el-tag v-if="row.history_source_only" size="small" type="info" effect="plain">免核销</el-tag>
                  <el-tag
                    v-else-if="Number(row.unallocated_qty || 0) <= 0"
                    size="small"
                    type="success"
                    effect="plain"
                  >已核销</el-tag>
                  <el-tag
                    v-else
                    size="small"
                    :type="Number(row.allocated_qty || 0) > 0 ? 'warning' : 'primary'"
                    effect="plain"
                  >待核 {{ row.unallocated_qty }}</el-tag>

                  <el-tag v-if="row.received" size="small" type="success" effect="plain">已收实物</el-tag>
                  <el-tag v-else-if="row.erp_approved" size="small" type="warning" effect="plain">待收实物</el-tag>
                </template>

                <!-- 对账与关账状态 -->
                <el-tag v-if="row.recon_state === 'CLOSED'" size="small" type="success" effect="plain">已关账</el-tag>
                <el-tag v-else-if="row.recon_state === 'CONFIRMED'" size="small" type="primary" effect="plain">待财务关账</el-tag>
                <el-tag v-if="row.open_diff_count > 0" size="small" type="danger">
                  {{ row.recon_check_status_name || `异常 ${row.open_diff_count}` }}
                </el-tag>
              </div>
            </template>
          </el-table-column>

          <el-table-column label="来源" width="96">
            <template #default="{ row }">
              <el-tag v-if="row.source === 'API_REF'" size="small" type="info" effect="plain">源单补拉</el-tag>
              <span v-else class="muted">{{ SOURCE_NAMES[row.source] || row.source }}</span>
            </template>
          </el-table-column>

          <el-table-column label="金蝶修改时间" width="155">
            <template #default="{ row }"><span class="muted num">{{ row.erp_modified_at || '—' }}</span></template>
          </el-table-column>

          <el-table-column prop="remark" label="备注" min-width="220" show-overflow-tooltip>
            <template #default="{ row }">{{ row.remark || '—' }}</template>
          </el-table-column>

          <el-table-column label="操作" width="138" fixed="right" align="center">
            <template #default="{ row }">
              <div class="op-row">
                <el-button
                  v-if="(row.doc_type === 'LL' || row.doc_type === 'AB') && !isFullyBound(row) && hasPerm('issue:view')"
                  size="small"
                  link
                  type="primary"
                  @click="goWorkIssue(row)"
                >去配单</el-button>
                <el-button
                  v-else-if="row.doc_type === 'TL' && (!row.history_source_only && Number(row.unallocated_qty || 0) > 0 || (row.erp_approved && !row.received)) && hasPerm('disposal:view')"
                  size="small"
                  link
                  type="primary"
                  @click="goWorkDispose('return', row)"
                >去核销</el-button>
                <el-button
                  v-else-if="row.open_diff_count > 0 && hasPerm('recon:view')"
                  size="small"
                  link
                  type="danger"
                  @click="router.push({ path: '/recon', query: { q: row.no } })"
                >去对账</el-button>
                <el-button
                  v-else-if="row.recon_state && row.recon_state !== 'CLOSED' && hasPerm('recon:view')"
                  size="small"
                  link
                  type="primary"
                  @click="router.push({ path: '/recon', query: { q: row.no } })"
                >看对账</el-button>

                <el-dropdown
                  v-if="hasPerm('erp:manage') && row.source !== 'API' && row.source !== 'API_REF' && !row.period_closed"
                  trigger="click"
                  @command="cmd => changeErpStatus(row, cmd)"
                >
                  <el-button size="small" link type="info">改状态</el-button>
                  <template #dropdown>
                    <el-dropdown-menu>
                      <el-dropdown-item v-for="(n, k) in ERP_STATUS_NAMES" :key="k" :command="{ s: k, c: 'A' }">
                        {{ k }} {{ n }}（未作废）
                      </el-dropdown-item>
                      <el-dropdown-item divided :command="{ s: row.erp_doc_status || 'C', c: 'B' }">
                        标记已作废
                      </el-dropdown-item>
                    </el-dropdown-menu>
                  </template>
                </el-dropdown>

                <span
                  v-if="!(
                    ((row.doc_type === 'LL' || row.doc_type === 'AB') && !isFullyBound(row) && hasPerm('issue:view'))
                    || (row.doc_type === 'TL' && (!row.history_source_only && Number(row.unallocated_qty || 0) > 0 || (row.erp_approved && !row.received)) && hasPerm('disposal:view'))
                    || (row.open_diff_count > 0 && hasPerm('recon:view'))
                    || (row.recon_state && row.recon_state !== 'CLOSED' && hasPerm('recon:view'))
                    || (hasPerm('erp:manage') && row.source !== 'API' && row.source !== 'API_REF' && !row.period_closed)
                  )"
                  class="muted"
                >—</span>
              </div>
            </template>
          </el-table-column>
        </el-table>
      </div>

      <div class="pager-bar">
        <span class="pager-info">
          共 <b>{{ pager.total }}</b> 张单据<template v-if="rows.length">，当前展示第 <b>{{ rangeStart }}</b>–<b>{{ rangeEnd }}</b> 条</template>
        </span>
        <el-pagination
          :current-page="pager.page"
          :page-size="pager.pageSize"
          :page-sizes="PAGE_SIZE_OPTIONS"
          :total="pager.total"
          :disabled="loading"
          size="small"
          background
          layout="sizes, prev, pager, next, jumper"
          @size-change="onPageSizeChange"
          @current-change="onPageChange"
        />
      </div>
    </div>

    <!-- 弹窗 1：应急手工录入金蝶单据 -->
    <el-dialog v-model="dlg" title="手工录入金蝶单据（应急兜底）" width="760px" destroy-on-close>
      <el-form label-width="92px">
        <el-row :gutter="12">
          <el-col :span="12">
            <el-form-item label="单据号" required><el-input v-model="f.no" placeholder="如 QTCK / QTRK / JMDD" /></el-form-item>
          </el-col>
          <el-col :span="12">
            <el-form-item label="单据类型" required>
              <el-select v-model="f.doc_type" style="width: 100%">
                <el-option v-for="(n, k) in MANUAL_DOC_TYPES" :key="k" :value="k" :label="`${k} ${n}`" />
              </el-select>
            </el-form-item>
          </el-col>
          <el-col :span="12">
            <el-form-item label="单据日期">
              <el-date-picker v-model="f.doc_date" value-format="YYYY-MM-DD" style="width: 100%" />
            </el-form-item>
          </el-col>
          <el-col :span="12">
            <el-form-item label="金蝶状态">
              <el-select v-model="f.erp_doc_status" style="width: 100%">
                <el-option v-for="(n, k) in ERP_STATUS_NAMES" :key="k" :value="k" :label="`${k} ${n}`" />
              </el-select>
            </el-form-item>
          </el-col>
          <el-col :span="24">
            <el-form-item label="备注">
              <el-input
                v-model="f.remark"
                :placeholder="f.doc_type === 'LL' || f.doc_type === 'AB' ? '领料单请填中台申请号，如 REQ-20261102-0001' : '选填单据备注'"
              />
            </el-form-item>
          </el-col>
        </el-row>
        <el-table :data="f.lines" size="small" border>
          <el-table-column label="行" width="48" align="center">
            <template #default="{ $index }">{{ $index + 1 }}</template>
          </el-table-column>
          <el-table-column label="物料编码" min-width="150">
            <template #default="{ row }"><el-input v-model="row.material_code" size="small" /></template>
          </el-table-column>
          <el-table-column label="数量" width="110">
            <template #default="{ row }"><el-input v-model="row.qty" size="small" /></template>
          </el-table-column>
          <el-table-column label="单价" width="100">
            <template #default="{ row }"><el-input v-model="row.unit_price" size="small" /></template>
          </el-table-column>
          <el-table-column label="项目号" width="120">
            <template #default="{ row }"><el-input v-model="row.project_code" size="small" /></template>
          </el-table-column>
          <el-table-column v-if="f.doc_type === 'TL'" label="源出库单号" width="150">
            <template #default="{ row }"><el-input v-model="row.src_bill_no" size="small" placeholder="QTCK..." /></template>
          </el-table-column>
          <el-table-column width="54" align="center">
            <template #default="{ $index }">
              <el-button v-if="f.lines.length > 1" size="small" link type="danger" @click="f.lines.splice($index, 1)">删</el-button>
            </template>
          </el-table-column>
        </el-table>
        <el-button size="small" style="margin-top: 8px" @click="f.lines.push({ material_code: '', qty: '' })">
          <el-icon><Plus /></el-icon>加一行
        </el-button>
      </el-form>
      <template #footer>
        <el-button @click="dlg = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="save">保存</el-button>
      </template>
    </el-dialog>

    <!-- 弹窗 2：灵活同步金蝶单据（按时间范围 / 按单据号） -->
    <el-dialog v-model="syncDlg" title="灵活同步金蝶单据" width="540px" destroy-on-close>
      <el-tabs v-model="syncForm.mode" class="sync-tabs">
        <el-tab-pane label="按时间范围同步" name="range">
          <el-form label-width="88px" style="margin-top: 8px">
            <el-form-item label="快捷范围">
              <div class="preset-btns">
                <el-button size="small" @click="applyDatePreset('default_3m')">近 3 个月（默认）</el-button>
                <el-button size="small" @click="applyDatePreset('prev_month_to_now')">上个月至今</el-button>
                <el-button size="small" @click="applyDatePreset('prev_month')">上个月整月</el-button>
                <el-button size="small" @click="applyDatePreset('this_month')">本月</el-button>
                <el-button size="small" @click="applyDatePreset('last_6m')">近半年</el-button>
              </div>
            </el-form-item>
            <el-form-item label="日期区间" required>
              <el-date-picker
                v-model="syncForm.dateRange"
                type="daterange"
                value-format="YYYY-MM-DD"
                range-separator="至"
                start-placeholder="起始日期"
                end-placeholder="结束日期"
                style="width: 100%"
              />
            </el-form-item>
            <el-form-item label="时间依据">
              <el-radio-group v-model="syncForm.dateField" size="small">
                <el-radio-button value="FDate">单据日期（推荐）</el-radio-button>
                <el-radio-button value="FModifyDate">金蝶修改时间</el-radio-button>
              </el-radio-group>
            </el-form-item>
            <el-form-item label="单据范围">
              <el-radio-group v-model="syncForm.docScope" size="small">
                <el-radio-button value="ALL">全部（出库 + 入库）</el-radio-button>
                <el-radio-button value="OUT">仅其他出库单</el-radio-button>
                <el-radio-button value="IN">仅其他入库单</el-radio-button>
              </el-radio-group>
            </el-form-item>
          </el-form>
          <div class="muted sync-tip">
            同步所选时间范围内金蝶的全部单据（不限金蝶单据类型、审核状态与源单关系）；已有单据将自动更新为最新状态与明细，且不影响日常增量水位。
          </div>
        </el-tab-pane>

        <el-tab-pane label="按单据号同步" name="bill_nos">
          <el-form label-width="88px" style="margin-top: 8px">
            <el-form-item label="金蝶单号" required>
              <el-input
                v-model="syncForm.billNosText"
                type="textarea"
                :rows="4"
                placeholder="输入金蝶单号，如 QTCK-ADT-26110540、QTRK…&#10;支持一次输入多个单号，使用换行、空格或逗号分隔"
              />
            </el-form-item>
            <el-form-item label="单据范围">
              <el-radio-group v-model="syncForm.docScope" size="small">
                <el-radio-button value="ALL">自动识别（出库 / 入库）</el-radio-button>
                <el-radio-button value="OUT">仅查其他出库单</el-radio-button>
                <el-radio-button value="IN">仅查其他入库单</el-radio-button>
              </el-radio-group>
            </el-form-item>
          </el-form>
          <div class="muted sync-tip">
            自动识别其他出库单（LL）与其他入库单（TL），不限日期、金蝶单据类型与审核状态；中台已有同号单据时直接更新至最新，不报错。
          </div>
        </el-tab-pane>
      </el-tabs>

      <template #footer>
        <el-button @click="syncDlg = false">取消</el-button>
        <el-button
          type="primary"
          :loading="syncing"
          :disabled="syncForm.mode === 'bill_nos' ? !syncForm.billNosText.trim() : !(syncForm.dateRange?.length === 2)"
          @click="doFlexibleSync"
        >开始同步</el-button>
      </template>
    </el-dialog>

    <!-- 弹窗 3：自动同步设置 -->
    <el-dialog v-model="autoDlg" title="金蝶单据自动同步设置" width="460px">
      <el-form label-width="90px">
        <el-form-item label="自动同步"><el-switch v-model="auto.enabled" active-text="开启" inactive-text="关闭" /></el-form-item>
        <el-form-item label="同步间隔">
          <el-select v-model="auto.interval" :disabled="!auto.enabled" style="width: 100%">
            <el-option v-for="m in sync.auto?.options || []" :key="m" :value="m" :label="`每 ${intervalText(m)}`" />
          </el-select>
        </el-form-item>
      </el-form>
      <div class="muted">
        按上次同步（含手动同步）时间加间隔，在之后的第一次定时巡检（每 15 分钟一次）时增量拉取全部其他出库单与其他入库单；关闭后只能手动同步。首次同步默认拉 .env 里 K3_SYNC_START_DATE（不填则默认今天往前 3 个月）之后的单据，也可随时在页面顶部选时间重新同步。
      </div>
      <template #footer>
        <el-button @click="autoDlg = false">取消</el-button>
        <el-button type="primary" @click="saveAuto">保存</el-button>
      </template>
    </el-dialog>

    <!-- 弹窗 4：Excel 应急导入说明 -->
    <el-dialog v-model="tplDlg" title="Excel 应急导入模板说明" width="460px">
      <div style="font-size: 13px; line-height: 1.7">
        <div style="font-weight: 600; margin-bottom: 6px">列顺序（.xlsx 首个工作表，首行为表头）</div>
        <div class="tpl-cols">
          单据号 | 类型(LL/AB/TL) | 日期 | 金蝶已审核(是/否) | 备注 | 源出库单号 | 行号 | 物料编码 | 数量 | 单价 | 项目号
        </div>
        <div class="muted" style="margin-top: 8px">
          每行一条明细，同单据号自动合并；退库与报废统一按退库单（TL，其他入库单）导入，建议填写源出库单号以便自动单对单核对。
        </div>
      </div>
      <template #footer>
        <el-button @click="tplDlg = false">关闭</el-button>
        <el-button type="primary" @click="tplDlg = false; triggerImport()">选择 .xlsx 导入</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { computed, nextTick, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { api } from '../api'
import { hasPerm } from '../store'
import { DOC_TYPES, copyText, today } from '../utils'
import { useRefresh } from '../useRefresh'

const route = useRoute()
const router = useRouter()

const ERP_STATUS_NAMES = { Z: '暂存', A: '创建', B: '审核中', C: '已审核', D: '重新审核' }
const SOURCE_NAMES = { API: '金蝶同步', API_REF: '源单补拉', IMPORT: 'Excel导入', MANUAL: '手工录入' }
const MANUAL_DOC_TYPES = {
  LL: DOC_TYPES.LL,
  AB: DOC_TYPES.AB,
  TL: DOC_TYPES.TL
}
const TYPE_PILLS = [
  { code: '', label: '全部' },
  { code: 'LL', label: '领料出库' },
  { code: 'AB', label: 'A 转 B' },
  { code: 'TL', label: '退库单（其他入库）' }
]
const VALID_TYPES = new Set(['', 'LL', 'AB', 'TL'])

const DEFAULT_PAGE_SIZE = 500
const PAGE_SIZE_OPTIONS = [100, 200, 500, 1000]

const summary = reactive({
  total: 0,
  issue: 0,
  return: 0,
  by_type: { LL: 0, AB: 0, TL: 0 },
  bill_types: []
})

const filter = reactive({
  docType: VALID_TYPES.has(String(route.query.doc_type || '').toUpperCase()) ? String(route.query.doc_type || '').toUpperCase() : '',
  erpBillType: typeof route.query.erp_bill_type === 'string' ? route.query.erp_bill_type : '',
  erpStatus: '',
  bizState: typeof route.query.biz_state === 'string' ? route.query.biz_state.toUpperCase() : '',
  srcScope: '',
  period: typeof route.query.period === 'string' ? route.query.period : '',
  q: typeof route.query.q === 'string' ? route.query.q : ''
})

const pager = reactive({ page: 1, pageSize: DEFAULT_PAGE_SIZE, total: 0 })
const rows = ref([])
const loading = ref(false)
const tableRef = ref(null)
const importInputRef = ref(null)
let loadSeq = 0

watch(
  () => [route.query.q, route.query.doc_type, route.query.biz_state, route.query.period],
  ([rawQ, rawType, rawBiz, rawPeriod]) => {
    let changed = false
    if (typeof rawQ === 'string' && rawQ !== filter.q) {
      filter.q = rawQ
      changed = true
    }
    if (typeof rawType === 'string') {
      const nt = rawType.toUpperCase()
      if (VALID_TYPES.has(nt) && nt !== filter.docType) {
        filter.docType = nt
        changed = true
      }
    }
    if (typeof rawBiz === 'string' && rawBiz.toUpperCase() !== filter.bizState) {
      filter.bizState = rawBiz.toUpperCase()
      changed = true
    }
    if (typeof rawPeriod === 'string' && rawPeriod !== filter.period) {
      filter.period = rawPeriod
      changed = true
    }
    if (changed) onFilterChange()
  }
)

const rangeStart = computed(() => (rows.value.length ? (pager.page - 1) * pager.pageSize + 1 : 0))
const rangeEnd = computed(() => (rows.value.length ? rangeStart.value + rows.value.length - 1 : 0))
const hasActiveFilter = computed(() =>
  Boolean(filter.docType || filter.erpBillType || filter.erpStatus || filter.bizState || filter.srcScope || filter.period || filter.q.trim())
)

const dlg = ref(false)
const saving = ref(false)
const f = reactive({})

const syncDlg = ref(false)
const syncForm = reactive({
  mode: 'range',
  dateRange: [],
  dateField: 'FDate',
  docScope: 'ALL',
  billNosText: ''
})
const quickSyncRange = ref([])
const quickBillNo = ref('')

const SYNC_RANGE_SHORTCUTS = [
  {
    text: '近 3 个月（默认）',
    value: () => {
      const end = new Date()
      const start = new Date(end.getFullYear(), end.getMonth() - 3, end.getDate())
      return [start, end]
    }
  },
  {
    text: '上个月至今',
    value: () => {
      const end = new Date()
      const start = new Date(end.getFullYear(), end.getMonth() - 1, 1)
      return [start, end]
    }
  },
  {
    text: '上个月整月',
    value: () => {
      const now = new Date()
      return [new Date(now.getFullYear(), now.getMonth() - 1, 1), new Date(now.getFullYear(), now.getMonth(), 0)]
    }
  },
  {
    text: '本月',
    value: () => {
      const end = new Date()
      return [new Date(end.getFullYear(), end.getMonth(), 1), end]
    }
  },
  {
    text: '近半年',
    value: () => {
      const end = new Date()
      return [new Date(end.getFullYear(), end.getMonth() - 6, end.getDate()), end]
    }
  }
]

const tplDlg = ref(false)
const syncing = ref(false)
const sync = ref({ configured: false })
const autoDlg = ref(false)
const auto = reactive({ enabled: true, interval: 15 })

function pillCount(code) {
  if (!code) return summary.total
  return summary.by_type?.[code] ?? 0
}
function isFullyBound(row) {
  return (row.lines?.length || 0) > 0 && (row.bound_line_count || 0) >= row.lines.length
}
function erpStatusTag(code) {
  if (code === 'C') return 'success'
  if (code === 'B' || code === 'D') return 'warning'
  return 'info'
}
function docTypeTag(code) {
  if (code === 'LL') return 'primary'
  if (code === 'AB') return 'info'
  if (code === 'TL') return 'success'
  return 'info'
}
function intervalText(m) { return m % 60 ? `${m} 分钟` : `${m / 60} 小时` }
function scrollTableTop() { tableRef.value?.setScrollTop?.(0) }

async function loadSummary() {
  const s = await api.get('/api/erp/docs/summary')
  Object.assign(summary, s)
  if (s.by_type) summary.by_type = { LL: 0, AB: 0, TL: 0, ...s.by_type }
  summary.bill_types = Array.isArray(s.bill_types) ? s.bill_types : []
}
async function loadSync() {
  const st = await api.get('/api/erp/docs/sync/status')
  sync.value = st
  if (!quickSyncRange.value?.length) {
    const now = new Date()
    const from = st?.default_date_from || fmtIsoDate(new Date(now.getFullYear(), now.getMonth() - 3, now.getDate()))
    const to = st?.default_date_to || fmtIsoDate(now)
    quickSyncRange.value = [from, to]
  }
}

async function load() {
  const seq = ++loadSeq
  loading.value = true
  try {
    const params = new URLSearchParams()
    if (filter.docType) params.set('doc_type', filter.docType)
    if (filter.erpBillType) params.set('erp_bill_type', filter.erpBillType)
    if (filter.erpStatus) params.set('erp_doc_status', filter.erpStatus)
    if (filter.bizState) params.set('biz_state', filter.bizState)
    if (filter.srcScope) params.set('src_scope', filter.srcScope)
    if (filter.period) params.set('period', filter.period)
    if (filter.q.trim()) params.set('q', filter.q.trim())
    params.set('page', String(pager.page))
    params.set('page_size', String(pager.pageSize))

    const res = await api.get(`/api/erp/docs?${params.toString()}`)
    if (seq !== loadSeq) return
    const items = Array.isArray(res) ? res : (res.items || [])
    const total = Array.isArray(res) ? items.length : Number(res.total || 0)
    pager.total = total
    if (!items.length && total > 0 && pager.page > 1) {
      pager.page = Math.max(1, Math.ceil(total / pager.pageSize))
      return await load()
    }
    rows.value = items
    await nextTick()
    tableRef.value?.doLayout?.()
  } finally {
    if (seq === loadSeq) loading.value = false
  }
}

async function loadAll() {
  await Promise.all([load(), loadSummary(), loadSync()])
}

function selectDocType(code) {
  if (filter.docType === code) return
  filter.docType = code
  onFilterChange()
}

function onFilterChange() {
  pager.page = 1
  scrollTableTop()
  load()
}

function resetFilters() {
  filter.docType = ''
  filter.erpBillType = ''
  filter.erpStatus = ''
  filter.bizState = ''
  filter.srcScope = ''
  filter.period = ''
  filter.q = ''
  onFilterChange()
}

function locateDoc(keyword) {
  filter.docType = ''
  filter.erpBillType = ''
  filter.erpStatus = ''
  filter.bizState = ''
  filter.srcScope = ''
  filter.period = ''
  filter.q = keyword || ''
  onFilterChange()
}

function onPageChange(page) {
  if (pager.page === page) return
  pager.page = page
  scrollTableTop()
  load()
}

function onPageSizeChange(size) {
  pager.pageSize = size
  pager.page = 1
  scrollTableTop()
  load()
}

async function doCopy(val) {
  const ok = await copyText(val)
  ElMessage[ok ? 'success' : 'warning'](ok ? `已复制单据号：${val}` : '复制失败')
}

function goWorkIssue(row) {
  router.push({ path: '/warehouse', query: { tab: 'issue', view: 'unbound', q: row.no } })
}

function goWorkDispose(targetTab, row) {
  const needReceiveOnly = (row.history_source_only || Number(row.unallocated_qty || 0) <= 0) && row.erp_approved && !row.received
  router.push({
    path: '/warehouse',
    query: { tab: targetTab, doc: String(row.id), ...(needReceiveOnly ? { view: 'receive' } : {}) }
  })
}

function openAuto() {
  Object.assign(auto, { enabled: sync.value.auto.enabled, interval: sync.value.auto.interval })
  autoDlg.value = true
}
async function saveAuto() {
  sync.value = await api.put('/api/erp/docs/sync/settings', { enabled: auto.enabled, interval: auto.interval })
  ElMessage.success('已保存')
  autoDlg.value = false
}

function fmtIsoDate(d) {
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
}

function applyDatePreset(preset) {
  const now = new Date()
  const end = fmtIsoDate(now)
  if (preset === 'default_3m') {
    const from = sync.value?.default_date_from || fmtIsoDate(new Date(now.getFullYear(), now.getMonth() - 3, now.getDate()))
    syncForm.dateRange = [from, sync.value?.default_date_to || end]
  } else if (preset === 'prev_month_to_now') {
    syncForm.dateRange = [fmtIsoDate(new Date(now.getFullYear(), now.getMonth() - 1, 1)), end]
  } else if (preset === 'prev_month') {
    const start = new Date(now.getFullYear(), now.getMonth() - 1, 1)
    const lastDay = new Date(now.getFullYear(), now.getMonth(), 0)
    syncForm.dateRange = [fmtIsoDate(start), fmtIsoDate(lastDay)]
  } else if (preset === 'this_month') {
    syncForm.dateRange = [fmtIsoDate(new Date(now.getFullYear(), now.getMonth(), 1)), end]
  } else if (preset === 'last_6m') {
    syncForm.dateRange = [fmtIsoDate(new Date(now.getFullYear(), now.getMonth() - 6, now.getDate())), end]
  }
}

function onSyncCommand(cmd) {
  if (cmd === 'full') syncK3(true)
  else if (cmd === 'range') openSyncDlg('range')
  else if (cmd === 'bill_nos') openSyncDlg('bill_nos')
}

function openSyncDlg(mode = 'range') {
  syncForm.mode = mode
  syncForm.dateField = 'FDate'
  syncForm.docScope = 'ALL'
  syncForm.billNosText = ''
  if (quickSyncRange.value?.length === 2) {
    syncForm.dateRange = [...quickSyncRange.value]
  } else {
    applyDatePreset('default_3m')
  }
  syncDlg.value = true
}

async function syncK3(full) {
  if (full) {
    try {
      await ElMessageBox.confirm(
        `全量重同步会忽略增量水位，从金蝶重新拉取默认起始日期（${sync.value?.default_date_from || '近 3 个月'}）起至今的全部其他出库单与其他入库单，耗时较长。继续？`,
        '全量重同步',
        { type: 'warning' }
      )
    } catch { return }
  }
  syncing.value = true
  try {
    const r = await api.post(`/api/erp/docs/sync${full ? '?full=true' : ''}`)
    ElMessage[r.errors?.length ? 'warning' : 'success'](
      `金蝶单据：取回 ${r.fetched}（出库 ${r.out_fetched ?? r.fetched}${r.ref_out_fetched ? `，补拉源单 ${r.ref_out_fetched}` : ''}，入库 ${r.in_fetched ?? 0}），新增 ${r.created}，更新 ${r.updated}，自动生成领用行 ${r.auto_bound}${r.materials_created ? `，自动补齐物料 ${r.materials_created}` : ''}${r.errors?.length ? `，跳过 ${r.errors.length} 张（已派待办）` : ''}`
    )
    loadAll()
  } finally { syncing.value = false }
}

async function runFlexiblePayload(payload, locateOnSingleBill = false) {
  syncing.value = true
  try {
    const r = await api.post('/api/erp/docs/sync', payload)
    const nf = r.not_found?.length ? `，未查到 ${r.not_found.length} 张（${r.not_found.slice(0, 3).join('、')}${r.not_found.length > 3 ? '…' : ''}）` : ''
    const errPart = r.errors?.length && !nf ? `，异常 ${r.errors.length} 张` : ''
    ElMessage[r.errors?.length ? 'warning' : 'success'](
      `同步完成：取回 ${r.fetched}（出库 ${r.out_fetched ?? 0}，入库 ${r.in_fetched ?? 0}），新增 ${r.created}，更新 ${r.updated}${r.auto_bound ? `，自动绑定 ${r.auto_bound}` : ''}${r.materials_created ? `，补齐物料 ${r.materials_created}` : ''}${nf}${errPart}`
    )
    if (locateOnSingleBill && r.synced_nos?.length === 1) {
      locateDoc(r.synced_nos[0])
      await Promise.all([loadSummary(), loadSync()])
    } else {
      await loadAll()
    }
    return r
  } finally { syncing.value = false }
}

async function doQuickRangeSync() {
  if (!(quickSyncRange.value?.length === 2)) return
  await runFlexiblePayload({
    mode: 'range',
    date_from: quickSyncRange.value[0],
    date_to: quickSyncRange.value[1],
    date_field: 'FDate',
    doc_scope: 'ALL',
    all_types: true
  })
}

async function doQuickBillNoSync() {
  const txt = quickBillNo.value.trim()
  if (!txt) return
  await runFlexiblePayload({
    mode: 'bill_nos',
    bill_nos_text: txt,
    doc_scope: 'ALL',
    all_types: true
  }, true)
  quickBillNo.value = ''
}

async function doFlexibleSync() {
  const payload = syncForm.mode === 'bill_nos'
    ? {
        mode: 'bill_nos',
        bill_nos_text: syncForm.billNosText,
        doc_scope: syncForm.docScope,
        all_types: true
      }
    : {
        mode: 'range',
        date_from: syncForm.dateRange?.[0] || null,
        date_to: syncForm.dateRange?.[1] || null,
        date_field: syncForm.dateField,
        doc_scope: syncForm.docScope,
        all_types: true
      }
  await runFlexiblePayload(payload, syncForm.mode === 'bill_nos')
  syncDlg.value = false
}

function onMoreCommand(cmd) {
  if (cmd === 'new') openNew()
  else if (cmd === 'import') triggerImport()
  else if (cmd === 'tpl') tplDlg.value = true
}

function triggerImport() {
  if (importInputRef.value) {
    importInputRef.value.value = ''
    importInputRef.value.click()
  }
}

async function onImportFilePicked(e) {
  const file = e.target?.files?.[0]
  if (!file) return
  const r = await api.upload('/api/erp/docs/import', file)
  ElMessage.success(`已导入 ${r.count} 张单据`)
  loadAll()
}

function openNew() {
  const preset = MANUAL_DOC_TYPES[filter.docType] ? filter.docType : 'LL'
  Object.assign(f, {
    no: '',
    doc_type: preset,
    doc_date: today(),
    erp_doc_status: 'C',
    erp_cancel_status: 'A',
    remark: '',
    lines: [{ material_code: '', qty: '' }]
  })
  dlg.value = true
}

async function save() {
  saving.value = true
  try {
    const body = {
      ...f,
      lines: f.lines.filter(l => l.material_code).map((l, i) => ({
        line_no: i + 1,
        material_code: l.material_code,
        qty: +l.qty,
        unit_price: l.unit_price ? +l.unit_price : null,
        project_code: l.project_code || null,
        src_bill_no: f.doc_type === 'TL' ? (l.src_bill_no || null) : null
      }))
    }
    await api.post('/api/erp/docs', body)
    ElMessage.success('已保存')
    dlg.value = false
    loadAll()
  } finally { saving.value = false }
}

async function changeErpStatus(row, { s, c }) {
  await api.post(`/api/erp/docs/${row.id}/erp-status`, { erp_doc_status: s, erp_cancel_status: c })
  ElMessage.success('已更新金蝶状态')
  loadAll()
}

useRefresh(loadAll)
</script>

<style scoped>
.erp-docs-page {
  flex: 1;
  min-height: 0;
  min-width: 0;
  height: 100%;
  width: 100%;
  display: flex;
  flex-direction: column;
  overflow: hidden;
}
.erp-docs-page > .page-head {
  flex: none;
  margin-bottom: 10px;
}

.sync-bar {
  flex: none;
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 8px 14px;
  margin-bottom: 10px;
  background: #f5f9ff;
  border: 1px solid #dce8fa;
  border-radius: var(--radius);
  font-size: 12.5px;
}
.sync-bar-row {
  display: flex;
  align-items: center;
  gap: 8px 10px;
  flex-wrap: wrap;
}
.sync-quick-row {
  padding-top: 6px;
  border-top: 1px dashed #d5e4fa;
}
.sync-label { font-weight: 600; color: var(--ink); }
.sync-sub-label { font-weight: 600; color: var(--ink2); font-size: 12px; }
.sync-sep { width: 1px; height: 16px; background: #d5e4fa; margin: 0 2px; }
.sync-bar-row .grow { flex: 1; }

.filter-panel {
  flex: none;
  display: flex;
  flex-direction: column;
  gap: 8px;
  margin-bottom: 10px;
}
.type-pills {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}
.type-pill {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 4px 11px;
  border-radius: 999px;
  border: 1px solid var(--line);
  background: var(--surface);
  color: var(--ink2);
  font: inherit;
  font-size: 12.5px;
  font-weight: 500;
  cursor: pointer;
  transition: all 0.14s;
}
.type-pill:hover {
  border-color: #aac5f2;
  color: var(--ink);
}
.type-pill.on {
  background: var(--brand);
  border-color: var(--brand);
  color: #fff;
  font-weight: 600;
}
.pill-cnt {
  font-size: 11.5px;
  padding: 0 5px;
  border-radius: 8px;
  background: #eef2f7;
  color: var(--ink2);
}
.type-pill.on .pill-cnt {
  background: rgba(255, 255, 255, 0.22);
  color: #fff;
}

.filter-row {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.filter-row .grow { flex: 1; }

.erp-table-card {
  flex: 1;
  min-height: 0;
  min-width: 0;
  width: 100%;
  margin-bottom: 0;
  display: flex;
  flex-direction: column;
  overflow: hidden;
}
.erp-table-wrap {
  flex: 1;
  min-height: 0;
  min-width: 0;
  width: 100%;
  overflow: hidden;
}
.erp-table-wrap :deep(.el-scrollbar__bar.is-horizontal) { height: 8px; }
.erp-table-wrap :deep(.el-scrollbar__bar.is-vertical) { width: 8px; }
.erp-table-wrap :deep(.expand-wrap) { overflow-x: auto; }

.doc-no-cell {
  display: inline-flex;
  align-items: center;
  gap: 4px;
}
.copy-ic-btn {
  padding: 2px;
  color: var(--ink3);
  opacity: 0.45;
  transition: opacity 0.14s, color 0.14s;
}
.doc-no-cell:hover .copy-ic-btn {
  opacity: 1;
  color: var(--brand);
}

.biz-tags {
  display: flex;
  align-items: center;
  gap: 5px;
  flex-wrap: wrap;
}
.mini-muted {
  font-size: 12px;
  color: var(--ink3);
}
.op-row {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
}

.pager-bar {
  flex: none;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px 14px;
  flex-wrap: wrap;
  padding: 9px 14px;
  border-top: 1px solid var(--line);
  background: var(--surface);
}
.pager-info {
  font-size: 12.5px;
  color: var(--ink2);
  font-variant-numeric: tabular-nums;
}
.pager-info b { color: var(--ink); }

.tpl-cols {
  padding: 8px 10px;
  border-radius: 6px;
  background: var(--surface-sub);
  border: 1px solid var(--line-soft);
  font-size: 12px;
  color: var(--ink);
  line-height: 1.6;
}
.sync-tabs :deep(.el-tabs__header) {
  margin-bottom: 10px;
}
.preset-btns {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}
.sync-tip {
  font-size: 12px;
  line-height: 1.6;
  padding-left: 88px;
}
</style>
