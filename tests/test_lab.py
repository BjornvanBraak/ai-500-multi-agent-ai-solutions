"""Offline tests: no Azure calls. Run with `uv run pytest`."""

from agent_framework_foundry import FoundryChatClient

from ai500_lab import mcp_server
from ai500_lab.agents import RESTART_LOG, build_agents, make_ops_mcp_tool, restart_service


class _NoCred:
    """Placeholder credential; never used because no request is sent."""

    async def get_token(self, *a, **k):  # pragma: no cover
        raise AssertionError("tests must not call Azure")


def _fake_client():
    return FoundryChatClient(
        project_endpoint="https://example.services.ai.azure.com/api/projects/p", model="gpt-4.1", credential=_NoCred()
    )


def test_mcp_tools_pure_functions():
    assert mcp_server.get_service_status("checkout-api")["status"] == "degraded"
    assert "error" in mcp_server.get_service_status("nope")
    assert mcp_server.search_runbooks("checkout 5xx")[0]["id"] == "RB-101"


async def test_mcp_server_over_stdio():
    async with make_ops_mcp_tool() as ops:
        names = {f.name for f in ops.functions}
        assert {"get_service_status", "search_runbooks", "list_services"} <= names


def test_restart_guardrail_blocks_non_allowlisted_service():
    RESTART_LOG.clear()
    assert restart_service.func(service="search-api", reason="x").startswith("REFUSED")
    assert restart_service.func(service="checkout-api", reason="RB-101").startswith("OK")
    assert RESTART_LOG == ["checkout-api"]


def test_only_remediation_delegation_requires_approval():
    agents = build_agents(_fake_client(), _fake_client(), ops_mcp=make_ops_mcp_tool())
    tools = {t.name: t for t in agents["orchestrator"].default_options["tools"]}
    assert tools["remediation_agent"].approval_mode == "always_require"
    assert tools["triage_agent"].approval_mode == "never_require"
    assert tools["comms_agent"].approval_mode == "never_require"
