"""Exercise rotation and revocation using a real isolated membership."""

import asyncio
from uuid import uuid4

import pytest
import sqlalchemy as sa

from backend.shared.config import McpClient, Settings, get_settings
from backend.shared.db import metadata_session
from backend.storage import mcp_access, mcp_discovery, mcp_oauth
from backend.storage.tests.test_file_sources import install as install

ISSUER = "https://assistant.example.test"
VERIFIER = "0123456789abcdef" * 4
CHALLENGE = "qK5ubukpq-o6_PxSWMjM1vhSc-DUYm0mxyefMlD3fI4"


@pytest.fixture
def configured(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "etchbi_session_secret", str(uuid4()) * 2)
    monkeypatch.setattr(settings, "etchbi_mcp_oauth_origin", ISSUER)
    return settings


@pytest.mark.parametrize(
    "origin",
    [
        "http://example.test",
        "https://test:invalid",
        "https://example.test/mcp",
        "https://someone@example.test",
        "https://example.test?host=x",
        "https://example.test#fragment",
        "https://a.test\\example.test",
    ],
)
def test_issuer_must_be_an_explicit_https_origin(origin):
    with pytest.raises(ValueError):
        Settings(
            _env_file=None,
            etchbi_mcp_oauth_origin=origin,
            etchbi_session_secret=str(uuid4()) * 2,
        )


async def exchange(code, verifier=VERIFIER):
    async with metadata_session() as session, session.begin():
        return await mcp_oauth.exchange(
            session, code, verifier, client=McpClient.CHATGPT
        )


async def rotate(secret):
    async with metadata_session() as session, session.begin():
        return await mcp_oauth.rotate(session, secret, client=McpClient.CHATGPT)


async def authenticate(token):
    async with metadata_session() as session:
        return await mcp_access.authenticate_token(session, token)


async def decide(account, intent="one", approve=True):
    async with metadata_session() as session, session.begin():
        return await mcp_oauth.decide(
            session,
            workspace=account[0],
            user=account[1],
            request_id=intent,
            challenge=CHALLENGE,
            approved=approve,
            client=McpClient.CHATGPT,
        )


@pytest.mark.asyncio
async def test_only_one_exchange_and_rotation_replay_retires_the_family(
    install, configured
):
    owner, other = install
    assert await decide(owner, "denied", False) is None
    with pytest.raises(ValueError):
        await decide(other, "denied")
    code = await decide(owner)
    with pytest.raises(ValueError):
        await decide(owner)
    assert await exchange(code, "b" * 64) is None
    first, second = await asyncio.gather(exchange(code), exchange(code))
    assert bool(first) != bool(second)
    pair = first or second
    assert pair and await authenticate(pair.refresh_token) is None
    principal = await authenticate(pair.access_token)
    assert principal and principal.access == "read"
    assert (principal.workspace_id, principal.user_id) == owner
    async with metadata_session() as session:
        listed = await mcp_access.list_tokens(session, owner[1], owner[0])
        assert len(listed) == 1 and listed[0].client == "ChatGPT"
        assert not await mcp_access.list_tokens(session, other[1], other[0])
        hashes_row = (
            await session.execute(
                sa.text("SELECT digest, refresh_hash FROM mcp_tokens WHERE id=:id"),
                {"id": principal.token_id},
            )
        ).one()
        assert hashes_row == (
            mcp_oauth.digest(pair.access_token),
            mcp_oauth.digest(pair.refresh_token),
        )
    renewed = await rotate(pair.refresh_token)
    assert renewed and renewed != pair
    assert not await authenticate(pair.access_token)
    assert await authenticate(renewed.access_token) == principal
    assert not await rotate("invalid")
    assert await authenticate(renewed.access_token) == principal
    assert not await rotate(pair.refresh_token)
    assert not await authenticate(renewed.access_token)
    assert not await rotate(renewed.refresh_token)


@pytest.mark.asyncio
async def test_access_is_bound_to_expiry_issuer_and_live_membership(
    install, configured, monkeypatch
):
    owner, _ = install
    pair = await exchange(await decide(owner))
    assert pair
    principal = await authenticate(pair.access_token)
    assert principal
    for bad in (None, "https://new.example.test"):
        monkeypatch.setattr(configured, "etchbi_mcp_oauth_origin", bad)
        assert not await authenticate(pair.access_token)
        assert not await rotate(pair.refresh_token)
        async with metadata_session() as session:
            with pytest.raises(mcp_access.McpAccessDenied):
                await mcp_access.require_current_principal(session, principal)
    monkeypatch.setattr(configured, "etchbi_mcp_oauth_origin", ISSUER)
    async with metadata_session() as session, session.begin():
        await session.execute(
            sa.text("UPDATE mcp_tokens SET expires_at=now() WHERE id=:id"),
            {"id": principal.token_id},
        )
    assert not await authenticate(pair.access_token)
    async with metadata_session() as session:
        assert not list(
            await session.scalars(mcp_discovery.viewable_datasets(principal))
        )
        with pytest.raises(mcp_access.McpAccessDenied):
            await mcp_access.require_current_principal(session, principal)
    renewed = await rotate(pair.refresh_token)
    assert renewed and await authenticate(renewed.access_token)
    async with metadata_session() as session, session.begin():
        assert await mcp_access.revoke_token(
            session, owner[1], owner[0], principal.token_id
        )
    assert not await authenticate(renewed.access_token)
    assert not await rotate(renewed.refresh_token)


def test_client_selection_defaults_to_prior_deployments_and_rejects_mistakes():
    options = {
        "_env_file": None,
        "etchbi_mcp_oauth_origin": ISSUER,
        "etchbi_session_secret": str(uuid4()) * 2,
    }
    assert Settings(**options).enabled_mcp_clients == (McpClient.CHATGPT,)
    assert Settings(
        **options, etchbi_mcp_oauth_clients=" Claude, chatGPT "
    ).enabled_mcp_clients == (
        McpClient.CHATGPT,
        McpClient.CLAUDE,
    )
    for value in ["", "unregistered", "claude,unknown", "claude,"]:
        with pytest.raises(ValueError):
            Settings(**options, etchbi_mcp_oauth_clients=value)


@pytest.mark.asyncio
async def test_disabled_client_loses_reads_while_personal_tokens_remain_valid(
    install, configured, monkeypatch
):
    from backend.storage.tests.test_file_sources import _import, _orders

    owner, _ = install
    dataset = await _import(owner, await _orders())
    monkeypatch.setattr(configured, "etchbi_mcp_oauth_clients", "chatgpt,claude")
    web = await exchange(await decide(owner))
    approved = await authenticate(web.access_token)
    assert approved
    async with metadata_session() as session, session.begin():
        _, personal = await mcp_access.create_token(session, owner[1], owner[0])
        assert list(
            await session.scalars(mcp_discovery.viewable_datasets(approved))
        ) == [dataset.id]
    monkeypatch.setattr(configured, "etchbi_mcp_oauth_clients", "claude")
    assert not await authenticate(web.access_token)
    assert not await rotate(web.refresh_token)
    local = await authenticate(personal)
    assert local
    async with metadata_session() as session:
        assert not list(
            await session.scalars(mcp_discovery.viewable_datasets(approved))
        )
        with pytest.raises(mcp_access.McpAccessDenied):
            await mcp_access.require_current_principal(session, approved)
        assert list(await session.scalars(mcp_discovery.viewable_datasets(local))) == [
            dataset.id
        ]
        await mcp_access.require_current_principal(session, local)
