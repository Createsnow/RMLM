"""金蝶云星空 WebAPI 只读客户端，以及 ErpReader 的金蝶实现。

只用三个服务：
- LoginByAppSecret：第三方应用登录，返回会话 cookie（kdservice-sessionid）；
- ExecuteBillQuery：按字段批量查询，每页最多 2000 行；
- View：按编码或内码查一张完整单据 / 档案。

本模块只读，不调用任何保存、提交、审核类服务。连接参数全部来自环境变量（见 config.py），
密钥不得写进代码或仓库。
"""
from __future__ import annotations

import asyncio
from collections.abc import Callable
import json
import logging
import uuid
from datetime import datetime

import httpx

from ..core.config import settings

log = logging.getLogger("rmlm.k3")

LOGIN_SVC = "Kingdee.BOS.WebApi.ServicesStub.AuthService.LoginByAppSecret.common.kdsvc"
VIEW_SVC = "Kingdee.BOS.WebApi.ServicesStub.DynamicFormService.View.common.kdsvc"
QUERY_SVC = "Kingdee.BOS.WebApi.ServicesStub.DynamicFormService.ExecuteBillQuery.common.kdsvc"
PAGE_MAX = 2000

# 物料档案 BD_MATERIAL 的查询字段（顺序即返回列顺序）
MATERIAL_FIELDS = (
    "FMaterialId",            # 内码
    "FNumber",                # 编码
    "FName",                  # 名称
    "FSpecification",         # 规格型号
    "FBaseUnitId.FName",      # 基本单位
    "FMaterialGroup.FName",   # 物料分组
    "FDocumentStatus",        # 数据状态：C 已审核
    "FForbidStatus",          # 禁用状态：A 否 / B 是
    "FModifyDate",            # 修改日期，增量同步用
)


class K3Error(RuntimeError):
    """金蝶接口调用失败（登录失败、权限不足、返回格式不对等）。"""


class K3NetworkError(K3Error):
    """没连上金蝶或金蝶没正常应答（超时、断连、5xx）：分页查询会按配置重试。"""


def _text(v) -> str:
    return "" if v is None else str(v).strip()


def _error_of(result) -> str | None:
    """ExecuteBillQuery 出错时返回 [[{Result: {ResponseStatus: …}}]] 或 {Result: …}。"""
    if isinstance(result, list):
        if result and isinstance(result[0], list) and result[0] and isinstance(result[0][0], dict):
            return _error_of(result[0][0])
        return _error_of(result[0]) if result and isinstance(result[0], dict) else None
    if isinstance(result, dict):
        status = (result.get("Result") or {}).get("ResponseStatus") or {}
        if status and status.get("IsSuccess") is False:
            msgs = [e.get("Message") for e in (status.get("Errors") or []) if e.get("Message")]
            return "; ".join(msgs) or json.dumps(status, ensure_ascii=False)
    return None


class K3Client:
    def __init__(self, server_url: str | None = None, acct_id: str | None = None, username: str | None = None,
                 app_id: str | None = None, app_secret: str | None = None, lcid: int | None = None,
                 timeout: int | None = None, transport: httpx.AsyncBaseTransport | None = None,
                 page_retries: int | None = None, page_retry_seconds: float | None = None) -> None:
        self.base = (server_url or settings.k3_server_url).rstrip("/") + "/"
        self.acct_id = acct_id or settings.k3_acct_id
        self.username = username or settings.k3_username
        self.app_id = app_id or settings.k3_app_id
        self.app_secret = app_secret or settings.k3_app_secret
        self.lcid = lcid or settings.k3_lcid
        # 超时（秒）：传了 timeout 就三类请求统一用它，否则按 K3_LOGIN_TIMEOUT / K3_QUERY_TIMEOUT / K3_VIEW_TIMEOUT
        self.login_timeout = timeout or settings.k3_login_timeout
        self.query_timeout = timeout or settings.k3_query_timeout
        self.view_timeout = timeout or settings.k3_view_timeout
        self.page_retries = settings.k3_page_retries if page_retries is None else page_retries
        self.page_retry_seconds = settings.k3_page_retry_seconds if page_retry_seconds is None else page_retry_seconds
        # trust_env=False：内网地址不走代理
        self.http = httpx.AsyncClient(timeout=self.query_timeout, trust_env=False, transport=transport)
        self.logged_in = False

    async def close(self) -> None:
        await self.http.aclose()

    async def __aenter__(self) -> "K3Client":
        return self

    async def __aexit__(self, *exc) -> None:
        await self.close()

    async def _post(self, service: str, *params, timeout: float | None = None) -> object:
        payload = {"format": 1, "useragent": "ApiClient", "rid": str(uuid.uuid4()), "parameters": list(params),
                   "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "v": "1.0"}
        try:
            resp = await self.http.post(self.base + service, json=payload, timeout=timeout or self.query_timeout)
            resp.raise_for_status()
            return resp.json()
        except httpx.HTTPStatusError as e:
            if e.response.status_code >= 500:
                raise K3NetworkError(f"金蝶服务异常：{e}") from e
            raise K3Error(f"金蝶拒绝请求：{e}") from e
        except httpx.HTTPError as e:
            raise K3NetworkError(f"连接金蝶失败：{e}") from e
        except ValueError as e:
            raise K3Error("金蝶返回的不是 JSON") from e

    async def login(self) -> None:
        result = await self._post(LOGIN_SVC, self.acct_id, self.username, self.app_id, self.app_secret, self.lcid,
                                  timeout=self.login_timeout)
        if not isinstance(result, dict) or result.get("LoginResultType") != 1:
            msg = result.get("Message") if isinstance(result, dict) else None
            raise K3Error(f"金蝶登录失败：{msg or result}")
        sid = result.get("KDSVCSessionId")
        if sid:
            self.http.cookies.set("kdservice-sessionid", sid)
        self.logged_in = True

    async def _ensure_login(self) -> None:
        if not self.logged_in:
            await self.login()

    async def query(self, form_id: str, fields: tuple[str, ...] | list[str], filter_string: str = "",
                    order: str = "", page_size: int = PAGE_MAX) -> list[dict]:
        """ExecuteBillQuery 分页拉全量，每行按字段名转成 dict。"""
        await self._ensure_login()
        keys = list(fields)
        limit = min(max(page_size, 1), PAGE_MAX)
        rows: list[dict] = []
        start = 0
        while True:
            data = {"FormId": form_id, "FieldKeys": ",".join(keys), "FilterString": filter_string,
                    "OrderString": order, "TopRowCount": 0, "StartRow": start, "Limit": limit}
            page = await self._query_page(json.dumps(data, ensure_ascii=False), form_id, start)
            err = _error_of(page)
            if err:
                raise K3Error(f"金蝶查询 {form_id} 失败：{err}")
            if not isinstance(page, list):
                raise K3Error(f"金蝶查询 {form_id} 返回格式不对：{type(page).__name__}")
            rows.extend({k: (r[i] if i < len(r) else None) for i, k in enumerate(keys)} for r in page)
            if len(page) < limit:
                return rows
            start += limit

    async def query_keyset_pages(
        self,
        form_id: str,
        fields: tuple[str, ...] | list[str],
        key_field: str,
        filter_string: str = "",
        page_size: int = PAGE_MAX,
    ):
        """ExecuteBillQuery 游标分页（按严格递增整数主键 key_field > last_id，StartRow 始终为 0），
        避免大表（如 20 万+ 物料）StartRow 深分页线性退化；按页异步产出 dict 列表。"""
        await self._ensure_login()
        keys = list(fields)
        if key_field not in keys:
            raise ValueError(f"key_field {key_field} must be included in fields")
        limit = min(max(page_size, 1), PAGE_MAX)
        last_id: int | None = None
        while True:
            if last_id is None:
                flt = filter_string
            elif filter_string:
                flt = f"{filter_string} AND {key_field}>{last_id}"
            else:
                flt = f"{key_field}>{last_id}"
            data = {
                "FormId": form_id,
                "FieldKeys": ",".join(keys),
                "FilterString": flt,
                "OrderString": f"{key_field} ASC",
                "TopRowCount": 0,
                "StartRow": 0,
                "Limit": limit,
            }
            page = await self._query_page(json.dumps(data, ensure_ascii=False), form_id, last_id or 0)
            err = _error_of(page)
            if err:
                raise K3Error(f"金蝶查询 {form_id} 失败：{err}")
            if not isinstance(page, list):
                raise K3Error(f"金蝶查询 {form_id} 返回格式不对：{type(page).__name__}")
            mapped = [{k: (r[i] if i < len(r) else None) for i, k in enumerate(keys)} for r in page]
            if mapped:
                yield mapped
            if len(page) < limit:
                return
            raw_last = mapped[-1].get(key_field)
            try:
                next_id = int(str(raw_last).strip())
            except (TypeError, ValueError) as exc:
                raise K3Error(f"金蝶游标分页 {form_id} 缺少有效整数主键 {key_field}：{raw_last!r}") from exc
            if last_id is not None and next_id <= last_id:
                raise K3Error(f"金蝶游标分页 {form_id} 主键未递增：{last_id} -> {next_id}")
            last_id = next_id

    async def query_keyset(
        self,
        form_id: str,
        fields: tuple[str, ...] | list[str],
        key_field: str,
        filter_string: str = "",
        page_size: int = PAGE_MAX,
    ) -> list[dict]:
        """ExecuteBillQuery 游标分页拉全量，按 key_field 递增逐页收集。"""
        rows: list[dict] = []
        async for page in self.query_keyset_pages(form_id, fields, key_field, filter_string, page_size):
            rows.extend(page)
        return rows

    async def _query_page(self, data: str, form_id: str, start: int) -> object:
        """查一页；网络类失败按 K3_PAGE_RETRIES / K3_PAGE_RETRY_SECONDS 重试，业务错误（权限等）不重试。"""
        for attempt in range(self.page_retries + 1):
            try:
                return await self._post(QUERY_SVC, data, timeout=self.query_timeout)
            except K3NetworkError as e:
                if attempt >= self.page_retries:
                    raise
                log.warning("金蝶查询 %s 第 %d 行起失败，%s 秒后第 %d 次重试：%s",
                            form_id, start, self.page_retry_seconds, attempt + 1, e)
                await asyncio.sleep(self.page_retry_seconds)
        raise AssertionError("unreachable")

    async def view(self, form_id: str, number: str = "", bill_id: str = "") -> dict:
        """View 单查：编码与内码二选一，返回 Result.Result。"""
        await self._ensure_login()
        data = {"CreateOrgId": 0, "Number": number, "Id": bill_id, "IsSortBySeq": False}
        result = await self._post(VIEW_SVC, form_id, json.dumps(data, ensure_ascii=False), timeout=self.view_timeout)
        err = _error_of(result)
        if err:
            raise K3Error(f"金蝶查看 {form_id} {number or bill_id} 失败：{err}")
        return ((result or {}).get("Result") or {}).get("Result") or {}


def material_filter(use_org: str, since: datetime | None) -> str:
    """已审核 + 指定使用组织；增量时加修改日期。禁用的也要取回来，用来把本地物料置为停用。"""
    parts = ["FDocumentStatus='C'"]
    if use_org:
        parts.append(f"FUseOrgId.FNumber='{use_org}'")
    if since is not None:
        parts.append(f"FModifyDate>='{since.strftime('%Y-%m-%d %H:%M:%S')}'")
    return " AND ".join(parts)


MATERIAL_CODE_BATCH = 200


def material_codes_filter(use_org: str, codes: list[str]) -> str:
    """按物料编码批量精准查询（单据补齐缺失物料用）：不排除禁用与重审状态，保留历史单据引用。"""
    parts = [f"FNumber IN ({','.join(_quote(c) for c in codes)})"]
    if use_org:
        parts.append(f"FUseOrgId.FNumber={_quote(use_org)}")
    return " AND ".join(parts)


def _parse_dt(v) -> datetime | None:
    s = _text(v)
    if not s:
        return None
    for fmt in ("%Y-%m-%dT%H:%M:%S.%f", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(s[:26], fmt)
        except ValueError:
            continue
    return None


def material_row(r: dict) -> dict:
    """把一行查询结果转成中台物料字段。"""
    return {
        "erp_id": int(r["FMaterialId"]) if _text(r.get("FMaterialId")).isdigit() else None,
        "code": _text(r.get("FNumber")),
        "name": _text(r.get("FName")),
        "spec": _text(r.get("FSpecification")) or None,
        "unit": _text(r.get("FBaseUnitId.FName")) or "个",
        "category": _text(r.get("FMaterialGroup.FName")) or None,
        "forbidden": _text(r.get("FForbidStatus")) == "B",
        "modified_at": _parse_dt(r.get("FModifyDate")),
    }


# ------------------------------------------------------------------ 单据
# 研发领料 = 其他出库单 STK_MisDelivery 中单据类型为"研发测试其他出库单""客供领料其他出库单"（K3_LL_BILL_TYPES）的单据，定时批量拉；
# 退库（含良品退库与报废退库）= 其他入库单 STK_MISCELLANEOUS，定时增量拉取，全部统一映射为退库单（TL）；
# 同时也保留按单号即时取单（fetch_doc）。A 转 B 单一期不接，继续手工录入 / Excel 导入。
MIS_OUT = "STK_MisDelivery"  # 其他出库单，单号 QTCK 开头
MIS_IN = "STK_MISCELLANEOUS"  # 其他入库单，单号 QTRK 开头
DOC_FIELDS = {
    # 顺序即返回列顺序；两张表单的元数据字段名大小写不同，金蝶查询不区分大小写，这里按各自文档写
    MIS_OUT: ("FBillNo", "FDate", "FDocumentStatus", "FCancelStatus", "FNote", "F_ora_xmbm", "FModifyDate",
              "FBillTypeID.FName", "FEntity_FEntryId", "FEntity_FSeq", "FMaterialId.FNumber", "FBaseQty", "FPrice",
              "FProjectNo", "FSrcBillTypeId", "FSrcBillNo", "FEntity_Link_FSId"),
    MIS_IN: ("FBillNo", "FDate", "FDocumentStatus", "FCANCELSTATUS", "FNOTE", "FModifyDate", "FBillTypeID.FName",
             "FEntity_FEntryId", "FEntity_FSeq", "FMATERIALID.FNumber", "FBaseQty", "FPrice", "FProjectNo",
             "FBillTypeID.FNumber", "FSrcBillTypeId", "FSrcBillNo", "FEntity_Link_FSId"),
}
# 金蝶单据状态（FDocumentStatus）与作废状态（FCancelStatus）字典
DOC_STATUS_NAMES = {
    "Z": "暂存",
    "A": "创建",
    "B": "审核中",
    "C": "已审核",
    "D": "重新审核",
}
CANCEL_STATUS_NAMES = {
    "A": "未作废",
    "B": "已作废",
}


def _quote(v: str) -> str:
    return "'" + v.replace("'", "''") + "'"


def _int_id(v) -> int | None:
    s = _text(v)
    if not s or not s.isdigit():
        return None
    n = int(s)
    return n if n > 0 else None


def doc_filter(
    org: str,
    bill_types: list[str],
    since: datetime | None,
    bill_no: str = "",
    src_bill_type: str = "",
    *,
    until: datetime | None = None,
    date_field: str = "FModifyDate",
    bill_nos: list[str] | None = None,
) -> str:
    """金蝶单据查询过滤条件：不限单据状态（暂存/创建/审核中/已审核/重新审核及作废均拉取），
    以便中台可绑定任意状态的单据；对账与审核生效校验依据落库的 FDocumentStatus / FCancelStatus。"""
    parts: list[str] = []
    if org:
        parts.append(f"FStockOrgId.FNumber={_quote(org)}")
    if bill_types:
        names = ",".join(_quote(t) for t in bill_types)
        parts.append(f"(FBillTypeID.FName IN ({names}) OR FBillTypeID.FNumber IN ({names}))")
    if src_bill_type:
        parts.append(f"FSrcBillTypeId={_quote(src_bill_type)}")
    field = "FDate" if date_field == "FDate" else "FModifyDate"
    if since is not None:
        parts.append(f"{field}>='{since.strftime('%Y-%m-%d %H:%M:%S')}'")
    if until is not None:
        parts.append(f"{field}<='{until.strftime('%Y-%m-%d %H:%M:%S')}'")
    if bill_no:
        parts.append(f"FBillNo={_quote(bill_no)}")
    elif bill_nos:
        clean_nos = [n.strip() for n in bill_nos if n and n.strip()]
        if clean_nos:
            parts.append(f"FBillNo IN ({','.join(_quote(n) for n in clean_nos)})")
    return " AND ".join(parts)


def _num(v):
    s = _text(v)
    try:
        return float(s) if s else 0.0
    except ValueError:
        return 0.0


def _misc_in_doc_type(_r: dict) -> str:
    """其他入库单统一归类为退库单 TL（退库与报废在金蝶均只开其他入库单）。"""
    return "TL"


def merge_doc_rows(rows: list[dict], doc_type: str | Callable[[dict], str]) -> list[dict]:
    """全查是一行一条明细：所有页取完后按单据号合并成单（ErpReader.fetch_docs 的格式）。
    数量取基本单位数量（中台物料单位就是金蝶基本单位）；成本价为 0 视为没有单价；项目号先取行上的项目编号，
    没有再取表头项目编码；同时提取分录内码与源单绑定关系（FSrcBillTypeId / FSrcBillNo / FEntity_Link_FSId），
    按单据行号去重防 FEntity_Link 展开出重复行；只返回金蝶原始字段，不含本系统对账过账状态。"""
    docs: dict[str, dict] = {}
    seen_seqs: dict[str, dict[int, dict]] = {}
    for r in rows:
        no = _text(r.get("FBillNo"))
        if not no:
            continue
        status = _text(r.get("FDocumentStatus")).upper() or None
        cancel = _text(r.get("FCancelStatus") or r.get("FCANCELSTATUS")).upper() or None
        d = docs.get(no)
        if d is None:
            dt = _parse_dt(r.get("FDate"))
            mod = _parse_dt(r.get("FModifyDate"))
            bill_type = _text(r.get("FBillTypeID.FName")) or None
            resolved_type = doc_type(r) if callable(doc_type) else doc_type
            d = docs[no] = {
                "no": no, "doc_type": resolved_type, "doc_date": dt.date() if dt else None,
                "erp_doc_status": status,
                "erp_cancel_status": cancel,
                "erp_bill_type": bill_type,
                "erp_modified_at": mod,
                "remark": _text(r.get("FNote") or r.get("FNOTE")) or None,
                "modified_at": mod, "bill_type": bill_type or "",
                "lines": [],
            }
            seen_seqs[no] = {}
        seq = _text(r.get("FEntity_FSeq"))
        if not seq.isdigit() or int(seq) <= 0:
            continue  # 没有明细的单据：全查返回的明细列为空
        line_no = int(seq)
        src_bill_type = _text(r.get("FSrcBillTypeId")) or None
        src_bill_no = _text(r.get("FSrcBillNo")) or None
        src_entry_id = _int_id(r.get("FEntity_Link_FSId"))
        existing_ln = seen_seqs[no].get(line_no)
        if existing_ln is not None:
            # 同一明细行若在 FEntity_Link 存在多条关联，保留首条并补齐空缺的源单信息，避免行号重复
            if not existing_ln["src_bill_type"] and src_bill_type:
                existing_ln["src_bill_type"] = src_bill_type
            if not existing_ln["src_bill_no"] and src_bill_no:
                existing_ln["src_bill_no"] = src_bill_no
            if not existing_ln["src_entry_id"] and src_entry_id:
                existing_ln["src_entry_id"] = src_entry_id
            continue
        price = _num(r.get("FPrice"))
        project = _text(r.get("FProjectNo")) or _text(r.get("F_ora_xmbm")) or None
        ln_dict = {
            "line_no": line_no,
            "material_code": _text(r.get("FMaterialId.FNumber") or r.get("FMATERIALID.FNumber")),
            # 退货方向的其他出库单数量可能为负，中台单据行只记绝对值
            "qty": abs(_num(r.get("FBaseQty"))), "unit_price": price if price > 0 else None,
            "project_code": project,
            "erp_entry_id": _int_id(r.get("FEntity_FEntryId")),
            "src_bill_type": src_bill_type,
            "src_bill_no": src_bill_no,
            "src_entry_id": src_entry_id,
        }
        seen_seqs[no][line_no] = ln_dict
        d["lines"].append(ln_dict)
    return list(docs.values())


class K3CloudReader:
    """ErpReader 的金蝶云星空异步实现：物料档案、研发领料单（批量）、其他入库单退料/报废（批量与按单号）。"""

    def __init__(self, client: K3Client | None = None, use_org: str | None = None) -> None:
        self.client = client or K3Client()
        self.use_org = settings.k3_use_org if use_org is None else use_org

    async def close(self) -> None:
        await self.client.close()

    async def __aenter__(self) -> "K3CloudReader":
        return self

    async def __aexit__(self, *exc) -> None:
        await self.close()

    async def iter_material_pages(self, since: datetime | None = None, *, page_size: int = PAGE_MAX):
        """按 FMaterialId 游标分页逐页拉取物料档案（每页最多 2000 条），彻底消除 20 万+ 物料的 StartRow 深分页瓶颈。"""
        flt = material_filter(self.use_org, since)
        async for page in self.client.query_keyset_pages(
            "BD_MATERIAL", MATERIAL_FIELDS, "FMaterialId", flt, page_size=page_size
        ):
            items = [m for m in (material_row(r) for r in page) if m["code"]]
            if items:
                yield items

    async def fetch_materials(self, since: datetime | None = None) -> list[dict]:
        rows: list[dict] = []
        async for page in self.iter_material_pages(since):
            rows.extend(page)
        return rows

    async def fetch_materials_by_codes(self, codes: list[str]) -> list[dict]:
        """按编码批量补查物料（优先当前使用组织；未命中的再不限组织补查一次，兼顾跨组织 / 已禁用历史物料）。"""
        uniq = sorted({c.strip() for c in codes if c and c.strip()})
        if not uniq:
            return []
        out: list[dict] = []
        found: set[str] = set()
        for i in range(0, len(uniq), MATERIAL_CODE_BATCH):
            batch = uniq[i:i + MATERIAL_CODE_BATCH]
            rows = await self.client.query("BD_MATERIAL", MATERIAL_FIELDS, material_codes_filter(self.use_org, batch),
                                           "FNumber ASC")
            for r in rows:
                m = material_row(r)
                if m["code"]:
                    out.append(m)
                    found.add(m["code"])
        rest = [c for c in uniq if c not in found]
        if rest and self.use_org:
            for i in range(0, len(rest), MATERIAL_CODE_BATCH):
                batch = rest[i:i + MATERIAL_CODE_BATCH]
                rows = await self.client.query("BD_MATERIAL", MATERIAL_FIELDS, material_codes_filter("", batch),
                                               "FNumber ASC")
                for r in rows:
                    m = material_row(r)
                    if m["code"]:
                        out.append(m)
        return out

    async def fetch_projects(self) -> list[dict]:
        raise NotImplementedError("项目档案在金蝶中的表单尚未确认，暂用 Excel 导入")

    async def fetch_docs(
        self,
        since: datetime | None = None,
        *,
        until: datetime | None = None,
        date_field: str = "FModifyDate",
        all_types: bool = False,
    ) -> list[dict]:
        """其他出库单（映射为 LL，全部状态）：默认不限单据类型（或按 K3_LL_BILL_TYPES 配置筛选），支持时间范围与修改日期增量。"""
        bill_types = [] if all_types else list(settings.k3_ll_bill_types)
        rows = await self.client.query(
            MIS_OUT,
            DOC_FIELDS[MIS_OUT],
            doc_filter(self.use_org, bill_types, since, until=until, date_field=date_field),
            "FBillNo ASC, FEntity_FEntryId ASC",
        )
        return merge_doc_rows(rows, "LL")

    async def fetch_docs_by_nos(
        self,
        bill_nos: list[str] | set[str],
        *,
        rd_only: bool = True,
    ) -> list[dict]:
        """按单号批量精准拉取其他出库单（用于按单补拉缺失源领料单或按单号批量同步）。"""
        uniq = sorted({n.strip() for n in bill_nos if n and n.strip()})
        if not uniq:
            return []
        bt_clause = ""
        if rd_only and settings.k3_ll_bill_types:
            names = ",".join(_quote(t) for t in settings.k3_ll_bill_types)
            bt_clause = f"(FBillTypeID.FName IN ({names}) OR FBillTypeID.FNumber IN ({names}))"
        all_rows: list[dict] = []
        for i in range(0, len(uniq), MATERIAL_CODE_BATCH):
            batch = uniq[i:i + MATERIAL_CODE_BATCH]
            parts = [f"FBillNo IN ({','.join(_quote(n) for n in batch)})"]
            if bt_clause:
                parts.append(bt_clause)
            if self.use_org:
                parts.append(f"FStockOrgId.FNumber={_quote(self.use_org)}")
            rows = await self.client.query(
                MIS_OUT,
                DOC_FIELDS[MIS_OUT],
                " AND ".join(parts),
                "FBillNo ASC, FEntity_FEntryId ASC",
            )
            all_rows.extend(rows)
        return merge_doc_rows(all_rows, "LL")

    async def fetch_docs_by_bill_nos(
        self,
        bill_nos: list[str] | set[str],
        *,
        doc_scope: str = "ALL",
    ) -> tuple[list[dict], list[dict]]:
        """按单据号批量同步：不限单据类型、审核状态与时间范围，跨其他出库单（LL）与其他入库单（TL）拉回完整单据。"""
        uniq = sorted({n.strip() for n in bill_nos if n and n.strip()})
        if not uniq:
            return [], []
        scope = (doc_scope or "ALL").strip().upper()
        out_rows: list[dict] = []
        in_rows: list[dict] = []
        if scope in ("ALL", "OUT"):
            for i in range(0, len(uniq), MATERIAL_CODE_BATCH):
                batch = uniq[i:i + MATERIAL_CODE_BATCH]
                rows = await self.client.query(
                    MIS_OUT,
                    DOC_FIELDS[MIS_OUT],
                    doc_filter(self.use_org, [], None, bill_nos=batch),
                    "FBillNo ASC, FEntity_FEntryId ASC",
                )
                out_rows.extend(rows)
        if scope in ("ALL", "IN"):
            for i in range(0, len(uniq), MATERIAL_CODE_BATCH):
                batch = uniq[i:i + MATERIAL_CODE_BATCH]
                rows = await self.client.query(
                    MIS_IN,
                    DOC_FIELDS[MIS_IN],
                    doc_filter(self.use_org, [], None, bill_nos=batch),
                    "FBillNo ASC, FEntity_FEntryId ASC",
                )
                in_rows.extend(rows)
        return merge_doc_rows(out_rows, "LL"), merge_doc_rows(in_rows, _misc_in_doc_type)

    async def filter_rd_src_bill_nos(
        self,
        bill_nos: set[str],
        *,
        known_ll_nos: set[str] | None = None,
    ) -> set[str]:
        """校验一批其他出库单号中哪些属于研发领料类型（K3_LL_BILL_TYPES）。"""
        uniq = {n.strip() for n in bill_nos if n and n.strip()}
        if not uniq:
            return set()
        rd = set(known_ll_nos or ()) & uniq
        unknown = sorted(uniq - rd)
        if not unknown:
            return rd
        fetched = await self.fetch_docs_by_nos(unknown, rd_only=True)
        rd.update(d["no"] for d in fetched if d.get("no"))
        return rd

    async def fetch_in_docs_with_sources(
        self,
        since: datetime | None = None,
        *,
        until: datetime | None = None,
        date_field: str = "FModifyDate",
        known_ll_nos: set[str] | None = None,
        all_types: bool = False,
    ) -> tuple[list[dict], list[dict]]:
        """拉取其他入库单（统一映射为 TL），同时按单号自动拉回本地缺失的源出库单（如超出同步时间范围的历史源单）。
        返回 (其他入库单列表, 待自动补拉的缺失源出库单列表)。"""
        only_linked = False if all_types else settings.k3_in_only_linked_ll
        bill_types = [] if all_types else (list(settings.k3_tl_bill_types) if settings.k3_tl_bill_types else [])
        src_type = MIS_OUT if only_linked else ""
        rows = await self.client.query(
            MIS_IN,
            DOC_FIELDS[MIS_IN],
            doc_filter(self.use_org, bill_types, since, src_bill_type=src_type, until=until, date_field=date_field),
            "FBillNo ASC, FEntity_FEntryId ASC",
        )
        docs = merge_doc_rows(rows, _misc_in_doc_type)
        if not docs:
            return [], []
        all_src_nos = {
            ln["src_bill_no"]
            for d in docs
            for ln in d["lines"]
            if ln.get("src_bill_type") == MIS_OUT and ln.get("src_bill_no")
        }
        known = set(known_ll_nos or ())
        missing_src_nos = sorted(all_src_nos - known)
        ref_ll_docs = (
            await self.fetch_docs_by_nos(missing_src_nos, rd_only=only_linked)
            if missing_src_nos else []
        )
        if not only_linked:
            return docs, ref_ll_docs
        rd_nos = (known & all_src_nos) | {d["no"] for d in ref_ll_docs if d.get("no")}
        filtered: list[dict] = []
        for d in docs:
            kept = [
                ln for ln in d["lines"]
                if ln.get("src_bill_type") == MIS_OUT and ln.get("src_bill_no") in rd_nos
            ]
            if kept:
                filtered.append({**d, "lines": kept})
        return filtered, ref_ll_docs

    async def fetch_in_docs(
        self,
        since: datetime | None = None,
        *,
        until: datetime | None = None,
        date_field: str = "FModifyDate",
        known_ll_nos: set[str] | None = None,
        all_types: bool = False,
    ) -> list[dict]:
        """退料 / 报废：其他入库单（全部状态），按时间范围或修改日期增量拉取。"""
        in_docs, _ = await self.fetch_in_docs_with_sources(
            since, until=until, date_field=date_field, known_ll_nos=known_ll_nos, all_types=all_types
        )
        return in_docs

    async def fetch_doc(self, bill_no: str, doc_type: str = "") -> dict | None:
        """按单号从金蝶取一张单据（自动识别或按指定类型）：
        - QTCK 开头优先查其他出库单（STK_MisDelivery → LL）；
        - QTRK 开头优先查其他入库单（STK_MISCELLANEOUS → TL）；
        - 其余按顺序查两张表单；不限单据类型、审核状态与修改日期。没找到返回 None。"""
        no = bill_no.strip()
        req_type = (doc_type or "").strip().upper()
        if req_type == "AUTO":
            req_type = ""
        if no.upper().startswith("QTCK"):
            forms = [MIS_OUT, MIS_IN]
        elif no.upper().startswith("QTRK"):
            forms = [MIS_IN, MIS_OUT]
        elif req_type in ("LL", "AB"):
            forms = [MIS_OUT, MIS_IN]
        else:
            forms = [MIS_IN, MIS_OUT]
        for form in forms:
            rows = await self.client.query(
                form,
                DOC_FIELDS[form],
                doc_filter(self.use_org, [], None, no),
                "FEntity_FEntryId ASC",
            )
            resolved = req_type or ("LL" if form == MIS_OUT else "TL")
            docs = merge_doc_rows(rows, resolved)
            if docs:
                return docs[0]
        return None
