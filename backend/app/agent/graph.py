"""v2 analyser: a LangGraph agent that investigates before concluding.

v1 (app.analysis.analyzer) is a fixed pipeline: gather context -> one LLM call.
v2 lets the model decide what else to look at:

    START -> investigate --(tool calls?)--> tools -> investigate -> ... -> conclude -> END
                         \\--(done / step limit)-----------------------/

- investigate: a tool-calling chat model reads the evidence summary and calls tools
  (search the knowledge base, inspect logs per service, metrics, deploys, alerts).
- tools: a LangGraph ToolNode executes the calls; results go back into the conversation.
- conclude: the SAME structured RCA prompt, schema and citation validation as v1, with any
  extra knowledge the agent found added as evidence. So v1 vs v2 measures exactly one thing:
  whether letting the model investigate improves the root cause (plan Phase 12).

Guards: a hard step limit (no infinite tool loops), per-step timeouts via the client, and the
checkpointer keeps every step inspectable (thread id = incident id).
"""

from typing import Annotated, Any, TypedDict

from langchain_core.messages import AnyMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.tools import BaseTool, tool
from langchain_ollama import ChatOllama
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.prebuilt import ToolNode

from app.analysis.analyzer import Diagnosis, diagnose
from app.analysis.context import Evidence, IncidentContext
from app.config import get_settings
from app.db import SessionLocal
from app.llm.gateway import LLMGateway
from app.retrieval.engine import retrieve
from app.retrieval.types import Filters, RetrievalConfig

MAX_TOOL_ROUNDS = 4

INVESTIGATOR_SYSTEM = """You are an SRE investigating a production incident in an e-commerce \
system (gateway -> orders -> inventory, payments; payments -> external payment-provider). \
You have tools to look deeper. Use them to test your leading theory: search past incidents and \
runbooks for the specific error you see, check the failing service's logs, metrics and recent \
deploys. Call at most a few tools, then reply with one short paragraph: your leading theory and \
what confirmed or contradicted it. Do not invent facts."""


class AgentState(TypedDict):
    messages: Annotated[list[AnyMessage], add_messages]
    rounds: int


def build_tools(ctx: IncidentContext, found: list[Evidence]) -> list[BaseTool]:
    """Tools close over this incident's context; knowledge they find is collected in `found`."""

    @tool
    async def search_knowledge(query: str) -> str:
        """Search runbooks and past incident postmortems. Use specific error text or symptoms."""
        async with SessionLocal() as s:
            res = await retrieve(s, query, RetrievalConfig(k=4), Filters(as_of=ctx.started_at))
        lines = []
        for h in res.hits:
            eid = f"X{len(found) + 1}"
            found.append(
                Evidence(eid, "knowledge", f"[{h.source_type}: {h.title}] {h.text}", {"uri": h.uri})
            )
            lines.append(f"[{eid}] {h.title}: {' '.join(h.text.split())[:300]}")
        return "\n".join(lines) or "no results"

    @tool
    def service_logs(service: str) -> str:
        """Error/warning log signatures (with counts) for one service."""
        rows = [e for e in ctx.logs if e.meta.get("service") == service]
        return "\n".join(f"[{e.id}] {e.text}" for e in rows) or f"no error logs for {service}"

    @tool
    def metrics() -> str:
        """Current metrics: error ratio, latency, request rate, pools, cache, memory."""
        return "\n".join(f"[{e.id}] {e.text}" for e in ctx.metrics) or "no metrics"

    @tool
    def recent_deploys() -> str:
        """Deploys shortly before the incident, most suspicious first, with diff summaries."""
        return "\n".join(f"[{e.id}] {e.text}" for e in ctx.deploys) or "no recent deploys"

    @tool
    def alerts() -> str:
        """All alerts in this incident, in firing order."""
        return "\n".join(f"[{e.id}] {e.text}" for e in ctx.alerts)

    return [search_knowledge, service_logs, metrics, recent_deploys, alerts]


def _brief(ctx: IncidentContext) -> str:
    alerts = "; ".join(e.text.split(":")[0] for e in ctx.alerts[:8])
    top_logs = "\n".join(e.text for e in ctx.logs[:4])
    return (
        f"Incident on services {', '.join(ctx.services)} (primary: {ctx.primary_service}).\n"
        f"Alerts: {alerts}\nTop log signatures:\n{top_logs}\n\nInvestigate."
    )


def build_graph(model: ChatOllama, tools: list[BaseTool]) -> Any:
    llm = model.bind_tools(tools)

    async def investigate(state: AgentState) -> dict[str, Any]:
        reply = await llm.ainvoke(state["messages"])
        return {"messages": [reply], "rounds": state["rounds"] + 1}

    def route(state: AgentState) -> str:
        last = state["messages"][-1]
        wants_tools = bool(getattr(last, "tool_calls", None))
        return "tools" if wants_tools and state["rounds"] < MAX_TOOL_ROUNDS else END

    g = StateGraph(AgentState)
    g.add_node("investigate", investigate)
    g.add_node("tools", ToolNode(tools))
    g.add_edge(START, "investigate")
    g.add_conditional_edges("investigate", route, {"tools": "tools", END: END})
    g.add_edge("tools", "investigate")
    return g.compile(checkpointer=InMemorySaver())


async def agent_diagnose(
    ctx: IncidentContext, gateway: LLMGateway, model_name: str | None = None
) -> tuple[Diagnosis, dict[str, Any]]:
    """Investigate with tools, then conclude with the v1 structured RCA step."""
    s = get_settings()
    model = ChatOllama(
        model=model_name or s.ollama_model,
        base_url=s.ollama_base_url,
        temperature=0.2,
        keep_alive=s.ollama_keep_alive,
        num_ctx=s.ollama_num_ctx,
    )
    found: list[Evidence] = []
    graph = build_graph(model, build_tools(ctx, found))
    final = await graph.ainvoke(
        {
            "messages": [SystemMessage(INVESTIGATOR_SYSTEM), HumanMessage(_brief(ctx))],
            "rounds": 0,
        },
        config={"configurable": {"thread_id": ctx.incident_id}, "recursion_limit": 25},
    )
    tool_calls = [m.name for m in final["messages"] if isinstance(m, ToolMessage)]
    # new knowledge joins the evidence (deduplicated by document) under fresh K ids
    known_uris = {e.meta.get("uri") for e in ctx.knowledge}
    for e in found:
        if e.meta.get("uri") not in known_uris:
            known_uris.add(e.meta.get("uri"))
            ctx.knowledge.append(
                Evidence(f"K{len(ctx.knowledge) + 1}", "knowledge", e.text, e.meta)
            )
    findings = str(final["messages"][-1].content)[:1500]
    ctx.metrics = [*ctx.metrics, Evidence("F1", "metric", f"Investigator notes: {findings}")]
    d = await diagnose(ctx, gateway)
    return d, {"tool_calls": tool_calls, "rounds": final["rounds"], "findings": findings}
