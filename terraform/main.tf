terraform {
  required_version = ">= 1.6"
  required_providers {
    google = {
      source  = "hashicorp/google"
      version = ">= 6.30, < 8"
    }
    google-beta = {
      source  = "hashicorp/google-beta"
      version = ">= 6.30, < 8"
    }
    random = {
      source  = "hashicorp/random"
      version = "~> 3.6"
    }
  }
}

provider "google" {
  project               = var.project_id
  region                = var.region
  user_project_override = true
  billing_project       = var.project_id
}

provider "google-beta" {
  project               = var.project_id
  region                = var.region
  user_project_override = true
  billing_project       = var.project_id
}

variable "project_id" { type = string }
variable "region" {
  type    = string
  default = "us-central1"
}
# Root domain on Cloudflare; every hostname (mcp.<domain>, auth.<domain>, console.<domain>, rancher.<domain>) is a
# Cloudflare Tunnel route to an in-cluster Service, so there is no load balancer, public IP or certificate to manage.
variable "domain" { type = string }
variable "github_repo" { type = string }
variable "alert_email" { type = string }
variable "cluster_name" {
  type    = string
  default = "ai-platform"
}

resource "google_project_service" "apis" {
  for_each = toset([
    "cloudresourcemanager.googleapis.com", "iam.googleapis.com", "iamcredentials.googleapis.com", "sts.googleapis.com",
    "compute.googleapis.com", "container.googleapis.com", "artifactregistry.googleapis.com", "cloudbuild.googleapis.com",
    "certificatemanager.googleapis.com", "bigquery.googleapis.com", "logging.googleapis.com", "monitoring.googleapis.com",
    "cloudtrace.googleapis.com", "secretmanager.googleapis.com", "aiplatform.googleapis.com", "serviceusage.googleapis.com",
  ])
  service            = each.value
  disable_on_destroy = false
}

data "google_project" "this" {}

# Images for every project of the series live here (mcp-servers, console, agentgateway+github, later: router, n8n nodes ...).
resource "google_artifact_registry_repository" "apps" {
  location      = var.region
  repository_id = "apps"
  format        = "DOCKER"
  depends_on    = [google_project_service.apis]
}

# Autopilot nodes run as the default Compute Engine identity, and the org policy strips its automatic grants, so the
# node identity must be allowed to pull explicitly (ErrImagePull otherwise).
resource "google_artifact_registry_repository_iam_member" "nodes_pull" {
  location   = google_artifact_registry_repository.apps.location
  repository = google_artifact_registry_repository.apps.name
  role       = "roles/artifactregistry.reader"
  member     = "serviceAccount:${data.google_project.this.number}-compute@developer.gserviceaccount.com"
}

# Ledger of every request the gateway saw: Cloud Logging -> BigQuery (partitioned), independent of the MCP servers.
resource "google_bigquery_dataset" "audit" {
  dataset_id                 = "audit"
  location                   = "US"
  delete_contents_on_destroy = true
  depends_on                 = [google_project_service.apis]
}

resource "google_logging_project_sink" "gateway_access" {
  name                   = "mcp-gateway-access"
  destination            = "bigquery.googleapis.com/projects/${var.project_id}/datasets/${google_bigquery_dataset.audit.dataset_id}"
  filter                 = "resource.type=\"k8s_container\" AND resource.labels.namespace_name=\"mcp\" AND resource.labels.container_name=\"agentgateway\""
  unique_writer_identity = true
  bigquery_options {
    use_partitioned_tables = true
  }
}

resource "google_bigquery_dataset_iam_member" "sink_writer" {
  dataset_id = google_bigquery_dataset.audit.dataset_id
  role       = "roles/bigquery.dataEditor"
  member     = google_logging_project_sink.gateway_access.writer_identity
}
