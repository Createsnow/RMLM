"""手工绑定和消息卡实发共用的单成员校验，不发起网络请求。"""
from unittest.mock import AsyncMock

import pytest

from app.core.errors import BizError
from app.db.models import User
from app.modules.org.routes import UserIn, _apply_user
from app.platform.wecom.client import WeComClient
from app.platform.wecom.constants import WeComError


@pytest.mark.asyncio
async def test_send_card_requires_one_member_before_protocol_call():
    client = AsyncMock(spec=WeComClient)
    client.call = AsyncMock(return_value={"errcode": 0})
    client.secret, client.agent_id = "test", "123"
    for ids in (
        [], [""], [" "], [None], ["@all"], ["@ALL"], [" @all "], ["a|b"], ["a", "b"],
        ["a\nb"], ["a b"], ["a,b"], ["a；b"], ["a\0b"], "a",
    ):
        with pytest.raises(WeComError, match="一位企微成员"):
            await WeComClient.send_card(client, ids, "通知", "说明", "/")
    client.call.assert_not_called()
    for userid in ("wx.user-01_A", "u01@example.com", "001"):
        await WeComClient.send_card(client, [userid], "通知", "说明", "/")
        assert client.call.await_args.kwargs["body"]["touser"] == userid


@pytest.mark.asyncio
async def test_manual_account_binding_rejects_group_identifiers_and_preserves_clear():
    db = AsyncMock()
    db.scalar.return_value = None
    user = User(id=7, wecom_userid="old")
    body = UserIn(username="alice", name="测试用户")
    for invalid in (" @all ", "@All", "wx1|wx2", "wx1,wx2", "wx1 wx2"):
        body.wecom_userid = invalid
        with pytest.raises(BizError, match="一位成员"):
            await _apply_user(db, user, body)
        assert user.wecom_userid == "old"
    body.wecom_userid = "  wx.user-01_A  "
    await _apply_user(db, user, body)
    assert user.wecom_userid == "wx.user-01_A"
    body.wecom_userid = ""
    await _apply_user(db, user, body)
    assert user.wecom_userid is None
