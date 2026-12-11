from __future__ import annotations

import socket
from types import SimpleNamespace

import pytest

from app.bot_gateway import BotGateway, _public_https_url


def test_endpoint_requires_https():
    with pytest.raises(ValueError):
        _public_https_url("http://example.com")


def test_endpoint_rejects_private_dns(monkeypatch):
    monkeypatch.setattr(
        socket, "getaddrinfo",
        lambda *args, **kwargs: [(None, None, None, None, ("127.0.0.1", 443))],
    )
    with pytest.raises(ValueError, match="public IP"):
        _public_https_url("https://bot.example.com")


def test_public_record_never_exposes_secret_reference():
    record = {"tenant_id": "tenant-a", "bot_id": "bot-1", "secret_arn": "arn:secret"}
    assert BotGateway.public_record(record) == {"tenant_id": "tenant-a", "bot_id": "bot-1"}


def test_side_effecting_capability_fails_closed(monkeypatch):
    gateway = BotGateway.__new__(BotGateway)
    gateway.get = lambda tenant_id, bot_id: {
        "tenant_id": tenant_id,
        "bot_id": bot_id,
        "capabilities": ["write:send-email"],
        "secret_arn": "arn:secret",
    }
    gateway.secrets = SimpleNamespace(
        get_secret_value=lambda **kwargs: {"SecretString": "do-not-leak"}
    )
    with pytest.raises(PermissionError, match="crushia_policy_required"):
        gateway.invoke_read("tenant-a", "bot-1", "write:send-email", {})


def test_unknown_capability_fails_closed():
    gateway = BotGateway.__new__(BotGateway)
    gateway.get = lambda tenant_id, bot_id: {
        "tenant_id": tenant_id,
        "bot_id": bot_id,
        "capabilities": ["read:search"],
        "secret_arn": "arn:secret",
    }
    with pytest.raises(PermissionError, match="capability_not_registered"):
        gateway.invoke_read("tenant-a", "bot-1", "read:admin", {})


def test_read_capability_path_traversal_rejected():
    gateway = BotGateway.__new__(BotGateway)
    gateway.get = lambda tenant_id, bot_id: {
        "tenant_id": tenant_id,
        "bot_id": bot_id,
        "capabilities": ["read:../admin"],
        "secret_arn": "arn:secret",
    }
    with pytest.raises(PermissionError, match="invalid_bot_capability_name"):
        gateway.invoke_read("tenant-a", "bot-1", "read:../admin", {})


def test_customer_bot_egress_fails_closed_without_controlled_proxy(monkeypatch):
    monkeypatch.delenv("HIOP_BOT_EGRESS_PROXY", raising=False)
    gateway = BotGateway.__new__(BotGateway)
    gateway.egress_proxy = ""
    with pytest.raises(RuntimeError, match="HIOP_BOT_EGRESS_PROXY is not configured"):
        gateway._outbound_proxy()


def test_customer_bot_egress_requires_https_proxy():
    gateway = BotGateway.__new__(BotGateway)
    gateway.egress_proxy = "http://proxy.internal:8080"
    with pytest.raises(RuntimeError, match="must be an HTTPS proxy"):
        gateway._outbound_proxy()
