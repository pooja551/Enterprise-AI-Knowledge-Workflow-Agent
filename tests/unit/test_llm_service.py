import pytest

from app.config import Settings
from app.services.llm_service import LLMService


@pytest.mark.asyncio
async def test_mock_llm_does_not_require_api_key() -> None:
    service = LLMService(Settings(openai_api_key=None, mock_llm=True))

    result = await service.generate(
        [{"role": "user", "content": "What is the travel policy?"}]
    )

    assert "Mock mode response" in result.answer
    assert result.latency_ms >= 0


@pytest.mark.asyncio
async def test_mock_tool_calling_does_not_require_api_key_or_execute_tools() -> None:
    service = LLMService(Settings(openai_api_key=None, mock_llm=True))

    result = await service.generate_with_tools(
        [{"role": "user", "content": "Create a support ticket"}],
        [
            {
                "type": "function",
                "function": {
                    "name": "create_support_ticket",
                    "parameters": {"type": "object"},
                },
            }
        ],
    )

    assert result.tool_calls == []
