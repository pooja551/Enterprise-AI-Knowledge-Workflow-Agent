import json
from collections.abc import Sequence
from dataclasses import dataclass
from time import perf_counter

from openai import AsyncOpenAI

from app.config import Settings


@dataclass(frozen=True)
class LLMResult:
    answer: str
    input_tokens: int = 0
    output_tokens: int = 0
    latency_ms: int = 0
    tool_calls: list[dict[str, object]] | None = None


class LLMService:
    def __init__(self, settings: Settings) -> None:
        settings.validate_runtime_configuration()
        self.settings = settings
        self.client = (
            AsyncOpenAI(api_key=settings.openai_api_key)
            if settings.openai_api_key and not settings.mock_llm
            else None
        )

    async def generate(
        self,
        messages: Sequence[dict[str, str]],
    ) -> LLMResult:
        started = perf_counter()
        if self.client is None:
            return LLMResult(
                answer=self._mock_answer(messages),
                latency_ms=self._elapsed_ms(started),
            )

        response = await self.client.chat.completions.create(
            model=self.settings.openai_model,
            messages=list(messages),
            temperature=0,
        )
        content = response.choices[0].message.content
        answer = content.strip() if content else ""
        if not answer:
            raise RuntimeError("LLM provider returned an empty response")
        usage = response.usage
        return LLMResult(
            answer=answer,
            input_tokens=usage.prompt_tokens if usage else 0,
            output_tokens=usage.completion_tokens if usage else 0,
            latency_ms=self._elapsed_ms(started),
        )

    async def generate_with_tools(
        self,
        messages: Sequence[dict[str, str]],
        tools: Sequence[dict[str, object]],
    ) -> LLMResult:
        if not tools:
            raise ValueError("At least one structured tool must be provided")
        started = perf_counter()
        if self.client is None:
            return LLMResult(
                answer="",
                latency_ms=self._elapsed_ms(started),
                tool_calls=[],
            )

        response = await self.client.chat.completions.create(
            model=self.settings.openai_model,
            messages=list(messages),
            tools=list(tools),
            tool_choice="auto",
            parallel_tool_calls=False,
            temperature=0,
        )
        message = response.choices[0].message
        tool_calls: list[dict[str, object]] = []
        for call in message.tool_calls or []:
            try:
                arguments = json.loads(call.function.arguments)
            except json.JSONDecodeError as exc:
                raise RuntimeError(
                    "LLM provider returned invalid tool arguments"
                ) from exc
            if not isinstance(arguments, dict):
                raise RuntimeError("LLM provider returned invalid tool arguments")
            tool_calls.append({"name": call.function.name, "arguments": arguments})

        answer = message.content.strip() if message.content else ""
        if not answer and not tool_calls:
            raise RuntimeError(
                "LLM provider returned neither an answer nor a tool call"
            )
        usage = response.usage
        return LLMResult(
            answer=answer,
            input_tokens=usage.prompt_tokens if usage else 0,
            output_tokens=usage.completion_tokens if usage else 0,
            latency_ms=self._elapsed_ms(started),
            tool_calls=tool_calls,
        )

    @staticmethod
    def _elapsed_ms(started: float) -> int:
        return round((perf_counter() - started) * 1000)

    @staticmethod
    def _mock_answer(messages: Sequence[dict[str, str]]) -> str:
        if any(
            "company-document context" in message["content"]
            for message in messages
            if message["role"] == "system"
        ):
            return (
                "Mock mode: retrieved document context is available, but grounded "
                "answer generation requires a live LLM. See the listed sources."
            )
        user_message = next(
            (
                message["content"]
                for message in reversed(messages)
                if message["role"] == "user"
            ),
            "",
        )
        if not user_message:
            return "Please provide a message."
        return (
            "Mock mode response: I received your message. "
            "Document retrieval and live LLM generation are not enabled."
        )
