# ruff: noqa: E501, ASYNC240  (long narration strings; blocking file IO is fine in this one-off CLI)
"""Record a narrated IncidentLens walkthrough (MP4 with voice-over) using Playwright.

Needs the full stack running (make victim-up) and an analysed incident, e.g. from `make chaos S=S1`.

    pip install playwright edge-tts imageio-ffmpeg && python -m playwright install chromium
    python scripts/record_demo.py <incident_id> [out_dir]    (or: make demo-video ID=<incident_id>)

How it stays in sync: every narration line is synthesised first (edge-tts, free neural voices; only
the narration text is sent to the speech service), so its length is known. The browser then pauses
on each step for exactly as long as its line lasts, and the start time of every line is logged.
Finally ffmpeg places each clip at its logged time and muxes voice + video into an MP4.
"""

import asyncio
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

import edge_tts
import imageio_ffmpeg
from playwright.sync_api import Page, sync_playwright

INCIDENT = sys.argv[1]
OUT = Path(sys.argv[2] if len(sys.argv) > 2 else "docs/demo")
BASE = "http://localhost"
W, H = 1366, 768
VOICE = "en-US-AndrewNeural"
FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()

SCRIPT = {
    "title": "This is IncidentLens, an on-call incident copilot. When an alert fires, it gathers the logs, metrics, recent deploys and runbooks, and returns a ranked list of likely root causes, each one backed by evidence.",
    "scenario": "For this demo, I broke the payments service so that it leaks database connections. Nothing in the logs says what I did, so the copilot has to work it out from the symptoms alone.",
    "prometheus": "Prometheus collects metrics from every service in the shop. Within a minute, three alert rules are firing: database pool saturated, high error rate, and high latency.",
    "alertmanager": "Alertmanager sends each alert to IncidentLens through a webhook, behind a Traefik load balancer.",
    "login": "This is the IncidentLens web app, built with React. I'll sign in as the on-call engineer.",
    "list": "Instead of a separate page for every alert, all the alerts from payments, orders and the gateway were grouped into one incident, using the service dependency graph.",
    "detail": "Behind the scenes, a background worker collected evidence in parallel: logs from Loki, metrics from Prometheus, recent deploys, and relevant runbooks from the knowledge base.",
    "timeline": "The timeline shows the error rate of each service, read live from Prometheus, with the alerts marked on it.",
    "hyp1": "Here are the ranked hypotheses. Number one is database pool exhaustion in payments, which is exactly the fault I injected.",
    "hyp2": "Every claim cites its evidence by I D. L is a log pattern, M is a metric, and K is a runbook. If the model invents an I D, it gets removed.",
    "evidence": "Over a thousand log lines were condensed into a handful of patterns, like this QueuePool error that happened hundreds of times.",
    "ask": "I can also ask follow-up questions. The answer comes only from this incident's evidence.",
    "thinking": "This runs on a small local model on my laptop's GPU, so it takes a few seconds.",
    "answer": "And there's the answer, with citations back to the evidence.",
    "analysed": "This panel shows exactly how the analysis was made: the model, token counts, timings, and the fallback chain. Every analysis is saved, so it can be replayed later for evaluation.",
    "knowledge": "The knowledge base page shows the search engine behind all of this.",
    "search1": "It combines vector search with keyword search, merges the two rankings, and then re-scores the top results with a cross-encoder model.",
    "search2": "For every result, you can see its rank at each stage, so it's clear why it came out on top.",
    "evals1": "Every change is measured. There's a set of a hundred and fifty test queries for search, and seventeen replayed incidents where the true root cause is known.",
    "evals2": "Search finds the right document in the top five, ninety-four percent of the time. And the LangGraph agent raised first-place accuracy from fifty-three to sixty-five percent, with the same small model.",
    "end": "It also handled two thousand simulated users with under one percent errors, and folded an alert storm of four hundred and eighty alerts a minute into a single incident. All built for zero dollars. Thanks for watching.",
}

CARD = """<!doctype html><html><body style="margin:0;height:100vh;display:flex;align-items:center;
justify-content:center;background:#0f172a;color:#e2e8f0;font-family:system-ui,sans-serif">
<div style="max-width:980px;padding:0 40px">{body}</div></body></html>"""


def duration(path: Path) -> float:
    err = subprocess.run([FFMPEG, "-i", str(path)], capture_output=True, text=True).stderr
    m = re.search(r"Duration: (\d+):(\d+):([\d.]+)", err)
    if not m:
        raise RuntimeError(f"cannot read duration of {path}")
    h, mi, s = m.groups()
    return int(h) * 3600 + int(mi) * 60 + float(s)


async def synthesise(directory: Path) -> dict[str, tuple[Path, float]]:
    directory.mkdir(parents=True, exist_ok=True)
    clips = {}
    for key, text in SCRIPT.items():
        path = directory / f"{key}.mp3"
        if not (path.exists() and path.stat().st_size > 0):  # resume after a failed run
            for attempt in range(5):
                try:
                    await edge_tts.Communicate(text, VOICE, rate="+3%").save(str(path))
                    break
                except edge_tts.exceptions.EdgeTTSException:
                    if attempt == 4:
                        raise
                    await asyncio.sleep(3 * (attempt + 1))  # service drops connections when rushed
            await asyncio.sleep(1)
        clips[key] = (path, duration(path))
    return clips


class Narrator:
    """Starts lines at logged times; `say` blocks for the line unless wait=False."""

    def __init__(self, clips: dict[str, tuple[Path, float]], page: Page) -> None:
        self.clips = clips
        self.page = page
        self.t0 = time.monotonic()
        self.busy_until = 0.0
        self.timeline: list[tuple[float, Path]] = []

    def say(self, key: str, wait: bool = True, gap: float = 0.45) -> None:
        self.wait()
        # Chromium's screencast sometimes misses a late repaint (e.g. Prometheus' UI replacing its
        # loading skeleton); a throwaway screenshot forces a fresh frame into the video.
        self.page.screenshot(type="jpeg", quality=10)
        path, dur = self.clips[key]
        self.timeline.append((time.monotonic() - self.t0, path))
        self.busy_until = time.monotonic() + dur + gap
        if wait:
            self.wait()

    def wait(self) -> None:
        if (left := self.busy_until - time.monotonic()) > 0:
            time.sleep(left)


def card(page: Page, body: str) -> None:
    page.set_content(CARD.format(body=body))


def scroll_to(page: Page, heading: str, settle: float = 0.9) -> None:
    page.get_by_text(heading, exact=False).first.evaluate(
        "e => e.scrollIntoView({behavior: 'smooth', block: 'start'})"
    )
    time.sleep(settle)


def slow_type(page: Page, selector: str, text: str) -> None:
    page.locator(selector).first.click()
    page.keyboard.type(text, delay=55)


def mux(video: Path, timeline: list[tuple[float, Path]], dest: Path) -> None:
    inputs, filters, labels = ["-i", str(video)], [], []
    for i, (start, clip) in enumerate(timeline, 1):
        ms = max(0, int(start * 1000))
        inputs += ["-i", str(clip)]
        filters.append(f"[{i}:a]adelay={ms}|{ms}[a{i}]")
        labels.append(f"[a{i}]")
    graph = ";".join(filters) + f";{''.join(labels)}amix=inputs={len(labels)}:normalize=0[aout]"
    subprocess.run(
        [FFMPEG, "-y", "-loglevel", "error", *inputs, "-filter_complex", graph,
         "-map", "0:v", "-map", "[aout]", "-c:v", "libx264", "-preset", "medium", "-crf", "22",
         "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", str(dest)],
        check=True,
    )  # fmt: skip


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    work = OUT / "_work"
    clips = asyncio.run(synthesise(work / "voice"))
    print(f"narration: {len(clips)} lines, {sum(d for _, d in clips.values()):.0f}s of speech")

    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(
            viewport={"width": W, "height": H},
            record_video_dir=str(work / "video"),
            record_video_size={"width": W, "height": H},
            color_scheme="light",
        )
        page = ctx.new_page()
        n = Narrator(clips, page)  # video recording starts with the page

        # 1. title + scenario
        card(
            page,
            """
          <div style="font-size:54px;font-weight:700">Incident<span style="color:#818cf8">Lens</span></div>
          <div style="font-size:26px;margin-top:10px;color:#cbd5e1">An on-call incident copilot: alert in, ranked root causes with evidence out</div>
          <div style="font-size:19px;margin-top:34px;line-height:1.7;color:#94a3b8">
            RAG (hybrid BM25 + vector, RRF, cross-encoder rerank) &middot; FastAPI &middot; React &middot; Postgres/pgvector<br>
            Prometheus &middot; Loki &middot; Traefik load balancing &middot; LangGraph &middot; Ollama llama3.2 3B &middot; $0</div>""",
        )
        time.sleep(0.8)
        n.say("title")
        card(
            page,
            """
          <div style="font-size:22px;color:#818cf8;font-weight:600">THE SCENARIO</div>
          <div style="font-size:34px;font-weight:650;margin-top:10px">A deploy makes <code>payments</code> leak database connections.</div>
          <div style="font-size:22px;margin-top:22px;line-height:1.6;color:#cbd5e1">
            We broke the demo shop with <code style="background:#1e293b;padding:2px 8px;border-radius:5px">make chaos S=S1</code>.<br>
            The logs never say "fault injection"; the copilot must diagnose from symptoms.</div>""",
        )
        n.say("scenario")

        # 2. Prometheus
        for _ in range(3):  # Prometheus' UI can sit on loading placeholders right after a restart
            page.goto("http://localhost:9090/alerts?state=firing")
            try:
                page.get_by_text("DBPoolSaturated").first.wait_for(timeout=15_000)
                break
            except Exception:
                continue
        time.sleep(1)
        n.say("prometheus")
        n.say("alertmanager")

        # 3. login (narrate while typing)
        page.goto(BASE + "/")
        page.wait_for_selector("input[autocomplete=username]")
        n.say("login", wait=False)
        slow_type(page, "input[autocomplete=username]", "oncall")
        slow_type(page, "input[type=password]", "change-me-oncall")
        n.wait()
        page.get_by_role("button", name="Sign in").click()
        page.wait_for_url("**/incidents")
        page.wait_for_load_state("load")
        time.sleep(1.5)

        # 4. list
        link = page.locator(f'a[href="/incidents/{INCIDENT}"]').first
        link.hover()
        n.say("list")
        link.click()
        page.get_by_text("Root-cause hypotheses").first.wait_for(timeout=30_000)
        time.sleep(0.8)

        # 5. detail
        n.say("detail")
        scroll_to(page, "Timeline")
        n.say("timeline")
        scroll_to(page, "Root-cause hypotheses")
        n.say("hyp1")
        n.say("hyp2")
        scroll_to(page, "Evidence")
        n.say("evidence", wait=False)
        time.sleep(2.5)
        page.mouse.wheel(0, 400)
        n.wait()

        # 6. ask
        scroll_to(page, "Ask about this incident")
        n.say("ask", wait=False)
        slow_type(
            page,
            'input[placeholder^="e.g."]',
            "What should I check first, and how do I mitigate it?",
        )
        n.wait()
        with page.expect_response(lambda r: r.url.endswith("/ask"), timeout=180_000):
            page.get_by_role("button", name="Ask", exact=True).click()
            n.say("thinking", wait=False)
        n.wait()
        time.sleep(0.6)
        page.mouse.wheel(0, 250)
        n.say("answer")
        scroll_to(page, "How this was analysed")
        n.say("analysed")

        # 7. knowledge playground
        page.get_by_role("link", name="Knowledge").first.click()
        page.wait_for_load_state("load")
        time.sleep(1.5)
        n.say("knowledge", wait=False)
        page.locator('textarea[aria-label="Search query"]').fill("")
        slow_type(
            page,
            'textarea[aria-label="Search query"]',
            "QueuePool limit reached connection timed out",
        )
        page.get_by_text("Cross-encoder rerank").click()
        n.wait()
        with page.expect_response(lambda r: "/search?" in r.url, timeout=60_000):
            page.get_by_role("button", name="Search").click()
        time.sleep(1)
        n.say("search1")
        n.say("search2")

        # 8. evals
        page.get_by_role("link", name="Evals").first.click()
        page.wait_for_load_state("load")
        time.sleep(1.5)
        n.say("evals1")
        n.say("evals2")

        # 9. end card
        card(
            page,
            """
          <div style="font-size:22px;color:#818cf8;font-weight:600">MEASURED</div>
          <div style="font-size:24px;margin-top:16px;line-height:1.9">
            Retrieval Recall@5: <b>94.3%</b> (hybrid + rerank, 150 golden queries)<br>
            Root cause top-1: <b>64.7%</b> with the LangGraph agent (17 replayed incidents)<br>
            <b>2,000</b> concurrent users (k6): <b>0.72%</b> errors on 4 API replicas<br>
            Alert storm, 480/min: webhook p99 <b>84 ms</b>, folded into <b>1</b> incident<br>
            Cost: <b>$0</b></div>""",
        )
        n.say("end")
        time.sleep(1.5)

        video = page.video
        ctx.close()
        browser.close()
        raw = Path(video.path())

    dest = OUT / "incidentlens-demo.mp4"
    mux(raw, n.timeline, dest)
    shutil.rmtree(work, ignore_errors=True)
    print(dest, dest.stat().st_size // 1024, "KB")


if __name__ == "__main__":
    main()
