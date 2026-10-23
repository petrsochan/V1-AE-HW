"""Tenká vrstva nad LLM API.

Agent pracuje s rozhraním `LLMClient` (Protocol) a historii drží ve formátu
OpenAI Chat Completions. Konkrétní klienti:

  * `OpenAIClient`    – OpenAI a OpenAI‑kompatibilní API (FastFlowLM, Ollama, OpenRouter …)
  * `AnthropicClient` – nativní Claude API; zprávy převádí do formátu Messages API

V testech se klient nahrazuje falešným, bez síťových volání.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    from .config import Settings

logger = logging.getLogger(__name__)

# Klíč, pod kterým si klient může do zprávy asistenta uložit původní obsah
# (např. thinking bloky Claude). Klíče začínající "_" se do OpenAI API neposílají.
PROVIDER_CONTENT_KEY = "_provider_content"

_THINK_RE = re.compile(r"<think>.*?</think>\s*", re.DOTALL)


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: str  # JSON string přesně tak, jak ho vytvořil model


@dataclass
class LLMResponse:
    content: str | None
    tool_calls: list[ToolCall] = field(default_factory=list)
    usage: dict[str, int] | None = None
    provider_content: list[dict[str, Any]] | None = None

    def to_message(self) -> dict[str, Any]:
        """Zpráva asistenta ve formátu Chat Completions (pro historii konverzace)."""
        # content=None je povolen jen u zprávy s tool_calls – jinak ho API odmítne
        content = self.content if self.content is not None or self.tool_calls else ""
        msg: dict[str, Any] = {"role": "assistant", "content": content}
        if self.tool_calls:
            msg["tool_calls"] = [
                {
                    "id": tc.id,
                    "type": "function",
                    "function": {"name": tc.name, "arguments": tc.arguments},
                }
                for tc in self.tool_calls
            ]
        if self.provider_content is not None:
            msg[PROVIDER_CONTENT_KEY] = self.provider_content
        return msg


class LLMClient(Protocol):
    def complete(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]],
                 *, tool_choice: str = "auto") -> LLMResponse:
        """`tool_choice="none"` = nástroje se pošlou (historie je obsahuje), ale model je nesmí volat."""
        ...


# ---------------------------------------------------------------------------
# OpenAI / OpenAI-kompatibilní API (OpenAI, FastFlowLM, Ollama, …)
# ---------------------------------------------------------------------------
class OpenAIClient:
    def __init__(self, api_key: str, model: str, base_url: str | None = None, temperature: float | None = None,
                 parallel_tool_calls: bool | None = True, http_client: Any = None) -> None:
        """`parallel_tool_calls=None` = parametr vůbec neposílat (pro servery, které ho neznají)."""
        from openai import OpenAI  # import až zde, aby testy nevyžadovaly síť ani klíč

        self._client = OpenAI(api_key=api_key, base_url=base_url, http_client=http_client)
        self.model = model
        self.temperature = temperature
        self.parallel_tool_calls = parallel_tool_calls

    def complete(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]],
                 *, tool_choice: str = "auto") -> LLMResponse:
        kwargs: dict[str, Any] = {
            "model": self.model,
            "messages": [{k: v for k, v in m.items() if not k.startswith("_")} for m in messages],
        }
        if self.temperature is not None:
            kwargs["temperature"] = self.temperature
        if tools:
            kwargs["tools"] = tools
            kwargs["tool_choice"] = tool_choice  # "auto" = model sám rozhodne, zda nástroj použije
            if self.parallel_tool_calls is not None and tool_choice != "none":
                kwargs["parallel_tool_calls"] = self.parallel_tool_calls

        logger.debug("LLM request: model=%s, zpráv=%d, nástrojů=%d", self.model, len(messages), len(tools))
        resp = self._client.chat.completions.create(**kwargs)
        msg = resp.choices[0].message

        tool_calls = [
            ToolCall(id=tc.id, name=tc.function.name, arguments=tc.function.arguments or "{}")
            for tc in (msg.tool_calls or [])
            # některé kompatibilní servery typ vynechávají (None)
            if tc.function is not None and tc.type in ("function", None)
        ]
        content = msg.content
        if content:
            # lokální „thinking“ modely (Qwen3 …) mohou vracet úvahy v <think>…</think>
            content = _THINK_RE.sub("", content).strip() or None
        usage = None
        if resp.usage:
            usage = {
                "prompt_tokens": resp.usage.prompt_tokens,
                "completion_tokens": resp.usage.completion_tokens,
                "total_tokens": resp.usage.total_tokens,
            }
        logger.debug("LLM response: finish_reason=%s, tool_calls=%d", resp.choices[0].finish_reason, len(tool_calls))
        return LLMResponse(content=content, tool_calls=tool_calls, usage=usage)


# ---------------------------------------------------------------------------
# Anthropic – nativní Claude Messages API
# ---------------------------------------------------------------------------
def to_anthropic_tools(tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """OpenAI `tools` → Anthropic `tools` (name, description, input_schema)."""
    return [
        {
            "name": t["function"]["name"],
            "description": t["function"].get("description", ""),
            "input_schema": t["function"]["parameters"],
        }
        for t in tools
    ]


def to_anthropic_messages(messages: list[dict[str, Any]]) -> tuple[str, list[dict[str, Any]]]:
    """Převede historii ve formátu Chat Completions na (system, messages) pro Messages API.

    * systémové zprávy → parametr `system` (pozdější se přidají jako text do user zprávy)
    * assistant.tool_calls → bloky `tool_use`
    * zprávy role="tool" → bloky `tool_result` v jedné user zprávě
    * po sobě jdoucí zprávy stejné role se sloučí (API vyžaduje střídání rolí)
    """
    system_parts: list[str] = []
    out: list[dict[str, Any]] = []

    def push(role: str, blocks: list[dict[str, Any]]) -> None:
        if out and out[-1]["role"] == role:
            out[-1]["content"].extend(blocks)
        else:
            out.append({"role": role, "content": list(blocks)})

    for i, m in enumerate(messages):
        role = m["role"]
        if role == "system":
            if not out:  # úvodní systémový prompt
                system_parts.append(m["content"])
            else:        # systémová zpráva uprostřed konverzace (např. limit iterací)
                push("user", [{"type": "text", "text": f"[Systém] {m['content']}"}])
        elif role == "user":
            push("user", [{"type": "text", "text": m["content"]}])
        elif role == "assistant":
            if m.get(PROVIDER_CONTENT_KEY):  # původní bloky od Claude (včetně thinking)
                blocks = m[PROVIDER_CONTENT_KEY]
            else:
                blocks = []
                if m.get("content"):
                    blocks.append({"type": "text", "text": m["content"]})
                for tc in m.get("tool_calls") or []:
                    try:
                        args = json.loads(tc["function"]["arguments"] or "{}")
                    except json.JSONDecodeError:
                        args = {}
                    blocks.append({"type": "tool_use", "id": tc["id"], "name": tc["function"]["name"],
                                   "input": args if isinstance(args, dict) else {}})
            if blocks:
                push("assistant", blocks)
        elif role == "tool":
            is_error = False
            try:
                is_error = json.loads(m["content"]).get("ok") is False
            except (json.JSONDecodeError, AttributeError):
                pass
            push("user", [{"type": "tool_result", "tool_use_id": m["tool_call_id"],
                           "content": m["content"], "is_error": is_error}])
        else:
            raise ValueError(f"Neznámá role zprávy na pozici {i}: {role}")

    return "\n\n".join(system_parts), out


class AnthropicClient:
    def __init__(self, api_key: str, model: str, base_url: str | None = None, temperature: float | None = None,
                 parallel_tool_calls: bool = True, max_tokens: int = 4096, http_client: Any = None) -> None:
        from anthropic import Anthropic

        self._client = Anthropic(api_key=api_key, base_url=base_url, http_client=http_client)
        self.model = model
        self.temperature = temperature
        self.parallel_tool_calls = parallel_tool_calls
        self.max_tokens = max_tokens

    def complete(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]],
                 *, tool_choice: str = "auto") -> LLMResponse:
        system, msgs = to_anthropic_messages(messages)
        kwargs: dict[str, Any] = {"model": self.model, "max_tokens": self.max_tokens, "messages": msgs}
        if system:
            kwargs["system"] = system
        if self.temperature is not None:
            kwargs["temperature"] = self.temperature
        if tools:
            # API odmítne historii s tool_use bloky bez definice nástrojů – proto "none" místo vynechání
            kwargs["tools"] = to_anthropic_tools(tools)
            if tool_choice == "none":
                kwargs["tool_choice"] = {"type": "none"}
            else:
                kwargs["tool_choice"] = {"type": "auto", "disable_parallel_tool_use": not self.parallel_tool_calls}

        logger.debug("Anthropic request: model=%s, zpráv=%d, nástrojů=%d", self.model, len(msgs), len(tools))
        resp = self._client.messages.create(**kwargs)

        texts, tool_calls = [], []
        for block in resp.content:
            if block.type == "text":
                texts.append(block.text)
            elif block.type == "tool_use":
                tool_calls.append(ToolCall(id=block.id, name=block.name,
                                           arguments=json.dumps(block.input, ensure_ascii=False)))
        usage = {
            "prompt_tokens": resp.usage.input_tokens,
            "completion_tokens": resp.usage.output_tokens,
            "total_tokens": resp.usage.input_tokens + resp.usage.output_tokens,
        }
        logger.debug("Anthropic response: stop_reason=%s, tool_calls=%d", resp.stop_reason, len(tool_calls))
        return LLMResponse(
            content="\n".join(texts).strip() or None,
            tool_calls=tool_calls,
            usage=usage,
            # původní bloky se posílají zpět beze změny (thinking bloky musí zůstat zachované)
            provider_content=[b.model_dump(mode="json", exclude_none=True) for b in resp.content],
        )


# ---------------------------------------------------------------------------
def create_llm_client(settings: Settings, parallel_tools: bool) -> LLMClient:
    if settings.provider == "anthropic":
        return AnthropicClient(settings.api_key, settings.model, settings.base_url, settings.temperature,
                               parallel_tools, settings.max_tokens)
    # lokální servery (FLM, Ollama) parametr parallel_tool_calls neznají – neposíláme ho
    parallel_flag: bool | None = parallel_tools if settings.provider == "openai" else None
    return OpenAIClient(settings.api_key, settings.model, settings.base_url, settings.temperature, parallel_flag)
