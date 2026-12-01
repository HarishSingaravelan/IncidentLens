# Remediation (fix) agent for Amazon Bedrock AgentCore Runtime. AgentCore runs on Graviton,
# so the image MUST be linux/arm64. Build context: backend/
#   docker buildx build --platform linux/arm64 --build-context agentcore=../infra/agentcore \n#     -f ../infra/agentcore/Dockerfile -t fix-agent .
FROM --platform=linux/arm64 python:3.12.8-slim AS builder
WORKDIR /app
RUN python -m venv /app/.venv
ENV PATH="/app/.venv/bin:$PATH"
COPY --from=agentcore requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

FROM --platform=linux/arm64 python:3.12.8-slim
RUN useradd -r -u 1001 appuser
WORKDIR /app
COPY --from=builder /app/.venv /app/.venv
COPY app ./app
ENV PATH="/app/.venv/bin:$PATH" PYTHONUNBUFFERED=1
USER appuser
EXPOSE 8080
# HTTP protocol contract: GET /ping, POST /invocations on :8080 (served by BedrockAgentCoreApp)
CMD ["python", "-m", "app.remediation.agentcore_app"]
