"""Tenant-isolated customer bot registry and read-only REST connector.

Bot credentials are stored in AWS Secrets Manager. DynamoDB stores metadata only.
Connected capabilities are descriptive, never authority grants. Side-effecting
invocations are refused until a CRUSHIA policy for that effect is configured.
"""
from __future__ import annotations

import ipaddress
import os
import re
import socket
import uuid
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlparse

import boto3
from boto3.dynamodb.conditions import Key
import httpx
from botocore.exceptions import ClientError


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _public_https_url(value: str) -> str:
    parsed = urlparse(value)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError("Bot endpoint must be an HTTPS URL without embedded credentials")
    try:
        addresses = socket.getaddrinfo(parsed.hostname, parsed.port or 443, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise ValueError("Bot endpoint hostname could not be resolved") from exc
    for item in addresses:
        ip = ipaddress.ip_address(item[4][0])
        if not ip.is_global:
            raise ValueError("Bot endpoint must resolve only to public IP addresses")
    return value.rstrip("/")


class BotGateway:
    def __init__(self) -> None:
        self.region = os.getenv("AWS_REGION", "us-east-1")
        self.table_name = os.getenv("HIOP_BOT_REGISTRY_TABLE", "")
        self.secrets = boto3.client("secretsmanager", region_name=self.region)
        self.dynamodb = boto3.resource("dynamodb", region_name=self.region)
        self.table = self.dynamodb.Table(self.table_name) if self.table_name else None
        self.egress_proxy = os.getenv("HIOP_BOT_EGRESS_PROXY", "").strip()

    def _outbound_proxy(self) -> str:
        """Require a controlled HTTPS egress proxy for all customer-controlled destinations.

        The proxy must resolve destinations itself and deny loopback, private, link-local,
        multicast, reserved, and cloud metadata ranges on every connection. Direct egress
        is deliberately disabled to prevent DNS-rebinding/SSRF bypasses.
        """
        if not self.egress_proxy:
            raise RuntimeError("HIOP_BOT_EGRESS_PROXY is not configured; customer bot egress is disabled")
        parsed = urlparse(self.egress_proxy)
        if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
            raise RuntimeError("HIOP_BOT_EGRESS_PROXY must be an HTTPS proxy URL without embedded credentials")
        return self.egress_proxy

    def _table(self):
        if self.table is None:
            raise RuntimeError("HIOP_BOT_REGISTRY_TABLE is not configured")
        return self.table

    def register(self, tenant_id: str, *, name: str, endpoint: str, capabilities: list[str], credential: str) -> dict[str, Any]:
        if not name.strip() or not credential.strip():
            raise ValueError("Bot name and credential are required")
        safe_endpoint = _public_https_url(endpoint)
        clean_caps = sorted({c.strip() for c in capabilities if c.strip()})
        if not clean_caps or len(clean_caps) > 50 or any(len(c) > 100 for c in clean_caps):
            raise ValueError("Provide 1–50 capability names, each no longer than 100 characters")
        bot_id = "bot_" + uuid.uuid4().hex
        secret_name = f"hiop/customer-bots/{tenant_id}/{bot_id}"
        secret = self.secrets.create_secret(
            Name=secret_name,
            SecretString=credential,
            Description="Customer-owned bot credential; metadata is stored separately.",
        )
        item = {
            "tenant_id": tenant_id,
            "bot_id": bot_id,
            "name": name.strip()[:120],
            "connection_type": "rest",
            "endpoint": safe_endpoint,
            "capabilities": clean_caps,
            "secret_arn": secret["ARN"],
            "status": "registered",
            "created_at": _now(),
            "updated_at": _now(),
        }
        try:
            self._table().put_item(
                Item=item,
                ConditionExpression="attribute_not_exists(tenant_id) AND attribute_not_exists(bot_id)",
            )
        except Exception:
            self.secrets.delete_secret(SecretId=secret["ARN"], ForceDeleteWithoutRecovery=True)
            raise
        return self.public_record(item)

    @staticmethod
    def public_record(item: dict[str, Any]) -> dict[str, Any]:
        return {k: v for k, v in item.items() if k not in {"secret_arn", "credential"}}

    def list(self, tenant_id: str) -> list[dict[str, Any]]:
        response = self._table().query(
            KeyConditionExpression=Key("tenant_id").eq(tenant_id)
        )
        return [self.public_record(x) for x in response.get("Items", [])]

    def get(self, tenant_id: str, bot_id: str) -> dict[str, Any] | None:
        item = self._table().get_item(Key={"tenant_id": tenant_id, "bot_id": bot_id}).get("Item")
        return item

    def remove(self, tenant_id: str, bot_id: str) -> bool:
        item = self.get(tenant_id, bot_id)
        if not item:
            return False
        self._table().delete_item(
            Key={"tenant_id": tenant_id, "bot_id": bot_id},
            ConditionExpression="attribute_exists(bot_id)",
        )
        try:
            self.secrets.delete_secret(SecretId=item["secret_arn"], ForceDeleteWithoutRecovery=True)
        except ClientError:
            pass
        return True

    def test_connection(self, tenant_id: str, bot_id: str) -> dict[str, Any]:
        item = self.get(tenant_id, bot_id)
        if not item:
            raise KeyError("bot_not_found")
        secret = self.secrets.get_secret_value(SecretId=item["secret_arn"])["SecretString"]
        async_result = httpx.get
        try:
            response = async_result(
                item["endpoint"] + "/health",
                headers={"Authorization": f"Bearer {secret}", "X-HIOP-Connection-Test": "true"},
                timeout=8.0,
                follow_redirects=False,
                proxy=self._outbound_proxy(),
                trust_env=False,
            )
            ok = 200 <= response.status_code < 300
            state = "connected" if ok else "unhealthy"
            detail = {"http_status": response.status_code}
        except httpx.HTTPError as exc:
            state, detail = "unreachable", {"error": type(exc).__name__}
        self._table().update_item(
            Key={"tenant_id": tenant_id, "bot_id": bot_id},
            UpdateExpression="SET #s=:s, updated_at=:t",
            ExpressionAttributeNames={"#s": "status"},
            ExpressionAttributeValues={":s": state, ":t": _now()},
        )
        return {"bot_id": bot_id, "status": state, **detail}

    def invoke_read(self, tenant_id: str, bot_id: str, capability: str, payload: dict[str, Any]) -> dict[str, Any]:
        item = self.get(tenant_id, bot_id)
        if not item:
            raise KeyError("bot_not_found")
        if capability not in item["capabilities"]:
            raise PermissionError("capability_not_registered")
        # Discovery and connectivity do not confer permission to perform effects.
        if not capability.startswith("read:"):
            raise PermissionError("crushia_policy_required_for_side_effecting_bot_actions")
        tool_name = capability.removeprefix("read:")
        if not re.fullmatch(r"[A-Za-z0-9_.-]{1,80}", tool_name):
            raise PermissionError("invalid_bot_capability_name")
        secret = self.secrets.get_secret_value(SecretId=item["secret_arn"])["SecretString"]
        response = httpx.post(
            item["endpoint"] + "/tools/" + tool_name,
            json={"input": payload, "tenant_id": tenant_id},
            headers={"Authorization": f"Bearer {secret}", "X-HIOP-Tenant": tenant_id},
            timeout=20.0,
            follow_redirects=False,
            proxy=self._outbound_proxy(),
            trust_env=False,
        )
        response.raise_for_status()
        return {"bot_id": bot_id, "capability": capability, "result": response.json()}
