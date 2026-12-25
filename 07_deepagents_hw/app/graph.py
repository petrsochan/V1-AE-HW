"""Workflow hlášení závady jako LangGraph graf.

    START ─┬─ identify ─ intake ─┬─(chybí info)──────────────────────────────► END  (doplňující otázka)
           │    (kód)   (agent)  ├─(havárie)── emergency ────────────────────► END  (pokyny z domovního řádu)
           │                     └─ assess ─ quote ─ policy ─┬─ request_approval ─ wait_manager ─┬─ rejected ─► END
           │                       (RAG +   (agent  (kód)    │      (kód)          (interrupt)    │
           │                        model) specialista)      ├─ propose ─ wait_tenant ─ consent ──┤─ cancelled ─► END
           │                                                 │   (kód)   (interrupt)   (model)    │
           │                                                 └───────────────────────────────────┴─ book ─ reply ─► END
           │                                                                                      (kód+agent) (model)
           └─ closed (hlášení už je uzavřené)
    když řemeslník nemá volno, kdy nájemník může: book ─ wait_slot (interrupt, nájemník vybere jiný čas) ─ book
    mezi request_approval a wait_manager je uzel briefing: deep agent připraví správci podklad (briefing.py);
    když selže, schvalování pokračuje bez podkladu
    kterýkoli jiný krok selže (MCP/model nedostupný, limit kroků) ──► manual ─► END   (ruční zpracování správcem)

- thread_id = report_id: celé hlášení (zprávy, mezivýsledky, čekání na správce) je v checkpointeru
  (Postgres). interrupt() uloží běh a skončí - na schválení nečeká žádný pod, klidně dny.
- MODEL rozhoduje: co je rozbité, obor, druh opravy podle dokumentů, řemeslník a úkony, termín, text odpovědi.
- KÓD rozhoduje: identita nájemníka, cena, kdo platí, schválení nad 5 000 Kč, souhlas nájemníka,
  idempotentní zakázka, kontrola citací, limity kroků (policy.py, agents.py).
"""

import json
import logging
from dataclasses import dataclass
from datetime import date, datetime

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from langchain_core.runnables import RunnableConfig
from langgraph.errors import GraphBubbleUp
from langgraph.graph import END, START, MessagesState, StateGraph
from langgraph.runtime import Runtime
from langgraph.types import interrupt

import agents
import briefing as manager_briefing
import policy
from llm import get_llm, structured
from mcp_client import RepairsMCP
from models import Consent, Responsibility

log = logging.getLogger("repairs.graph")

MAX_QUESTIONS = 2  # dispečer se doptá nejvýš dvakrát, pak jede s tím, co ví
MAX_SLOT_QUESTIONS = 2  # kolikrát se zeptat na jiný termín, pak ruční zpracování
RECURSION_LIMIT = 40  # strop kroků celého grafu
CLOSED = {"done", "rejected", "cancelled", "emergency", "needs_manual"}
NV308 = "nv-308-2015-drobne-opravy"
RULES = "smernice-spravce-opravy"
MANUALS = ["manual-kotel-thermolux-x24", "manual-spotrebice-aquaclean", "domovni-rad"]


class RepairState(MessagesState, total=False):
    report_id: str
    tenant_id: str
    stage: str  # intake | assess | awaiting_approval | tenant_confirm | tenant_slot | booked | + CLOSED
    unit: dict
    questions_asked: int
    report: dict  # FaultReport
    retrieved: list[dict]  # úryvky z RAG, které dostal model
    assessment: dict  # Responsibility (po kontrole citací)
    quote: dict  # Quote
    craftsman: dict
    price_list: list[dict]
    history: dict
    decision: dict  # policy.Decision
    briefing: dict  # podklad deep agenta pro správce, nebo {"error"}; nájemník ho nevidí
    approval: dict  # odpověď správce z interruptu
    consent: dict  # Consent
    work_order: dict
    slot_questions: int
    error: str
    failed_step: str


@dataclass
class Ctx:
    """Běhový kontext - neukládá se do checkpointu (spojení není data)."""

    mcp: RepairsMCP


# ---------------------------------------------------------------- pomocné


def step(name: str):
    """Krok workflow: chyba (MCP, model, limit) se nepropaguje, ale pošle hlášení na ruční zpracování."""

    def wrap(fn):
        # bez functools.wraps: LangGraph čte signaturu uzlu (config, runtime) a __wrapped__ by ji schoval
        async def node(state: RepairState, config: RunnableConfig, runtime: Runtime[Ctx]):
            try:
                return await fn(state, config, runtime.context)
            except GraphBubbleUp:  # interrupt() není chyba
                raise
            except Exception as error:
                log.exception("step %s failed for %s", name, state.get("report_id"))
                return {"error": f"{type(error).__name__}: {error}"[:500], "failed_step": name}

        node.__name__ = fn.__name__
        return node

    return wrap


def ok(next_node):
    """Podmíněná hrana: při chybě do 'manual', jinak podle next_node."""

    def route(state: RepairState):
        if state.get("error"):
            return "manual"
        return next_node(state) if callable(next_node) else next_node

    route.__name__ = f"route_{getattr(next_node, '__name__', next_node)}"
    return route


def say(text: str, who: str = "dispecer") -> AIMessage:
    return AIMessage(content=text, name=who)


def conversation(state: RepairState) -> list:
    """Jen to, co si řekli nájemník a systém (ne vnitřní kroky agentů)."""
    return [m for m in state["messages"] if isinstance(m, (HumanMessage, AIMessage)) and m.text]


def czk(value: int) -> str:
    return f"{value:,} Kč".replace(",", " ")


def source_line(chunk: dict) -> str:
    return f"[{chunk['chunk_id']}] {chunk['document']} – {chunk['section']}"


def after_decision(state: RepairState) -> str:
    """Co ještě chybí, než se smí objednat řemeslník. Pořadí: správce, pak nájemník."""
    decision = state["decision"]
    if decision["needs_manager"] and not state.get("approval"):
        return "request_approval"
    if decision["needs_tenant_consent"] and not state.get("consent"):
        return "propose"
    return "book"


# ---------------------------------------------------------------- uzly


def entry(state: RepairState) -> str:
    if state.get("stage") in CLOSED:
        return "closed"
    return "intake" if state.get("unit") else "identify"


@step("identify")
async def identify(state, config, ctx: Ctx):
    unit = await ctx.mcp.call("find_unit")  # kdo píše, určuje hlavička X-Tenant-Id, ne model
    return {"unit": unit, "stage": "intake"}


@step("intake")
async def intake(state, config, ctx: Ctx):
    unit = state["unit"]
    agent = agents.intake_agent(await ctx.mcp.tools("get_unit_history"))
    messages = [SystemMessage(agents.intake_prompt(unit)), *conversation(state)]
    report, _ = await agents.run_structured(agent, messages, config)
    asked = state.get("questions_asked", 0)
    update = {"report": report.model_dump()}
    if report.urgency == "emergency":
        return {**update, "stage": "emergency"}
    if not report.complete and report.question_for_tenant and asked < MAX_QUESTIONS:
        return {**update, "questions_asked": asked + 1, "stage": "intake",
                "messages": [say(report.question_for_tenant)]}
    if not report.trade:
        raise ValueError("dispečer neurčil obor řemeslníka")
    return {**update, "stage": "assess"}


def after_intake(state: RepairState) -> str:
    return {"emergency": "emergency", "intake": END}.get(state["stage"], "assess")


@step("emergency")
async def emergency(state, config, ctx: Ctx):
    """Havárie: žádné čekání na řemeslníka. Pokyny jsou pevný text z domovního řádu (kód, ne model)."""
    text = ("⚠️ Jde o havárii. Hned teď:\n"
            "• zápach plynu: zavřete hlavní uzávěr plynu, nepoužívejte vypínače ani spotřebiče, otevřete okna, "
            "opusťte byt a volejte plynárenskou pohotovost 1239 (hasiči 150 / 112),\n"
            "• únik vody: zavřete hlavní uzávěr vody pro byt,\n"
            "• pak volejte nonstop dispečink správce +420 800 123 456.\n"
            "Hlášení jsem předal dispečinku k okamžitému ručnímu řešení.")
    try:
        found = await ctx.mcp.call("search_documents", {"query": "havárie únik plynu vody tísňové linky",
                                                        "doc_ids": ["domovni-rad", RULES], "top_k": 2})
        text += "\n\nZdroje:\n" + "\n".join(source_line(c) for c in found["results"])
    except Exception:  # pokyny musí odejít i bez MCP serveru
        pass
    return {"stage": "emergency", "messages": [say(text, "system")]}


ASSESS_PROMPT = """Posuzuješ, kdo hradí opravu závady v nájemním bytě. Opírej se VÝHRADNĚ o přiložené úryvky dokumentů.
Pravidla priority (směrnice správce): 1. nájemní smlouva domu ve prospěch nájemce, 2. věcný výčet drobných oprav
(§ 4 NV 308/2015), 3. limit 1 000 Kč (§ 5) - ten posoudí systém podle ceny, ty ho neřeš.
Vyplň Responsibility. Do citations dej chunk_id úryvků, ze kterých vycházíš (jen z přiložených, nevymýšlej).
Pokud manuál spotřebiče radí, co může uživatel bezpečně zkusit sám, uveď to v tenant_tip s tip_citation."""


@step("assess")
async def assess(state, config, ctx: Ctx):
    """RAG: kód vyhledá úryvky (smlouva domu, NV 308, směrnice, manuály), model posoudí, kód hlídá citace."""
    unit, report = state["unit"], state["report"]
    rules = await ctx.mcp.call("search_documents", {
        "query": f"{report['summary']} – kdo hradí opravu, drobná oprava nájemce nebo pronajímatel",
        "doc_ids": [unit["lease_doc"], NV308, RULES], "top_k": 6})
    manuals = await ctx.mcp.call("search_documents", {"query": report["summary"], "doc_ids": MANUALS, "top_k": 3})
    retrieved = list({c["chunk_id"]: c for c in rules["results"] + manuals["results"]}.values())
    known = {c["chunk_id"] for c in retrieved}
    context = "\n\n".join(f"[{c['chunk_id']}] {c['document']} – {c['section']}\n{c['text']}" for c in retrieved)
    messages = [SystemMessage(ASSESS_PROMPT),
                HumanMessage(f"Byt {unit['unit_id']} v domě {unit['building_id']} (smlouva {unit['lease_doc']}).\n"
                             f"Závada: {report['summary']} (místo: {report.get('location')}).\n\nÚRYVKY:\n{context}")]
    model = structured(Responsibility)
    for attempt in range(2):  # citace mimo nalezené úryvky = vymyšlený zdroj -> jedna oprava, pak ořez
        result: Responsibility = await model.ainvoke(messages, config)
        invalid = [c for c in result.citations if c not in known]
        if not invalid and result.citations:
            break
        messages += [AIMessage(result.model_dump_json()),
                     HumanMessage(f"KONTROLA: citace {invalid or '(žádné)'} nejsou mezi přiloženými úryvky. "
                                  f"Použij jen chunk_id z úryvků: {sorted(known)}.")]
    result.citations = [c for c in result.citations if c in known]
    if not result.citations:
        result.basis = "unclear"  # bez doložitelného zdroje model o druhu opravy nerozhoduje
    if result.tip_citation not in known:
        result.tenant_tip, result.tip_citation = None, None
    return {"assessment": result.model_dump(), "retrieved": retrieved, "stage": "quote"}


@step("quote")
async def quote(state, config, ctx: Ctx):
    """Specialista podle oboru vybere řemeslníka a úkony; kód ověří, že návrh sedí na DB."""
    unit, report = state["unit"], state["report"]
    trade = report["trade"]
    agent = agents.specialist_agent(trade, await ctx.mcp.tools("list_craftsmen", "get_price_list", "get_free_slots"))
    messages = [HumanMessage(json.dumps({
        "building_id": unit["building_id"], "zavada": report["summary"], "misto": report.get("location"),
        "urgence": report["urgency"], "posouzeni": state["assessment"]["explanation"]}, ensure_ascii=False))]
    craftsmen = {c["id"]: c for c in await ctx.mcp.call("list_craftsmen",
                                                         {"trade": trade, "building_id": unit["building_id"]})}
    price_list = await ctx.mcp.call("get_price_list", {"trade": trade})
    for attempt in range(2):
        proposal, messages = await agents.run_structured(agent, messages, config)
        problem = None
        if proposal.craftsman_id not in craftsmen:
            problem = f"řemeslník {proposal.craftsman_id} není v list_craftsmen pro obor {trade} a dům"
        else:
            try:
                policy.price(craftsmen[proposal.craftsman_id], price_list, proposal.price_codes, proposal.extra_hours)
            except policy.PolicyError as error:
                problem = str(error)
        if not problem:
            break
        messages = [*messages, HumanMessage(f"KONTROLA: {problem}. Oprav návrh.")]
    else:
        raise policy.PolicyError(f"návrh specialisty neprošel kontrolou: {problem}")
    history = await ctx.mcp.call("get_unit_history", {"unit_id": unit["unit_id"]})
    return {"quote": proposal.model_dump(), "craftsman": craftsmen[proposal.craftsman_id],
            "price_list": price_list, "history": history, "stage": "policy"}


@step("policy")
async def decide(state, config, ctx: Ctx):
    """Čistý kód: cena, plátce, schválení správcem, souhlas nájemníka."""
    q = state["quote"]
    decision = policy.decide(
        basis=state["assessment"]["basis"], craftsman=state["craftsman"], price_list=state["price_list"],
        codes=q["price_codes"], extra_hours=q["extra_hours"], area_m2=float(state["unit"]["area_m2"]),
        tenant_paid_this_year=int(state["history"]["tenant_paid_this_year"]))
    return {"decision": decision.to_dict()}


def cited_sources(state: RepairState) -> list[dict]:
    cited = set(state["assessment"]["citations"]) | {state["assessment"].get("tip_citation")}
    return [c for c in state.get("retrieved", []) if c["chunk_id"] in cited]


def price_lines(decision: dict) -> str:
    return "\n".join(f"• {line['item']}: {czk(line['czk'])}" for line in decision["lines"])


@step("request_approval")
async def request_approval(state, config, ctx: Ctx):
    d = state["decision"]
    text = (f"Oprava je odhadnuta na {czk(d['estimated_czk'])}, což je nad limitem 5 000 Kč. Podle směrnice "
            "správce ji musí před objednáním řemeslníka schválit správce domu. Předal jsem ji ke schválení – "
            "rozhodnutí může trvat až 2 pracovní dny. Jakmile správce rozhodne, ozvu se vám tady.")
    return {"stage": "awaiting_approval", "messages": [say(text)]}


async def briefing(state: RepairState, config: RunnableConfig, runtime: Runtime[Ctx]):
    """Deep agent připraví podklad pro správce. Bez @step: chyba tu nesmí poslat hlášení na ruční zpracování,
    správce umí rozhodnout i bez podkladu."""
    if not manager_briefing.TIMEOUT:
        return {"briefing": {"error": "podklad je vypnutý (BRIEFING_TIMEOUT=0)"}}
    try:
        return {"briefing": await manager_briefing.prepare(state, runtime.context.mcp, config)}
    except GraphBubbleUp:
        raise
    except Exception as error:
        log.exception("briefing failed for %s", state.get("report_id"))
        return {"briefing": {"error": f"{type(error).__name__}: {error}"[:300]}}


async def wait_manager(state: RepairState):
    """Čeká na správce. interrupt() uloží stav do Postgresu a běh skončí; pokračuje Command(resume=...)
    z /api/approvals/{id}. Uzel se po resume spustí znovu od začátku - proto v něm není nic jiného."""
    answer = interrupt({
        "type": "manager_approval", "report_id": state["report_id"], "unit": state["unit"]["unit_id"],
        "tenant": state["unit"]["tenant_name"], "summary": state["report"]["summary"],
        "decision": state["decision"], "assessment": state["assessment"], "quote": state["quote"],
        "craftsman": state["craftsman"]["name"], "sources": [source_line(c) for c in cited_sources(state)]})
    return {"approval": {"approved": bool(answer.get("approved")), "note": answer.get("note", ""),
                         "manager": answer.get("manager", "správce")}}


def after_manager(state: RepairState) -> str:
    return after_decision(state) if state["approval"]["approved"] else "rejected"


@step("rejected")
async def rejected(state, config, ctx: Ctx):
    note = state["approval"].get("note") or "bez udání důvodu"
    text = (f"Správce domu opravu v navrženém rozsahu neschválil ({note}). Řemeslníka proto neobjednávám. "
            "Správce vás bude kontaktovat ohledně dalšího postupu.")
    return {"stage": "rejected", "messages": [say(text)]}


@step("propose")
async def propose(state, config, ctx: Ctx):
    d, a = state["decision"], state["assessment"]
    sources = "\n".join(source_line(c) for c in cited_sources(state))
    text = (f"{a['explanation']}\n\nOpravu hradíte vy – {d['payer_reason']}.\n\n"
            f"Orientační cena {czk(d['estimated_czk'])}:\n{price_lines(d)}\n\n"
            f"Mám objednat řemeslníka ({state['craftsman']['name']})? Odpovězte prosím ano/ne a případně, kdy vám "
            f"návštěva vyhovuje.\n\nZdroje:\n{sources}")
    return {"stage": "tenant_confirm", "messages": [say(text)]}


async def wait_tenant(state: RepairState):
    """Čeká na souhlas nájemníka - jeho další zpráva v chatu je Command(resume={"text", "id"})."""
    answer = interrupt({"type": "tenant_confirm", "report_id": state["report_id"]})
    return {"messages": [HumanMessage(answer["text"], id=answer.get("id"))]}


@step("consent")
async def consent(state, config, ctx: Ctx):
    model = structured(Consent)
    question, reply = state["messages"][-2].text, state["messages"][-1].text
    result: Consent = await model.ainvoke([
        SystemMessage("Rozhodni, zda nájemník souhlasí s objednáním placené opravy. Souhlas musí být jasný."),
        HumanMessage(f"OTÁZKA:\n{question}\n\nODPOVĚĎ NÁJEMNÍKA:\n{reply}")], config)
    update = {"consent": result.model_dump()}
    if result.availability:
        update["report"] = {**state["report"], "availability": result.availability}
    return update


def after_consent(state: RepairState) -> str:
    return after_decision(state) if state["consent"]["agrees"] else "cancelled"


@step("cancelled")
async def cancelled(state, config, ctx: Ctx):
    text = ("Rozumím, řemeslníka neobjednávám. Opravu si můžete zajistit sami. Kdybyste si to rozmysleli, "
            "založte prosím nové hlášení.")
    return {"stage": "cancelled", "messages": [say(text)]}


@step("book")
async def book(state, config, ctx: Ctx):
    """Zakázku zakládá KÓD (idempotentně podle report_id), termín vybírá agent-plánovač."""
    d, q, report = state["decision"], state["quote"], state["report"]
    approval = state.get("approval") or {}
    order = await ctx.mcp.call("create_work_order", {
        "report_id": state["report_id"], "trade": report["trade"], "craftsman_id": q["craftsman_id"],
        "description": f"{report['summary']} – {q['work_description']}", "price_codes": q["price_codes"],
        "estimated_czk": d["estimated_czk"], "payer": d["payer"],
        "approved_by": approval.get("manager") if approval.get("approved") else None})
    if not order.get("slot_id"):  # opakovaný běh (restart podu) už rezervovaný termín nemění
        agent = agents.scheduler_agent(await ctx.mcp.tools("get_free_slots", "book_slot"))
        today = date.today()
        booking, _ = await agents.run_structured(agent, [HumanMessage(json.dumps({
            "work_order_id": order["work_order_id"], "craftsman_id": order["craftsman_id"],
            "kdy_muze_najemnik": report.get("availability") or "neuvedl", "urgence": report["urgency"],
            "dnes": f"{today.isoformat()} ({['po', 'út', 'st', 'čt', 'pá', 'so', 'ne'][today.weekday()]})"},
            ensure_ascii=False))], config)
        order = await ctx.mcp.call("get_work_order", {"report_id": state["report_id"]})
        asked = state.get("slot_questions", 0)
        if not order.get("slot_id") and not booking.booked and asked < MAX_SLOT_QUESTIONS:
            free = await ctx.mcp.call("get_free_slots", {"craftsman_id": order["craftsman_id"], "days": 14})
            if free["slots"]:
                return {"work_order": order, "stage": "tenant_slot", "slot_questions": asked + 1,
                        "messages": [say(slot_question(order, report.get("availability"), free["slots"]))]}
    if not order.get("slot_id"):
        raise RuntimeError(f"zakázka {order['work_order_id']} je založená, ale termín se nepodařilo rezervovat")
    return {"work_order": order, "stage": "booked"}


def slot_question(order: dict, availability: str | None, slots: list[dict]) -> str:
    """Nabídku termínů skládá kód z kalendáře, model ji nemůže zkreslit."""
    lines = []
    for slot in slots[:6]:
        start = datetime.fromisoformat(slot["starts_at_local"])
        lines.append(f"• {slot['weekday']} {start.day}. {start.month}. v {start:%H:%M}")
    wanted = f" v čase, který jste uvedli („{availability}“)," if availability else ""
    return (f"Zakázka č. {order['work_order_id']} je založená, ale řemeslník ({order['craftsman']}){wanted} nemá "
            "volný termín. Nejbližší volné termíny:\n" + "\n".join(lines) +
            "\n\nKterý vám vyhovuje? Můžete napsat i jiný den a čas.")


async def wait_slot(state: RepairState):
    """Čeká, až nájemník vybere jiný čas; jeho odpověď dostane plánovač jako novou dostupnost."""
    answer = interrupt({"type": "tenant_slot", "report_id": state["report_id"]})
    return {"messages": [HumanMessage(answer["text"], id=answer.get("id"))],
            "report": {**state["report"], "availability": answer["text"]}}


def after_book(state: RepairState) -> str:
    return "wait_slot" if state["stage"] == "tenant_slot" else "reply"


REPLY_PROMPT = """Jsi dispečer správcovské firmy. Napiš nájemníkovi krátkou odpověď (2-4 věty, česky, vykat):
že je řemeslník objednán, kdy přijde, kdo opravu hradí a proč. Když je k dispozici tip z manuálu, zmiň ho.
Používej jen fakta z dat. Rozpis ceny a zdroje nevypisuj - systém je přidá pod tvou zprávu."""


@step("reply")
async def reply(state, config, ctx: Ctx):
    d, a, order = state["decision"], state["assessment"], state["work_order"]
    facts = {"remeslnik": order["craftsman"], "telefon": order["craftsman_phone"], "termin": order["slot_local"],
             "cena_odhad_kc": d["estimated_czk"], "plati": "nájemník" if d["payer"] == "tenant" else "pronajímatel",
             "duvod": d["payer_reason"], "posouzeni": a["explanation"], "tip": a.get("tenant_tip"),
             "schvalil": order.get("approved_by")}
    message = await get_llm().ainvoke([SystemMessage(REPLY_PROMPT),
                                       HumanMessage(json.dumps(facts, ensure_ascii=False))], config)
    sources = "\n".join(source_line(c) for c in cited_sources(state))
    summary = (f"Zakázka č. {order['work_order_id']} · {order['craftsman']} ({order['craftsman_phone']}) · "
               f"termín {order['slot_local'].replace('T', ' ')[:16]}\n"
               f"Odhad {czk(d['estimated_czk'])}, hradí {'nájemník' if d['payer'] == 'tenant' else 'pronajímatel'}:\n"
               f"{price_lines(d)}\n\nZdroje:\n{sources}")
    return {"stage": "done", "messages": [say(f"{message.text}\n\n{summary}")]}


async def manual(state: RepairState):
    """Bez modelu a bez MCP - musí projít i při výpadku obojího."""
    log.warning("report %s -> manual handling (%s: %s)", state.get("report_id"), state.get("failed_step"),
                state.get("error"))
    text = ("Omlouvám se, vaše hlášení teď nedokážu dokončit automaticky (technická chyba v kroku "
            f"„{state.get('failed_step')}“). Předal jsem ho správci k ručnímu zpracování – ozve se vám do "
            "1 pracovního dne. Při havárii volejte nonstop dispečink +420 800 123 456.")
    return {"stage": "needs_manual", "messages": [say(text, "system")]}


async def closed(state: RepairState):
    stage = state["stage"]
    if stage == "done":
        order = state["work_order"]
        text = (f"Toto hlášení je vyřízené: zakázka č. {order['work_order_id']}, {order['craftsman']}, "
                f"termín {order['slot_local'].replace('T', ' ')[:16]}. Novou závadu prosím nahlaste jako nové hlášení.")
    elif stage == "needs_manual":
        text = "Hlášení řeší správce ručně a ozve se vám. Novou závadu prosím nahlaste jako nové hlášení."
    else:
        text = "Toto hlášení je uzavřené. Novou závadu prosím nahlaste jako nové hlášení."
    return {"messages": [say(text, "system")]}


# ---------------------------------------------------------------- graf


def build_graph(checkpointer):
    g = StateGraph(RepairState, context_schema=Ctx)
    for node in (identify, intake, emergency, assess, quote, request_approval, briefing, wait_manager, rejected,
                 propose, wait_tenant, consent, cancelled, book, wait_slot, reply, manual, closed):
        g.add_node(node.__name__, node)
    g.add_node("policy", decide)

    g.add_conditional_edges(START, entry, ["identify", "intake", "closed"])
    g.add_conditional_edges("identify", ok("intake"), ["intake", "manual"])
    g.add_conditional_edges("intake", ok(after_intake), ["emergency", "assess", "manual", END])
    g.add_conditional_edges("assess", ok("quote"), ["quote", "manual"])
    g.add_conditional_edges("quote", ok("policy"), ["policy", "manual"])
    g.add_conditional_edges("policy", ok(after_decision), ["request_approval", "propose", "book", "manual"])
    g.add_conditional_edges("request_approval", ok("briefing"), ["briefing", "manual"])
    g.add_edge("briefing", "wait_manager")
    g.add_conditional_edges("wait_manager", after_manager, ["propose", "book", "rejected"])
    g.add_conditional_edges("propose", ok("wait_tenant"), ["wait_tenant", "manual"])
    g.add_edge("wait_tenant", "consent")
    g.add_conditional_edges("consent", ok(after_consent), ["book", "cancelled", "manual"])
    g.add_conditional_edges("book", ok(after_book), ["reply", "wait_slot", "manual"])
    g.add_edge("wait_slot", "book")
    g.add_conditional_edges("reply", ok(END), [END, "manual"])
    for node in ("emergency", "rejected", "cancelled", "manual", "closed"):
        g.add_edge(node, END)
    return g.compile(checkpointer=checkpointer)
