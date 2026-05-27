#!/usr/bin/env python3
"""Local MCP client for exercising all Kubernetes tools in server.py."""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import sys
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import Any

import anyio
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.types import CallToolResult, TextContent


EXPECTED_KUBERNETES_TOOLS = {
    "kubernetes_namespaces",
    "kubernetes_pods",
    "kubernetes_nodes",
    "kubernetes_analyze_events",
    "kubernetes_describe_pod",
    "kubernetes_pod_logs",
}


@dataclass
class ToolCheck:
    name: str
    status: str
    arguments: dict[str, Any]
    result: dict[str, Any] | None = None
    error: str | None = None


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Start the local MCP server over stdio and test every Kubernetes MCP tool."
        )
    )
    parser.add_argument(
        "--server",
        default=str(Path(__file__).with_name("server.py")),
        help="Path to the MCP server script. Defaults to ./server.py.",
    )
    parser.add_argument(
        "--python",
        default=sys.executable,
        help="Python executable used to launch the MCP server.",
    )
    parser.add_argument(
        "--namespace",
        help=(
            "Namespace used for pod listing and pod-specific tests. "
            "When omitted, pods are listed across all namespaces."
        ),
    )
    parser.add_argument(
        "--pod",
        help="Pod name for describe/log tests. Defaults to the first listed pod.",
    )
    parser.add_argument(
        "--container",
        help="Container name for the pod logs test.",
    )
    parser.add_argument(
        "--tail-lines",
        type=int,
        default=50,
        help="Number of log lines to request for kubernetes_pod_logs.",
    )
    parser.add_argument(
        "--previous",
        action="store_true",
        help="Request logs for the previous terminated container instance.",
    )
    parser.add_argument(
        "--timeout-seconds",
        type=float,
        default=60.0,
        help="MCP request timeout per tool call.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Emit full JSON results instead of the compact human summary.",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help=(
            "Exit non-zero when a tool returns ok=false or pod-specific tests "
            "cannot run because no pod is available."
        ),
    )
    parser.add_argument(
        "--server-stderr",
        choices=("quiet", "show"),
        default="quiet",
        help="Show or suppress diagnostic stderr from the MCP server process.",
    )
    return parser.parse_args()


def decode_tool_result(result: CallToolResult) -> dict[str, Any]:
    if result.structuredContent is not None:
        return dict(result.structuredContent)

    for content in result.content:
        if isinstance(content, TextContent):
            try:
                return json.loads(content.text)
            except json.JSONDecodeError:
                return {"ok": not result.isError, "data": {"text": content.text}}

    return {"ok": not result.isError, "data": result.model_dump(mode="json")}


async def call_tool(
    session: ClientSession,
    checks: list[ToolCheck],
    name: str,
    arguments: dict[str, Any] | None = None,
    timeout_seconds: float = 60.0,
) -> dict[str, Any] | None:
    arguments = arguments or {}
    check = ToolCheck(name=name, status="running", arguments=arguments)
    checks.append(check)

    try:
        result = await session.call_tool(
            name,
            arguments,
            read_timeout_seconds=timedelta(seconds=timeout_seconds),
        )
        decoded = decode_tool_result(result)
    except Exception as exc:  # noqa: BLE001 - report any MCP/client failure.
        check.status = "client_error"
        check.error = f"{type(exc).__name__}: {exc}"
        return None

    check.result = decoded
    check.status = "ok" if decoded.get("ok") is True and not result.isError else "tool_error"
    if result.isError and check.error is None:
        check.error = "MCP server marked the tool result as an error."
    return decoded


def first_pod_from(result: dict[str, Any] | None) -> tuple[str, str] | None:
    if not result or result.get("ok") is not True:
        return None

    pods = result.get("data", {}).get("pods", [])
    for pod in pods:
        name = pod.get("name")
        namespace = pod.get("namespace")
        if name and namespace:
            return name, namespace
    return None


async def run_checks(args: argparse.Namespace) -> tuple[list[ToolCheck], set[str]]:
    server_path = Path(args.server).expanduser().resolve()
    server_parameters = StdioServerParameters(
        command=args.python,
        args=[str(server_path)],
        cwd=str(server_path.parent),
    )

    checks: list[ToolCheck] = []
    errlog_context = (
        contextlib.nullcontext(sys.stderr)
        if args.server_stderr == "show"
        else open(os.devnull, "w", encoding="utf-8")
    )
    with errlog_context as errlog:
        async with stdio_client(server_parameters, errlog=errlog) as streams:
            async with ClientSession(*streams) as session:
                await session.initialize()
                tools_result = await session.list_tools()
                available_tools = {tool.name for tool in tools_result.tools}
                kubernetes_tools = {
                    name for name in available_tools if name.startswith("kubernetes_")
                }

                await call_tool(
                    session,
                    checks,
                    "kubernetes_namespaces",
                    timeout_seconds=args.timeout_seconds,
                )
                pods_result = await call_tool(
                    session,
                    checks,
                    "kubernetes_pods",
                    {"namespace": args.namespace} if args.namespace else {},
                    timeout_seconds=args.timeout_seconds,
                )
                await call_tool(
                    session,
                    checks,
                    "kubernetes_nodes",
                    timeout_seconds=args.timeout_seconds,
                )
                event_args = {"limit": 50}
                if args.namespace:
                    event_args["namespace"] = args.namespace
                await call_tool(
                    session,
                    checks,
                    "kubernetes_analyze_events",
                    event_args,
                    timeout_seconds=args.timeout_seconds,
                )

                selected_pod = None
                if args.pod:
                    selected_pod = (args.pod, args.namespace or "default")
                else:
                    selected_pod = first_pod_from(pods_result)

                if selected_pod is None:
                    skipped_args = {
                        "reason": (
                            "No pod was provided with --pod and kubernetes_pods did "
                            "not return a pod to use automatically."
                        )
                    }
                    checks.append(
                        ToolCheck(
                            name="kubernetes_describe_pod",
                            status="skipped",
                            arguments=skipped_args,
                        )
                    )
                    checks.append(
                        ToolCheck(
                            name="kubernetes_pod_logs",
                            status="skipped",
                            arguments=skipped_args,
                        )
                    )
                else:
                    pod_name, pod_namespace = selected_pod
                    await call_tool(
                        session,
                        checks,
                        "kubernetes_describe_pod",
                        {"name": pod_name, "namespace": pod_namespace},
                        timeout_seconds=args.timeout_seconds,
                    )

                    log_args: dict[str, Any] = {
                        "name": pod_name,
                        "namespace": pod_namespace,
                        "tail_lines": args.tail_lines,
                        "previous": args.previous,
                    }
                    if args.container:
                        log_args["container"] = args.container

                    await call_tool(
                        session,
                        checks,
                        "kubernetes_pod_logs",
                        log_args,
                        timeout_seconds=args.timeout_seconds,
                    )

                return checks, kubernetes_tools


def summarize_result(result: dict[str, Any] | None) -> str:
    if result is None:
        return "no result"
    if result.get("ok") is not True:
        error = result.get("error", {})
        return error.get("message") or error.get("type") or "tool returned ok=false"

    data = result.get("data", {})
    if "count" in data:
        return f"count={data['count']}"
    if "line_count" in data:
        return f"line_count={data['line_count']}"
    if "pod" in data:
        pod = data["pod"]
        if isinstance(pod, dict):
            return f"pod={pod.get('namespace')}/{pod.get('name')}"
    return "ok"


def print_human_summary(checks: list[ToolCheck], missing: set[str]) -> None:
    if missing:
        print(f"Missing Kubernetes tools: {', '.join(sorted(missing))}")
    else:
        print("All expected Kubernetes tools are registered.")

    for check in checks:
        detail = (
            check.error
            or check.arguments.get("reason")
            or summarize_result(check.result)
        )
        print(f"{check.status.upper():12} {check.name:28} {detail}")


def should_fail(checks: list[ToolCheck], missing: set[str], strict: bool) -> bool:
    if missing:
        return True

    failing_statuses = {"client_error"}
    if strict:
        failing_statuses.update({"tool_error", "skipped"})

    return any(check.status in failing_statuses for check in checks)


def main() -> None:
    args = parse_args()
    checks, kubernetes_tools = anyio.run(run_checks, args)
    missing = EXPECTED_KUBERNETES_TOOLS - kubernetes_tools

    payload = {
        "missing_tools": sorted(missing),
        "checks": [
            {
                "name": check.name,
                "status": check.status,
                "arguments": check.arguments,
                "result": check.result,
                "error": check.error,
            }
            for check in checks
        ],
    }

    if args.json:
        print(json.dumps(payload, indent=2, sort_keys=True))
    else:
        print_human_summary(checks, missing)

    raise SystemExit(1 if should_fail(checks, missing, args.strict) else 0)


if __name__ == "__main__":
    main()
