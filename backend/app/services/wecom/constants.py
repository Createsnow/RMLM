"""企业微信模块常量与异常定义（零内部模块依赖）。"""

JOB = "wecom_contacts"
SCOPE_DEPTS_KEY = "wecom_sync_depts"
SCOPE_CHILDREN_KEY = "wecom_sync_include_children"
# 未指定节点且可见范围部门数超此阈值时，先只同步部门树并提示选节点，防误拉全公司几万人
LARGE_SCOPE_DEPT_LIMIT = 20
MAX_TRIES = 3
# 企业微信待办单条参与人上限（官方限制 20 人）
MAX_TODO_ATTENDEES = 20
# 响应头：本次请求新创建的企微原生待办 ID 列表（逗号分隔），前端在企微内自动唤起 ww.createTodo
WECOM_TODOS_HEADER = "X-WeCom-Todos"

TOKEN_ERRORS = {40014, 42001}  # access_token 无效 / 过期
API_FORBIDDEN = 48002  # 该 Secret 无权调用此接口
DEPT_NOT_FOUND = 60003  # 部门不存在
NO_PRIVILEGE = 60011  # 无权读取该成员或部门（通常因不在应用可见范围内）
IP_NOT_ALLOWED = 60020  # 调用出口 IP 不在企微自建应用的企业可信 IP 白名单内
USER_NOT_FOUND = 60111  # 成员在企业微信中不存在（已删除）

STATUS_ACTIVE, STATUS_DISABLED, STATUS_UNACTIVATED, STATUS_QUIT = 1, 2, 4, 5
ACTIVE_STATUSES = (STATUS_ACTIVE, STATUS_UNACTIVATED)

DEFAULT_EMP_NO_ATTRS = (
    "工号", "员工工号", "员工编号", "人员编号", "编号",
    "emp_no", "employee_no", "employeeid", "job_number",
)


class WeComError(RuntimeError):
    def __init__(self, msg: str, code: int | None = None) -> None:
        super().__init__(msg)
        self.code = code
