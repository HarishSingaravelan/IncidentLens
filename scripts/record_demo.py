# ruff: noqa: E501  (caption and title-card strings read better unwrapped)
"""Record a captioned IncidentLens walkthrough to video with Playwright.

Needs the full stack running (make victim-up) and an analysed incident, e.g. from `make chaos S=S1`.

usage: python scripts/record_demo.py <incident_id> [out_dir]   (or: make demo-video ID=<incident_id>)
"""

import shutil
import sys
import time
from pathlib import Path

from playwright.sync_api import Page, sync_playwright

INCIDENT = sys.argv[1]
OUT = Path(sys.argv[2] if len(sys.argv) > 2 else "docs/demo")
BASE = "http://localhost"
W, H = 1366, 768

CAPTION_JS = """
(text) => {
  let el = document.getElementById('__cap');
  if (!el) {
    el = document.createElement('div');
    el.id = '__cap';
    Object.assign(el.style, {
      position: 'fixed', left: '50%', bottom: '28px', transform: 'translateX(-50%)',
      maxWidth: '1100px', padding: '12px 22px', borderRadius: '10px', zIndex: 2147483647,
      background: 'rgba(15,23,42,.92)', color: '#fff', font: '500 19px/1.4 system-ui, sans-serif',
      boxShadow: '0 6px 24px rgba(0,0,0,.35)', textAlign: 'center', transition: 'opacity .3s',
      pointerEvents: 'none'
    });
    document.body.appendChild(el);
  }
  el.style.opacity = text ? '1' : '0';
  if (text) el.innerHTML = text;
}
"""

CARD = """<!doctype html><html><body style="margin:0;height:100vh;display:flex;align-items:center;
justify-content:center;background:#0f172a;color:#e2e8f0;font-family:system-ui,sans-serif">
<div style="max-width:980px;padding:0 40px">{body}</div></body></html>"""


def cap(page: Page, text: str, hold: float = 0) -> None:
    page.evaluate(CAPTION_JS, text)
    if hold:
        time.sleep(hold)


def card(page: Page, body: str, hold: float) -> None:
    page.set_content(CARD.format(body=body))
    time.sleep(hold)


def scroll_to(page: Page, heading: str, hold: float) -> None:
    page.get_by_text(heading, exact=False).first.evaluate(
        "e => e.scrollIntoView({behavior: 'smooth', block: 'start'})"
    )
    time.sleep(hold)


def slow_type(page: Page, selector: str, text: str) -> None:
    page.locator(selector).first.click()
    page.keyboard.type(text, delay=55)


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    tmp = OUT / "_raw"
    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(
            viewport={"width": W, "height": H},
            record_video_dir=str(tmp),
            record_video_size={"width": W, "height": H},
            color_scheme="light",
        )
        page = ctx.new_page()

        # 1. title
        card(
            page,
            """
          <div style="font-size:54px;font-weight:700">Incident<span style="color:#818cf8">Lens</span></div>
          <div style="font-size:26px;margin-top:10px;color:#cbd5e1">An on-call incident copilot: alert in, ranked root causes with evidence out</div>
          <div style="font-size:19px;margin-top:34px;line-height:1.7;color:#94a3b8">
            RAG (hybrid BM25 + vector, RRF, cross-encoder rerank) &middot; FastAPI &middot; React &middot; Postgres/pgvector<br>
            Prometheus &middot; Loki &middot; Traefik load balancing &middot; LangGraph &middot; Ollama llama3.2 3B &middot; $0</div>""",
            5,
        )

        card(
            page,
            """
          <div style="font-size:22px;color:#818cf8;font-weight:600">THE SCENARIO</div>
          <div style="font-size:34px;font-weight:650;margin-top:10px">A deploy makes <code>payments</code> leak database connections.</div>
          <div style="font-size:22px;margin-top:22px;line-height:1.6;color:#cbd5e1">
            We broke the demo shop with <code style="background:#1e293b;padding:2px 8px;border-radius:5px">make chaos S=S1</code>.<br>
            The logs never say "fault injection"; the copilot must diagnose from symptoms.</div>""",
            6,
        )

        # 2. Prometheus sees it
        page.goto("http://localhost:9090/alerts?state=firing")
        page.wait_for_load_state("load")
        time.sleep(2)
        cap(
            page,
            "<b>Prometheus</b> scrapes the shop's <code>/metrics</code>. Alert rules fire: DBPoolSaturated, HighErrorRate, HighLatencyP95",
            6,
        )
        cap(page, "Alertmanager POSTs each alert to IncidentLens' webhook through Traefik", 4)

        # 3. login
        page.goto(BASE + "/")
        page.wait_for_selector("input[autocomplete=username]")
        cap(
            page,
            "IncidentLens UI (React 19 + Vite). JWT login with roles: viewer &lt; responder &lt; admin",
        )
        slow_type(page, "input[autocomplete=username]", "oncall")
        slow_type(page, "input[type=password]", "change-me-oncall")
        time.sleep(0.6)
        page.get_by_role("button", name="Sign in").click()
        page.wait_for_url("**/incidents")
        page.wait_for_load_state("load")
        time.sleep(2)

        # 4. list
        cap(
            page,
            "Every alert from payments, orders and gateway was grouped into <b>one incident</b> along the service dependency graph",
            5,
        )
        link = page.locator(f'a[href="/incidents/{INCIDENT}"]').first
        link.hover()
        time.sleep(0.8)
        link.click()
        page.get_by_text("Root-cause hypotheses").first.wait_for(timeout=30_000)
        time.sleep(1)

        # 5. detail
        cap(
            page,
            "An arq worker collected evidence in parallel: Loki logs, Prometheus metrics, recent deploys, and the knowledge base",
            5,
        )
        scroll_to(page, "Timeline", 1)
        cap(
            page,
            "Timeline: 5xx rate per service, read live from Prometheus. Alerts (▲) and deploys (◆) are overlaid",
            6,
        )
        scroll_to(page, "Root-cause hypotheses", 1)
        cap(
            page,
            "The LLM returns ranked hypotheses in a fixed taxonomy. #1 is <b>db_pool_exhaustion</b>, the correct answer",
            7,
        )
        cap(
            page,
            "Every claim cites evidence ids (L1 = log signature, M1 = metric, K1 = runbook). Invented ids are stripped",
            6,
        )
        scroll_to(page, "Evidence", 1)
        cap(
            page,
            "Evidence: 1,000+ log lines mined into signatures, plus runbooks and past postmortems from hybrid RAG",
            6,
        )
        page.mouse.wheel(0, 500)
        time.sleep(3)

        # 6. ask
        scroll_to(page, "Ask about this incident", 1)
        cap(
            page,
            "Follow-up Q&amp;A, answered only from this incident's evidence (local Ollama, llama3.2 3B)",
        )
        slow_type(
            page,
            'input[placeholder^="e.g."]',
            "What should I check first, and how do I mitigate it?",
        )
        time.sleep(0.5)
        cap(page, "Thinking… (local 3B model on a laptop GPU)")
        with page.expect_response(lambda r: r.url.endswith("/ask"), timeout=180_000):
            page.get_by_role("button", name="Ask", exact=True).click()
        time.sleep(1.5)
        page.mouse.wheel(0, 250)
        cap(page, "Answer with citations back to the evidence", 7)

        scroll_to(page, "How this was analysed", 1)
        cap(
            page,
            "Full transparency: model, prompt version, retrieval config, timings. Every analysis is snapshotted for offline replay evals",
            6,
        )

        # 7. knowledge playground
        page.get_by_role("link", name="Knowledge").first.click()
        page.wait_for_load_state("load")
        time.sleep(2)
        cap(page, "Knowledge playground: the retrieval engine behind the analysis")
        page.locator('textarea[aria-label="Search query"]').fill("")
        slow_type(
            page,
            'textarea[aria-label="Search query"]',
            "QueuePool limit reached connection timed out",
        )
        page.get_by_text("Cross-encoder rerank").click()
        time.sleep(0.4)
        with page.expect_response(lambda r: "/search?" in r.url, timeout=60_000):
            page.get_by_role("button", name="Search").click()
        time.sleep(1.5)
        cap(
            page,
            "Dense (pgvector HNSW) + sparse (BM25 on Postgres) fused with RRF, then reranked by a cross-encoder",
            6,
        )
        cap(page, "The trace shows each result's rank in every stage, so you can see why it won", 5)

        # 8. evals
        page.get_by_role("link", name="Evals").first.click()
        page.wait_for_load_state("load")
        time.sleep(2)
        time.sleep(1)
        cap(
            page,
            "Evals: 150-query golden retrieval set + 17 replayed incidents with known root causes",
            6,
        )
        cap(
            page,
            "Recall@5 94.3% with rerank · top-1 root cause 52.9% → 64.7% with the LangGraph agent",
            6,
        )

        # 9. end
        cap(page, "")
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
            7,
        )

        video = page.video
        ctx.close()
        browser.close()
        src = Path(video.path())
        dest = OUT / "incidentlens-demo.webm"
        shutil.move(str(src), dest)
        shutil.rmtree(tmp, ignore_errors=True)
        print(dest, dest.stat().st_size // 1024, "KB")


if __name__ == "__main__":
    main()
