import sys
from pathlib import Path
from unittest.mock import Mock

import pytest


@pytest.fixture
def verifier(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import verify_live

    monkeypatch.setattr(verify_live, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(verify_live, "verify_auth_discovery", Mock())
    monkeypatch.setattr(verify_live, "acquire_token_m", Mock(return_value="test-token"))
    monkeypatch.setattr(verify_live, "run_inspector", Mock())
    return verify_live


@pytest.mark.parametrize("target", ["local", "gateway"])
def test_target_selects_only_its_own_file(verifier, target, tmp_path, monkeypatch):
    urls = {
        "local": "http://127.0.0.1:8100/mcp",
        "gateway": "https://gateway.example.com/service/mcp",
    }
    for name, url in urls.items():
        (tmp_path / f".env.verify_live.{name}").write_text(
            f"MCP_RESOURCE_URL={url}\n"
            f"ENTRA_TENANT_ID=tenant-{name}\n"
            f"ENTRA_MCP_CLIENT_ID=mcp-{name}\n"
            f"ENTRA_LIVE_TEST_CLIENT_ID=client-{name}\n"
            f"PORTKEY_API_KEY=key-{name}\n"
            f"MCP_LIVE_TEST_QUERY=query-{name}\n"
        )
    monkeypatch.setenv("MCP_RESOURCE_URL", "https://wrong.example.com/mcp")
    monkeypatch.setenv("ENTRA_MCP_SCOPE", "wrong-scope")
    monkeypatch.setattr(sys, "argv", ["verify_live.py", "--target", target])
    verifier.main()

    scope = f"api://mcp-{target}/access_as_user"
    verifier.verify_auth_discovery.assert_called_once_with(
        urls[target], scope, f"https://login.microsoftonline.com/tenant-{target}/v2.0",
        gateway=target == "gateway",
    )
    verifier.acquire_token_m.assert_called_once_with(
        f"tenant-{target}", f"client-{target}", scope
    )
    assert verifier.run_inspector.call_args.kwargs["api_key"] == (
        "key-gateway" if target == "gateway" else None
    )
    assert verifier.run_inspector.call_args.args[:3] == (
        urls[target], "test-token", f"query-{target}"
    )


def test_missing_gateway_file_stops_before_login(verifier, monkeypatch):
    monkeypatch.setattr(sys, "argv", ["verify_live.py", "--target", "gateway"])
    with pytest.raises(RuntimeError, match=r"\.env\.verify_live\.gateway\.example"):
        verifier.main()
    verifier.verify_auth_discovery.assert_not_called()
    verifier.acquire_token_m.assert_not_called()


def test_missing_gateway_key_stops_before_login(verifier, tmp_path, monkeypatch):
    (tmp_path / ".env.verify_live.gateway").write_text(
        "MCP_RESOURCE_URL=https://gateway.example.com/service/mcp\n"
        "ENTRA_TENANT_ID=tenant\nENTRA_MCP_CLIENT_ID=mcp\n"
        "ENTRA_LIVE_TEST_CLIENT_ID=client\n"
    )
    monkeypatch.setenv("PORTKEY_API_KEY", "shell-key")
    monkeypatch.setattr(sys, "argv", ["verify_live.py", "--target", "gateway"])
    with pytest.raises(RuntimeError, match="PORTKEY_API_KEY"):
        verifier.main()
    verifier.acquire_token_m.assert_not_called()
