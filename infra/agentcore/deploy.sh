#!/usr/bin/env bash
# Deploy the remediation (fix) agent to Amazon Bedrock AgentCore. Safe to re-run: existing
# resources are reused and the runtime is updated to the new image.
#
#   AgentCore Memory  incidentlens_fix_memory   checkpoints of the paused LangGraph run
#   ECR repository    incidentlens/fix-agent    ARM64 image (keeps the last 3)
#   IAM role          incidentlens-fix-agent-runtime   least privilege, see role-policy below
#   AgentCore Runtime incidentlens_fix_agent    HTTP protocol, public endpoint, IAM (SigV4) auth
#
# Cost: Runtime bills active vCPU/GB-seconds only (waiting on the LLM is free); Memory bills
# per stored event; ECR ~$0.10/GB-month. Nothing runs between invocations.
# Remove everything with infra/agentcore/destroy.sh.
#
# Usage (Git Bash or Linux/macOS, from the repo root):  bash infra/agentcore/deploy.sh
set -euo pipefail

REGION="${AWS_REGION:-us-east-2}"
NAME="incidentlens_fix_agent"
MEMORY_NAME="incidentlens_fix_memory"
REPO="incidentlens/fix-agent"
ROLE="incidentlens-fix-agent-runtime"
MODEL="${REMEDIATION_BEDROCK_MODEL:-us.amazon.nova-pro-v1:0}"
HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
aws_() { aws --region "$REGION" "$@"; }
fileuri() { if command -v cygpath >/dev/null; then echo "file://$(cygpath -m "$1")"; else echo "file://$1"; fi; }

ACCOUNT="$(aws_ sts get-caller-identity --query Account --output text)"
echo "account $ACCOUNT, region $REGION"

# ---- 1. AgentCore Memory (short-term events only: checkpoints, no extraction strategies)
MEMORY_ID="$(aws_ bedrock-agentcore-control list-memories --query "memories[?starts_with(id, '${MEMORY_NAME}')].id | [0]" --output text)"
if [ "$MEMORY_ID" = "None" ] || [ -z "$MEMORY_ID" ]; then
  echo "creating memory $MEMORY_NAME"
  MEMORY_ID="$(aws_ bedrock-agentcore-control create-memory --name "$MEMORY_NAME" \
    --description "IncidentLens remediation checkpoints (paused fix proposals)" \
    --event-expiry-duration 7 --query memory.id --output text)"
fi
for _ in $(seq 1 60); do
  status="$(aws_ bedrock-agentcore-control get-memory --memory-id "$MEMORY_ID" --query memory.status --output text)"
  [ "$status" = "ACTIVE" ] && break
  echo "  memory $status..."; sleep 10
done
MEMORY_ARN="arn:aws:bedrock-agentcore:${REGION}:${ACCOUNT}:memory/${MEMORY_ID}"
echo "memory $MEMORY_ID ($status)"

# ---- 2. ECR repository + ARM64 image
if ! aws_ ecr describe-repositories --repository-names "$REPO" >/dev/null 2>&1; then
  aws_ ecr create-repository --repository-name "$REPO" \
    --image-scanning-configuration scanOnPush=true >/dev/null
  aws_ ecr put-lifecycle-policy --repository-name "$REPO" --lifecycle-policy-text \
    '{"rules":[{"rulePriority":1,"description":"keep last 3","selection":{"tagStatus":"any","countType":"imageCountMoreThan","countNumber":3},"action":{"type":"expire"}}]}' >/dev/null
fi
REGISTRY="${ACCOUNT}.dkr.ecr.${REGION}.amazonaws.com"
TAG="$(git -C "$ROOT" rev-parse --short HEAD)-$(date +%Y%m%d%H%M%S)"
IMAGE="${REGISTRY}/${REPO}:${TAG}"
aws_ ecr get-login-password | docker login --username AWS --password-stdin "$REGISTRY" >/dev/null
echo "building $IMAGE (linux/arm64)"
docker buildx build --platform linux/arm64 --provenance=false \
  --build-context agentcore="$HERE" -f "$HERE/Dockerfile" -t "$IMAGE" --push "$ROOT/backend"

# ---- 3. IAM execution role (trusted only by AgentCore in this account)
cat > "$TMP/trust.json" <<EOF
{"Version":"2012-10-17","Statement":[{"Effect":"Allow",
 "Principal":{"Service":"bedrock-agentcore.amazonaws.com"},"Action":"sts:AssumeRole",
 "Condition":{"StringEquals":{"aws:SourceAccount":"${ACCOUNT}"},
              "ArnLike":{"aws:SourceArn":"arn:aws:bedrock-agentcore:${REGION}:${ACCOUNT}:*"}}}]}
EOF
cat > "$TMP/policy.json" <<EOF
{"Version":"2012-10-17","Statement":[
 {"Sid":"PullImage","Effect":"Allow","Action":["ecr:BatchGetImage","ecr:GetDownloadUrlForLayer"],
  "Resource":"arn:aws:ecr:${REGION}:${ACCOUNT}:repository/${REPO}"},
 {"Sid":"EcrAuth","Effect":"Allow","Action":"ecr:GetAuthorizationToken","Resource":"*"},
 {"Sid":"Logs","Effect":"Allow","Action":["logs:CreateLogGroup","logs:CreateLogStream","logs:PutLogEvents","logs:DescribeLogStreams"],
  "Resource":"arn:aws:logs:${REGION}:${ACCOUNT}:log-group:/aws/bedrock-agentcore/runtimes/*"},
 {"Sid":"LogGroups","Effect":"Allow","Action":"logs:DescribeLogGroups","Resource":"arn:aws:logs:${REGION}:${ACCOUNT}:log-group:*"},
 {"Sid":"NovaModels","Effect":"Allow","Action":["bedrock:InvokeModel","bedrock:InvokeModelWithResponseStream"],
  "Resource":["arn:aws:bedrock:*::foundation-model/amazon.nova-*",
              "arn:aws:bedrock:${REGION}:${ACCOUNT}:inference-profile/us.amazon.nova-*"]},
 {"Sid":"Checkpoints","Effect":"Allow","Action":["bedrock-agentcore:CreateEvent","bedrock-agentcore:GetEvent",
   "bedrock-agentcore:ListEvents","bedrock-agentcore:DeleteEvent","bedrock-agentcore:ListSessions"],
  "Resource":"${MEMORY_ARN}"}]}
EOF
if ! aws_ iam get-role --role-name "$ROLE" >/dev/null 2>&1; then
  aws_ iam create-role --role-name "$ROLE" --assume-role-policy-document "$(fileuri "$TMP/trust.json")" \
    --description "IncidentLens fix agent on AgentCore Runtime" >/dev/null
  echo "created role $ROLE (waiting for IAM to propagate)"; sleep 15
fi
aws_ iam put-role-policy --role-name "$ROLE" --policy-name runtime --policy-document "$(fileuri "$TMP/policy.json")"
ROLE_ARN="arn:aws:iam::${ACCOUNT}:role/${ROLE}"

# ---- 4. AgentCore Runtime (create, or update to the new image)
cat > "$TMP/runtime.json" <<EOF
{"agentRuntimeArtifact":{"containerConfiguration":{"containerUri":"${IMAGE}"}},
 "roleArn":"${ROLE_ARN}",
 "networkConfiguration":{"networkMode":"PUBLIC"},
 "protocolConfiguration":{"serverProtocol":"HTTP"},
 "lifecycleConfiguration":{"idleRuntimeSessionTimeout":120,"maxLifetime":3600},
 "environmentVariables":{"AGENTCORE_MEMORY_ID":"${MEMORY_ID}","LLM_PROVIDER":"bedrock",
   "LLM_FALLBACK_PROVIDER":"none","REMEDIATION_BEDROCK_MODEL":"${MODEL}",
   "REMEDIATION_OLLAMA_MODEL":"","AWS_REGION":"${REGION}"}}
EOF
RUNTIME_ID="$(aws_ bedrock-agentcore-control list-agent-runtimes --query "agentRuntimes[?agentRuntimeName=='${NAME}'].agentRuntimeId | [0]" --output text)"
if [ "$RUNTIME_ID" = "None" ] || [ -z "$RUNTIME_ID" ]; then
  echo "creating runtime $NAME"
  # a just-written role policy takes a little while to reach AgentCore's image check: retry
  for attempt in $(seq 1 12); do
    if RUNTIME_ID="$(aws_ bedrock-agentcore-control create-agent-runtime --agent-runtime-name "$NAME" \
      --description "IncidentLens remediation agent (LangGraph, human-approved fixes)" \
      --cli-input-json "$(fileuri "$TMP/runtime.json")" --query agentRuntimeId --output text 2>"$TMP/create.err")"; then
      break
    fi
    if ! grep -q "Access denied while validating ECR URI" "$TMP/create.err" || [ "$attempt" = 12 ]; then
      cat "$TMP/create.err"; exit 1
    fi
    echo "  role not visible to AgentCore yet, retrying..."; sleep 10
  done
else
  echo "updating runtime $RUNTIME_ID"
  aws_ bedrock-agentcore-control update-agent-runtime --agent-runtime-id "$RUNTIME_ID" \
    --cli-input-json "$(fileuri "$TMP/runtime.json")" >/dev/null
fi
for _ in $(seq 1 60); do
  status="$(aws_ bedrock-agentcore-control get-agent-runtime --agent-runtime-id "$RUNTIME_ID" --query status --output text)"
  case "$status" in READY) break ;; *FAILED*) echo "runtime $status"; exit 1 ;; esac
  echo "  runtime $status..."; sleep 10
done
RUNTIME_ARN="$(aws_ bedrock-agentcore-control get-agent-runtime --agent-runtime-id "$RUNTIME_ID" --query agentRuntimeArn --output text)"

# keep runtime logs for a week, not forever
LOG_GROUP="$(aws_ logs describe-log-groups --log-group-name-prefix "/aws/bedrock-agentcore/runtimes/${RUNTIME_ID}" --query 'logGroups[0].logGroupName' --output text 2>/dev/null || true)"
[ -n "$LOG_GROUP" ] && [ "$LOG_GROUP" != "None" ] && aws_ logs put-retention-policy --log-group-name "$LOG_GROUP" --retention-in-days 7 || true

echo
echo "READY. Put these in .env to run fixes on AgentCore:"
echo "  AGENT_RUNTIME=agentcore"
echo "  AGENTCORE_RUNTIME_ARN=${RUNTIME_ARN}"
