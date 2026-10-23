"""Hlavní logika: tool calling smyčka.

    uživatel → LLM → (tool_calls?) → spuštění nástrojů → výsledky → LLM → … → finální odpověď

Agent neví nic o konkrétních nástrojích – dostane `ToolRegistry` a `LLMClient`.
"""

from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any, Callable

from .llm_client import LLMClient, LLMResponse, ToolCall
from .tools import ToolRegistry, ToolResult

logger = logging.getLogger(__name__)

SYSTEM_PROMPT = """Jsi užitečný asistent, který odpovídá česky, stručně a věcně.
Máš k dispozici nástroje. Sám rozhodni, zda je potřebuješ:
- Na obecné otázky a konverzaci odpovídej přímo bez nástrojů.
- Výpočty, převody jednotek a měn, práci s daty, aktuální datum/čas a údaje o českých městech
  vždy zjišťuj pomocí nástrojů – nehádej a nepočítej z hlavy.
- Nezávislé nástroje můžeš volat najednou (paralelně); závislé postupně – výsledek jednoho použij jako vstup dalšího.
- Pokud nástroj vrátí chybu (ok=false), přečti si ji. Když jde o chybu ve tvých argumentech, oprav je a zkus to znovu.
  Pokud chybu opravit nelze (např. dělení nulou, nesmyslný převod), vysvětli uživateli srozumitelně, proč to nejde.
- Ve finální odpovědi uveď výsledek a krátce, z čeho vychází."""


@dataclass
class ToolStep:
    iteration: int
    call: ToolCall
    result: ToolResult


@dataclass
class AgentResult:
    answer: str
    steps: list[ToolStep] = field(default_factory=list)
    iterations: int = 0
    hit_iteration_limit: bool = False
    usage: dict[str, int] = field(default_factory=dict)

    @property
    def tools_used(self) -> list[str]:
        return [s.call.name for s in self.steps]


# Události pro průběžné zobrazování v CLI: ("tool_call", ToolCall) / ("tool_result", ToolStep) / ("llm", LLMResponse)
EventCallback = Callable[[str, Any], None]


class Agent:
    def __init__(
        self,
        llm: LLMClient,
        registry: ToolRegistry,
        *,
        system_prompt: str = SYSTEM_PROMPT,
        max_iterations: int = 8,
        parallel_tools: bool = True,
        max_workers: int = 4,
        on_event: EventCallback | None = None,
    ) -> None:
        self.llm = llm
        self.registry = registry
        self.max_iterations = max_iterations
        self.parallel_tools = parallel_tools
        self.max_workers = max_workers
        self.on_event = on_event or (lambda *_: None)
        self.messages: list[dict[str, Any]] = [{"role": "system", "content": system_prompt}]

    # ------------------------------------------------------------------
    def reset(self) -> None:
        self.messages = self.messages[:1]

    def ask(self, user_input: str) -> AgentResult:
        """Zpracuje jeden dotaz uživatele (historie konverzace se zachovává)."""
        logger.info("Dotaz uživatele: %s", user_input)
        self.messages.append({"role": "user", "content": user_input})
        tools = self.registry.schemas()
        result = AgentResult(answer="")

        for iteration in range(1, self.max_iterations + 1):
            result.iterations = iteration
            response = self.llm.complete(self.messages, tools)
            self._add_usage(result, response)
            self.messages.append(response.to_message())
            self.on_event("llm", response)

            if not response.tool_calls:
                logger.info("Finální odpověď po %d iteracích, %d voláních nástrojů", iteration, len(result.steps))
                result.answer = response.content or ""
                return result

            logger.info(
                "Iterace %d: model požaduje %d nástroj(ů): %s",
                iteration, len(response.tool_calls), ", ".join(tc.name for tc in response.tool_calls),
            )
            for step in self._run_tools(iteration, response.tool_calls):
                result.steps.append(step)
                # Výsledek (i chybu) vracíme modelu – musí odpovídat tool_call_id.
                self.messages.append({
                    "role": "tool",
                    "tool_call_id": step.call.id,
                    "content": step.result.to_message_content(),
                })

        # Pojistka proti nekonečné smyčce: poslední volání bez nástrojů.
        logger.warning("Dosažen limit %d iterací – vynucuji finální odpověď", self.max_iterations)
        result.hit_iteration_limit = True
        # Pokyn platí jen pro toto volání – do historie ho neukládáme, aby neovlivnil další dotazy.
        limit_note = {
            "role": "system",
            "content": "Byl dosažen limit volání nástrojů. Odpověz uživateli z informací, které už máš.",
        }
        response = self.llm.complete(self.messages + [limit_note], tools, tool_choice="none")
        self._add_usage(result, response)
        if response.tool_calls:  # model nástroj i tak požádal – bez výsledků by rozbil historii
            logger.warning("Model ve finálním volání požadoval nástroje – ignoruji je")
            response.tool_calls, response.provider_content = [], None
        if not response.content:  # do historie uložíme to, co uživatel skutečně viděl
            response.content, response.provider_content = "Nepodařilo se dokončit odpověď v rámci limitu kroků.", None
        self.messages.append(response.to_message())
        result.answer = response.content
        return result

    # ------------------------------------------------------------------
    def _run_tools(self, iteration: int, calls: list[ToolCall]) -> list[ToolStep]:
        for call in calls:
            self.on_event("tool_call", call)

        def run(call: ToolCall) -> ToolStep:
            return ToolStep(iteration, call, self.registry.execute(call.name, call.arguments))

        if self.parallel_tools and len(calls) > 1:
            logger.info("Spouštím %d nástrojů paralelně", len(calls))
            with ThreadPoolExecutor(max_workers=min(self.max_workers, len(calls))) as pool:
                steps = list(pool.map(run, calls))  # map zachová pořadí
            # Události posíláme z hlavního vlákna – výpis se nemíchá a chyba callbacku neshodí nástroje.
            for step in steps:
                self.on_event("tool_result", step)
            return steps

        steps = []
        for call in calls:
            step = run(call)
            self.on_event("tool_result", step)
            steps.append(step)
        return steps

    @staticmethod
    def _add_usage(result: AgentResult, response: LLMResponse) -> None:
        for k, v in (response.usage or {}).items():
            if isinstance(v, (int, float)):  # kompatibilní servery někdy vracejí null
                result.usage[k] = result.usage.get(k, 0) + v
