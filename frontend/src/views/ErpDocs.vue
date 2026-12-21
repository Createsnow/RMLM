<template>
  <div class="erp-docs-page">
    <!-- 极简顶栏：唯一同步与应急补录入口 -->
    <header class="page-head">
      <div class="head-title">
        <h2>金蝶单据</h2>
        <span class="sub">{{ $t('erp.reconScope') }}</span>
      </div>

      <div class="head-actions">
        <template v-if="hasPerm('erp:manage')">
          <el-tooltip :disabled="sync.configured" content="未配置金蝶接口，请先配置或使用应急补录" placement="bottom">
            <span class="sync-dd-wrap">
              <el-dropdown
                split-button
                size="small"
                type="primary"
                :disabled="!sync.configured || syncing"
                @click="syncK3(false)"
                @command="onSyncCommand"
              >
                {{ syncing ? '同步中…' : '同步金蝶单据' }}
                <template #dropdown>
                  <el-dropdown-menu>
                    <el-dropdown-item command="full">全量重同步（忽略增量水位，近 3 个月）</el-dropdown-item>
                  </el-dropdown-menu>
                </template>
              </el-dropdown>
            </span>
          </el-tooltip>

          <el-button v-if="sync.configured" size="small" :disabled="syncing" @click="openSyncDlg('range')">
            <el-icon><Download /></el-icon>按时间 / 单号同步
          </el-button>

          <el-dropdown trigger="click" placement="bottom-end" @command="onMoreCommand">
            <el-button size="small">
              应急补录<el-icon class="el-icon--right"><ArrowDown /></el-icon>
            </el-button>
            <template #dropdown>
              <el-dropdown-menu>
                <el-dropdown-item command="new">手工录入单据</el-dropdown-item>
                <el-dropdown-item command="import">Excel 导入（.xlsx）</el-dropdown-item>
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
        </template>

        <el-tooltip content="刷新" placement="bottom">
          <el-button size="small" :loading="loading" @click="loadAll">
            <el-icon v-if="!loading"><Refresh /></el-icon>
          </el-button>
        </el-tooltip>
      </div>
    </header>

    <!-- 精简单行自动同步状态条 -->
    <div v-if="sync.configured && hasPerm('erp:manage')" class="sync-bar erp-sync-bar">
      <span class="sync-label">金蝶自动同步</span>
      <el-tag v-if="!sync.scheduler" type="danger" size="small">定时任务未启动（RMLM_SCHEDULER=0）</el-tag>
      <el-tag v-else-if="sync.auto?.enabled" type="success" size="small">每 {{ intervalText(sync.auto.interval) }}</el-tag>
      <el-tag v-else type="info" size="small">已关闭</el-tag>
      <span class="muted">最近同步：{{ sync.last_run_at || '尚未同步' }}</span>
      <span v-if="sync.scheduler && sync.auto?.next_run_at" class="muted">下次约：{{ sync.auto.next_run_at }}</span>
      <span v-if="!sync.last_run_at && sync.start_date" class="muted">首次起点：{{ sync.start_date }}</span>
      <span class="grow" />
      <el-button v-if="hasPerm('sys:sync_settings')" size="small" @click="openAuto">自动同步设置</el-button>
    </div>

    <!-- 统一单行筛选栏：方向胶囊 + 联动条件筛选（不显示无数据的多余页签/筛选项） -->
    <div class="filter-bar erp-filter-bar">
      <div class="type-pills" role="tablist" aria-label="单据方向筛选">
        <button
          v-for="pill in visibleTypePills"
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

      <span class="bar-sep" aria-hidden="true" />

      <el-select
        v-if="availableBillTypes.length"
        v-model="filter.erpBillType"
        clearable
        filterable
        value-on-clear=""
        placeholder="金蝶单据类型"
        size="small"
        style="width: 168px"
        @change="onFilterChange"
      >
        <el-option v-for="bt in availableBillTypes" :key="bt" :value="bt" :label="bt" />
      </el-select>

      <el-select
        v-model="filter.erpStatus"
        clearable
        value-on-clear=""
        placeholder="金蝶状态"
        size="small"
        style="width: 112px"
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
        style="width: 128px"
        @change="onFilterChange"
      >
        <el-option v-for="opt in availableBizStates" :key="opt.value" :value="opt.value" :label="opt.label" />
      </el-select>

      <el-select
        v-if="filter.docType === 'TL'"
        v-model="filter.srcScope"
        clearable
        value-on-clear=""
        placeholder="源单归属"
        size="small"
        style="width: 108px"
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
        style="width: 122px"
        @change="onFilterChange"
      />

      <el-input
        v-model="filter.q"
        placeholder="搜单据号 / 源单号 / 物料 / 备注"
        clearable
        size="small"
        style="width: 235px"
        @input="filter.exact = false"
        @change="onFilterChange"
      >
        <template #prefix>
          <span v-if="filter.exact">单号</span>
          <el-icon v-else><Search /></el-icon>
        </template>
      </el-input>

      <el-tag v-if="filter.docId" size="small" closable @close="resetFilters">待办单据</el-tag>
      <el-button v-if="hasActiveFilter" size="small" link type="primary" @click="resetFilters">重置</el-button>
    </div>

    <!-- 单据总表（数据层独立上下/左右滑动 + 底部分页） -->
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
          <el-table-column type="expand" width="44">
            <template #default="{ row }">
              <div class="expand-wrap">
                <div class="expand-title">
                  <span>单据明细（{{ row.lines.length }} 行）</span>
                  <span class="muted">来源：{{ SOURCE_NAMES[row.source] || row.source }}</span>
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

                  <!-- 出库单行关联 -->
                  <template v-if="row.doc_type === 'LL' || row.doc_type === 'AB'">
                    <el-table-column label="已绑领用行" min-width="184">
                      <template #default="{ row: l }">
                        <template v-if="l.bound_lines?.length">
                          <div v-for="line in l.bound_lines" :key="line.id" class="tag-group">
                            <router-link :to="`/line/${line.id}`" class="mono">{{ line.code }}</router-link>
                            <router-link v-if="line.requisition_id" :to="`/req/${line.requisition_id}`">申请详情</router-link>
                          </div>
                        </template>
                        <span v-else-if="l.bound_line" class="mono">{{ l.bound_line }}</span>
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

                  <!-- 入库单行关联 -->
                  <template v-else-if="row.doc_type === 'TL'">
                    <el-table-column label="源出库单" min-width="175">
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

          <el-table-column label="单据号" width="215">
            <template #default="{ row }">
              <div class="cell-stack">
                <div class="doc-no-cell">
                  <span class="mono">{{ row.no }}</span>
                  <el-button link class="copy-ic-btn" title="复制单据号" @click.stop="doCopy(row.no)">
                    <el-icon><CopyDocument /></el-icon>
                  </el-button>
                </div>
                <div v-if="row.source && row.source !== 'API'" class="src-badge-row">
                  <el-tag size="small" type="info" effect="plain">
                    {{ SOURCE_BADGES[row.source] || SOURCE_NAMES[row.source] || row.source }}
                  </el-tag>
                </div>
              </div>
            </template>
          </el-table-column>

          <!-- 合并方向标签与金蝶单据类型，避免两列重复 -->
          <el-table-column label="单据类型" min-width="195">
            <template #default="{ row }">
              <div class="type-cell">
                <el-tag size="small" effect="plain" :type="docTypeTag(row.doc_type)">
                  {{ DOC_DIR_SHORT[row.doc_type] || row.doc_type }}
                </el-tag>
                <span
                  class="type-name"
                  :title="row.erp_bill_type || DOC_TYPE_FALLBACK[row.doc_type] || row.doc_type"
                >{{ row.erp_bill_type || DOC_TYPE_FALLBACK[row.doc_type] || row.doc_type }}</span>
              </div>
            </template>
          </el-table-column>

          <el-table-column label="单据日期" width="106">
            <template #default="{ row }">
              <span class="num" :title="row.erp_modified_at ? `金蝶修改时间：${row.erp_modified_at}` : undefined">
                {{ row.doc_date }}
              </span>
            </template>
          </el-table-column>

          <el-table-column label="明细" width="70" align="center">
            <template #default="{ row }"><span class="num">{{ row.lines.length }} 行</span></template>
          </el-table-column>

          <el-table-column label="金蝶状态" width="94">
            <template #default="{ row }">
              <el-tag v-if="row.erp_cancel_status === 'B'" type="danger" size="small">已作废</el-tag>
              <el-tag v-else-if="row.erp_doc_status" :type="erpStatusTag(row.erp_doc_status)" size="small">
                {{ row.erp_doc_status_name || row.erp_doc_status }}
              </el-tag>
              <span v-else class="muted">—</span>
            </template>
          </el-table-column>

          <!-- 上下游追溯列：点击后原地过滤定位 -->
          <el-table-column label="上下游关联" min-width="185" show-overflow-tooltip>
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

          <!-- 业务闭环进度列 -->
          <el-table-column label="业务进度" min-width="200">
            <template #default="{ row }">
              <div class="biz-tags">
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
                  <el-tag v-if="row.recon_in_scope === false" type="info" size="small" effect="plain">
                    {{ $t('erp.outsideRecon') }}
                  </el-tag>
                </template>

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

                <el-tag v-if="row.recon_state === 'CLOSED'" size="small" type="success" effect="plain">已关账</el-tag>
                <el-tag v-else-if="row.recon_state === 'CONFIRMED'" size="small" type="primary" effect="plain">待财务关账</el-tag>
                <el-tag v-if="row.open_diff_count > 0" size="small" type="danger">
                  {{ row.recon_check_status_name || `异常 ${row.open_diff_count}` }}
                </el-tag>
              </div>
            </template>
          </el-table-column>

          <el-table-column prop="remark" label="备注" min-width="200" show-overflow-tooltip>
            <template #default="{ row }">{{ row.remark || '—' }}</template>
          </el-table-column>

          <el-table-column label="操作" width="128" fixed="right" align="center">
            <template #default="{ row }">
              <div class="op-row">
                <el-button
                  v-if="rowAction(row)"
                  size="small"
                  link
                  :type="rowAction(row).type"
                  @click="rowAction(row).run()"
                >{{ rowAction(row).label }}</el-button>

                <el-dropdown
                  v-if="canEditStatus(row)"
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

                <span v-if="!rowAction(row) && !canEditStatus(row)" class="muted">—</span>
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
            <el-form-item label="单据号" required><el-input v-model="f.no" placeholder="如 QTCK / QTRK" /></el-form-item>
          </el-col>
          <el-col :span="12">
            <el-form-item label="单据类型" required>
              <el-select v-model="f.doc_type" style="width: 100%">
                <el-option v-for="opt in MANUAL_DOC_OPTIONS" :key="opt.value" :value="opt.value" :label="opt.label" />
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
                :placeholder="f.doc_type === 'LL' || f.doc_type === 'AB' ? '出库单请填中台申请号，如 REQ-20261102-0001' : '选填单据备注'"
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

    <!-- 弹窗 2：按时间 / 单号同步金蝶单据（单一简洁表单，无重复页签） -->
    <el-dialog v-model="syncDlg" title="按时间 / 单号同步金蝶单据" width="520px" destroy-on-close>
      <el-form label-width="84px">
        <el-form-item label="同步方式">
          <el-radio-group v-model="syncForm.mode" size="small">
            <el-radio-button value="range">按时间范围</el-radio-button>
            <el-radio-button value="bill_nos">按单据号</el-radio-button>
          </el-radio-group>
        </el-form-item>

        <template v-if="syncForm.mode === 'range'">
          <el-form-item label="日期区间" required>
            <el-date-picker
              v-model="syncForm.dateRange"
              type="daterange"
              value-format="YYYY-MM-DD"
              :shortcuts="SYNC_RANGE_SHORTCUTS"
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
        </template>

        <template v-else>
          <el-form-item label="金蝶单号" required>
            <el-input
              v-model="syncForm.billNosText"
              type="textarea"
              :rows="3"
              placeholder="如 QTCK-ADT-26110540、QTRK…&#10;支持多单号，用换行、空格或逗号分隔"
            />
          </el-form-item>
        </template>

        <el-form-item label="单据范围">
          <el-radio-group v-model="syncForm.docScope" size="small">
            <el-radio-button value="ALL">{{ syncForm.mode === 'bill_nos' ? '自动识别' : '全部（出库 + 入库）' }}</el-radio-button>
            <el-radio-button value="OUT">仅其他出库单</el-radio-button>
            <el-radio-button value="IN">仅其他入库单</el-radio-button>
          </el-radio-group>
        </el-form-item>
      </el-form>

      <div class="muted sync-tip">
        <template v-if="syncForm.mode === 'range'">
          拉取所选区间内的全部金蝶单据（不限金蝶单据类型与审核状态）；已有单据自动更新，不影响日常增量水位。
        </template>
        <template v-else>
          按单号精确拉取并自动识别其他出库单 / 其他入库单（不限日期、类型与审核状态）；已有同号单据直接更新。
        </template>
      </div>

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
      <div class="muted" style="line-height: 1.65">
        按上次同步时间加间隔，在之后的定时巡检（每 15 分钟一次）时增量拉取其他出库单与其他入库单；关闭后仅手动同步。首次默认拉取近 3 个月（或 K3_SYNC_START_DATE 之后）的单据。
      </div>
      <template #footer>
        <el-button @click="autoDlg = false">取消</el-button>
        <el-button type="primary" @click="saveAuto">保存</el-button>
      </template>
    </el-dialog>

    <!-- 弹窗 4：Excel 应急导入（列说明与文件上传合一） -->
    <el-dialog v-model="importDlg" title="Excel 应急导入（.xlsx）" width="480px">
      <div style="font-size: 13px; line-height: 1.7">
        <div style="font-weight: 600; margin-bottom: 6px">列顺序（首个工作表，首行为表头）</div>
        <div class="tpl-cols">
          单据号 | 类型(LL/AB/TL) | 日期 | 金蝶已审核(是/否) | 备注 | 源出库单号 | 行号 | 物料编码 | 数量 | 单价 | 项目号
        </div>
        <div class="muted" style="margin-top: 8px">
          每行一条明细，同单据号自动合并；退库与报废统一按其他入库单（TL）导入，建议填写源出库单号以便自动单对单核对。
        </div>
      </div>
      <template #footer>
        <el-button @click="importDlg = false">取消</el-button>
        <el-button type="primary" :loading="importing" @click="triggerImport">选择 .xlsx 导入</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { computed, nextTick, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { businessId } from '../todoLink'
import { ElMessage, ElMessageBox } from 'element-plus'
import { api } from '../api'
import { hasPerm } from '../store'
import { copyText, today } from '../utils'
import { useRefresh } from '../useRefresh'

const route = useRoute()
const router = useRouter()

const ERP_STATUS_NAMES = { Z: '暂存', A: '创建', B: '审核中', C: '已审核', D: '重新审核' }
const SOURCE_NAMES = { API: '金蝶同步', API_REF: '源单补拉', IMPORT: 'Excel导入', MANUAL: '手工录入' }
const SOURCE_BADGES = { API_REF: '源单补拉', IMPORT: '导入', MANUAL: '手工' }
const DOC_DIR_SHORT = { LL: '出库', TL: '入库', AB: 'A转B' }
const DOC_TYPE_FALLBACK = { LL: '其他出库单', TL: '其他入库单', AB: 'A 转 B 单' }
const MANUAL_DOC_OPTIONS = [
  { value: 'LL', label: 'LL 其他出库单（领料）' },
  { value: 'TL', label: 'TL 其他入库单（退库 / 报废）' },
  { value: 'AB', label: 'AB A 转 B 单' }
]
const ALL_BIZ_STATES = [
  { value: 'UNBOUND', label: '未绑完出库单', types: ['LL', 'AB'] },
  { value: 'UNALLOC', label: '待核销退库单', types: ['TL'] },
  { value: 'PENDING_RECEIVE', label: '待确认实物', types: ['TL'] },
  { value: 'RECON_CLOSED', label: '对账已关账', types: ['LL', 'AB'] },
  { value: 'HAS_DIFF', label: '对账有异常', types: ['LL', 'AB'] }
]
const VALID_TYPES = new Set(['', 'LL', 'AB', 'TL'])

const DEFAULT_PAGE_SIZE = 500
const PAGE_SIZE_OPTIONS = [100, 200, 500, 1000]

const summary = reactive({
  total: 0,
  issue: 0,
  return: 0,
  by_type: { LL: 0, AB: 0, TL: 0 },
  bill_types: [],
  bill_types_by_type: { LL: [], AB: [], TL: [] }
})

function filtersFromQuery(query) {
  const docType = String(query.doc_type || '').toUpperCase()
  const q = typeof query.q === 'string' ? query.q.trim() : ''
  return {
    docId: businessId(query.doc),
    docType: VALID_TYPES.has(docType) ? docType : '',
    erpBillType: typeof query.erp_bill_type === 'string' ? query.erp_bill_type : '',
    erpStatus: '',
    bizState: typeof query.biz_state === 'string' ? query.biz_state.toUpperCase() : '',
    srcScope: '',
    period: typeof query.period === 'string' ? query.period : '',
    exact: !!q && query.exact === '1',
    q
  }
}
const filter = reactive(filtersFromQuery(route.query))

const pager = reactive({ page: 1, pageSize: DEFAULT_PAGE_SIZE, total: 0 })
const rows = ref([])
const loading = ref(false)
const tableRef = ref(null)
const importInputRef = ref(null)
let loadSeq = 0

// 方向胶囊：常态仅展示「全部 / 其他出库单 / 其他入库单」，仅当存在历史手工 AB 单据时才动态展示「A 转 B」
const visibleTypePills = computed(() => {
  const pills = [
    { code: '', label: '全部' },
    { code: 'LL', label: '其他出库单' },
    { code: 'TL', label: '其他入库单' }
  ]
  if ((summary.by_type?.AB || 0) > 0 || filter.docType === 'AB') {
    pills.push({ code: 'AB', label: 'A 转 B' })
  }
  return pills
})

// 按当前方向联动可筛选的金蝶单据类型
const availableBillTypes = computed(() => {
  if (filter.docType && Array.isArray(summary.bill_types_by_type?.[filter.docType])) {
    return summary.bill_types_by_type[filter.docType]
  }
  return summary.bill_types || []
})

// 按当前方向联动业务进度选项（出库不显示退库核销项，入库不显示未绑出库项）
const availableBizStates = computed(() => {
  if (!filter.docType) return ALL_BIZ_STATES
  return ALL_BIZ_STATES.filter(o => o.types.includes(filter.docType))
})

watch(() => route.fullPath, () => {
  if (route.path !== '/erp' || !Object.keys(route.query).length) return
  const next = filtersFromQuery(route.query)
  if (Object.keys(next).some(key => filter[key] !== next[key])) {
    Object.assign(filter, next)
    reloadFirstPage()
  }
})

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

const SYNC_RANGE_SHORTCUTS = [
  {
    text: '近 3 个月（默认）',
    value: () => {
      const end = new Date()
      return [new Date(end.getFullYear(), end.getMonth() - 3, end.getDate()), end]
    }
  },
  {
    text: '上个月至今',
    value: () => {
      const end = new Date()
      return [new Date(end.getFullYear(), end.getMonth() - 1, 1), end]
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

const importDlg = ref(false)
const importing = ref(false)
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
function canEditStatus(row) {
  return hasPerm('erp:manage') && row.source !== 'API' && row.source !== 'API_REF' && !row.period_closed
}
function rowAction(row) {
  if (['LL', 'AB'].includes(row.doc_type) && !row.period_closed && hasPerm('issue:view') &&
      row.erp_cancel_status !== 'B' && row.lines.some(line => !line.bound_line && Number(line.qty) > 0)) {
    return { label: '去配单', type: 'primary', run: () => goWorkIssue(row) }
  }
  if (row.doc_type === 'TL' && row.erp_approved && hasPerm('disposal:view')) {
    const needAlloc = !row.history_source_only && Number(row.unallocated_qty || 0) > 0
    if (needAlloc) {
      return { label: '去核销', type: 'primary', run: () => goWorkDispose('return', row) }
    }
    if (!row.received) {
      return { label: '确认实物', type: 'primary', run: () => goWorkDispose('receive', row) }
    }
  }
  if (row.open_diff_count > 0 && hasPerm('recon:view')) {
    return { label: '去对账', type: 'danger', run: () => router.push({ path: '/recon', query: { q: row.no } }) }
  }
  if (row.recon_state && row.recon_state !== 'CLOSED' && hasPerm('recon:view')) {
    return { label: '看对账', type: 'primary', run: () => router.push({ path: '/recon', query: { q: row.no } }) }
  }
  return null
}
function erpStatusTag(code) {
  if (code === 'C') return 'success'
  if (code === 'B' || code === 'D') return 'warning'
  return 'info'
}
function docTypeTag(code) {
  if (code === 'LL') return 'primary'
  if (code === 'TL') return 'success'
  return 'info'
}
function intervalText(m) { return m % 60 ? `${m} 分钟` : `${m / 60} 小时` }
function scrollTableTop() { tableRef.value?.setScrollTop?.(0) }
function fmtIsoDate(d) {
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
}

async function loadSummary() {
  const s = await api.get('/api/erp/docs/summary')
  Object.assign(summary, s)
  summary.by_type = { LL: 0, AB: 0, TL: 0, ...(s.by_type || {}) }
  summary.bill_types = Array.isArray(s.bill_types) ? s.bill_types : []
  summary.bill_types_by_type = {
    LL: [],
    AB: [],
    TL: [],
    ...(s.bill_types_by_type || {})
  }
}
async function loadSync() {
  sync.value = await api.get('/api/erp/docs/sync/status')
}

async function load() {
  const seq = ++loadSeq
  loading.value = true
  try {
    const params = new URLSearchParams()
    if (filter.docId) params.set('doc_id', filter.docId)
    if (filter.docType) params.set('doc_type', filter.docType)
    if (filter.erpBillType) params.set('erp_bill_type', filter.erpBillType)
    if (filter.erpStatus) params.set('erp_doc_status', filter.erpStatus)
    if (filter.bizState) params.set('biz_state', filter.bizState)
    if (filter.srcScope) params.set('src_scope', filter.srcScope)
    if (filter.period) params.set('period', filter.period)
    if (filter.q.trim()) params.set(filter.exact ? 'exact_no' : 'q', filter.q.trim())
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
    if ((filter.exact || filter.docId) && items.length === 1) tableRef.value?.toggleRowExpansion(rows.value[0], true)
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
  if (code !== 'TL') filter.srcScope = ''
  if (filter.erpBillType && !availableBillTypes.value.includes(filter.erpBillType)) {
    filter.erpBillType = ''
  }
  if (filter.bizState && !availableBizStates.value.some(o => o.value === filter.bizState)) {
    filter.bizState = ''
  }
  onFilterChange()
}

function onFilterChange() {
  filter.docId = null
  reloadFirstPage()
}

function reloadFirstPage() {
  pager.page = 1
  scrollTableTop()
  load()
}

function resetFilters() {
  locateDoc('')
}

function locateDoc(keyword) {
  Object.assign(filter, filtersFromQuery({ q: keyword }))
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
  router.push({ path: '/issue', query: { view: 'unbound', q: row.no } })
}

function goWorkDispose(targetTab, row) {
  const query = { doc: String(row.id) }
  if (targetTab === 'receive') query.view = 'receive'
  router.push({ path: '/returns', query })
}

function openAuto() {
  Object.assign(auto, {
    enabled: sync.value.auto?.enabled ?? true,
    interval: sync.value.auto?.interval ?? 15
  })
  autoDlg.value = true
}
async function saveAuto() {
  sync.value = await api.put('/api/erp/docs/sync/settings', { enabled: auto.enabled, interval: auto.interval })
  ElMessage.success('已保存')
  autoDlg.value = false
}

function defaultSyncDateRange() {
  const now = new Date()
  const from = sync.value?.default_date_from || fmtIsoDate(new Date(now.getFullYear(), now.getMonth() - 3, now.getDate()))
  const to = sync.value?.default_date_to || fmtIsoDate(now)
  return [from, to]
}

function onSyncCommand(cmd) {
  if (cmd === 'full') syncK3(true)
}

function openSyncDlg(mode = 'range') {
  syncForm.mode = mode
  syncForm.dateField = 'FDate'
  syncForm.docScope = 'ALL'
  syncForm.billNosText = ''
  syncForm.dateRange = defaultSyncDateRange()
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
  syncing.value = true
  try {
    const r = await api.post('/api/erp/docs/sync', payload)
    const nf = r.not_found?.length ? `，未查到 ${r.not_found.length} 张（${r.not_found.slice(0, 3).join('、')}${r.not_found.length > 3 ? '…' : ''}）` : ''
    const errPart = r.errors?.length && !nf ? `，异常 ${r.errors.length} 张` : ''
    ElMessage[r.errors?.length ? 'warning' : 'success'](
      `同步完成：取回 ${r.fetched}（出库 ${r.out_fetched ?? 0}，入库 ${r.in_fetched ?? 0}），新增 ${r.created}，更新 ${r.updated}${r.auto_bound ? `，自动绑定 ${r.auto_bound}` : ''}${r.materials_created ? `，补齐物料 ${r.materials_created}` : ''}${nf}${errPart}`
    )
    syncDlg.value = false
    if (syncForm.mode === 'bill_nos' && r.synced_nos?.length === 1) {
      locateDoc(r.synced_nos[0])
      await Promise.all([loadSummary(), loadSync()])
    } else {
      await loadAll()
    }
  } finally { syncing.value = false }
}

function onMoreCommand(cmd) {
  if (cmd === 'new') openNew()
  else if (cmd === 'import') importDlg.value = true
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
  importing.value = true
  try {
    const r = await api.upload('/api/erp/docs/import', file)
    ElMessage.success(`已导入 ${r.count} 张单据`)
    importDlg.value = false
    loadAll()
  } finally { importing.value = false }
}

function openNew() {
  const preset = MANUAL_DOC_OPTIONS.some(o => o.value === filter.docType) ? filter.docType : 'LL'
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
.sync-dd-wrap {
  display: inline-flex;
}

.erp-sync-bar {
  flex: none;
  padding: 7px 14px;
  margin-bottom: 10px;
  background: #f5f9ff;
  border-color: #dce8fa;
}
.sync-label { font-weight: 600; color: var(--ink); }

.erp-filter-bar {
  flex: none;
  padding: 8px 12px;
  gap: 8px;
  margin-bottom: 10px;
}
.type-pills {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  flex-wrap: wrap;
}
.type-pill {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 4px 10px;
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
.bar-sep {
  width: 1px;
  height: 18px;
  background: var(--line);
  margin: 0 2px;
}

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
.src-badge-row {
  margin-top: 2px;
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

.type-cell {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
  max-width: 100%;
}
.type-name {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.biz-tags {
  display: flex;
  align-items: center;
  gap: 5px;
  flex-wrap: wrap;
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
.sync-tip {
  font-size: 12px;
  line-height: 1.6;
  padding-left: 84px;
}
</style>
