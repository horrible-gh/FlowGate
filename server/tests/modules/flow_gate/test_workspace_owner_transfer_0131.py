"""F131-1 acceptance: only the current Owner hands over ownership; a system administrator only
names an Owner for a workspace that has none."""
from __future__ import annotations

from tests.modules.flow_gate.test_workspaces_settings_0020 import (
    ADMIN,
    _client,
    _user,
    pytest,
    store,
)

ADMIN2 = {"user_id": "u_admin2", "is_admin": 1, "is_active": 1}
OWNER = _user("u_dev")
WS_ADMIN = _user("u_view")
MEMBER = _user("u_free")


def _lab(name="Owner Lab"):
    from flowgate.account.identity.workspaces import service as ws

    wid = ws.create_workspace(ADMIN, name, "u_dev")["workspace_id"]
    ws.add_member(ADMIN, wid, "u_view", "admin")
    ws.add_member(ADMIN, wid, "u_free", "member")
    ws.add_member(ADMIN, wid, "u_admin2", "admin")
    return wid


def _ownerless(store, name="Ownerless Lab"):
    wid = _lab(name)
    store._execute("DELETE FROM workspace_members WHERE workspace_id=? AND role='owner'", [wid])
    return wid


def _roles(store, wid):
    return {r["user_id"]: r["role"] for r in store._fetch_all(
        "SELECT user_id, role FROM workspace_members WHERE workspace_id=?", [wid])}


def _can(user, wid):
    from flowgate.account.identity.workspaces import service as ws

    return ws.can_transfer_owner(user, ws._require(wid))


def _detail_flag(user, wid):
    from flowgate.account.identity.workspaces import service as ws

    return ws.get_detail(user, wid)["can_transfer_owner"]


def _transfer(client, wid, target):
    url = f"/api/v1/workspaces/{wid}/owner"
    preview = client.post(url, params={"preview": True}, json={"user_id": target})
    if preview.status_code != 200:
        return preview
    return client.post(url, params={"revision": preview.json()["revision"]}, json={"user_id": target})


class TestSystemAdminCannotTransferAnOwnedWorkspace:
    def test_service_refuses_and_owner_stays(self, store):
        from flowgate.account.identity.workspaces import service as ws

        wid = _lab()
        before = _roles(store, wid)
        for actor in (ADMIN, ADMIN2):
            with pytest.raises(ws.WorkspaceError) as denied:
                ws.transfer_owner(actor, wid, "u_view")
            assert denied.value.status == 403 and denied.value.code == "forbidden"
        assert _roles(store, wid) == before
        assert ws.get_detail(ADMIN, wid)["owner"]["user_id"] == "u_dev"

    def test_route_and_preview_refuse_and_owner_stays(self, store):
        wid = _lab()
        before = _roles(store, wid)
        client = _client({**ADMIN, "username": "admin"})
        url = f"/api/v1/workspaces/{wid}/owner"
        preview = client.post(url, params={"preview": True}, json={"user_id": "u_view"})
        assert preview.status_code == 403 and preview.json()["detail"]["code"] == "forbidden"
        revision = _client(OWNER).post(url, params={"preview": True}, json={"user_id": "u_view"}).json()["revision"]
        direct = client.post(url, params={"revision": revision}, json={"user_id": "u_view"})
        assert direct.status_code == 403 and direct.json()["detail"]["code"] == "forbidden"
        assert _roles(store, wid) == before

    def test_disabled_workspace_follows_the_same_rule(self, store):
        from flowgate.account.identity.workspaces import service as ws

        wid = _lab()
        ws.update_workspace(ADMIN, wid, status="disabled")
        with pytest.raises(ws.WorkspaceError) as denied:
            ws.transfer_owner(ADMIN, wid, "u_view")
        assert denied.value.code == "forbidden"
        ws.transfer_owner(OWNER, wid, "u_view")
        assert _roles(store, wid)["u_view"] == "owner"


class TestOwnerTransfers:
    def test_owner_hands_over_and_becomes_admin(self, store):
        from flowgate.account.identity.workspaces import service as ws

        wid = _lab()
        detail = ws.transfer_owner(OWNER, wid, "u_free")
        assert detail["owner"]["user_id"] == "u_free"
        roles = _roles(store, wid)
        assert roles["u_free"] == "owner" and roles["u_dev"] == "admin"
        assert list(roles.values()).count("owner") == 1

    def test_owner_hands_over_through_the_route(self, store):
        wid = _lab()
        resp = _transfer(_client(OWNER), wid, "u_view")
        assert resp.status_code == 200
        assert resp.json()["result"]["owner"]["user_id"] == "u_view"
        roles = _roles(store, wid)
        assert roles["u_view"] == "owner" and roles["u_dev"] == "admin"
        assert list(roles.values()).count("owner") == 1

    def test_previous_owner_loses_the_right(self, store):
        from flowgate.account.identity.workspaces import service as ws

        wid = _lab()
        ws.transfer_owner(OWNER, wid, "u_view")
        with pytest.raises(ws.WorkspaceError) as denied:
            ws.transfer_owner(OWNER, wid, "u_dev")
        assert denied.value.code == "forbidden"
        assert _roles(store, wid)["u_view"] == "owner"


class TestOwnerlessWorkspace:
    def test_system_admin_names_an_owner(self, store):
        from flowgate.account.identity.workspaces import service as ws

        wid = _ownerless(store)
        detail = ws.transfer_owner(ADMIN, wid, "u_view")
        assert detail["owner"]["user_id"] == "u_view"
        assert list(_roles(store, wid).values()).count("owner") == 1

    def test_system_admin_names_an_owner_through_the_route(self, store):
        wid = _ownerless(store)
        resp = _transfer(_client({**ADMIN, "username": "admin"}), wid, "u_free")
        assert resp.status_code == 200
        roles = _roles(store, wid)
        assert roles["u_free"] == "owner"
        assert list(roles.values()).count("owner") == 1

    def test_workspace_admin_cannot_name_an_owner(self, store):
        from flowgate.account.identity.workspaces import service as ws

        wid = _ownerless(store)
        with pytest.raises(ws.WorkspaceError) as denied:
            ws.transfer_owner(WS_ADMIN, wid, "u_view")
        assert denied.value.code == "forbidden"
        assert "owner" not in _roles(store, wid).values()


class TestWorkspaceAdminAndMemberCannotTransfer:
    @pytest.mark.parametrize("actor", [WS_ADMIN, MEMBER], ids=["workspace_admin", "member"])
    def test_service_refuses(self, store, actor):
        from flowgate.account.identity.workspaces import service as ws

        wid = _lab()
        before = _roles(store, wid)
        with pytest.raises(ws.WorkspaceError) as denied:
            ws.transfer_owner(actor, wid, actor["user_id"])
        assert denied.value.status == 403 and denied.value.code == "forbidden"
        assert _roles(store, wid) == before

    @pytest.mark.parametrize("actor", [WS_ADMIN, MEMBER], ids=["workspace_admin", "member"])
    def test_route_and_preview_refuse(self, store, actor):
        wid = _lab()
        before = _roles(store, wid)
        client = _client(actor)
        url = f"/api/v1/workspaces/{wid}/owner"
        preview = client.post(url, params={"preview": True}, json={"user_id": actor["user_id"]})
        assert preview.status_code == 403 and preview.json()["detail"]["code"] == "forbidden"
        revision = _client(OWNER).post(url, params={"preview": True}, json={"user_id": actor["user_id"]}).json()["revision"]
        direct = client.post(url, params={"revision": revision}, json={"user_id": actor["user_id"]})
        assert direct.status_code == 403 and direct.json()["detail"]["code"] == "forbidden"
        assert _roles(store, wid) == before


class TestCanTransferOwnerFlag:
    def test_owned_workspace(self, store):
        wid = _lab()
        expected = {"u_admin": False, "u_admin2": False, "u_dev": True, "u_view": False, "u_free": False}
        for actor in (ADMIN, ADMIN2, OWNER, WS_ADMIN, MEMBER):
            assert _can(actor, wid) is expected[actor["user_id"]]
            assert _detail_flag(actor, wid) is expected[actor["user_id"]]

    def test_ownerless_workspace(self, store):
        wid = _ownerless(store)
        expected = {"u_admin": True, "u_admin2": True, "u_dev": False, "u_view": False, "u_free": False}
        for actor in (ADMIN, ADMIN2, WS_ADMIN, MEMBER):
            assert _can(actor, wid) is expected[actor["user_id"]]
            assert _detail_flag(actor, wid) is expected[actor["user_id"]]

    def test_disabled_workspace(self, store):
        from flowgate.account.identity.workspaces import service as ws

        wid = _lab()
        ws.update_workspace(ADMIN, wid, status="disabled")
        assert _can(OWNER, wid) is True and _detail_flag(OWNER, wid) is True
        assert _can(ADMIN, wid) is False and _detail_flag(ADMIN, wid) is False

    def test_flag_follows_the_new_owner(self, store):
        from flowgate.account.identity.workspaces import service as ws

        wid = _lab()
        ws.transfer_owner(OWNER, wid, "u_view")
        assert _detail_flag(OWNER, wid) is False
        assert _detail_flag(WS_ADMIN, wid) is True

    def test_list_and_route_carry_the_flag(self, store):
        from flowgate.account.identity.workspaces import service as ws

        wid = _lab()
        listed = {w["workspace_id"]: w for w in ws.list_workspaces(ADMIN)["workspaces"]}
        assert listed[wid]["can_transfer_owner"] is False
        assert listed["ws_default"]["can_transfer_owner"] is True
        assert _client(OWNER).get(f"/api/v1/workspaces/{wid}").json()["can_transfer_owner"] is True
        assert _client({**ADMIN, "username": "admin"}).get(f"/api/v1/workspaces/{wid}").json()["can_transfer_owner"] is False


class TestSystemAdminKeepsWorkspaceAdministration:
    def test_rename_disable_enable_and_delete(self, store):
        from flowgate.account.identity.workspaces import service as ws

        wid = ws.create_workspace(ADMIN, "Admin Lab", "u_dev")["workspace_id"]
        detail = ws.get_detail(ADMIN, wid)
        assert detail["can_admin"] is True and detail["can_transfer_owner"] is False
        assert ws.update_workspace(ADMIN, wid, name="Admin Lab 2")["name"] == "Admin Lab 2"
        assert ws.update_workspace(ADMIN, wid, status="disabled")["status"] == "disabled"
        assert ws.update_workspace(ADMIN, wid, status="active")["status"] == "active"
        ws.delete_workspace(ADMIN, wid)
        assert store._fetch_one("SELECT 1 FROM workspaces WHERE workspace_id=?", [wid]) is None

    def test_rename_disable_and_delete_through_the_route(self, store):
        from flowgate.account.identity.workspaces import service as ws

        wid = ws.create_workspace(ADMIN, "Route Lab", "u_dev")["workspace_id"]
        client = _client({**ADMIN, "username": "admin"})
        assert client.patch(f"/api/v1/workspaces/{wid}", json={"name": "Route Lab 2"}).json()["name"] == "Route Lab 2"
        assert client.patch(f"/api/v1/workspaces/{wid}", json={"status": "disabled"}).json()["status"] == "disabled"
        assert client.patch(f"/api/v1/workspaces/{wid}", json={"status": "active"}).json()["status"] == "active"
        assert client.delete(f"/api/v1/workspaces/{wid}").status_code == 200
