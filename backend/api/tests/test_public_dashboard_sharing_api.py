"""Share links: resolved by token alone, opened only by a signed-in member.

ux-003 made a share token resolve globally (the token's hash, never the caller's
ambient Workspace, decides the Workspace and Dashboard). RB-6 (ADR 0011, amended
2026-10-01) then made the link open only for a signed-in member of that
Workspace: an anonymous request gets the usual 401 (so the visitor can sign in
and come back), and a signed-in non-member gets the same non-enumerating 404 as
an unknown or revoked token.

These tests exercise both representations:
- the legacy workspace-scoped route,
  ``/api/workspaces/{workspace_id}/dashboards/{dashboard_id}?share_token=...``
  (the token decides the Workspace; the path's workspace_id is ignored and only
  the resolved dashboard_id must match the path's);
- the dedicated route, ``/api/public/dashboards/{share_token}/...``.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient
from sqlalchemy import text

from backend.api.app import create_app
from backend.api.tests.dashboard_api_fixtures import seed_report_response
from backend.api.tests.test_dashboards_api import (
    _auth,
    _cleanup,
    _publish_dashboard,
    _seed,
    _seed_pin,
    run_db,
)
from backend.shared.config import get_settings
from backend.shared.db import metadata_session
from backend.storage.dashboard_sharing import revoke_share_link
from backend.storage.dashboards import soft_delete_dashboard


class _StubCustomerPool:
    """A customer connection pool double for filter-values requests.

    These tests seed fake connection credentials (no real customer DB), so
    any endpoint that actually executes SQL against the "customer" pool
    (unlike tile-data's no-filter cached-response shortcut) needs this
    stubbed in, exactly like ``test_get_dashboard_filter_values_returns_live_
    distinct_values`` in test_dashboards_api.py does.
    """

    async def execute(
        self,
        requested_workspace_id,
        requested_connection_id,
        sql,
        *,
        purpose,
        dataset_id=None,
        conversation_id=None,
    ):
        del (
            requested_workspace_id,
            requested_connection_id,
            sql,
            purpose,
            dataset_id,
            conversation_id,
        )
        return type("QueryResult", (), {"rows": [{"month": "Jan"}]})()


def _seed_dashboard_with_tile(
    *,
    workspace_id: uuid.UUID,
    admin_id: uuid.UUID,
    connection_id: uuid.UUID,
    dataset_id: uuid.UUID,
    pin_id: uuid.UUID,
    client: TestClient,
    title: str,
) -> str:
    run_db(_seed(workspace_id, admin_id, connection_id, dataset_id))

    async def _extra_seed() -> None:
        async with metadata_session() as session:
            await _seed_pin(session, workspace_id, dataset_id, pin_id, title=title)
            await session.commit()

    run_db(_extra_seed())

    admin_headers = _auth(admin_id, workspace_id)
    created = seed_report_response(
        f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/dashboards",
        json={"title": title},
        headers=admin_headers,
    )
    assert created.status_code == 201, created.text
    dash_id = created.json()["id"]

    updated = client.put(
        f"/api/workspaces/{workspace_id}/dashboards/{dash_id}",
        json={
            "title": title,
            "layout": [{"i": str(pin_id), "x": 0, "y": 0, "w": 6, "h": 4}],
            "expected_version": 1,
        },
        headers=admin_headers,
    )
    assert updated.status_code == 200, updated.text
    _publish_dashboard(
        client,
        workspace_id,
        dash_id,
        admin_headers,
        expected_version=updated.json()["version"],
    )
    return dash_id


class _TwoWorkspaceFixture:
    """Workspace A and Workspace B, each with their own live Dashboard/pin.

    Deliberately similar shapes (same dataset/table setup, same pin schema)
    per the ux-003 test plan's "deliberately similar names/ids" guidance —
    the point is that nothing except the token's own identity should ever
    let a request resolve to the wrong one.
    """

    def __init__(self, client: TestClient) -> None:
        self.client = client
        self.workspace_a = uuid.uuid4()
        self.admin_a = uuid.uuid4()
        self.connection_a = uuid.uuid4()
        self.dataset_a = uuid.uuid4()
        self.pin_a = uuid.uuid4()

        self.workspace_b = uuid.uuid4()
        self.admin_b = uuid.uuid4()
        self.connection_b = uuid.uuid4()
        self.dataset_b = uuid.uuid4()
        self.pin_b = uuid.uuid4()

        self.dashboard_a = _seed_dashboard_with_tile(
            workspace_id=self.workspace_a,
            admin_id=self.admin_a,
            connection_id=self.connection_a,
            dataset_id=self.dataset_a,
            pin_id=self.pin_a,
            client=client,
            title="Workspace A Revenue",
        )
        self.dashboard_b = _seed_dashboard_with_tile(
            workspace_id=self.workspace_b,
            admin_id=self.admin_b,
            connection_id=self.connection_b,
            dataset_id=self.dataset_b,
            pin_id=self.pin_b,
            client=client,
            title="Workspace B Revenue",
        )

    def create_share_link_for_a(self, **kwargs: object) -> str:
        created = self.client.post(
            f"/api/workspaces/{self.workspace_a}/dashboards/{self.dashboard_a}"
            "/shares/links",
            headers=_auth(self.admin_a, self.workspace_a),
            json=kwargs or None,
        )
        assert created.status_code == 201, created.text
        share_url = created.json()["share_url"]
        return share_url.split("share_token=", 1)[1]

    @property
    def member_a(self) -> dict[str, str]:
        """A signed-in member of Workspace A (its admin)."""
        return _auth(self.admin_a, self.workspace_a)

    @property
    def member_b(self) -> dict[str, str]:
        """A signed-in member of Workspace B only: a non-member of A."""
        return _auth(self.admin_b, self.workspace_b)

    def cleanup(self) -> None:
        run_db(_cleanup(self.workspace_a, self.admin_a))
        run_db(_cleanup(self.workspace_b, self.admin_b))


def _blank_bootstrap_env(monkeypatch) -> None:
    # A local .env may define bootstrap ids, which would give anonymous
    # requests an ambient auth context and change the observed behavior.
    monkeypatch.setenv("ETCHBI_BOOTSTRAP_USER_ID", "")
    monkeypatch.setenv("ETCHBI_BOOTSTRAP_WORKSPACE_ID", "")
    get_settings.cache_clear()


def test_anonymous_share_requests_get_401_on_both_routers(monkeypatch) -> None:
    """A share link never replaces a session: the visitor signs in first."""
    _blank_bootstrap_env(monkeypatch)
    client = TestClient(create_app())
    fixture = _TwoWorkspaceFixture(client)
    try:
        token_a = fixture.create_share_link_for_a()
        legacy_base = (
            f"/api/workspaces/{fixture.workspace_a}/dashboards/{fixture.dashboard_a}"
        )
        public_base = f"/api/public/dashboards/{token_a}"

        for url in (
            f"{legacy_base}?share_token={token_a}",
            f"{legacy_base}/tiles/{fixture.pin_a}/data?share_token={token_a}",
            f"{legacy_base}/filter-values?share_token={token_a}&column=month",
            public_base,
            f"{public_base}/tiles/{fixture.pin_a}/data",
            f"{public_base}/filter-values?column=month",
        ):
            response = client.get(url)
            assert response.status_code == 401, f"{url}: {response.text}"
            assert response.json() == {
                "code": "session_invalid",
                "detail": "Not authenticated",
                "other_workspaces": [],
            }
            set_cookie = response.headers["set-cookie"].lower()
            assert "etchbi_session=" in set_cookie
            assert "max-age=0" in set_cookie
    finally:
        get_settings.cache_clear()
        fixture.cleanup()


def test_a_member_opens_the_link_whichever_workspace_their_session_is_in(
    monkeypatch,
) -> None:
    """THE CORE REGRESSION (ux-003), now for a signed-in member.

    A token minted in Workspace A is presented on the legacy path with
    Workspace B's id (the ambient/wrong Workspace, e.g. the browser's
    currently-active one) but the correct dashboard_id from the link itself.
    The token's own hash decides the Workspace, so the request resolves to
    Workspace A's Dashboard and Workspace B's ids never participate. The caller
    still has to be a member of A.
    """
    _blank_bootstrap_env(monkeypatch)
    client = TestClient(create_app())
    fixture = _TwoWorkspaceFixture(client)
    try:
        token_a = fixture.create_share_link_for_a()

        response = client.get(
            f"/api/workspaces/{fixture.workspace_b}/dashboards/{fixture.dashboard_a}"
            f"?share_token={token_a}",
            headers=fixture.member_a,
        )

        assert response.status_code == 200, response.text
        body = response.json()
        assert body["id"] == fixture.dashboard_a
        assert body["title"] == "Workspace A Revenue"
        assert body["title"] != "Workspace B Revenue"
        # A member's own capabilities never ride on a share-token read.
        assert body["can_edit"] is False
        assert body["can_manage_sharing"] is False
    finally:
        get_settings.cache_clear()
        fixture.cleanup()


def test_a_signed_in_non_member_gets_the_same_404_as_a_bad_token(monkeypatch) -> None:
    """Workspace B's admin cannot use their own session to open A's link."""
    _blank_bootstrap_env(monkeypatch)
    client = TestClient(create_app())
    fixture = _TwoWorkspaceFixture(client)
    try:
        token_a = fixture.create_share_link_for_a()
        legacy_base = (
            f"/api/workspaces/{fixture.workspace_b}/dashboards/{fixture.dashboard_a}"
        )

        bad_token = client.get(
            f"{legacy_base}?share_token=not-a-real-token", headers=fixture.member_b
        )
        assert bad_token.status_code == 404
        for url in (
            f"{legacy_base}?share_token={token_a}",
            f"{legacy_base}/tiles/{fixture.pin_a}/data?share_token={token_a}",
            f"{legacy_base}/filter-values?share_token={token_a}&column=month",
            f"/api/public/dashboards/{token_a}",
            f"/api/public/dashboards/{token_a}/tiles/{fixture.pin_a}/data",
            f"/api/public/dashboards/{token_a}/filter-values?column=month",
        ):
            response = client.get(url, headers=fixture.member_b)
            assert response.status_code == 404, f"{url}: {response.text}"
            assert (
                response.json() == bad_token.json() == {"detail": "Dashboard not found"}
            )
            assert "Workspace A" not in response.text
    finally:
        get_settings.cache_clear()
        fixture.cleanup()


def test_a_token_for_a_never_opens_workspace_b_dashboard(monkeypatch) -> None:
    """A token for A, presented against B's OWN dashboard_id, is denied.

    dashboard_id is the one path value that still participates in validation:
    it must match what the token resolves to. It never will here, so this is
    denied identically to an invalid token even for a member of both sides.
    """
    _blank_bootstrap_env(monkeypatch)
    client = TestClient(create_app())
    fixture = _TwoWorkspaceFixture(client)
    try:
        token_a = fixture.create_share_link_for_a()

        for headers in (fixture.member_a, fixture.member_b):
            response = client.get(
                f"/api/workspaces/{fixture.workspace_b}/dashboards/"
                f"{fixture.dashboard_b}?share_token={token_a}",
                headers=headers,
            )
            assert response.status_code == 404, response.text
            assert "Workspace B" not in response.text
            assert str(fixture.workspace_a) not in response.text
    finally:
        get_settings.cache_clear()
        fixture.cleanup()


def test_invalid_revoked_expired_and_deleted_dashboard_share_tokens_deny_identically(
    monkeypatch,
) -> None:
    _blank_bootstrap_env(monkeypatch)
    client = TestClient(create_app())
    fixture = _TwoWorkspaceFixture(client)
    try:
        legacy_base = (
            f"/api/workspaces/{fixture.workspace_a}/dashboards/{fixture.dashboard_a}"
        )
        unknown_response = client.get(
            f"{legacy_base}?share_token=not-a-real-token", headers=fixture.member_a
        )

        revoked_token = fixture.create_share_link_for_a()
        links = client.get(f"{legacy_base}/shares", headers=fixture.member_a).json()[
            "links"
        ]
        run_db(
            revoke_share_link(
                fixture.workspace_a,
                uuid.UUID(fixture.dashboard_a),
                uuid.UUID(links[0]["id"]),
            )
        )
        revoked_response = client.get(
            f"{legacy_base}?share_token={revoked_token}", headers=fixture.member_a
        )

        expired_token = fixture.create_share_link_for_a()

        # Directly age the link's expiry rather than sleeping in the test.
        async def _expire_it() -> None:
            async with metadata_session() as session:
                await session.execute(
                    text(
                        "UPDATE dashboard_share_links SET expires_at = :expires_at"
                        " WHERE id = ("
                        "   SELECT id FROM dashboard_share_links"
                        "   WHERE dashboard_id = :dashboard_id"
                        "     AND revoked_at IS NULL"
                        "   ORDER BY created_at DESC LIMIT 1"
                        " )"
                    ),
                    {
                        "expires_at": datetime.now(UTC) - timedelta(hours=1),
                        "dashboard_id": fixture.dashboard_a,
                    },
                )
                await session.commit()

        run_db(_expire_it())
        expired_response = client.get(
            f"{legacy_base}?share_token={expired_token}", headers=fixture.member_a
        )

        deleted_dashboard_token = fixture.create_share_link_for_a()
        run_db(
            soft_delete_dashboard(fixture.workspace_a, uuid.UUID(fixture.dashboard_a))
        )
        deleted_response = client.get(
            f"{legacy_base}?share_token={deleted_dashboard_token}",
            headers=fixture.member_a,
        )

        for response in (
            unknown_response,
            revoked_response,
            expired_response,
            deleted_response,
        ):
            assert response.status_code == 404, response.text
            assert response.json() == {"detail": "Dashboard not found"}
    finally:
        get_settings.cache_clear()
        fixture.cleanup()


def test_revocation_takes_immediate_effect_across_dashboard_tile_data_and_filter_values(
    monkeypatch,
) -> None:
    import backend.api.routes.dashboards as dashboards_route

    monkeypatch.setattr(
        dashboards_route,
        "build_customer_pool",
        lambda: _StubCustomerPool(),
    )
    _blank_bootstrap_env(monkeypatch)
    client = TestClient(create_app())
    fixture = _TwoWorkspaceFixture(client)
    try:
        token_a = fixture.create_share_link_for_a()
        legacy_base = (
            f"/api/workspaces/{fixture.workspace_a}/dashboards/{fixture.dashboard_a}"
        )
        public_base = f"/api/public/dashboards/{token_a}"
        member = fixture.member_a

        # Live, before revocation: legacy + new representations both work.
        assert (
            client.get(
                f"{legacy_base}?share_token={token_a}", headers=member
            ).status_code
            == 200
        )
        assert (
            client.get(
                f"{legacy_base}/tiles/{fixture.pin_a}/data?share_token={token_a}",
                headers=member,
            ).status_code
            == 200
        )
        assert client.get(public_base, headers=member).status_code == 200
        assert (
            client.get(
                f"{public_base}/tiles/{fixture.pin_a}/data", headers=member
            ).status_code
            == 200
        )

        links = client.get(f"{legacy_base}/shares", headers=member).json()["links"]
        revoke_response = client.delete(
            f"{legacy_base}/shares/links/{links[0]['id']}", headers=member
        )
        assert revoke_response.status_code == 204

        # Immediately after revocation: every dependent request denies for a
        # member too, through both representations.
        assert (
            client.get(
                f"{legacy_base}?share_token={token_a}", headers=member
            ).status_code
            == 404
        )
        assert (
            client.get(
                f"{legacy_base}/tiles/{fixture.pin_a}/data?share_token={token_a}",
                headers=member,
            ).status_code
            == 404
        )
        assert (
            client.get(
                f"{legacy_base}/filter-values?share_token={token_a}&column=month",
                headers=member,
            ).status_code
            == 404
        )
        assert client.get(public_base, headers=member).status_code == 404
        assert (
            client.get(
                f"{public_base}/tiles/{fixture.pin_a}/data", headers=member
            ).status_code
            == 404
        )
        assert (
            client.get(
                f"{public_base}/filter-values?column=month", headers=member
            ).status_code
            == 404
        )
    finally:
        get_settings.cache_clear()
        fixture.cleanup()


def test_public_dashboard_router_resolves_by_token_alone(monkeypatch) -> None:
    import backend.api.routes.dashboards as dashboards_route

    monkeypatch.setattr(
        dashboards_route,
        "build_customer_pool",
        lambda: _StubCustomerPool(),
    )
    _blank_bootstrap_env(monkeypatch)
    client = TestClient(create_app())
    fixture = _TwoWorkspaceFixture(client)
    try:
        saved_view = {"version": 1, "filters": []}
        token_a = fixture.create_share_link_for_a(saved_view=saved_view)
        member = fixture.member_a

        dashboard_response = client.get(
            f"/api/public/dashboards/{token_a}", headers=member
        )
        assert dashboard_response.status_code == 200, dashboard_response.text
        body = dashboard_response.json()
        assert body["id"] == fixture.dashboard_a
        assert body["saved_view"] == saved_view
        assert body["can_edit"] is False
        assert body["can_manage_sharing"] is False

        tile_response = client.get(
            f"/api/public/dashboards/{token_a}/tiles/{fixture.pin_a}/data",
            headers=member,
        )
        assert tile_response.status_code == 200, tile_response.text
        assert tile_response.json()["widget_spec"]["widget"] == "ranked_breakdown"

        filter_values_response = client.get(
            f"/api/public/dashboards/{token_a}/filter-values?column=month",
            headers=member,
        )
        assert filter_values_response.status_code == 200, filter_values_response.text
        assert filter_values_response.json()["column"] == "month"
    finally:
        get_settings.cache_clear()
        fixture.cleanup()


def test_share_responses_are_uncacheable_and_do_not_leak_the_token(
    monkeypatch,
) -> None:
    """The token is a bearer credential carried IN THE URL.

    A shared cache must not retain one tenant's dashboard against a URL that
    contains the credential, the token must not ride outbound Referer headers,
    and a pasted link must not end up in a search index. Denials matter as
    much as successes here, so assert both — the 404 short-circuits before any
    route handler runs, which is exactly why the headers are applied by
    middleware rather than a route dependency.
    """
    import backend.api.routes.dashboards as dashboards_route

    monkeypatch.setattr(
        dashboards_route,
        "build_customer_pool",
        lambda: _StubCustomerPool(),
    )
    _blank_bootstrap_env(monkeypatch)
    client = TestClient(create_app())
    fixture = _TwoWorkspaceFixture(client)
    try:
        token_a = fixture.create_share_link_for_a()

        expected = {
            "cache-control": "no-store",
            "referrer-policy": "no-referrer",
            "x-robots-tag": "noindex, nofollow",
        }

        granted = client.get(
            f"/api/public/dashboards/{token_a}", headers=fixture.member_a
        )
        assert granted.status_code == 200, granted.text
        for header, value in expected.items():
            assert granted.headers.get(header) == value

        denied = client.get(
            "/api/public/dashboards/not-a-real-token", headers=fixture.member_a
        )
        assert denied.status_code == 404
        for header, value in expected.items():
            assert denied.headers.get(header) == value
    finally:
        get_settings.cache_clear()
        fixture.cleanup()


def test_public_dashboard_router_denies_unknown_token(monkeypatch) -> None:
    _blank_bootstrap_env(monkeypatch)
    client = TestClient(create_app())
    fixture = _TwoWorkspaceFixture(client)
    try:
        response = client.get(
            "/api/public/dashboards/not-a-real-token", headers=fixture.member_a
        )
        assert response.status_code == 404
        assert response.json() == {"detail": "Dashboard not found"}

        # Anonymous: the visitor is asked to sign in, whatever the token.
        anonymous = client.get("/api/public/dashboards/not-a-real-token")
        assert anonymous.status_code == 401

        # Writes are never available here, signed in or not.
        write_response = client.put(
            "/api/public/dashboards/not-a-real-token",
            json={"title": "Nope"},
        )
        assert write_response.status_code == 401
    finally:
        get_settings.cache_clear()
        fixture.cleanup()


# ─── ux-005 — what a share-link read discloses and answers ──────────────────
#
# A share link opens for any member of the Workspace, including one with no
# access to the Dataset, so the read stays narrower than the direct route:
#
# 1. No member identity or internal conversation/turn linkage on the wire.
# 2. `filter-values` and tile-data `filters` are confined to columns this
#    Dashboard declares or already displays, not the Dataset's whole semantic
#    layer.
# 3. Every non-read Dashboard route keeps rejecting a share token, enumerated
#    rather than assumed.


def test_public_dashboard_read_omits_member_and_conversation_identifiers(
    monkeypatch,
) -> None:
    """Assert against the SERIALIZED JSON, not `PublicDashboardContext`."""
    _blank_bootstrap_env(monkeypatch)
    client = TestClient(create_app())
    workspace_id = uuid.uuid4()
    admin_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    pin_id = uuid.uuid4()
    conversation_id = uuid.uuid4()
    turn_id = uuid.uuid4()

    run_db(_seed(workspace_id, admin_id, connection_id, dataset_id))

    async def _extra_seed() -> None:
        async with metadata_session() as session:
            await session.execute(
                text(
                    "INSERT INTO conversations (id, workspace_id, dataset_id)"
                    " VALUES (:id, :ws, :ds)"
                ),
                {"id": conversation_id, "ws": workspace_id, "ds": dataset_id},
            )
            await _seed_pin(
                session,
                workspace_id,
                dataset_id,
                pin_id,
                conversation_id=conversation_id,
                turn_id=turn_id,
            )
            await session.commit()

    run_db(_extra_seed())

    admin_headers = _auth(admin_id, workspace_id)
    try:
        created = seed_report_response(
            f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/dashboards",
            json={"title": "Provenance Dashboard"},
            headers=admin_headers,
        )
        assert created.status_code == 201, created.text
        dash_id = created.json()["id"]

        updated = client.put(
            f"/api/workspaces/{workspace_id}/dashboards/{dash_id}",
            json={
                "title": "Provenance Dashboard",
                "layout": [{"i": str(pin_id), "x": 0, "y": 0, "w": 6, "h": 4}],
                "expected_version": 1,
            },
            headers=admin_headers,
        )
        assert updated.status_code == 200, updated.text
        _publish_dashboard(
            client,
            workspace_id,
            dash_id,
            admin_headers,
            expected_version=updated.json()["version"],
        )

        link_created = client.post(
            f"/api/workspaces/{workspace_id}/dashboards/{dash_id}/shares/links",
            headers=admin_headers,
        )
        assert link_created.status_code == 201, link_created.text
        share_token = link_created.json()["share_url"].split("share_token=", 1)[1]

        # Direct read: the fields are present and correct — proves the NEXT
        # assertions narrow the share boundary, not the model.
        direct = client.get(
            f"/api/workspaces/{workspace_id}/dashboards/{dash_id}",
            headers=admin_headers,
        )
        assert direct.status_code == 200, direct.text
        direct_body = direct.json()
        assert direct_body["created_by"] == str(admin_id)
        direct_tile = direct_body["layout"][0]
        assert direct_tile["source_turn_id"] == str(turn_id)
        assert direct_tile["source_conversation_id"] == str(conversation_id)

        # Via BOTH share representations: absent.
        for share_response in (
            client.get(f"/api/public/dashboards/{share_token}", headers=admin_headers),
            client.get(
                f"/api/workspaces/{workspace_id}/dashboards/{dash_id}"
                f"?share_token={share_token}",
                headers=admin_headers,
            ),
        ):
            assert share_response.status_code == 200, share_response.text
            body = share_response.json()
            assert "created_by" in body
            assert body["created_by"] is None
            tile = body["layout"][0]
            assert tile["source_turn_id"] is None
            assert tile["source_conversation_id"] is None
    finally:
        get_settings.cache_clear()
        run_db(_cleanup(workspace_id, admin_id))


def test_public_filter_values_denies_undeclared_column_but_allows_declared_and_visible(
    monkeypatch,
) -> None:
    """Spec item 5 — filter/column allowlisting on the share surface only.

    ``customer_email`` sits in the parent Dataset's semantic layer but is
    neither a declared control on this Dashboard nor shown on any of its
    tiles — a crafted share request must not be able to probe its live
    distinct values. ``region`` is declared as a control but shown on no
    tile (proves "declared" is its own admission path). ``month`` is a
    visible tile column but not declared (proves "visible" is too). The
    direct authenticated route keeps today's broader semantic-layer-wide
    behavior unchanged — this narrows the share surface only.
    """
    import backend.api.routes.dashboards as dashboards_route

    monkeypatch.setattr(
        dashboards_route,
        "build_customer_pool",
        lambda: _StubCustomerPool(),
    )
    _blank_bootstrap_env(monkeypatch)
    client = TestClient(create_app())
    workspace_id = uuid.uuid4()
    admin_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    pin_id = uuid.uuid4()

    run_db(_seed(workspace_id, admin_id, connection_id, dataset_id))

    async def _extra_seed() -> None:
        async with metadata_session() as session:
            await session.execute(
                text(
                    "UPDATE datasets SET semantic_layer = CAST(:sl AS jsonb)"
                    " WHERE id = :id"
                ),
                {
                    "id": dataset_id,
                    "sl": (
                        '{"columns": ['
                        '{"name": "month"}, {"name": "revenue"},'
                        '{"name": "customer_email"}'
                        "]}"
                    ),
                },
            )
            await _seed_pin(session, workspace_id, dataset_id, pin_id)
            await session.commit()

    run_db(_extra_seed())

    admin_headers = _auth(admin_id, workspace_id)
    try:
        created = seed_report_response(
            f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/dashboards",
            json={"title": "Filter Allowlist"},
            headers=admin_headers,
        )
        assert created.status_code == 201, created.text
        dash_id = created.json()["id"]

        layout_put = client.put(
            f"/api/workspaces/{workspace_id}/dashboards/{dash_id}",
            json={
                "title": "Filter Allowlist",
                "layout": [{"i": str(pin_id), "x": 0, "y": 0, "w": 6, "h": 4}],
                "expected_version": 1,
            },
            headers=admin_headers,
        )
        assert layout_put.status_code == 200, layout_put.text

        controls_put = client.put(
            f"/api/workspaces/{workspace_id}/dashboards/{dash_id}/controls",
            json={"version": 1, "filters": [{"column": "region"}]},
            headers=admin_headers,
        )
        assert controls_put.status_code == 200, controls_put.text
        _publish_dashboard(
            client,
            workspace_id,
            dash_id,
            admin_headers,
            expected_version=controls_put.json()["version"],
        )

        link_created = client.post(
            f"/api/workspaces/{workspace_id}/dashboards/{dash_id}/shares/links",
            headers=admin_headers,
        )
        assert link_created.status_code == 201, link_created.text
        share_token = link_created.json()["share_url"].split("share_token=", 1)[1]
        public_base = f"/api/public/dashboards/{share_token}"

        # Visible tile column: allowed.
        visible = client.get(
            f"{public_base}/filter-values?column=month", headers=admin_headers
        )
        assert visible.status_code == 200, visible.text

        # Declared control column, shown on no tile: allowed.
        declared = client.get(
            f"{public_base}/filter-values?column=region", headers=admin_headers
        )
        assert declared.status_code == 200, declared.text

        # Dataset-wide semantic-layer column, neither declared nor visible
        # on THIS Dashboard: denied non-enumeratingly (the same stable 404
        # the rest of the share surface uses).
        undeclared = client.get(
            f"{public_base}/filter-values?column=customer_email",
            headers=admin_headers,
        )
        assert undeclared.status_code == 404, undeclared.text
        assert undeclared.json() == {"detail": "Dashboard not found"}

        # Direct authenticated route: unchanged, broader semantic-layer-wide
        # behavior — proves the narrowing above is share-only.
        direct = client.get(
            f"/api/workspaces/{workspace_id}/dashboards/{dash_id}"
            "/filter-values?column=customer_email",
            headers=admin_headers,
        )
        assert direct.status_code == 200, direct.text
    finally:
        get_settings.cache_clear()
        run_db(_cleanup(workspace_id, admin_id))


def test_public_tile_data_denies_tile_not_on_the_resolved_dashboard(
    monkeypatch,
) -> None:
    """A share token only grants tile-data for tiles actually on that
    Dashboard — Workspace B's own pin id is a real pin, just not one of
    Dashboard A's tiles, and must be denied exactly like a nonexistent one.
    """
    _blank_bootstrap_env(monkeypatch)
    client = TestClient(create_app())
    fixture = _TwoWorkspaceFixture(client)
    try:
        token_a = fixture.create_share_link_for_a()

        missing = client.get(
            f"/api/public/dashboards/{token_a}/tiles/{uuid.uuid4()}/data",
            headers=fixture.member_a,
        )
        response = client.get(
            f"/api/public/dashboards/{token_a}/tiles/{fixture.pin_b}/data",
            headers=fixture.member_a,
        )
        assert response.status_code == missing.status_code == 404
        assert response.json() == missing.json()
    finally:
        get_settings.cache_clear()
        fixture.cleanup()


def test_non_read_dashboard_routes_reject_an_anonymous_share_token(
    monkeypatch,
) -> None:
    """Prove the negative surface with a VALID, live token.

    A share token grants read to a signed-in member and nothing else. Enumerated
    rather than assumed, so a future endpoint that forgets to gate on a session
    fails this test instead of silently shipping a mutation/management/trace/
    authoring hole on an anonymous surface.
    """
    _blank_bootstrap_env(monkeypatch)
    client = TestClient(create_app())
    fixture = _TwoWorkspaceFixture(client)
    try:
        token_a = fixture.create_share_link_for_a()
        legacy_base = (
            f"/api/workspaces/{fixture.workspace_a}/dashboards/{fixture.dashboard_a}"
        )
        public_base = f"/api/public/dashboards/{token_a}"

        legacy_attempts: list[tuple[str, str, object]] = [
            ("PUT", legacy_base, {"title": "Hijacked"}),
            ("DELETE", legacy_base, None),
            ("POST", f"{legacy_base}/restore", None),
            ("PUT", f"{legacy_base}/controls", {"version": 1, "filters": []}),
            ("PUT", f"{legacy_base}/visibility", {"visibility": "workspace"}),
            ("GET", f"{legacy_base}/shares", None),
            ("POST", f"{legacy_base}/shares/links", None),
            ("GET", f"{legacy_base}/operations", None),
            ("POST", f"{legacy_base}/tiles/rebuild", {}),
            ("POST", f"{legacy_base}/authoring/propose", {}),
            ("POST", f"{legacy_base}/authoring/revise-intent", {}),
            ("GET", f"{legacy_base}/tiles/{fixture.pin_a}/swap-options", None),
            ("POST", f"{legacy_base}/tiles/{fixture.pin_a}/swap", {}),
        ]
        for method, path, body in legacy_attempts:
            response = client.request(
                method,
                f"{path}?share_token={token_a}",
                json=body,
            )
            assert response.status_code == 401, (
                f"{method} {path} unexpectedly allowed a share token: "
                f"{response.status_code} {response.text}"
            )

        # UX-005 names refresh and trace explicitly among the capabilities a
        # share must NOT carry, and neither lives under the dashboards
        # router — so neither was covered by the enumeration above. A share
        # token must not requery a Pin nor open the agent trace behind a tile.
        refresh_and_trace: list[tuple[str, str, object]] = [
            (
                "POST",
                f"/api/workspaces/{fixture.workspace_a}/pins/{fixture.pin_a}/refresh",
                None,
            ),
            (
                "GET",
                f"/api/conversations/{uuid.uuid4()}/turns/{uuid.uuid4()}/trace",
                None,
            ),
        ]
        for method, path, body in refresh_and_trace:
            response = client.request(
                method,
                f"{path}?share_token={token_a}",
                json=body,
            )
            assert response.status_code in (401, 404), (
                f"{method} {path} unexpectedly allowed a share token: "
                f"{response.status_code} {response.text}"
            )

        public_attempts: list[tuple[str, str, object]] = [
            ("PUT", public_base, {"title": "Hijacked"}),
            ("DELETE", public_base, None),
            ("POST", f"{public_base}/tiles/{fixture.pin_a}/data", None),
        ]
        for method, path, body in public_attempts:
            response = client.request(method, path, json=body)
            assert response.status_code == 401, (
                f"{method} {path} unexpectedly allowed a share token: "
                f"{response.status_code} {response.text}"
            )
    finally:
        get_settings.cache_clear()
        fixture.cleanup()
