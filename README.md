# DevOps MCP Server

A Python-based Model Context Protocol (MCP) server that exposes DevOps operations as structured tools for MCP clients. The current implementation focuses on Kubernetes diagnostics through `kubectl`, with module placeholders for future GitHub, Azure, and Terraform integrations.

The server runs over `stdio` using FastMCP, making it suitable for local MCP clients that launch tools as subprocesses.

## Architecture

```text
MCP client
  |
  | stdio transport
  v
server.py
  |
  | FastMCP tool registry
  v
tools/
  |-- kubernetes.py   kubectl-backed Kubernetes inspection tools
  |-- github.py       reserved for GitHub DevOps tools
  |-- azure.py        reserved for Azure cloud operations
  `-- terraform.py    reserved for Terraform/IaC workflows
```

### Runtime Flow

1. An MCP client starts `server.py` as a Python subprocess.
2. `server.py` creates a FastMCP server named `DevOps-MCP`.
3. Kubernetes tool calls are routed to functions in `tools/kubernetes.py`.
4. Kubernetes functions execute `kubectl` commands against the active kubeconfig context.
5. Raw Kubernetes JSON is normalized into compact, structured MCP responses.

All tool responses follow a predictable shape:

```json
{
  "ok": true,
  "data": {},
  "metadata": {
    "command": ["kubectl", "..."],
    "timeout_seconds": 20,
    "returncode": 0
  }
}
```

Failures return `ok: false` with an `error` object containing a stable error `type` and human-readable `message`.

## Features

### Kubernetes Tools

| Tool | Description |
| --- | --- |
| `kubernetes_namespaces` | Lists namespaces with status, creation time, and labels. |
| `kubernetes_pods` | Lists pods in one namespace or across all namespaces. |
| `kubernetes_nodes` | Lists cluster nodes with readiness, roles, versions, runtime, OS, architecture, IPs, and labels. |
| `kubernetes_analyze_events` | Retrieves and summarizes cluster events with filters for namespace, type, reason, involved kind, and involved object name. |
| `kubernetes_describe_pod` | Returns structured pod metadata, spec, status, container states, and related pod events. |
| `kubernetes_pod_logs` | Returns recent pod logs with optional container selection, tail line control, and previous-container support. |

### Reliability and Guardrails

- Uses `kubectl -o json` where possible to avoid fragile text parsing.
- Validates Kubernetes resource names before shelling out.
- Enforces limits for event analysis and log tail size.
- Handles missing `kubectl`, command failures, timeouts, and JSON parse failures with structured errors.
- Includes a local MCP client test script for validating registered Kubernetes tools end to end.

## Setup

### Prerequisites

- Python 3.12 or newer
- `kubectl` installed and available on `PATH`
- A valid Kubernetes kubeconfig context
- Access permissions for the Kubernetes resources you want to inspect

### Install Dependencies

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

### Verify Kubernetes Access

```bash
kubectl config current-context
kubectl get namespaces
kubectl get pods --all-namespaces
```

### Run the MCP Server

```bash
python server.py
```

The server uses MCP `stdio` transport, so it is normally launched by an MCP client instead of being run as a long-lived HTTP service.

### Example MCP Client Configuration

Use the absolute path to this repository when registering the server with an MCP client:

```json
{
  "mcpServers": {
    "devops-mcp": {
      "command": "/absolute/path/to/python",
      "args": ["/absolute/path/to/python-mcp-server/server.py"]
    }
  }
}
```

If you use a virtual environment, point `command` at `.venv/bin/python`.

## Local Kubernetes Testing

The repository includes `test_kubernetes_mcp_tools.py`, a local MCP client that starts `server.py`, lists registered tools, and calls every Kubernetes tool.

### Run the Default Smoke Test

```bash
python test_kubernetes_mcp_tools.py
```

This validates:

- All expected Kubernetes MCP tools are registered.
- Namespace, pod, node, and event tools can be called.
- Pod describe and log tools run when a pod is available.

### Test a Specific Namespace

```bash
python test_kubernetes_mcp_tools.py --namespace default
```

### Test a Specific Pod

```bash
python test_kubernetes_mcp_tools.py \
  --namespace default \
  --pod my-pod-name \
  --tail-lines 100
```

### Include Full JSON Results

```bash
python test_kubernetes_mcp_tools.py --json
```

### Strict Mode for CI

```bash
python test_kubernetes_mcp_tools.py --strict
```

In strict mode, the script exits non-zero if a tool returns `ok: false` or if pod-specific checks are skipped because no pod is available.

### Local Cluster Options

Any local Kubernetes distribution works as long as `kubectl` can reach it:

```bash
# kind
kind create cluster --name devops-mcp
kubectl cluster-info --context kind-devops-mcp

# minikube
minikube start
kubectl config use-context minikube

# Docker Desktop Kubernetes
kubectl config use-context docker-desktop
```

After the cluster is running, create a simple workload to exercise pod and log tools:

```bash
kubectl create deployment nginx --image=nginx
kubectl rollout status deployment/nginx
kubectl get pods
python test_kubernetes_mcp_tools.py --namespace default --strict
```

## Example Outputs

### `kubernetes_namespaces`

```json
{
  "ok": true,
  "data": {
    "namespaces": [
      {
        "name": "default",
        "status": "Active",
        "created_at": "2026-05-28T04:30:12Z",
        "labels": {
          "kubernetes.io/metadata.name": "default"
        }
      }
    ],
    "count": 1
  }
}
```

### `kubernetes_pods`

```json
{
  "ok": true,
  "data": {
    "pods": [
      {
        "name": "nginx-7854ff8877-x7f4p",
        "namespace": "default",
        "phase": "Running",
        "node_name": "devops-mcp-control-plane",
        "pod_ip": "10.244.0.5",
        "host_ip": "172.18.0.2",
        "restart_count": 0,
        "containers_ready": 1,
        "containers_total": 1,
        "created_at": "2026-05-28T04:35:20Z",
        "labels": {
          "app": "nginx"
        }
      }
    ],
    "count": 1
  }
}
```

### `kubernetes_analyze_events`

```json
{
  "ok": true,
  "data": {
    "analysis": {
      "total_events": 8,
      "total_occurrences": 8,
      "warning_events": 0,
      "warning_occurrences": 0,
      "normal_occurrences": 8,
      "top_reasons": [
        {
          "reason": "Scheduled",
          "count": 1
        }
      ],
      "top_affected_objects": [
        {
          "namespace": "default",
          "kind": "Pod",
          "name": "nginx-7854ff8877-x7f4p",
          "event_count": 3,
          "warning_count": 0,
          "reasons": {
            "Scheduled": 1,
            "Pulled": 1,
            "Started": 1
          }
        }
      ]
    },
    "count": 8,
    "matched_count": 8,
    "truncated": false
  }
}
```

### `kubernetes_pod_logs`

```json
{
  "ok": true,
  "data": {
    "pod": "nginx-7854ff8877-x7f4p",
    "namespace": "default",
    "container": null,
    "previous": false,
    "tail_lines": 50,
    "line_count": 2,
    "logs": [
      "/docker-entrypoint.sh: Configuration complete; ready for start up",
      "2026/05/28 04:35:21 [notice] 1#1: start worker processes"
    ]
  }
}
```

### Error Example

```json
{
  "ok": false,
  "error": {
    "type": "kubectl_not_found",
    "message": "kubectl is not installed or is not available on PATH."
  },
  "metadata": {
    "command": ["kubectl", "get", "namespaces", "-o", "json"],
    "timeout_seconds": 20
  }
}
```

## Project Structure

```text
.
|-- server.py                       MCP server entrypoint and tool registry
|-- requirements.txt                Python dependencies
|-- test_kubernetes_mcp_tools.py    Local MCP client test harness
`-- tools/
    |-- kubernetes.py               Kubernetes command execution and response shaping
    |-- github.py                   Future GitHub integration module
    |-- azure.py                    Future Azure integration module
    `-- terraform.py                Future Terraform integration module
```

## Future Roadmap

- Add GitHub tools for repository health, pull request checks, workflow runs, and deployment status.
- Add Azure tools for subscription inventory, AKS diagnostics, resource group inspection, and cost signals.
- Add Terraform tools for plan summaries, state inspection, drift detection, and module inventory.
- Add role-aware Kubernetes diagnostics for deployments, services, ingress, jobs, and persistent volumes.
- Add remediation hints for common Kubernetes failures such as `ImagePullBackOff`, `CrashLoopBackOff`, unschedulable pods, and failed probes.
- Add unit tests with mocked `kubectl` responses for deterministic CI.
- Add container packaging for running the MCP server in controlled DevOps environments.
- Add optional HTTP/SSE transport for clients that cannot launch stdio subprocesses.
- Add structured logging and configurable command timeouts.
- Add permission documentation for least-privilege Kubernetes RBAC.

## Security Notes

- The server executes `kubectl` against the active kubeconfig context of the process owner.
- MCP clients should run this server with the least-privileged kubeconfig needed for the intended workflows.
- Tool responses may include labels, annotations, pod specs, container images, and logs. Treat output as operationally sensitive.
- Do not expose this server to untrusted clients without authentication, authorization, and audit controls.
