"""ops-cloud: the GCP project itself through Workload Identity (sa-ops-cloud). Reads are free; stop_instance needs
an approval."""
from __future__ import annotations

import datetime as dt
import json
import os

from fastmcp import FastMCP

from common import audited, guarded, serve

PROJECT = os.environ["PROJECT_ID"]
REGION = os.environ.get("REGION", "us-central1")
mcp = FastMCP("ops-cloud", instructions=f"Google Cloud project {PROJECT}: instances, Cloud Run services, error logs. stop_instance is destructive and needs an admin approval.")


@mcp.tool
@audited
def list_instances() -> str:
    """Compute Engine instances in the project (all zones) with status, machine type and labels."""
    from google.cloud import compute_v1
    out = []
    for zone, scoped in compute_v1.InstancesClient().aggregated_list(project=PROJECT):
        for inst in scoped.instances or []:
            out.append({"name": inst.name, "zone": zone.rsplit("/", 1)[-1], "status": inst.status,
                        "machine_type": inst.machine_type.rsplit("/", 1)[-1], "labels": dict(inst.labels)})
    return json.dumps(out)


@mcp.tool
@audited
def list_cloud_run_services(region: str = REGION) -> str:
    """Cloud Run services in a region with their URLs and latest ready revision."""
    from google.cloud import run_v2
    out = []
    for s in run_v2.ServicesClient().list_services(parent=f"projects/{PROJECT}/locations/{region}"):
        out.append({"name": s.name.rsplit("/", 1)[-1], "uri": s.uri, "latest_ready": s.latest_ready_revision.rsplit("/", 1)[-1]})
    return json.dumps(out)


@mcp.tool
@audited
def gke_clusters() -> str:
    """GKE clusters with version, mode and node count."""
    from google.cloud import container_v1
    resp = container_v1.ClusterManagerClient().list_clusters(parent=f"projects/{PROJECT}/locations/-")
    return json.dumps([{"name": c.name, "location": c.location, "version": c.current_master_version, "status": c.status.name,
                        "autopilot": bool(c.autopilot and c.autopilot.enabled), "nodes": c.current_node_count} for c in resp.clusters])


@mcp.tool
@audited
def recent_error_logs(minutes: int = 30, limit: int = 20) -> str:
    """Error-and-above log entries from the last N minutes (any resource in the project)."""
    from google.cloud import logging as gcl
    since = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=max(1, min(minutes, 1440)))).isoformat()
    flt = f'severity>=ERROR AND timestamp>="{since}"'
    out = []
    for e in gcl.Client(project=PROJECT).list_entries(filter_=flt, order_by=gcl.DESCENDING, max_results=max(1, min(limit, 100))):
        payload = e.payload if isinstance(e.payload, str) else json.dumps(e.payload, default=str)
        out.append({"time": e.timestamp.isoformat(), "severity": e.severity, "resource": e.resource.type,
                    "labels": dict(e.resource.labels), "message": payload[:300]})
    return json.dumps(out)


@mcp.tool
@guarded
def stop_instance(zone: str, name: str) -> str:
    """Stop a Compute Engine instance (destructive: needs an admin approval)."""
    from google.cloud import compute_v1
    op = compute_v1.InstancesClient().stop(project=PROJECT, zone=zone, instance=name)
    return f"stop requested for {zone}/{name}: operation {op.name}"


if __name__ == "__main__":
    serve(mcp)
