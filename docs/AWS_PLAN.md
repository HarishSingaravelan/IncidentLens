# IncidentLens on AWS: plan

Goal: run IncidentLens on AWS with the **same code and the same Docker images** as the local stack, switching between local and AWS purely through configuration. The agent workloads (the LangGraph investigation agent and the remediation workflow) run on **Amazon Bedrock AgentCore**.

Status: draft, nothing provisioned yet. Prices quoted below come from third-party summaries; confirm them on the AWS pricing pages before building.

## 1. Target architecture

```
                         Route 53 + ACM (TLS)
                                 │
                 ┌───────────────┴────────────────┐
           CloudFront ── S3 (React build)    Application Load Balancer (+ WAF rate limit)
                                                   │ /api/*
                                   ┌───────────────┴───────────────┐
                                   │ ECS Fargate: api (2..N tasks) │──────────┐
                                   └───────────────┬───────────────┘          │ InvokeAgentRuntime
                                                   │ jobs (arq)               ▼
   Alertmanager / CloudWatch ──webhook──▶ api   ElastiCache (Valkey)   AgentCore Runtime
                                                   │                    ├─ investigation agent (LangGraph v2)
                                   ┌───────────────┴───────────────┐    └─ remediation agent (LangGraph, interrupt)
                                   │ ECS Fargate: worker (1..N)    │           │        │
                                   │ ingestion, v1 analysis        │      AgentCore   AgentCore Gateway (MCP tools)
                                   └───────────────┬───────────────┘      Memory       ├─ search_knowledge ─▶ api
                                                   │                    (checkpoints)  ├─ logs (CloudWatch/Loki)
     RDS PostgreSQL 16 + pgvector ◀────────────────┤                                   ├─ metrics (AMP)
     S3: documents, patches, eval results ◀────────┘                                   └─ deploys
     Bedrock models (analysis, fixes) ◀──── api / worker / agents
     Secrets Manager · KMS · CloudWatch (logs, metrics, AgentCore observability) · ECR
```

## 2. Component mapping

| Concern | Local today | AWS | Why this choice |
|---|---|---|---|
| TLS, routing, load balancing | Traefik | **ALB** + ACM certificate | Managed health checks, the same `/api/healthz` liveness rule we learned from load testing |
| Rate limiting, body cap | Traefik middlewares | **AWS WAF** rate-based rule on the ALB | Per-IP limits without app code |
| Frontend | nginx container | **S3 + CloudFront** | Static files; no container to run |
| API | `api` containers ×N | **ECS Fargate** service, autoscaled on CPU / request count | Same image; stateless, so horizontal scaling is trivial |
| Ingestion + v1 analysis | arq `worker` | **ECS Fargate** service, scaled on queue depth (custom CloudWatch metric) | Same image and job code |
| DB migrations | `migrate` container | One-off **ECS task** in the deploy pipeline | Runs before new tasks start |
| Agents (v2 investigation, remediation) | Inside the worker | **Bedrock AgentCore Runtime** | Isolated microVM per session, built for long-running agents, LangGraph supported (see section 3) |
| Agent tools | Python functions | **AgentCore Gateway** (tools exposed as MCP) | Tools become reusable and access-controlled; agents call them over MCP |
| Agent checkpoints (human-in-the-loop) | Postgres checkpointer | **AgentCore Memory** (`AgentCoreMemorySaver`), or keep Postgres | Either works; section 3 |
| Relational data + vectors | Postgres 16 + pgvector | **RDS for PostgreSQL 16** with the `vector` extension (Multi-AZ in prod) | No retrieval code changes; HNSW + full-text stay in one store |
| Queue, pub/sub, cache, quotas | Redis 7 | **ElastiCache for Valkey** (Redis-compatible) | arq, SSE pub/sub and the semantic cache work unchanged |
| LLMs | Gemini free tier → Ollama | **Amazon Bedrock** (e.g. Claude for analysis and fixes, a small model for Q&A) | Data isn't used for training, unlike the Gemini free tier, so real incidents are allowed |
| Embeddings | FastEmbed bge-small in the container | Keep FastEmbed first (no re-embedding); optional later: **Titan Text Embeddings** | Changing the model means a new dimension and re-embedding; do it as a measured experiment |
| Uploaded docs, patches, eval results | `./data` volume | **S3** | Durable, versioned |
| Secrets (DB password, JWT secret, keys) | `.env` | **Secrets Manager**, injected into ECS tasks as env vars; KMS encryption | The code still reads env vars |
| Logs | Loki + Alloy | **CloudWatch Logs** (ECS awslogs driver); optional: keep Loki with S3 storage | Fewer moving parts |
| Metrics + dashboards | Prometheus + Grafana | **Amazon Managed Service for Prometheus** + **Amazon Managed Grafana**, or CloudWatch Container Insights | The existing PromQL and dashboard JSON carry over to AMP + Managed Grafana |
| Alerts in | Alertmanager → webhook | Same webhook from Alertmanager/AMP; or **CloudWatch Alarms → SNS → HTTPS** to the API | The intake endpoint already exists |
| Fix delivery | Download `.patch` | **Open a GitHub pull request** (GitHub App token in Secrets Manager / AgentCore Identity) | Approved fixes go through normal review and CI |
| Images | Local build | **ECR** | |
| Deploys | `docker compose up` | **GitHub Actions** with OIDC (no long-lived keys) → ECR → ECS / AgentCore | |
| Infrastructure | Compose files | **Terraform** (`infra/terraform/envs/{dev,prod}`) | Reproducible; `terraform destroy` after demos |
| Auth | App JWT + bootstrap users | Keep the app JWT first; later **Cognito** user pool | One change at a time |

## 3. Is AgentCore possible? Yes, for the agent parts only

**What fits:**
- **AgentCore Runtime** is framework-agnostic and documents LangGraph support, so both graphs deploy as they are, wrapped in the AgentCore entrypoint. Each session runs in its own isolated microVM.
- **AgentCore Memory** ships a LangGraph checkpointer (`AgentCoreMemorySaver`). It maps the LangGraph `thread_id` to an AgentCore `session_id`. Today's thread id is the remediation id, so it maps one to one.
- **AgentCore Gateway** turns the agent's tools (search knowledge, logs, metrics, deploys) into MCP tools, so other agents could reuse them.
- **AgentCore Identity** holds outbound credentials, for example the GitHub token for opening PRs.
- **AgentCore Observability** reports traces and metrics to CloudWatch.
- **AgentCore Code Interpreter** (optional) could upgrade the "compile" step: run the patched service's unit tests in an isolated sandbox instead of only `compile()`. Verify this fits before committing to it.

**What to watch out for:**
1. **Human approval takes longer than a session lives.** A microVM session ends after 15 idle minutes by default (configurable) and lives at most 8 hours; a separate "Instances" compute type allows up to 14 days. A reviewer may take hours, but that's fine: the graph's state is in the checkpointer, not in memory. Each decision becomes a **new invocation** that resumes from the checkpoint, which is how the worker already works. *To verify with a spike:* an `interrupt()`, then the session terminates, then resume with `AgentCoreMemorySaver` on the same `thread_id`.
2. **Keep the system of record in RDS.** The `remediations` table (status, diff, checks, approvals) stays in Postgres; the UI and audit trail read it there. AgentCore Memory stores only graph checkpoints. Alternatively, keep the Postgres checkpointer: `CHECKPOINTER=postgres|agentcore` is one setting.
3. **Don't move everything to AgentCore.** Webhook intake, grouping, retrieval, ingestion and the API are ordinary request/queue workloads, which are cheaper and simpler on Fargate. AgentCore is for the parts that reason in loops and pause for humans.
4. **Region and quotas.** Pick a region where AgentCore and the chosen Bedrock models are both available, and check model access and token quotas first.

**Rough AgentCore pricing (third-party summaries):**

| Item | Price |
|---|---|
| Runtime | about $0.0895 per vCPU-hour + $0.00945 per GB-hour, billed on active CPU |
| Gateway | about $0.005 per 1,000 tool calls |
| Memory (short-term) | about $0.25 per 1,000 events |
| Observability | standard CloudWatch rates |
| Model tokens | billed separately |

At demo volume the agent bill is cents. The fixed costs are elsewhere (section 6).

## 4. Configuration: switching between local and AWS

Principle: **each dependency gets its own setting, plus an interface with one implementation per environment.** Avoid scattering `if aws:` checks through the code. The LLM gateway already works this way.

| Setting | Local | AWS | Code to add |
|---|---|---|---|
| `LLM_PROVIDER` / `LLM_FALLBACK_PROVIDER` | `ollama` / `gemini` | `bedrock` | `BedrockProvider` in `app/llm/providers.py` (boto3 Converse API, JSON via tool-use or schema prompt) |
| `EMBEDDING_PROVIDER` | `fastembed` | `fastembed` (later `bedrock`) | `BedrockEmbedder` (only for the later experiment) |
| `STORAGE_BACKEND` | `local` | `s3` | `ObjectStore` interface: `LocalStore`, `S3Store` (uploads, patches, eval results) |
| `CHECKPOINTER` | `postgres` | `postgres` or `agentcore` | factory in `app/remediation/runner.py` |
| `AGENT_RUNTIME` | `local` | `agentcore` | `AgentClient`: run the graph in-process, or call `InvokeAgentRuntime` |
| `LOG_SOURCE` / `METRIC_SOURCE` | `loki` / `prometheus` | `cloudwatch` (or `loki`) / `amp` | collectors behind the same interface `collect_raw` already uses |
| `FIX_DELIVERY` | `patch` | `github_pr` | `GitHubPRDelivery` (branch + commit + PR via the GitHub API) |
| `REMEDIATION_SOURCE` | `mount` (read-only `/src`) | `github` (read files at a commit) | `SourceReader` interface |

Profiles:

```
.env.local      # what .env is today
.env.aws        # non-secret AWS settings (region, bucket names, model ids)
APP_PROFILE=aws # pydantic-settings loads .env + .env.$APP_PROFILE; secrets come from env vars (ECS ← Secrets Manager)
```

Rules:
- The same image runs everywhere; only configuration differs.
- No secrets in profile files.
- Terraform outputs (bucket names, endpoints) feed the ECS task definitions, not the code.
- `make up` stays the local path. `make deploy-aws ENV=dev` wraps `terraform apply` plus an image push.

## 5. Phases

| # | Phase | Deliverable | Done when |
|---|---|---|---|
| A | **Config seams (local only)** | Settings + interfaces above; `BedrockProvider`, `S3Store`, checkpointer factory; unit tests with fakes | Local stack unchanged; `make eval` runs with `LLM_PROVIDER=bedrock` from a laptop |
| B | **Foundation (Terraform)** | VPC (2 AZ), ECR, RDS + pgvector, ElastiCache, S3, Secrets Manager, IAM roles, budget alarm | `terraform apply` creates it and `terraform destroy` removes it cleanly |
| C | **App on Fargate** | ALB + WAF, `api`/`worker` services, migrate task, CloudFront + S3 frontend, CloudWatch logs | UI reachable over HTTPS; webhook → incident → v1 analysis works on AWS |
| D | **Agents on AgentCore** | Investigation + remediation graphs on AgentCore Runtime; tools via Gateway; checkpointer spike (section 3 item 1) | Approve diagnosis → fix → approve → patch, end to end on AWS, with a human pause of more than 15 minutes |
| E | **Delivery + observability** | GitHub PR delivery; AMP + Managed Grafana (reuse dashboard JSON) or Container Insights; AgentCore traces in CloudWatch | An approved fix opens a PR; dashboards show API, queue and LLM metrics |
| F | **CI/CD** | GitHub Actions with OIDC: test → build → push → migrate → deploy; manual approval for prod | A merge to `main` deploys to dev automatically |
| G | **Re-measure** | Replay evals with Bedrock models; k6 load test against the ALB | New rows in `EXPERIMENTS.md` and `loadtest/RESULTS.md`: local vs AWS numbers |

Phase A has no cloud cost and makes everything after it easier. Phase G turns the migration into interview material ("same eval harness, new numbers").

**Progress (Dec 2026).** Account on the Free plan ($100 credits), CLI as an IAM user (not root), monthly budget with alerts at $5, $20, $50 actual and $50 forecast (credits excluded, so alerts reflect real usage). Phase A, LLM part, is done: `BedrockProvider` (Converse API), `APP_PROFILE=local|aws`, `docker-compose.aws.yml` for local stack + Bedrock, and the first Phase G numbers: Nova Pro 70.6% top-1, Nova Lite 64.7% ([EXPERIMENTS.md](../eval/EXPERIMENTS.md)). Still open in Phase A: `S3Store` and the checkpointer factory.

**Phase D, fix agent deployed on AgentCore (Dec 2026).** The fix agent runs on AgentCore Runtime with AgentCore Memory as its LangGraph checkpointer (`app/remediation/agentcore_app.py`); the worker forwards start/resume and applies the returned status updates (`app/remediation/remote.py`, `AGENT_RUNTIME=agentcore`, the default in hybrid mode once `AGENTCORE_RUNTIME_ARN` is set). `infra/agentcore/deploy.sh` / `destroy.sh` create and remove Memory, ECR, the IAM role and the Runtime (ARM64 image, 120 s idle timeout, 7-day log retention). **Verified on AWS:** a fix is proposed and checked in 8.6 s and pauses for approval; after 150 s (past the idle timeout, so the microVM is gone) a new invocation resumes it from AgentCore Memory and approves it in 7.2 s. This closes the spike in section 3 item 1. **Region:** the account runs in **us-east-2**; the managed account's region SCP allows only Bedrock model calls in us-east-1/us-west-2, which the `us.` cross-region inference profiles still use. Not done yet: the investigation agent on AgentCore, AgentCore Gateway for tools.

## 6. Cost control

This is the end of the $0 setup. Some items cost money **while they exist, even when idle**:
- the ALB
- NAT gateways (a common surprise; prefer VPC endpoints for ECR, S3, Secrets Manager, CloudWatch and Bedrock)
- RDS
- ElastiCache
- Managed Grafana (per user)

To keep the bill down:
- Create an **AWS Budgets alert before anything else**.
- Use the smallest instance classes, a single AZ in dev, and no NAT gateway in dev.
- Scale ECS services to 0 outside demos, and run `terraform destroy` between demo periods.
- Set Bedrock model choice and token caps per purpose (analysis vs Q&A vs fix generation). The gateway already logs tokens per call in `llm_calls`.

## 7. Open questions

- Terraform or AWS CDK? Plan assumes Terraform, which is more portable and more common in job postings.
- Run the demo shop on AWS too (more realistic, more cost), or keep it local and point its Alertmanager at the AWS endpoint?
- Cognito now or later?
- Which Bedrock models are enabled in the chosen region and account?
