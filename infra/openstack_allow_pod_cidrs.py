#!/usr/bin/env python3
"""Allow k0s pod traffic on weather-forecast Neutron ports.

This OpenStack cloud drops packets whose source or destination IP is not the
VM address. allowed_address_pairs are accepted by the API but are not enforced
on the dataplane, so Kubernetes node-to-node pod traffic times out. Disabling
port security on the cluster ports is required for k0s kube-router routing.
"""

from __future__ import annotations

import json
import os
import ssl
import sys
import urllib.error
import urllib.request

NAME_PREFIX = os.environ.get("NAME_PREFIX", "weather-forecast")


def _auth() -> tuple[str, dict[str, str]]:
    auth_url = os.environ["OS_AUTH_URL"].rstrip("/")
    if not auth_url.endswith("/v3"):
        auth_url += "/v3"
    domain = os.environ.get("OS_USER_DOMAIN_NAME", "Default")
    project_domain = os.environ.get("OS_PROJECT_DOMAIN_NAME", domain)
    body = {
        "auth": {
            "identity": {
                "methods": ["password"],
                "password": {
                    "user": {
                        "name": os.environ["OS_USERNAME"],
                        "domain": {"name": domain},
                        "password": os.environ["OS_PASSWORD"],
                    }
                },
            },
            "scope": {
                "project": {
                    "name": os.environ.get("OS_PROJECT_NAME", "student"),
                    "domain": {"name": project_domain},
                }
            },
        }
    }
    req = urllib.request.Request(
        auth_url + "/auth/tokens",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
    )
    ctx = ssl.create_default_context()
    with urllib.request.urlopen(req, context=ctx, timeout=30) as resp:
        token = resp.headers["X-Subject-Token"]
        catalog = json.loads(resp.read().decode())["token"]["catalog"]
    endpoints: dict[str, str] = {}
    for service in catalog:
        for endpoint in service.get("endpoints", []):
            if endpoint.get("interface") in ("public", "internal"):
                endpoints.setdefault(service["type"], endpoint["url"].rstrip("/"))
    return token, endpoints


def _request(method: str, url: str, token: str, payload: dict | None = None) -> dict:
    data = None if payload is None else json.dumps(payload).encode()
    req = urllib.request.Request(
        url,
        data=data,
        method=method,
        headers={"X-Auth-Token": token, "Content-Type": "application/json"},
    )
    ctx = ssl.create_default_context()
    with urllib.request.urlopen(req, context=ctx, timeout=30) as resp:
        raw = resp.read().decode()
        return json.loads(raw) if raw else {}


def main() -> int:
    token, endpoints = _auth()
    nova = endpoints["compute"]
    neutron = endpoints["network"]
    servers = _request("GET", nova + "/servers/detail", token)["servers"]
    updated = 0
    for server in servers:
        name = server.get("name") or ""
        if not name.startswith(NAME_PREFIX):
            continue
        if server.get("status") != "ACTIVE":
            continue
        ports = _request(
            "GET",
            neutron + f"/v2.0/ports?device_id={server['id']}",
            token,
        )["ports"]
        for port in ports:
            if port.get("port_security_enabled") is False:
                print(f"already open {name} {port['id']}")
                continue
            if port.get("allowed_address_pairs"):
                _request(
                    "PUT",
                    neutron + f"/v2.0/ports/{port['id']}",
                    token,
                    {"port": {"allowed_address_pairs": []}},
                )
            _request(
                "PUT",
                neutron + f"/v2.0/ports/{port['id']}",
                token,
                {"port": {"port_security_enabled": False, "security_groups": []}},
            )
            print(f"updated {name} {port['id']}")
            updated += 1
    print(f"ports_updated={updated}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except urllib.error.HTTPError as exc:
        print(f"OpenStack HTTP error: {exc.code}", file=sys.stderr)
        raise SystemExit(1)
