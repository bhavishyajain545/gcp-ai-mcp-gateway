#!/usr/bin/env bash
# What is left in the project that could bill? Expect nothing but Secret Manager versions and empty datasets.
set -uo pipefail
P="${1:-$(grep -E '^project_id' "$(dirname "$0")/terraform/terraform.tfvars" | cut -d'"' -f2)}"
echo "project $P"
echo "- gke clusters:      $(gcloud container clusters list --project "$P" --format='value(name)' 2>/dev/null | wc -l)"
echo "- compute instances: $(gcloud compute instances list --project "$P" --format='value(name)' 2>/dev/null | wc -l)"
echo "- disks:             $(gcloud compute disks list --project "$P" --format='value(name)' 2>/dev/null | wc -l)"
echo "- addresses:         $(gcloud compute addresses list --project "$P" --format='value(name)' 2>/dev/null | wc -l)"
echo "- forwarding rules:  $(gcloud compute forwarding-rules list --project "$P" --format='value(name)' 2>/dev/null | wc -l)"
echo "- routers/NAT:       $(gcloud compute routers list --project "$P" --format='value(name)' 2>/dev/null | wc -l)"
echo "- networks:          $(gcloud compute networks list --project "$P" --format='value(name)' 2>/dev/null | tr '\n' ' ')"
echo "- AR repos:          $(gcloud artifacts repositories list --project "$P" --format='value(name)' 2>/dev/null | wc -l)"
echo "- buckets:           $(gcloud storage ls --project "$P" 2>/dev/null | tr '\n' ' ')"
echo "- bq datasets:       $(bq ls --project_id "$P" 2>/dev/null | tail -n +3 | awk '{print $1}' | tr '\n' ' ')"
echo "- log sinks:         $(gcloud logging sinks list --project "$P" --format='value(name)' 2>/dev/null | grep -v _Default | grep -v _Required | tr '\n' ' ')"
echo "- secrets (free):    $(gcloud secrets list --project "$P" --format='value(name)' 2>/dev/null | tr '\n' ' ')"
