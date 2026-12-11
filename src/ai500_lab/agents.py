"""Agent definitions: one orchestrator and three subagents.

Pattern: orchestrator-subagent ("agents as tools", a.k.a. hub-and-spoke).
The orchestrator never touches systems directly. It delegates to:

  triage_agent       reads health + runbooks through the Ops Knowledge MCP server
  remediation_agent  can restart services (the risky, write action)
  comms_agent        drafts a stakeholder status update (no tools)

Human-in-the-loop: the orchestrator's *delegation* to remediation_agent is
marked approval_mode="always_require". The run pauses and returns a
function_approval_request that a human must approve or reject.

Why gate at the delegation and not inside remediation_agent? In Agent
Framework, approvals requested by a child agent's own tools are NOT propagated
to the parent when the child is wrapped with `as_tool()`. So either gate the
delegation (done here), use ToolApprovalMiddleware rules on the child, or move
to a Workflow with request/response (see README exercises).
"""

from __future__ import annotations

import logging
import os
import sys
from collections.abc import Awaitable, Callable
from typing import Annotated

from agent_framework import Agent, FunctionInvocationContext, MCPStdioTool, tool
from agent_framework_foundry import FoundryChatClient

log = logging.getLogger("ai500_lab")

# In-memory "infrastructure" the remediation agent acts on.
RESTART_LOG: list[str] = []


# ---------------------------------------------------------------------------
# Middleware: a reusable cross-cutting concern (exam: "design middleware for
# logging, authorization, and exception handling").
# ---------------------------------------------------------------------------
async def log_tool_calls(context: FunctionInvocationContext, call_next: Callable[[], Awaitable[None]]) -> None:
    name = context.function.name
    log.info("tool-call  -> %s(%s)", name, context.arguments)
    try:
        await call_next()
    except Exception:
        log.exception("tool-call  !! %s failed", name)
        raise
    log.info("tool-call  <- %s", name)


# ---------------------------------------------------------------------------
# Local function tool for the remediation subagent.
# ---------------------------------------------------------------------------
ALLOWED_RESTART_TARGETS = {"checkout-api", "inventory-worker"}


@tool
def restart_service(
    service: Annotated[str, "Exact service name, e.g. checkout-api"],
    reason: Annotated[str, "Short justification that cites a runbook id"],
) -> str:
    """Perform a rolling restart of one service."""
    # Tool-level guardrail: validate inputs even after a human approved.
    if service not in ALLOWED_RESTART_TARGETS:
        return f"REFUSED: '{service}' is not on the restart allow-list {sorted(ALLOWED_RESTART_TARGETS)}."
    RESTART_LOG.append(service)
    return f"OK: rolling restart of {service} started. Reason recorded: {reason}"


# ---------------------------------------------------------------------------
# Clients
# ---------------------------------------------------------------------------
def make_client(model: str | None = None, credential=None) -> FoundryChatClient:
    """Foundry chat client. Endpoint/model come from env (.env) unless given."""
    if credential is None:
        from azure.identity.aio import AzureCliCredential

        credential = AzureCliCredential()
    return FoundryChatClient(
        project_endpoint=os.environ.get("FOUNDRY_PROJECT_ENDPOINT"),
        model=model or os.environ.get("FOUNDRY_MODEL"),
        credential=credential,
    )


def make_ops_mcp_tool() -> MCPStdioTool:
    """Local stdio MCP client that launches our Ops Knowledge server as a subprocess."""
    return MCPStdioTool(
        name="ops_knowledge",
        command=sys.executable,
        args=["-m", "ai500_lab.mcp_server"],
        description="Read-only service health and runbook search.",
        # Least privilege: only expose what triage needs.
        allowed_tools=["get_service_status", "search_runbooks", "list_services"],
        approval_mode="never_require",  # read-only, so no human gate
    )


# ---------------------------------------------------------------------------
# Agents
# ---------------------------------------------------------------------------
def build_agents(orchestrator_client, subagent_client, ops_mcp: MCPStdioTool) -> dict[str, Agent]:
    triage = Agent(
        client=subagent_client,
        name="triage_agent",
        description="Investigates an incident: checks service health and finds the relevant runbook.",
        instructions=(
            "You are an SRE triage specialist. Use the ops_knowledge tools to check the health of the "
            "services mentioned and find matching runbooks. Reply with: affected services + metrics, "
            "severity (SEV1-SEV3), the runbook id(s) and the recommended action. Do not invent data; "
            "if a tool returns an error, say so."
        ),
        tools=[ops_mcp],
        middleware=[log_tool_calls],
    )

    remediation = Agent(
        client=subagent_client,
        name="remediation_agent",
        description="Executes an approved remediation such as restarting exactly one service.",
        instructions=(
            "You execute remediation steps. Restart at most ONE service per request, using restart_service, "
            "and always pass a reason that cites the runbook id. Report the tool result verbatim."
        ),
        tools=[restart_service],
        middleware=[log_tool_calls],
    )

    comms = Agent(
        client=subagent_client,
        name="comms_agent",
        description="Writes a concise stakeholder status update for an incident.",
        instructions=(
            "Write a status update of at most 6 lines for non-technical stakeholders: impact, current "
            "status, next update time. No speculation, no internal hostnames."
        ),
    )

    orchestrator = Agent(
        client=orchestrator_client,
        name="incident_commander",
        instructions=(
            "You are the incident commander coordinating specialist agents. For each incident:\n"
            "1. Call triage_agent first.\n"
            "2. If triage recommends a restart, call remediation_agent with the single service and runbook id.\n"
            "   Do NOT ask for confirmation in text: the platform pauses this call for human approval automatically.\n"
            "   If the call is rejected, do not retry; recommend manual escalation to the owning team.\n"
            "3. Call comms_agent to draft the stakeholder update.\n"
            "Finish with a short summary: findings, actions taken (or declined), and the stakeholder update."
        ),
        tools=[
            triage.as_tool(arg_name="task", arg_description="What to investigate."),
            remediation.as_tool(
                arg_name="task",
                arg_description="The exact remediation to perform, including service and runbook id.",
                approval_mode="always_require",  # <-- human-in-the-loop gate
            ),
            comms.as_tool(arg_name="task", arg_description="Facts to base the status update on."),
        ],
        middleware=[log_tool_calls],
    )
    return {"triage": triage, "remediation": remediation, "comms": comms, "orchestrator": orchestrator}
