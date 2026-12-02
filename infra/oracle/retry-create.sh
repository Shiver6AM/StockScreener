#!/bin/bash
# Re-applies a Resource Manager stack until Oracle has Arm capacity ("Out of host capacity").
# Run in Oracle Cloud Shell:  bash retry-create.sh <stack-ocid>
# Find the stack OCID:
#   oci resource-manager stack list --compartment-id "$OCI_TENANCY" \
#     --query 'data[].{name:"display-name",id:id}' --output table
# Stops on success, or on any error other than "out of capacity".
STACK_ID="${1:?usage: bash retry-create.sh <stack-ocid>}"
WAIT=300  # seconds between attempts (shorter waits trigger Oracle's TooManyRequests)

while true; do
  JOB=$(oci resource-manager job create-apply-job --stack-id "$STACK_ID" \
        --execution-plan-strategy AUTO_APPROVED --query 'data.id' --raw-output) \
    || { echo "$(date '+%F %T') could not start a job, retrying"; sleep "$WAIT"; continue; }
  while true; do
    STATE=$(oci resource-manager job get --job-id "$JOB" \
            --query 'data."lifecycle-state"' --raw-output)
    case "$STATE" in SUCCEEDED|FAILED|CANCELED) break ;; esac
    sleep 15
  done
  if [ "$STATE" = "SUCCEEDED" ]; then
    echo "$(date '+%F %T') SUCCESS: server created. Check Compute -> Instances."; break
  fi
  LOG=$(oci resource-manager job get-job-logs-content --job-id "$JOB" --raw-output 2>/dev/null)
  if echo "$LOG" | grep -q "Out of host capacity"; then
    echo "$(date '+%F %T') out of capacity, trying again in $((WAIT / 60)) minutes"
    sleep "$WAIT"
  else
    echo "$(date '+%F %T') failed for a different reason. Stopping. Job: $JOB"
    echo "$LOG" | grep -i error; break
  fi
done
