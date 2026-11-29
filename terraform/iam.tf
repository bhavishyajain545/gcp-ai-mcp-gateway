# Workload Identity: each MCP server pod runs as its own Google identity with the minimum it needs.
locals {
  wi_pool = "${var.project_id}.svc.id.goog"
}

# ops-cloud MCP server: reads the project, may stop instances (destructive tool behind approval).
resource "google_service_account" "ops_cloud" {
  account_id   = "sa-ops-cloud"
  display_name = "MCP server ops-cloud"
  depends_on   = [google_project_service.apis]
}

resource "google_project_iam_member" "ops_cloud" {
  for_each = toset([
    "roles/compute.viewer", "roles/logging.viewer", "roles/monitoring.viewer", "roles/run.viewer",
    "roles/compute.instanceAdmin.v1", "roles/container.viewer", "roles/serviceusage.serviceUsageConsumer",
  ])
  project = var.project_id
  role    = each.value
  member  = google_service_account.ops_cloud.member
}

resource "google_service_account_iam_member" "ops_cloud_wi" {
  service_account_id = google_service_account.ops_cloud.name
  role               = "roles/iam.workloadIdentityUser"
  member             = "serviceAccount:${local.wi_pool}[mcp/ops-cloud]"
  depends_on         = [google_container_cluster.platform]
}

# OpenTelemetry collector: gateway traces -> Cloud Trace, metrics -> Cloud Monitoring.
resource "google_service_account" "otel" {
  account_id   = "sa-otel"
  display_name = "OpenTelemetry collector"
  depends_on   = [google_project_service.apis]
}

resource "google_project_iam_member" "otel" {
  for_each = toset(["roles/cloudtrace.agent", "roles/monitoring.metricWriter", "roles/logging.logWriter"])
  project  = var.project_id
  role     = each.value
  member   = google_service_account.otel.member
}

resource "google_service_account_iam_member" "otel_wi" {
  service_account_id = google_service_account.otel.name
  role               = "roles/iam.workloadIdentityUser"
  member             = "serviceAccount:${local.wi_pool}[mcp/otel]"
  depends_on         = [google_container_cluster.platform]
}

# Console: reads the BigQuery audit ledger next to its own Postgres ledger (completeness check).
resource "google_service_account" "console" {
  account_id   = "sa-console"
  display_name = "MCP approvals console"
  depends_on   = [google_project_service.apis]
}

resource "google_project_iam_member" "console" {
  for_each = toset(["roles/bigquery.jobUser"])
  project  = var.project_id
  role     = each.value
  member   = google_service_account.console.member
}

resource "google_bigquery_dataset_iam_member" "console_reader" {
  dataset_id = google_bigquery_dataset.audit.dataset_id
  role       = "roles/bigquery.dataViewer"
  member     = google_service_account.console.member
}

resource "google_service_account_iam_member" "console_wi" {
  service_account_id = google_service_account.console.name
  role               = "roles/iam.workloadIdentityUser"
  member             = "serviceAccount:${local.wi_pool}[mcp/console]"
  depends_on         = [google_container_cluster.platform]
}

# ---------------------------------------------------------------------------
# Bootstrap build identity for `gcloud builds submit`.
# ---------------------------------------------------------------------------
resource "google_service_account" "build" {
  account_id   = "sa-build"
  display_name = "Cloud Build (image builds)"
  depends_on   = [google_project_service.apis]
}

resource "google_project_iam_member" "build_roles" {
  for_each = toset(["roles/logging.logWriter", "roles/artifactregistry.writer", "roles/storage.objectViewer"])
  project  = var.project_id
  role     = each.value
  member   = google_service_account.build.member
}

# ---------------------------------------------------------------------------
# Keyless CI (GitHub Actions -> WIF): runs the e2e conformance test against the live gateway and reads the ledger.
# ---------------------------------------------------------------------------
resource "google_iam_workload_identity_pool" "github" {
  workload_identity_pool_id = "github"
  display_name              = "GitHub Actions"
  depends_on                = [google_project_service.apis]
}

resource "google_iam_workload_identity_pool_provider" "github" {
  workload_identity_pool_id          = google_iam_workload_identity_pool.github.workload_identity_pool_id
  workload_identity_pool_provider_id = "github-oidc"
  display_name                       = "GitHub OIDC"
  attribute_mapping = {
    "google.subject"       = "assertion.sub"
    "attribute.repository" = "assertion.repository"
  }
  attribute_condition = "assertion.repository == \"${var.github_repo}\""
  oidc {
    issuer_uri = "https://token.actions.githubusercontent.com"
  }
}

resource "google_service_account" "ci" {
  account_id   = "sa-github-ci"
  display_name = "GitHub Actions CI (read-only)"
  depends_on   = [google_project_service.apis]
}

resource "google_project_iam_member" "ci_roles" {
  for_each = toset(["roles/bigquery.jobUser", "roles/serviceusage.serviceUsageConsumer"])
  project  = var.project_id
  role     = each.value
  member   = google_service_account.ci.member
}

resource "google_bigquery_dataset_iam_member" "ci_reader" {
  dataset_id = google_bigquery_dataset.audit.dataset_id
  role       = "roles/bigquery.dataViewer"
  member     = google_service_account.ci.member
}

resource "google_service_account_iam_member" "ci_wif" {
  service_account_id = google_service_account.ci.name
  role               = "roles/iam.workloadIdentityUser"
  member             = "principalSet://iam.googleapis.com/${google_iam_workload_identity_pool.github.name}/attribute.repository/${var.github_repo}"
}
