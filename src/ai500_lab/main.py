"""Run the incident-commander orchestrator with a human approval loop.

    uv run ai500-lab                                  # interactive approval (y/n)
    uv run ai500-lab --approve auto                   # approve everything (demo/CI)
    uv run ai500-lab --approve deny                   # reject everything
    uv run ai500-lab "inventory-worker stopped processing orders"
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
from contextlib import AsyncExitStack

from agent_framework import Message
from dotenv import load_dotenv

from ai500_lab.agents import RESTART_LOG, build_agents, make_client, make_ops_mcp_tool

DEFAULT_INCIDENT = "Customers report checkout failures since 09:40. Investigate and fix if safe."


def ask_human(name: str, arguments: object, mode: str) -> bool:
    if mode == "auto":
        print(f"[auto-approve] {name}({arguments})")
        return True
    if mode == "deny":
        print(f"[auto-deny] {name}({arguments})")
        return False
    answer = input(f"\nAPPROVAL NEEDED -> {name}\n  args: {arguments}\n  approve? [y/N] ")
    return answer.strip().lower() in {"y", "yes"}


async def run(incident: str, approve_mode: str) -> str:
    async with AsyncExitStack() as stack:
        from azure.identity.aio import AzureCliCredential

        credential = await stack.enter_async_context(AzureCliCredential())
        ops_mcp = await stack.enter_async_context(make_ops_mcp_tool())  # starts the MCP subprocess

        orchestrator_client = make_client(os.environ.get("FOUNDRY_MODEL"), credential)
        subagent_client = make_client(
            os.environ.get("FOUNDRY_SUBAGENT_MODEL") or os.environ.get("FOUNDRY_MODEL"), credential
        )
        orchestrator = build_agents(orchestrator_client, subagent_client, ops_mcp)["orchestrator"]

        # Short-term memory: the session carries the conversation AND the pending
        # approval requests, so the resume must use the same session object.
        session = orchestrator.create_session()
        current: str | list[Message] = incident

        for _ in range(5):  # loop control: bounded number of approval rounds
            result = await orchestrator.run(current, session=session)
            requests = [r for r in result.user_input_requests if r.function_call is not None]
            if not requests:
                return result.text
            current = [
                Message(
                    role="user",
                    contents=[
                        r.to_function_approval_response(
                            ask_human(r.function_call.name, r.function_call.arguments, approve_mode)
                        )
                    ],
                )
                for r in requests
            ]
        return "Stopped: too many approval rounds."


def cli() -> None:
    load_dotenv()
    parser = argparse.ArgumentParser(description="AI-500 multi-agent incident lab")
    parser.add_argument("incident", nargs="?", default=DEFAULT_INCIDENT)
    parser.add_argument("--approve", choices=["ask", "auto", "deny"], default="ask")
    parser.add_argument("-v", "--verbose", action="store_true", help="log every tool call")
    args = parser.parse_args()
    logging.basicConfig(level=logging.WARNING, format="%(message)s")
    logging.getLogger("ai500_lab").setLevel(logging.INFO if args.verbose else logging.WARNING)

    for var in ("FOUNDRY_PROJECT_ENDPOINT", "FOUNDRY_MODEL"):
        if not os.environ.get(var):
            raise SystemExit(f"Missing {var}. Copy .env.example to .env and fill it in.")

    print(asyncio.run(run(args.incident, args.approve)))
    print(f"\n[restart log] {RESTART_LOG or 'no restarts performed'}")


if __name__ == "__main__":
    cli()
