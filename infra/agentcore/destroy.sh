#!/usr/bin/env bash
# Remove everything deploy.sh created (runtime, memory, image repository, role, logs).
# Paused fix proposals stored in AgentCore Memory are deleted with it.
#   bash infra/agentcore/destroy.sh
set -uo pipefail

REGION="${AWS_REGION:-us-east-1}"
aws_() { aws --region "$REGION" "$@"; }

RUNTIME_ID="$(aws_ bedrock-agentcore-control list-agent-runtimes --query "agentRuntimes[?agentRuntimeName=='incidentlens_fix_agent'].agentRuntimeId | [0]" --output text)"
if [ -n "$RUNTIME_ID" ] && [ "$RUNTIME_ID" != "None" ]; then
  aws_ bedrock-agentcore-control delete-agent-runtime --agent-runtime-id "$RUNTIME_ID" >/dev/null && echo "deleted runtime $RUNTIME_ID"
  aws_ logs delete-log-group --log-group-name "/aws/bedrock-agentcore/runtimes/${RUNTIME_ID}-DEFAULT" 2>/dev/null
fi
MEMORY_ID="$(aws_ bedrock-agentcore-control list-memories --query "memories[?starts_with(id, 'incidentlens_fix_memory')].id | [0]" --output text)"
if [ -n "$MEMORY_ID" ] && [ "$MEMORY_ID" != "None" ]; then
  aws_ bedrock-agentcore-control delete-memory --memory-id "$MEMORY_ID" >/dev/null && echo "deleted memory $MEMORY_ID"
fi
aws_ ecr delete-repository --repository-name incidentlens/fix-agent --force >/dev/null 2>&1 && echo "deleted ECR repository"
aws_ iam delete-role-policy --role-name incidentlens-fix-agent-runtime --policy-name runtime 2>/dev/null
aws_ iam delete-role --role-name incidentlens-fix-agent-runtime 2>/dev/null && echo "deleted IAM role"
echo "done"
