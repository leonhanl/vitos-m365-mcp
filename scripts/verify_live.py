"""Verify Microsoft 365 access directly on localhost or through the AI Gateway.

This script uses MSAL only to obtain a real delegated Token M through Device Code
Flow. It then delegates MCP protocol verification and the real tool call to the
official MCP Inspector CLI. Tokens are never printed or placed in command arguments.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import httpx
import msal
from dotenv import dotenv_values

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def load_config(target: str) -> dict[str, str]:
    path = PROJECT_ROOT / f".env.verify_live.{target}"
    if not path.is_file():
        raise RuntimeError(f"Missing {path.name}. Copy {path.name}.example and fill it in.")

    # Keep choices independent of any service settings exported in the shell.
    values = dotenv_values(path, interpolate=False)
    config = {key: value.strip() for key, value in values.items() if value and value.strip()}
    for key in (
        "MCP_RESOURCE_URL",
        "ENTRA_TENANT_ID",
        "ENTRA_MCP_CLIENT_ID",
        "ENTRA_LIVE_TEST_CLIENT_ID",
    ):
        if not config.get(key) or config[key].startswith("<"):
            raise RuntimeError(f"Set {key} in {path.name}.")

    if target == "gateway" and (
        not config.get("PORTKEY_API_KEY") or config["PORTKEY_API_KEY"].startswith("<")
    ):
        raise RuntimeError(f"Set PORTKEY_API_KEY in {path.name}.")

    try:
        url = urlsplit(config["MCP_RESOURCE_URL"])
        port = url.port
    except ValueError:
        raise RuntimeError(f"Invalid MCP_RESOURCE_URL in {path.name}.") from None
    if (
        url.scheme not in {"http", "https"}
        or not url.hostname
        or url.username is not None
        or url.query
        or url.fragment
    ):
        raise RuntimeError(f"Expected an HTTP(S) MCP endpoint in {path.name}.")
    loopback = url.hostname in {"localhost", "127.0.0.1", "::1"}
    if target == "local" and not loopback:
        raise RuntimeError(f"Use a loopback address in {path.name}.")
    if target == "gateway" and loopback and port == 8001:
        raise RuntimeError(f"Set the AI Gateway endpoint in {path.name}.")
    return config


def protected_resource_metadata_url(resource_url: str) -> str:
    parsed = urlsplit(resource_url)
    path = parsed.path if parsed.path != "/" else ""
    return urlunsplit(
        (
            parsed.scheme,
            parsed.netloc,
            f"/.well-known/oauth-protected-resource{path}",
            "",
            "",
        )
    )


def health_url(resource_url: str) -> str:
    parsed = urlsplit(resource_url)
    return urlunsplit((parsed.scheme, parsed.netloc, "/health", "", ""))


def acquire_token_m(tenant_id: str, test_client_id: str, scope: str) -> str:
    application = msal.PublicClientApplication(
        client_id=test_client_id,
        authority=f"https://login.microsoftonline.com/{tenant_id}",
    )
    flow = application.initiate_device_flow(scopes=[scope])
    message = flow.get("message") if isinstance(flow, dict) else None
    if not isinstance(message, str):
        raise RuntimeError("Microsoft Entra did not start Device Code Flow.")

    print(message, file=sys.stderr, flush=True)
    result = application.acquire_token_by_device_flow(flow)
    token = result.get("access_token") if isinstance(result, dict) else None
    if isinstance(token, str) and token.strip():
        return token

    error_code = result.get("error") if isinstance(result, dict) else None
    raise RuntimeError(f"Could not acquire Token M (error={error_code or 'unknown'}).")


def verify_auth_discovery(
    resource_url: str,
    expected_scope: str,
    expected_issuer: str,
    *,
    gateway: bool = False,
) -> None:
    metadata_url = protected_resource_metadata_url(resource_url)
    with httpx.Client(timeout=10.0, follow_redirects=False) as client:
        health = client.get(health_url(resource_url))
        health.raise_for_status()
        status = health.json()
        if gateway:
            if status.get("status") != "healthy":
                raise RuntimeError("Unexpected gateway health response.")
        elif status != {"status": "ok"}:
            raise RuntimeError("Unexpected health response.")

        challenge = client.post(resource_url)
        if challenge.status_code != 401:
            raise RuntimeError(
                f"Anonymous MCP request returned {challenge.status_code}, expected 401."
            )
        if metadata_url not in challenge.headers.get("www-authenticate", ""):
            raise RuntimeError("401 response does not reference MCP resource metadata.")

        metadata = client.get(metadata_url)
        metadata.raise_for_status()
        payload = metadata.json()
        if payload.get("resource") != resource_url:
            raise RuntimeError("Protected resource metadata has the wrong resource URL.")
        scopes = payload.get("scopes_supported")
        required = {"mcp:tools:list", "mcp:tools:call"} if gateway else {expected_scope}
        if not isinstance(scopes, list) or not required.issubset(scopes):
            raise RuntimeError("Protected resource metadata is missing the MCP scope.")
        authorization_servers = payload.get("authorization_servers")
        if (
            not isinstance(authorization_servers, list)
            or (resource_url if gateway else expected_issuer) not in authorization_servers
        ):
            raise RuntimeError(
                "Protected resource metadata has the wrong authorization server."
            )

    print("✓ Health, 401 challenge, and protected resource metadata are valid.")


def run_inspector(
    resource_url: str,
    token_m: str,
    query: str,
    inspector_package: str,
    api_key: str | None = None,
) -> None:
    if shutil.which("npx") is None:
        raise RuntimeError("npx is required. Install a supported Node.js release first.")

    headers = {"Authorization": f"Bearer {token_m}"}
    if api_key:
        headers["x-portkey-api-key"] = api_key
    config = {
        "mcpServers": {
            "vitos-m365-mcp": {
                "type": "http",
                "url": resource_url,
                "headers": headers,
            }
        }
    }

    config_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            prefix="vitos-m365-mcp-live-",
            suffix=".json",
            delete=False,
        ) as config_file:
            config_path = Path(config_file.name)
            os.chmod(config_path, 0o600)
            json.dump(config, config_file)

        environment = os.environ.copy()
        environment.pop("MCP_CATALOG_PATH", None)
        base_command = [
            "npx",
            "-y",
            inspector_package,
            "--cli",
            "--config",
            str(config_path),
            "--server",
            "vitos-m365-mcp",
        ]

        print("\nListing tools with the official MCP Inspector...")
        subprocess.run(
            [*base_command, "--method", "tools/list"],
            check=True,
            env=environment,
        )

        print("\nCalling real search_sharepoint through MCP -> OBO -> Graph...")
        subprocess.run(
            [
                *base_command,
                "--method",
                "tools/call",
                "--tool-name",
                "search_sharepoint",
                "--tool-args-json",
                json.dumps({"query": query, "top": 1}),
            ],
            check=True,
            env=environment,
        )
    finally:
        if config_path is not None:
            config_path.unlink(missing_ok=True)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Run a live SharePoint search through the selected MCP endpoint."
    )
    parser.add_argument(
        "--target",
        choices=("local", "gateway"),
        required=True,
        help="local: direct MCP access (.env.verify_live.local). "
        "gateway: via AI Gateway (.env.verify_live.gateway).",
    )
    target = parser.parse_args().target
    config = load_config(target)
    resource_url = config["MCP_RESOURCE_URL"]
    print(f"Live verification [.env.verify_live.{target}]: {resource_url}", flush=True)
    tenant_id = config["ENTRA_TENANT_ID"]
    mcp_client_id = config["ENTRA_MCP_CLIENT_ID"]
    test_client_id = config["ENTRA_LIVE_TEST_CLIENT_ID"]
    required_scope = config.get("ENTRA_REQUIRED_SCOPE", "access_as_user")
    scope = config.get("ENTRA_MCP_SCOPE", f"api://{mcp_client_id}/{required_scope}")
    query = config.get("MCP_LIVE_TEST_QUERY", "VPN")
    inspector_package = config.get(
        "MCP_INSPECTOR_PACKAGE", "@modelcontextprotocol/inspector@2.2.0"
    )

    expected_issuer = f"https://login.microsoftonline.com/{tenant_id}/v2.0"
    gateway = target == "gateway"
    verify_auth_discovery(resource_url, scope, expected_issuer, gateway=gateway)
    token_m = acquire_token_m(tenant_id, test_client_id, scope)
    try:
        run_inspector(
            resource_url, token_m, query, inspector_package,
            api_key=config["PORTKEY_API_KEY"] if gateway else None,
        )
    finally:
        token_m = ""

    print(f"\n✓ Live verification passed [{target}]: {resource_url}")


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, httpx.HTTPError, subprocess.CalledProcessError) as exc:
        print(f"\nLive verification failed: {exc}", file=sys.stderr)
        raise SystemExit(1) from None
