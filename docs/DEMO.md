# Running the demo

Two narrated recordings: [demo/incidentlens-short.mp4](demo/incidentlens-short.mp4) (short: incident → root cause → reviewed fix) and [demo/incidentlens-demo.mp4](demo/incidentlens-demo.mp4) (full walkthrough). They play in any video player. This page explains how to run the same demo live and how to record your own.

## 1. Start everything (about 3 minutes)

Requirements: Docker Desktop running and Ollama running with `llama3.2:3b` pulled (`ollama pull llama3.2:3b`).

```bash
make victim-up          # core stack + demo shop + Prometheus/Alertmanager/Loki/Grafana
make seed               # first time only: ingest runbooks + postmortems
```

On Windows, `make` comes from MSYS2. If `make: command not found`, run `export PATH="/c/msys64/usr/bin:$PATH"` first (Git Bash), or run the commands behind each target directly, for example `docker compose -f docker-compose.yml -f docker-compose.victim.yml up -d --build`.

Check it is up: http://localhost/api/readyz should return `"status":"ready"`.

## 2. Break something (about 2 minutes)

```bash
make chaos S=S1         # payments leaks DB connections
```

| Time after `make chaos` | What happens | Where to look |
|---|---|---|
| 0 s | payments starts leaking pooled connections | http://localhost:8103/metrics |
| ~30 s | Prometheus alert rules go *firing* | http://localhost:9090/alerts |
| ~40 s | Alertmanager posts the webhook, and IncidentLens opens an incident | http://localhost (Incidents) |
| ~60 s | the worker collects evidence and asks the LLM | incident page: "Analysis in progress" (live via SSE) |
| ~80 s | ranked hypotheses with cited evidence | incident page |

Log in as `oncall` / `change-me-oncall` (or whatever `BOOTSTRAP_USERS` in `.env` says).

## 3. What to show, in order (a 3-minute talk track)

1. **Prometheus alerts page** (http://localhost:9090/alerts): "The shop exposes metrics; these alert rules fired on their own. Nothing tells the copilot what we broke."
2. **Incidents list**: "Seven alerts from three services became one incident, because alerts are grouped along the service dependency graph in causal direction."
3. **Incident page, Timeline**: "This chart is read live from Prometheus for the incident window."
4. **Hypotheses**: "#1 is `db_pool_exhaustion` at 80%. Every claim cites evidence ids: L = log signature, M = metric, K = knowledge. Ids the model invents are removed by citation validation."
5. **Evidence column**: "1,000+ log lines were mined into signatures like `QueuePool limit of size 8 overflow 0 reached` x193."
6. **Ask box**: type *What should I check first?* "Answered only from this incident's evidence by a local 3B model."
7. **How this was analysed**: "Model, tokens, latency, citation validity, per-stage timings and the fallback chain (Gemini not configured, so Ollama). Every analysis stores a snapshot of its inputs for offline replay evals."
8. **Knowledge base**: search `QueuePool limit reached`, tick *Cross-encoder rerank*. "Vector and BM25 ranks, the RRF score and the rerank score for every result."
9. **Evals**: "Every experiment is a row: hybrid + rerank gives Recall@5 94.3%, and the LangGraph agent lifts top-1 from 52.9% to 64.7% on the same model."

Optional extras if there's time:

- **Grafana** (http://localhost:3000): the provisioned IncidentLens dashboard.
- **Loki**: in Grafana Explore, run `{service="payments"} |= "QueuePool"`.
- **Scaling**: `docker compose up -d --scale api=4`, then refresh the Traefik dashboard (http://localhost:8080).

Clean up afterwards:

```bash
make chaos-reset        # clear faults, roll back flagged deploys
make victim-down        # stop everything (data volumes are kept)
```

## 4. Recording

**Automatic (narrated browser recording):** once an incident has been analysed, take its id from the URL of the incident page and run:

```bash
pip install playwright edge-tts imageio-ffmpeg && python -m playwright install chromium   # once
make demo-video ID=<incident id>                 # full: docs/demo/incidentlens-demo.mp4
make demo-video ID=<incident id> VARIANT=short   # short: docs/demo/incidentlens-short.mp4
```

The script ([scripts/record_demo.py](../scripts/record_demo.py)) drives a headless Chromium through the walkthrough, including the fix workflow (approve diagnosis → patch → request changes / approve), with a synthesised voice-over. Waits on the local model are fast-forwarded with a visible badge (edge-tts; only the narration text is sent to Microsoft's speech service), then muxes voice and video into an MP4 with ffmpeg. Edit the `SCRIPT` lines in it to change what is said.

**Yourself, with your voice** (better for interviews and LinkedIn):

| Tool | How |
|---|---|
| Snipping Tool (Windows 11) | `Win + Shift + R`, drag a region, Start. Saves MP4. Microphone toggle is in the toolbar. |
| Xbox Game Bar | `Win + Alt + R` starts and stops recording of the active window; `Win + Alt + M` toggles the mic. Records only one app window. |
| OBS Studio (free) | Best quality: one scene with "Display Capture" plus "Audio Input Capture", record at 1080p/30 fps. |

Tips: set the browser zoom to 110–125% so text stays readable, close other tabs, and start `make chaos S=S1` about 2 minutes before you hit record so the incident is ready. Alternatively, record the live "Analysis in progress" view and speed that part up in the editor (Clipchamp is built into Windows).

## Troubleshooting

| Symptom | Fix |
|---|---|
| No incident after 3 minutes | `make chaos-status` shows the fault? Check http://localhost:9093 (Alertmanager), then `make logs S=api`. |
| Hypotheses say "degraded" | The LLM wasn't reachable. Is Ollama running (`curl localhost:11434/api/tags`)? |
| Many old incidents in the list | They are from earlier runs and load tests. The newest one is at the top. |
| Port 80 already in use | Stop IIS, Skype or another web server, or change Traefik's port in `docker-compose.yml`. |
