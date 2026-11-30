# ruff: noqa: E501, ASYNC240  (long narration strings; blocking file IO is fine in this one-off CLI)
"""Record narrated IncidentLens walkthroughs (MP4 with voice-over) using Playwright.

Needs the full stack running (make victim-up), a firing scenario and an analysed incident, e.g. from
`make chaos S=S1`. The incident should have no fix in progress.

    pip install playwright edge-tts imageio-ffmpeg && python -m playwright install chromium
    python scripts/record_demo.py <incident_id> [--variant full|short] [--out docs/demo]
    (or: make demo-video ID=<incident_id> [VARIANT=short])

Variants: `full` (~5 min: monitoring, analysis, Q&A, the fix workflow, retrieval, evals) and
`short` (~1.5 min: incident, root cause, the fix workflow, results).

How it stays in sync: every narration line is synthesised first (edge-tts, free neural voices; only
the narration text is sent to the speech service), so its length is known. The browser pauses on
each step for as long as its line lasts, and every line's start time is logged. Waits on the local
LLM are fast-forwarded: the silent stretch is cut to ~2 s (a "sped up" badge is shown) and the
narration timeline is shifted to match. ffmpeg then places each clip and muxes voice + video.
The fix scene adapts to the model: a wrong first patch is sent back with a comment, a good one is
approved.
"""

import argparse
import asyncio
import re
import shutil
import subprocess
import time
from pathlib import Path

import edge_tts
import imageio_ffmpeg
from playwright.sync_api import Page, sync_playwright

BASE = "http://localhost"
W, H = 1366, 768
VOICE = "en-US-AndrewNeural"
FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()
USER, PASSWORD = "oncall", "change-me-oncall"

SCRIPT = {
    # full
    "title": "This is IncidentLens, an on-call incident copilot. When an alert fires, it gathers the logs, metrics, recent deploys and runbooks, ranks the likely root causes with evidence, and can propose a code fix, with a human approving every step.",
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
    # short
    "title_s": "This is IncidentLens, an on-call incident copilot. It turns production alerts into ranked, evidence-backed root causes, and can propose a code fix that a human approves.",
    "list_s": "I broke the payments service so it leaks database connections. Prometheus alerts fired, and IncidentLens grouped all of them into one incident.",
    "hyp_s": "Its number one root cause, database pool exhaustion in payments, is correct. Every claim cites the logs and metrics behind it.",
    "end_s": "Measured on replayed incidents: ninety-four percent retrieval recall, and sixty-five percent correct first answers with the LangGraph agent. It handled two thousand simulated users, all built for zero dollars. Thanks for watching.",
    # the fix workflow (both)
    "fix_intro": "The engineer agrees with the diagnosis, so they approve it, and ask for a fix. That's the first human approval.",
    "fix_generating": "A LangGraph workflow writes a patch for the payments service, applies it to a sandbox copy, and compiles and checks it. The real code is never touched.",
    "fix_bad": "Here's the first patch. It compiles and passes every check, but it's wrong: it would make every payment wait two seconds. Automated checks can't catch that, and that's why a human approves every patch. So I'll request changes.",
    "fix_revising": "My comment goes back to the model, and the workflow resumes from where it paused, saved in Postgres.",
    "fix_good_after": "The revised patch does what I asked: it gives the payments database pool more connections. It's a two-line change, and every check passes.",
    "fix_good": "The model proposes giving the payments database pool more connections. It's a two-line change, and every check passes: it compiles, it's small, and nothing unsafe was added.",
    "fix_approve": "That's the second human approval.",
    "fix_done": "Approved. The patch is ready to download and open as a pull request. Nothing is ever deployed automatically.",
}

CARD = """<!doctype html><html><body style="margin:0;height:100vh;display:flex;align-items:center;
justify-content:center;background:#0f172a;color:#e2e8f0;font-family:system-ui,sans-serif">
<div style="max-width:1000px;padding:0 40px">{body}</div></body></html>"""

TITLE_CARD = """
  <div style="font-size:54px;font-weight:700">Incident<span style="color:#818cf8">Lens</span></div>
  <div style="font-size:26px;margin-top:10px;color:#cbd5e1">An on-call incident copilot: alert in, ranked root causes with evidence out, and a human-approved fix</div>
  <div style="font-size:19px;margin-top:34px;line-height:1.7;color:#94a3b8">
    RAG (hybrid BM25 + vector, RRF, cross-encoder rerank) &middot; FastAPI &middot; React &middot; Postgres/pgvector<br>
    Prometheus &middot; Loki &middot; Traefik &middot; LangGraph (human-in-the-loop) &middot; Ollama llama3.2 3B &middot; $0</div>"""

RESULTS_CARD = """
  <div style="font-size:22px;color:#818cf8;font-weight:600">MEASURED</div>
  <div style="font-size:24px;margin-top:16px;line-height:1.9">
    Retrieval Recall@5: <b>94.3%</b> (hybrid + rerank, 150 golden queries)<br>
    Root cause top-1: <b>64.7%</b> with the LangGraph agent (17 replayed incidents)<br>
    <b>2,000</b> concurrent users (k6): <b>0.72%</b> errors on 4 API replicas<br>
    Alert storm, 480/min: webhook p99 <b>84 ms</b>, folded into <b>1</b> incident<br>
    Fixes: proposed, compiled &amp; checked, <b>human-approved</b>; never auto-deployed<br>
    Cost: <b>$0</b></div>"""

BADGE_JS = """(on) => {
  let el = document.getElementById('__ff');
  if (!el) {
    el = document.createElement('div'); el.id = '__ff';
    el.textContent = '⏩  waiting for the local model (sped up)';
    Object.assign(el.style, {position: 'fixed', top: '14px', right: '14px', zIndex: 2147483647,
      padding: '8px 14px', borderRadius: '8px', background: 'rgba(79,70,229,.95)', color: '#fff',
      font: '600 15px system-ui, sans-serif', boxShadow: '0 4px 16px rgba(0,0,0,.3)'});
    document.body.appendChild(el);
  }
  el.style.display = on ? 'block' : 'none';
}"""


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
    """Starts lines at logged times (`say` blocks unless wait=False) and records fast-forwards."""

    def __init__(self, clips: dict[str, tuple[Path, float]], page: Page) -> None:
        self.clips = clips
        self.page = page
        self.t0 = time.monotonic()
        self.busy_until = 0.0
        self.timeline: list[tuple[float, Path]] = []
        self.cuts: list[tuple[float, float]] = []

    def now(self) -> float:
        return time.monotonic() - self.t0

    def say(self, key: str, wait: bool = True, gap: float = 0.45) -> None:
        self.wait()
        # Chromium's screencast sometimes misses a late repaint (e.g. Prometheus' UI replacing its
        # loading skeleton); a throwaway screenshot forces a fresh frame into the video.
        self.page.screenshot(type="jpeg", quality=10)
        path, dur = self.clips[key]
        self.timeline.append((self.now(), path))
        self.busy_until = time.monotonic() + dur + gap
        if wait:
            self.wait()

    def wait(self) -> None:
        if (left := self.busy_until - time.monotonic()) > 0:
            time.sleep(left)

    def fast_forward(self, until: object, timeout_ms: int = 300_000) -> None:
        """Wait (silently) for `until()` to succeed; that stretch is cut from the video."""
        self.wait()  # never cut through speech
        self.page.evaluate(BADGE_JS, True)
        self.page.screenshot(type="jpeg", quality=10)
        start = self.now()
        until(timeout_ms)  # type: ignore[operator]
        end = self.now()
        self.page.screenshot(type="jpeg", quality=10)
        time.sleep(0.8)
        self.page.evaluate(BADGE_JS, False)
        if end - start > 2.5:  # keep ~1.2 s of the badge, then jump to the result
            self.cuts.append((start + 1.2, end - 0.2))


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


def login(page: Page, narrate: Narrator | None) -> None:
    page.goto(BASE + "/")
    page.wait_for_selector("input[autocomplete=username]")
    if narrate:
        narrate.say("login", wait=False)
        slow_type(page, "input[autocomplete=username]", USER)
        slow_type(page, "input[type=password]", PASSWORD)
        narrate.wait()
    else:
        page.fill("input[autocomplete=username]", USER)
        page.fill("input[type=password]", PASSWORD)
    page.get_by_role("button", name="Sign in").click()
    page.wait_for_url("**/incidents")
    page.get_by_text("Analysed").first.wait_for(timeout=20_000)
    time.sleep(1)


# ------------------------------------------------------------------ scenes


def fix_scene(page: Page, n: Narrator) -> None:
    """Gate 1 (approve diagnosis) -> generated + checked patch -> gate 2 (approve / revise)."""
    panel = page.locator("section", has_text="Proposed fix")
    approve_patch = page.get_by_role("button", name=re.compile("Approve patch"))

    scroll_to(page, "Root-cause hypotheses")
    n.say("fix_intro", wait=False)
    time.sleep(2.5)
    btn = page.get_by_role("button", name=re.compile("Approve & propose fix")).first
    btn.scroll_into_view_if_needed()
    btn.hover()
    n.wait()
    btn.click()
    panel.first.wait_for(timeout=20_000)
    panel.first.evaluate("e => e.scrollIntoView({behavior: 'smooth', block: 'start'})")
    time.sleep(0.8)
    n.say("fix_generating")
    n.fast_forward(
        lambda t: page.wait_for_function(
            "() => [...document.querySelectorAll('button')].some(b => b.textContent.includes('Approve patch'))"
            ' || document.body.innerText.includes("Couldn\'t produce a patch")',
            timeout=t,
        )
    )
    if not approve_patch.is_visible():
        raise RuntimeError("the fix workflow failed; see the Proposed fix panel")
    panel.first.evaluate("e => e.scrollIntoView({behavior: 'smooth', block: 'start'})")
    time.sleep(0.8)

    def diff_text() -> str:
        return page.locator("pre[aria-label='Patch diff']").inner_text()

    if "DBPool(size=" not in diff_text():  # the classic wrong first try: slow down every charge
        n.say("fix_bad", wait=False)
        time.sleep(4)
        page.locator("pre[aria-label='Patch diff']").scroll_into_view_if_needed()
        n.wait()
        page.get_by_role("button", name="Request changes").click()
        slow_type(
            page,
            'textarea[aria-label="Requested changes"]',
            "That makes every charge wait 2 seconds. Leave the provider code alone; give the payments DB pool more connections instead.",
        )
        time.sleep(0.4)
        page.get_by_role("button", name="Send back for changes").click()
        n.say("fix_revising")
        n.fast_forward(
            lambda t: page.wait_for_function(
                "() => [...document.querySelectorAll('button')].some(b => b.textContent.includes('Approve patch'))"
                " && document.querySelector(\"pre[aria-label='Patch diff']\")?.textContent.includes('DBPool(size=')",
                timeout=t,
            )
        )
        panel.first.evaluate("e => e.scrollIntoView({behavior: 'smooth', block: 'start'})")
        time.sleep(0.8)
        n.say("fix_good_after")
    else:
        n.say("fix_good")
    approve_patch.scroll_into_view_if_needed()
    approve_patch.hover()
    n.say("fix_approve")
    approve_patch.click()
    page.get_by_role("button", name="Download .patch").wait_for(timeout=60_000)
    page.get_by_role("button", name="Download .patch").scroll_into_view_if_needed()
    time.sleep(0.6)
    n.say("fix_done")


def full(page: Page, n: Narrator, incident: str) -> None:
    card(page, TITLE_CARD)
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

    login(page, n)
    link = page.locator(f'a[href="/incidents/{incident}"]').first
    link.hover()
    n.say("list")
    link.click()
    page.get_by_text("Root-cause hypotheses").first.wait_for(timeout=30_000)
    time.sleep(0.8)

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

    scroll_to(page, "Ask about this incident")
    n.say("ask", wait=False)
    slow_type(
        page, 'input[placeholder^="e.g."]', "What should I check first, and how do I mitigate it?"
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

    fix_scene(page, n)

    page.get_by_role("link", name="Knowledge").first.click()
    page.wait_for_load_state("load")
    time.sleep(1.5)
    n.say("knowledge", wait=False)
    page.locator('textarea[aria-label="Search query"]').fill("")
    slow_type(
        page, 'textarea[aria-label="Search query"]', "QueuePool limit reached connection timed out"
    )
    page.get_by_text("Cross-encoder rerank").click()
    n.wait()
    with page.expect_response(lambda r: "/search?" in r.url, timeout=60_000):
        page.get_by_role("button", name="Search").click()
    time.sleep(1)
    n.say("search1")
    n.say("search2")

    page.get_by_role("link", name="Evals").first.click()
    page.wait_for_load_state("load")
    time.sleep(1.5)
    n.say("evals1")
    n.say("evals2")

    card(page, RESULTS_CARD)
    n.say("end")
    time.sleep(1.5)


def short(page: Page, n: Narrator, incident: str) -> None:
    card(page, TITLE_CARD)
    time.sleep(0.6)
    n.say("title_s")
    page.goto(BASE + "/incidents")
    page.get_by_text("Analysed").first.wait_for(timeout=20_000)
    time.sleep(0.8)
    link = page.locator(f'a[href="/incidents/{incident}"]').first
    link.hover()
    n.say("list_s")
    link.click()
    page.get_by_text("Root-cause hypotheses").first.wait_for(timeout=30_000)
    time.sleep(0.6)
    scroll_to(page, "Root-cause hypotheses")
    n.say("hyp_s")
    fix_scene(page, n)
    card(page, RESULTS_CARD)
    n.say("end_s")
    time.sleep(1.2)


# ------------------------------------------------------------------ assembly


def mux(video: Path, n: Narrator, dest: Path) -> None:
    """Cut the fast-forwarded stretches, shift the narration accordingly, mux to MP4."""

    def shifted(t: float) -> float:
        return t - sum(b - a for a, b in n.cuts if b <= t)

    inputs, filters, labels = ["-i", str(video)], [], []
    keep = "+".join(f"between(t,{a:.3f},{b:.3f})" for a, b in n.cuts)
    vf = "fps=25" + (f",select='not({keep})',setpts=N/25/TB" if n.cuts else "")
    for i, (start, clip) in enumerate(n.timeline, 1):
        ms = max(0, int(shifted(start) * 1000))
        inputs += ["-i", str(clip)]
        filters.append(f"[{i}:a]adelay={ms}|{ms}[a{i}]")
        labels.append(f"[a{i}]")
    graph = (
        f"[0:v]{vf}[vout];"
        + ";".join(filters)
        + f";{''.join(labels)}amix=inputs={len(labels)}:normalize=0[aout]"
    )
    subprocess.run(
        [FFMPEG, "-y", "-loglevel", "error", *inputs, "-filter_complex", graph,
         "-map", "[vout]", "-map", "[aout]", "-c:v", "libx264", "-preset", "medium", "-crf", "22",
         "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", str(dest)],
        check=True,
    )  # fmt: skip


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("incident")
    ap.add_argument("--variant", choices=["full", "short"], default="full")
    ap.add_argument("--out", type=Path, default=Path("docs/demo"))
    args = ap.parse_args()

    args.out.mkdir(parents=True, exist_ok=True)
    work = args.out / f"_work_{args.variant}"
    clips = asyncio.run(synthesise(args.out / "_voice"))  # shared by both variants

    with sync_playwright() as p:
        browser = p.chromium.launch()
        # log in outside the recording for the short cut; the full one shows the login
        state = None
        if args.variant == "short":
            pre = browser.new_context(viewport={"width": W, "height": H})
            login(pre.new_page(), None)
            state = pre.storage_state()
            pre.close()
        ctx = browser.new_context(
            viewport={"width": W, "height": H},
            record_video_dir=str(work),
            record_video_size={"width": W, "height": H},
            color_scheme="light",
            storage_state=state,
        )
        page = ctx.new_page()
        n = Narrator(clips, page)  # video recording starts with the page
        (full if args.variant == "full" else short)(page, n, args.incident)
        video = page.video
        ctx.close()
        browser.close()
        assert video is not None
        raw = Path(video.path())

    name = "incidentlens-demo.mp4" if args.variant == "full" else "incidentlens-short.mp4"
    dest = args.out / name
    mux(raw, n, dest)
    shutil.rmtree(work, ignore_errors=True)
    cut = sum(b - a for a, b in n.cuts)
    print(f"{dest}: {dest.stat().st_size // 1024} KB, fast-forwarded {cut:.0f}s of model waits")


if __name__ == "__main__":
    main()
