"""ops-k8s: read the cluster, change only the demo-apps namespace, and only with an approval."""
from __future__ import annotations

import datetime as dt
import json
import os

from fastmcp import FastMCP
from kubernetes import client, config

from common import audited, guarded, serve

mcp = FastMCP("ops-k8s", instructions="Kubernetes operations on the ai-platform cluster. Reads anywhere; restart_deployment, scale_deployment and rollback_deployment are destructive and need an admin approval.")
WRITE_NAMESPACES = set(os.environ.get("WRITE_NAMESPACES", "demo-apps").split(","))

try:
    config.load_incluster_config()
except Exception:
    config.load_kube_config()
core, apps = client.CoreV1Api(), client.AppsV1Api()


@mcp.tool
@audited
def list_pods(namespace: str = "demo-apps") -> str:
    """Pods in a namespace with phase, restarts, age and node."""
    out = []
    for p in core.list_namespaced_pod(namespace).items:
        restarts = sum(c.restart_count for c in (p.status.container_statuses or []))
        age = (dt.datetime.now(dt.timezone.utc) - p.metadata.creation_timestamp).total_seconds()
        out.append({"name": p.metadata.name, "phase": p.status.phase, "restarts": restarts, "age_s": int(age), "node": p.spec.node_name})
    return json.dumps(out)


@mcp.tool
@audited
def list_deployments(namespace: str = "demo-apps") -> str:
    """Deployments with ready/desired replicas and image."""
    out = []
    for d in apps.list_namespaced_deployment(namespace).items:
        out.append({"name": d.metadata.name, "ready": d.status.ready_replicas or 0, "desired": d.spec.replicas,
                    "image": d.spec.template.spec.containers[0].image})
    return json.dumps(out)


@mcp.tool
@audited
def pod_logs(namespace: str, pod: str, tail_lines: int = 50) -> str:
    """Last lines of a pod's logs (first container)."""
    return core.read_namespaced_pod_log(pod, namespace, tail_lines=max(1, min(tail_lines, 500)))


@mcp.tool
@audited
def recent_events(namespace: str = "demo-apps", limit: int = 20) -> str:
    """Most recent Kubernetes events in a namespace (warnings first)."""
    evs = core.list_namespaced_event(namespace).items
    evs.sort(key=lambda e: (e.type != "Warning", -(e.last_timestamp or e.event_time or e.metadata.creation_timestamp).timestamp()))
    return json.dumps([{"type": e.type, "reason": e.reason, "object": f"{e.involved_object.kind}/{e.involved_object.name}",
                        "message": e.message, "count": e.count} for e in evs[:limit]])


def _revisions(namespace: str, name: str) -> list:
    """ReplicaSets owned by the deployment, newest revision first."""
    dep = apps.read_namespaced_deployment(name, namespace)
    owned = [rs for rs in apps.list_namespaced_replica_set(namespace).items
             if any(o.kind == "Deployment" and o.uid == dep.metadata.uid for o in (rs.metadata.owner_references or []))]
    owned.sort(key=lambda rs: -int((rs.metadata.annotations or {}).get("deployment.kubernetes.io/revision", "0")))
    return owned


@mcp.tool
@audited
def rollout_history(namespace: str = "demo-apps", name: str = "shop-web", limit: int = 5) -> str:
    """What changed: a deployment's revisions (newest first) with image, command, change-cause, time and replicas."""
    out = []
    for rs in _revisions(namespace, name)[:max(1, min(limit, 20))]:
        c = rs.spec.template.spec.containers[0]
        ann = rs.metadata.annotations or {}
        out.append({"revision": int(ann.get("deployment.kubernetes.io/revision", "0")), "image": c.image,
                    "command": " ".join((c.command or []) + (c.args or [])) or None,
                    "change_cause": ann.get("kubernetes.io/change-cause"), "created": rs.metadata.creation_timestamp.isoformat(),
                    "replicas": rs.status.replicas or 0, "ready": rs.status.ready_replicas or 0})
    return json.dumps(out)


def _writable(namespace: str) -> None:
    if namespace not in WRITE_NAMESPACES:
        raise PermissionError(f"writes are limited to {sorted(WRITE_NAMESPACES)}; {namespace} is read-only for this server")


@mcp.tool
@guarded
def restart_deployment(namespace: str, name: str) -> str:
    """Rolling restart of a deployment (destructive: needs an admin approval)."""
    _writable(namespace)
    patch = {"spec": {"template": {"metadata": {"annotations": {"kubectl.kubernetes.io/restartedAt": dt.datetime.now(dt.timezone.utc).isoformat()}}}}}
    apps.patch_namespaced_deployment(name, namespace, patch)
    return f"rolling restart of {namespace}/{name} started"


@mcp.tool
@guarded
def scale_deployment(namespace: str, name: str, replicas: int) -> str:
    """Scale a deployment (destructive: needs an admin approval)."""
    _writable(namespace)
    replicas = max(0, min(int(replicas), 10))
    apps.patch_namespaced_deployment_scale(name, namespace, {"spec": {"replicas": replicas}})
    return f"{namespace}/{name} scaled to {replicas}"


@mcp.tool
@guarded
def rollback_deployment(namespace: str, name: str, to_revision: int = 0) -> str:
    """Roll a deployment back to an earlier revision (default: the previous one), like `kubectl rollout undo`
    (destructive: needs an admin approval)."""
    _writable(namespace)
    revs = _revisions(namespace, name)
    if len(revs) < 2:
        raise ValueError(f"{namespace}/{name} has no earlier revision to roll back to")
    current = int((revs[0].metadata.annotations or {}).get("deployment.kubernetes.io/revision", "0"))
    if to_revision:
        target = next((rs for rs in revs if int((rs.metadata.annotations or {}).get("deployment.kubernetes.io/revision", "0")) == int(to_revision)), None)
        if target is None:
            raise ValueError(f"revision {to_revision} not found")
    else:
        target = revs[1]
    tmpl = client.ApiClient().sanitize_for_serialization(target.spec.template)
    tmpl.get("metadata", {}).get("labels", {}).pop("pod-template-hash", None)
    rev = int((target.metadata.annotations or {}).get("deployment.kubernetes.io/revision", "0"))
    # Replace the whole pod template (a JSON patch, like `kubectl rollout undo`): a merge patch would keep fields the
    # bad revision added and the good one simply lacks (e.g. a new `command`).
    apps.patch_namespaced_deployment(name, namespace, [{"op": "replace", "path": "/spec/template", "value": tmpl}])
    apps.patch_namespaced_deployment(name, namespace, {"metadata": {"annotations": {
        "kubernetes.io/change-cause": f"rollback from revision {current} to {rev} (approved)"}}})
    return f"{namespace}/{name} rolled back from revision {current} to the template of revision {rev} ({tmpl['spec']['containers'][0].get('image')})"


if __name__ == "__main__":
    serve(mcp)
