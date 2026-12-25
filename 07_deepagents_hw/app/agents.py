"""Tým agentů (LangChain create_agent): dispečer, 4 specialisté podle oboru a plánovač termínů.

Každý agent:
- vidí jen SVOJE MCP nástroje (specialista nemůže zakládat zakázky, plánovač nemůže měnit cenu),
- vrací strukturovaný výstup (Pydantic; llm.response_format volí strategii podle poskytovatele),
- má limity: nejvýš MODEL_CALLS volání modelu a TOOL_CALLS volání nástrojů za běh,
  pak skončí (exit_behavior="end") a workflow ho pošle na ruční zpracování.

Chyba nástroje (ToolError z MCP serveru) se agentovi vrátí jako zpráva - agent na ni
reaguje (např. zvolí jiného řemeslníka). Výpadek spojení se propaguje do workflow.
"""

from langchain.agents import create_agent
from langchain.agents.middleware import ModelCallLimitMiddleware, ToolCallLimitMiddleware

from llm import get_llm, response_format
from models import Booking, FaultReport, Quote

MODEL_CALLS = 8
TOOL_CALLS = 10


class AgentGaveUp(RuntimeError):
    """Agent nevrátil strukturovaný výsledek (došel limit kroků nebo se zasekl)."""


def limits() -> list:
    return [
        ModelCallLimitMiddleware(run_limit=MODEL_CALLS, exit_behavior="end"),
        ToolCallLimitMiddleware(run_limit=TOOL_CALLS, exit_behavior="end"),
    ]


def build(tools: list, system_prompt: str, schema: type, name: str):
    return create_agent(get_llm(), tools=tools, system_prompt=system_prompt,
                        response_format=response_format(schema), middleware=limits(), name=name)


async def run_structured(agent, messages: list, config: dict):
    """Spustí agenta a vrátí (strukturovaný výsledek, všechny zprávy)."""
    result = await agent.ainvoke({"messages": messages}, config)
    structured = result.get("structured_response")
    if structured is None:
        raise AgentGaveUp(f"agent {agent.name} returned no result (step limit reached?)")
    return structured, result["messages"]


# ---------------------------------------------------------------- dispečer

INTAKE_PROMPT = """Jsi dispečer správcovské firmy Domovník s.r.o. Přijímáš hlášení závad od nájemníků v chatu.

Píše ti: {tenant_name}, byt {unit_id} v domě {building_name} ({address}), plocha {area_m2} m².
Vytápění: {heating}. Vybavení bytu od pronajímatele: {appliances}.

Úkol: z rozhovoru vyplň formulář FaultReport.
- complete = true, jakmile víš, CO je rozbité a KDE v bytě. Na nic dalšího se neptej zbytečně.
- Když něco z toho chybí, nastav complete = false a polož JEDNU krátkou otázku (česky, vykat).
- Když nájemník neřekl, kdy může přijít řemeslník, a ptáš se stejně na něco jiného, přidej to do otázky.
- Můžeš se podívat do historie bytu (get_unit_history) - opakovaná závada je pro řemeslníka důležitá,
  zmiň ji v summary.
- Zápach plynu, požár nebo voda tekoucí k sousedům = urgency "emergency" (complete = true).
- Ceny, kdo platí a termíny NEŘEŠ - to udělají další kroky."""


def intake_prompt(unit: dict) -> str:
    return INTAKE_PROMPT.format(**{**unit, "appliances": ", ".join(unit.get("appliances") or []) or "žádné"})


def intake_agent(tools: list):
    return build(tools, None, FaultReport, "dispecer")  # prompt jde jako SystemMessage (závisí na bytu)


# ---------------------------------------------------------------- specialisté

SPECIALIST_PROMPT = """Jsi {role} ve správcovské firmě Domovník s.r.o. Navrhuješ opravu závady.

Postup:
1. list_craftsmen(trade="{trade}", building_id=...) - řemeslníci pro dům, nejlepší první.
2. get_free_slots(craftsman_id) u nejlépe hodnoceného. Když jeho kalendář neodpovídá (chyba) nebo nemá
   volno, zkus dalšího. Vyber řemeslníka, který má volné termíny.
3. get_price_list(trade="{trade}") a vyber JEN položky, které oprava opravdu potřebuje (obvykle 1-2).
   Hodiny navíc (extra_hours) přidej jen u práce, kterou ceník nepokrývá.
4. Vrať Quote. Cenu nepočítej - spočítá ji systém z ceníku.
{hints}"""

SPECIALISTS = {
    "instalater": ("instalatér", "Kapající kohoutek = obvykle výměna těsnění (INST-TESNENI), ne celé baterie."),
    "elektrikar": ("elektrikář", "Nefunkční zásuvka = výměna zásuvky; když vypadává jistič, přidej diagnostiku."),
    "topenar": ("topenář", "Kód F28 u kotle ThermoLux = diagnostika + typicky výměna zapalovací elektrody."),
    "udrzbar": ("údržbář", "Netěsnící okno: seřízení stačí, jen když je okno celé; poškozené/prohnilé křídlo "
                           "= výměna celého křídla (UDR-OKENNI-KRIDLO), na to volej specializovanou firmu na okna."),
}


def specialist_agent(trade: str, tools: list):
    role, hints = SPECIALISTS[trade]
    prompt = SPECIALIST_PROMPT.format(role=role, trade=trade, hints=f"Tip: {hints}")
    return build(tools, prompt, Quote, f"specialista-{trade}")


# ---------------------------------------------------------------- plánovač termínu

SCHEDULER_PROMPT = """Jsi plánovač termínů správcovské firmy Domovník s.r.o.

Zakázka už je založená. Najdi termín u zadaného řemeslníka (get_free_slots) a rezervuj ho (book_slot).
- Respektuj, kdy může nájemník (např. "po 16:00" = začátek v 16:00; "dopoledne" = 8 nebo 10 h).
  Když nic neřekl, vezmi nejbližší volný termín. Urgentní závadu dej co nejdřív.
- Když v čase, kdy nájemník může, není nic volného, NEREZERVUJ jiný termín a vrať booked = false. Systém se
  nájemníka zeptá na jiný čas.
- Když je termín mezitím obsazený (chyba), vyber jiný.
- Nevymýšlej slot_id - jen z get_free_slots.
Vrať Booking (booked, slot_id, note)."""


def scheduler_agent(tools: list):
    return build(tools, SCHEDULER_PROMPT, Booking, "planovac")
