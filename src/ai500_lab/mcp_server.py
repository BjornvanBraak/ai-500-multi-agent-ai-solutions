"""Ops Knowledge MCP server (stdio).

A tiny, self-contained MCP server exposing read-only operational data that the
triage subagent consumes. All data is fake and in-memory so the lab needs no
backing services.

Run standalone to poke at it with an MCP inspector:
    uv run ops-mcp-server

Exam link (AI-500, "Build and integrate tool ecosystems"): this is the
"design and build MCP servers" piece. In production you would host the same
tools on Azure Functions (MCP extension) or expose an existing API through
Azure API Management's MCP server feature, and switch transport to
streamable-http.
"""

from __future__ import annotations

from mcp.server.mcpserver import MCPServer

SERVICES: dict[str, dict[str, str | float]] = {
    "checkout-api": {"status": "degraded", "error_rate": 0.18, "p95_ms": 2400, "owner": "payments-team"},
    "search-api": {"status": "healthy", "error_rate": 0.002, "p95_ms": 180, "owner": "discovery-team"},
    "inventory-worker": {"status": "down", "error_rate": 1.0, "p95_ms": 0, "owner": "supply-team"},
}

RUNBOOKS: list[dict[str, str]] = [
    {
        "id": "RB-101",
        "title": "checkout-api elevated 5xx",
        "body": "Check downstream payment-gateway latency. If gateway healthy, restart checkout-api pods "
        "(rolling). Escalate to payments-team if error rate > 25% for 10 min.",
    },
    {
        "id": "RB-204",
        "title": "inventory-worker not consuming queue",
        "body": "Verify Service Bus connection string in Key Vault has not rotated. Restart inventory-worker. "
        "If dead-letter count > 1000, page supply-team.",
    },
    {
        "id": "RB-300",
        "title": "General: safe restart policy",
        "body": "Restarts of customer-facing services require human approval from the on-call lead. "
        "Never restart more than one service at a time.",
    },
]

mcp = MCPServer(
    name="ops-knowledge",
    instructions="Read-only operational data: service health and runbooks.",
)


@mcp.tool()
def get_service_status(service: str) -> dict[str, str | float]:
    """Return current health metrics for a service (status, error_rate, p95_ms, owner)."""
    if service not in SERVICES:
        return {"error": f"unknown service '{service}'", "known_services": ", ".join(SERVICES)}
    return {"service": service, **SERVICES[service]}


@mcp.tool()
def search_runbooks(query: str) -> list[dict[str, str]]:
    """Keyword search over operational runbooks. Returns matching runbooks (id, title, body)."""
    terms = [t for t in query.lower().split() if len(t) > 2]
    hits = [rb for rb in RUNBOOKS if any(t in (rb["title"] + " " + rb["body"]).lower() for t in terms)]
    return hits or [RUNBOOKS[-1]]


@mcp.tool()
def list_services() -> list[str]:
    """List all known service names."""
    return list(SERVICES)


def main() -> None:
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
