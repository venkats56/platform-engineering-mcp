import json
import re
import subprocess
from typing import Any


DEFAULT_TIMEOUT_SECONDS = 20
LOG_TIMEOUT_SECONDS = 30
DEFAULT_LOG_TAIL_LINES = 200
MAX_LOG_TAIL_LINES = 10000
MAX_EVENT_LIMIT = 1000
KUBERNETES_NAME_PATTERN = re.compile(r"^[a-z0-9]([-a-z0-9.]*[a-z0-9])?$")


def _response(
    *,
    ok: bool,
    data: Any = None,
    error: dict[str, Any] | None = None,
    metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    response: dict[str, Any] = {"ok": ok}

    if data is not None:
        response["data"] = data
    if error is not None:
        response["error"] = error
    if metadata is not None:
        response["metadata"] = metadata

    return response


def _run_kubectl(
    args: list[str],
    *,
    timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    command = ["kubectl", *args]

    try:
        completed = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
            check=False,
        )
    except FileNotFoundError:
        return _response(
            ok=False,
            error={
                "type": "kubectl_not_found",
                "message": "kubectl is not installed or is not available on PATH.",
            },
            metadata={"command": command, "timeout_seconds": timeout_seconds},
        )
    except subprocess.TimeoutExpired as exc:
        return _response(
            ok=False,
            error={
                "type": "timeout",
                "message": f"kubectl command timed out after {timeout_seconds} seconds.",
                "stdout": exc.stdout or "",
                "stderr": exc.stderr or "",
            },
            metadata={"command": command, "timeout_seconds": timeout_seconds},
        )
    except OSError as exc:
        return _response(
            ok=False,
            error={
                "type": "execution_error",
                "message": str(exc),
            },
            metadata={"command": command, "timeout_seconds": timeout_seconds},
        )

    metadata = {
        "command": command,
        "timeout_seconds": timeout_seconds,
        "returncode": completed.returncode,
    }

    if completed.returncode != 0:
        return _response(
            ok=False,
            error={
                "type": "kubectl_error",
                "message": completed.stderr.strip() or "kubectl command failed.",
                "stdout": completed.stdout,
                "stderr": completed.stderr,
            },
            metadata=metadata,
        )

    return _response(
        ok=True,
        data={"stdout": completed.stdout, "stderr": completed.stderr},
        metadata=metadata,
    )


def _run_kubectl_json(
    args: list[str],
    *,
    timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    result = _run_kubectl(
        [*args, "-o", "json"],
        timeout_seconds=timeout_seconds,
    )

    if not result["ok"]:
        return result

    stdout = result["data"]["stdout"]
    try:
        data = json.loads(stdout)
    except json.JSONDecodeError as exc:
        return _response(
            ok=False,
            error={
                "type": "json_parse_error",
                "message": "kubectl returned output that could not be parsed as JSON.",
                "details": str(exc),
            },
            metadata=result.get("metadata"),
        )

    return _response(ok=True, data=data, metadata=result.get("metadata"))


def _validation_error(message: str) -> dict[str, Any]:
    return _response(
        ok=False,
        error={
            "type": "validation_error",
            "message": message,
        },
    )


def _validate_kubernetes_name(value: str, field_name: str) -> dict[str, Any] | None:
    if not value:
        return _validation_error(f"{field_name} is required.")

    if not KUBERNETES_NAME_PATTERN.match(value):
        return _validation_error(
            f"{field_name} must be a valid Kubernetes resource name."
        )

    return None


def _condition_status(conditions: list[dict[str, Any]], condition_type: str) -> str | None:
    for condition in conditions:
        if condition.get("type") == condition_type:
            return condition.get("status")
    return None


def _container_restart_count(statuses: list[dict[str, Any]]) -> int:
    return sum(status.get("restartCount", 0) for status in statuses)


def _container_summaries(statuses: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            "name": status.get("name"),
            "ready": status.get("ready", False),
            "restart_count": status.get("restartCount", 0),
            "image": status.get("image"),
            "image_id": status.get("imageID"),
            "state": status.get("state", {}),
            "last_state": status.get("lastState", {}),
        }
        for status in statuses
    ]


def _event_involved_object(event: dict[str, Any]) -> dict[str, Any]:
    involved_object = event.get("involvedObject") or event.get("regarding") or {}
    return {
        "kind": involved_object.get("kind"),
        "namespace": involved_object.get("namespace"),
        "name": involved_object.get("name"),
        "uid": involved_object.get("uid"),
        "api_version": involved_object.get("apiVersion"),
        "resource_version": involved_object.get("resourceVersion"),
        "field_path": involved_object.get("fieldPath"),
    }


def _event_timestamp(event: dict[str, Any], metadata: dict[str, Any]) -> str | None:
    return (
        event.get("eventTime")
        or event.get("lastTimestamp")
        or event.get("deprecatedLastTimestamp")
        or event.get("series", {}).get("lastObservedTime")
        or metadata.get("creationTimestamp")
        or event.get("firstTimestamp")
        or event.get("deprecatedFirstTimestamp")
    )


def _event_count(event: dict[str, Any]) -> int:
    count = (
        event.get("count")
        or event.get("deprecatedCount")
        or event.get("series", {}).get("count")
        or 1
    )
    return count if isinstance(count, int) else 1


def _event_summary(event: dict[str, Any]) -> dict[str, Any]:
    metadata = event.get("metadata", {})
    involved_object = _event_involved_object(event)

    return {
        "name": metadata.get("name"),
        "namespace": metadata.get("namespace") or involved_object.get("namespace"),
        "type": event.get("type"),
        "reason": event.get("reason"),
        "message": event.get("message") or event.get("note"),
        "action": event.get("action"),
        "reporting_controller": event.get("reportingController"),
        "reporting_instance": event.get("reportingInstance"),
        "source": event.get("source", {}),
        "count": _event_count(event),
        "first_timestamp": event.get("firstTimestamp")
        or event.get("deprecatedFirstTimestamp"),
        "last_timestamp": event.get("lastTimestamp")
        or event.get("deprecatedLastTimestamp"),
        "event_time": event.get("eventTime"),
        "created_at": metadata.get("creationTimestamp"),
        "observed_at": _event_timestamp(event, metadata),
        "involved_object": involved_object,
    }


def _matches_filter(value: str | None, expected: str | None) -> bool:
    return expected is None or value == expected


def _event_analysis(events: list[dict[str, Any]]) -> dict[str, Any]:
    by_type: dict[str, int] = {}
    by_reason: dict[str, int] = {}
    by_involved_kind: dict[str, int] = {}
    affected_objects: dict[str, dict[str, Any]] = {}

    for event in events:
        event_type = event.get("type") or "<unknown>"
        reason = event.get("reason") or "<unknown>"
        involved_object = event.get("involved_object", {})
        kind = involved_object.get("kind") or "<unknown>"
        object_namespace = involved_object.get("namespace") or event.get("namespace")
        object_name = involved_object.get("name") or "<unknown>"
        object_key = f"{object_namespace or '<none>'}/{kind}/{object_name}"
        count = event.get("count", 1)

        by_type[event_type] = by_type.get(event_type, 0) + count
        by_reason[reason] = by_reason.get(reason, 0) + count
        by_involved_kind[kind] = by_involved_kind.get(kind, 0) + count

        affected = affected_objects.setdefault(
            object_key,
            {
                "namespace": object_namespace,
                "kind": kind,
                "name": object_name,
                "event_count": 0,
                "warning_count": 0,
                "reasons": {},
            },
        )
        affected["event_count"] += count
        if event_type == "Warning":
            affected["warning_count"] += count
        affected["reasons"][reason] = affected["reasons"].get(reason, 0) + count

    top_reasons = sorted(
        [{"reason": key, "count": value} for key, value in by_reason.items()],
        key=lambda item: item["count"],
        reverse=True,
    )
    top_affected_objects = sorted(
        affected_objects.values(),
        key=lambda item: (item["warning_count"], item["event_count"]),
        reverse=True,
    )

    return {
        "total_events": len(events),
        "total_occurrences": sum(event.get("count", 1) for event in events),
        "warning_events": sum(1 for event in events if event.get("type") == "Warning"),
        "warning_occurrences": by_type.get("Warning", 0),
        "normal_occurrences": by_type.get("Normal", 0),
        "by_type": by_type,
        "by_reason": by_reason,
        "by_involved_kind": by_involved_kind,
        "top_reasons": top_reasons[:10],
        "top_affected_objects": top_affected_objects[:10],
    }


def _pod_summary(pod: dict[str, Any]) -> dict[str, Any]:
    metadata = pod.get("metadata", {})
    status = pod.get("status", {})
    spec = pod.get("spec", {})
    container_statuses = status.get("containerStatuses", [])

    return {
        "name": metadata.get("name"),
        "namespace": metadata.get("namespace"),
        "phase": status.get("phase"),
        "node_name": spec.get("nodeName"),
        "pod_ip": status.get("podIP"),
        "host_ip": status.get("hostIP"),
        "restart_count": _container_restart_count(container_statuses),
        "containers_ready": sum(1 for item in container_statuses if item.get("ready")),
        "containers_total": len(spec.get("containers", [])),
        "created_at": metadata.get("creationTimestamp"),
        "labels": metadata.get("labels", {}),
    }


def get_namespaces() -> dict[str, Any]:
    result = _run_kubectl_json(["get", "namespaces"])
    if not result["ok"]:
        return result

    namespaces = []
    for item in result["data"].get("items", []):
        metadata = item.get("metadata", {})
        namespaces.append(
            {
                "name": metadata.get("name"),
                "status": item.get("status", {}).get("phase"),
                "created_at": metadata.get("creationTimestamp"),
                "labels": metadata.get("labels", {}),
            }
        )

    return _response(
        ok=True,
        data={"namespaces": namespaces, "count": len(namespaces)},
        metadata=result.get("metadata"),
    )


def get_pods(namespace: str | None = None) -> dict[str, Any]:
    args = ["get", "pods"]
    if namespace:
        validation_error = _validate_kubernetes_name(namespace, "namespace")
        if validation_error is not None:
            return validation_error

        args.extend(["--namespace", namespace])
    else:
        args.append("--all-namespaces")

    result = _run_kubectl_json(args)
    if not result["ok"]:
        return result

    pods = [_pod_summary(item) for item in result["data"].get("items", [])]

    return _response(
        ok=True,
        data={"pods": pods, "count": len(pods)},
        metadata={
            **(result.get("metadata") or {}),
            "namespace": namespace or "all",
        },
    )


def get_nodes() -> dict[str, Any]:
    result = _run_kubectl_json(["get", "nodes"])
    if not result["ok"]:
        return result

    nodes = []
    for item in result["data"].get("items", []):
        metadata = item.get("metadata", {})
        status = item.get("status", {})
        node_info = status.get("nodeInfo", {})
        labels = metadata.get("labels", {})
        roles = [
            key.removeprefix("node-role.kubernetes.io/")
            for key in labels
            if key.startswith("node-role.kubernetes.io/")
        ]

        addresses = {
            address.get("type"): address.get("address")
            for address in status.get("addresses", [])
        }

        nodes.append(
            {
                "name": metadata.get("name"),
                "ready": _condition_status(status.get("conditions", []), "Ready"),
                "roles": roles or ["<none>"],
                "created_at": metadata.get("creationTimestamp"),
                "kubelet_version": node_info.get("kubeletVersion"),
                "container_runtime_version": node_info.get("containerRuntimeVersion"),
                "os_image": node_info.get("osImage"),
                "architecture": node_info.get("architecture"),
                "internal_ip": addresses.get("InternalIP"),
                "external_ip": addresses.get("ExternalIP"),
                "labels": labels,
            }
        )

    return _response(
        ok=True,
        data={"nodes": nodes, "count": len(nodes)},
        metadata=result.get("metadata"),
    )


def analyze_events(
    namespace: str | None = None,
    event_type: str | None = None,
    reason: str | None = None,
    involved_kind: str | None = None,
    involved_name: str | None = None,
    limit: int = 200,
    timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    if namespace:
        validation_error = _validate_kubernetes_name(namespace, "namespace")
        if validation_error is not None:
            return validation_error

    if involved_name:
        validation_error = _validate_kubernetes_name(involved_name, "involved_name")
        if validation_error is not None:
            return validation_error

    if not isinstance(limit, int) or isinstance(limit, bool):
        return _validation_error("limit must be an integer.")
    if limit < 1 or limit > MAX_EVENT_LIMIT:
        return _validation_error(f"limit must be between 1 and {MAX_EVENT_LIMIT}.")

    if not isinstance(timeout_seconds, int) or isinstance(timeout_seconds, bool):
        return _validation_error("timeout_seconds must be an integer.")
    if timeout_seconds < 1 or timeout_seconds > 120:
        return _validation_error("timeout_seconds must be between 1 and 120.")

    args = ["get", "events"]
    if namespace:
        args.extend(["--namespace", namespace])
    else:
        args.append("--all-namespaces")

    result = _run_kubectl_json(args, timeout_seconds=timeout_seconds)
    if not result["ok"]:
        return result

    events = [_event_summary(item) for item in result["data"].get("items", [])]
    filtered_events = [
        event
        for event in events
        if _matches_filter(event.get("type"), event_type)
        and _matches_filter(event.get("reason"), reason)
        and _matches_filter(event.get("involved_object", {}).get("kind"), involved_kind)
        and _matches_filter(event.get("involved_object", {}).get("name"), involved_name)
    ]
    filtered_events.sort(key=lambda event: event.get("observed_at") or "", reverse=True)

    limited_events = filtered_events[:limit]
    filters = {
        "namespace": namespace or "all",
        "event_type": event_type,
        "reason": reason,
        "involved_kind": involved_kind,
        "involved_name": involved_name,
        "limit": limit,
    }

    return _response(
        ok=True,
        data={
            "events": limited_events,
            "analysis": _event_analysis(filtered_events),
            "count": len(limited_events),
            "matched_count": len(filtered_events),
            "truncated": len(filtered_events) > limit,
            "filters": filters,
        },
        metadata={
            **(result.get("metadata") or {}),
            "namespace": namespace or "all",
            "timeout_seconds": timeout_seconds,
        },
    )


def describe_pod(name: str, namespace: str = "default") -> dict[str, Any]:
    for value, field_name in ((name, "name"), (namespace, "namespace")):
        validation_error = _validate_kubernetes_name(value, field_name)
        if validation_error is not None:
            return validation_error

    pod_result = _run_kubectl_json(["get", "pod", name, "--namespace", namespace])
    if not pod_result["ok"]:
        return pod_result

    pod = pod_result["data"]
    metadata = pod.get("metadata", {})
    spec = pod.get("spec", {})
    status = pod.get("status", {})
    container_statuses = status.get("containerStatuses", [])

    event_result = _run_kubectl_json(
        [
            "get",
            "events",
            "--namespace",
            namespace,
            "--field-selector",
            f"involvedObject.kind=Pod,involvedObject.name={name}",
        ]
    )

    events: list[dict[str, Any]] = []
    events_error = None
    if event_result["ok"]:
        for item in event_result["data"].get("items", []):
            event_metadata = item.get("metadata", {})
            events.append(
                {
                    "type": item.get("type"),
                    "reason": item.get("reason"),
                    "message": item.get("message"),
                    "count": item.get("count"),
                    "first_timestamp": item.get("firstTimestamp"),
                    "last_timestamp": item.get("lastTimestamp"),
                    "event_time": item.get("eventTime"),
                    "created_at": event_metadata.get("creationTimestamp"),
                }
            )
    else:
        events_error = event_result.get("error")

    data = {
        "pod": _pod_summary(pod),
        "metadata": {
            "uid": metadata.get("uid"),
            "resource_version": metadata.get("resourceVersion"),
            "annotations": metadata.get("annotations", {}),
            "owner_references": metadata.get("ownerReferences", []),
        },
        "spec": {
            "service_account": spec.get("serviceAccountName"),
            "restart_policy": spec.get("restartPolicy"),
            "scheduler_name": spec.get("schedulerName"),
            "priority_class_name": spec.get("priorityClassName"),
            "tolerations": spec.get("tolerations", []),
            "node_selector": spec.get("nodeSelector", {}),
            "containers": spec.get("containers", []),
            "init_containers": spec.get("initContainers", []),
            "volumes": spec.get("volumes", []),
        },
        "status": {
            "phase": status.get("phase"),
            "reason": status.get("reason"),
            "message": status.get("message"),
            "conditions": status.get("conditions", []),
            "container_statuses": _container_summaries(container_statuses),
            "init_container_statuses": _container_summaries(
                status.get("initContainerStatuses", [])
            ),
            "qos_class": status.get("qosClass"),
            "start_time": status.get("startTime"),
        },
        "events": events,
    }

    if events_error is not None:
        data["events_error"] = events_error

    return _response(ok=True, data=data, metadata=pod_result.get("metadata"))


def pod_logs(
    name: str,
    namespace: str = "default",
    container: str | None = None,
    tail_lines: int = DEFAULT_LOG_TAIL_LINES,
    previous: bool = False,
) -> dict[str, Any]:
    for value, field_name in ((name, "name"), (namespace, "namespace")):
        validation_error = _validate_kubernetes_name(value, field_name)
        if validation_error is not None:
            return validation_error

    if container:
        validation_error = _validate_kubernetes_name(container, "container")
        if validation_error is not None:
            return validation_error

    if not isinstance(tail_lines, int) or isinstance(tail_lines, bool):
        return _validation_error("tail_lines must be an integer.")

    if tail_lines < 1 or tail_lines > MAX_LOG_TAIL_LINES:
        return _validation_error(
            f"tail_lines must be between 1 and {MAX_LOG_TAIL_LINES}."
        )

    args = [
        "logs",
        name,
        "--namespace",
        namespace,
        "--tail",
        str(tail_lines),
    ]
    if container:
        args.extend(["--container", container])
    if previous:
        args.append("--previous")

    result = _run_kubectl(args, timeout_seconds=LOG_TIMEOUT_SECONDS)
    if not result["ok"]:
        return result

    stdout = result["data"]["stdout"]
    lines = stdout.splitlines()

    return _response(
        ok=True,
        data={
            "pod": name,
            "namespace": namespace,
            "container": container,
            "previous": previous,
            "tail_lines": tail_lines,
            "line_count": len(lines),
            "logs": lines,
        },
        metadata=result.get("metadata"),
    )
