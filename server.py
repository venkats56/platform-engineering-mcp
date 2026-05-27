from typing import Any

from mcp.server.fastmcp import FastMCP

from tools.kubernetes import (
    analyze_events,
    describe_pod,
    get_namespaces,
    get_nodes,
    get_pods,
    pod_logs,
)


mcp = FastMCP("DevOps-MCP")


@mcp.tool()
def kubernetes_namespaces() -> dict[str, Any]:
    """List Kubernetes namespaces."""
    return get_namespaces()


@mcp.tool()
def kubernetes_pods(namespace: str | None = None) -> dict[str, Any]:
    """List Kubernetes pods in one namespace, or all namespaces when omitted."""
    return get_pods(namespace=namespace)


@mcp.tool()
def kubernetes_nodes() -> dict[str, Any]:
    """List Kubernetes nodes."""
    return get_nodes()


@mcp.tool()
def kubernetes_analyze_events(
    namespace: str | None = None,
    event_type: str | None = None,
    reason: str | None = None,
    involved_kind: str | None = None,
    involved_name: str | None = None,
    limit: int = 200,
    timeout_seconds: int = 20,
) -> dict[str, Any]:
    """Analyze Kubernetes events with optional namespace and event filters."""
    return analyze_events(
        namespace=namespace,
        event_type=event_type,
        reason=reason,
        involved_kind=involved_kind,
        involved_name=involved_name,
        limit=limit,
        timeout_seconds=timeout_seconds,
    )


@mcp.tool()
def kubernetes_describe_pod(name: str, namespace: str = "default") -> dict[str, Any]:
    """Return structured details and events for a Kubernetes pod."""
    return describe_pod(name=name, namespace=namespace)


@mcp.tool()
def kubernetes_pod_logs(
    name: str,
    namespace: str = "default",
    container: str | None = None,
    tail_lines: int = 200,
    previous: bool = False,
) -> dict[str, Any]:
    """Return recent logs for a Kubernetes pod."""
    return pod_logs(
        name=name,
        namespace=namespace,
        container=container,
        tail_lines=tail_lines,
        previous=previous,
    )


if __name__ == "__main__":
    mcp.run(transport="stdio")
