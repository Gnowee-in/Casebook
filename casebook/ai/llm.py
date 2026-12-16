"""OpenAI chat model access. Every AI call returns validated JSON.

`structured()` asks for a strict JSON schema built from a Pydantic model,
checks the result (schema plus an optional extra check), and on failure sends
the error back to the model and tries again.
"""

import logging
from collections.abc import Callable
from typing import TypeVar

from langchain_core.messages import BaseMessage, HumanMessage, SystemMessage
from langchain_openai import ChatOpenAI
from pydantic import BaseModel, ValidationError

from casebook.config import settings

log = logging.getLogger("casebook.ai")

T = TypeVar("T", bound=BaseModel)


class AINotConfigured(RuntimeError):
    def __init__(self) -> None:
        super().__init__("AI is off. Add OPENAI_API_KEY and OPENAI_MODEL to .env and restart the app.")


class AIOutputError(RuntimeError):
    """The model kept returning output that failed validation."""


def get_model() -> ChatOpenAI:
    if not settings.ai_enabled:
        raise AINotConfigured()
    kwargs: dict = {
        "model": settings.openai_model,
        "api_key": settings.openai_api_key,
        "max_retries": 3,
        "timeout": 180,
    }
    if settings.openai_temperature is not None:
        kwargs["temperature"] = settings.openai_temperature
    return ChatOpenAI(**kwargs)


async def structured(
    schema: type[T],
    system: str,
    user: str,
    *,
    history: list[BaseMessage] | None = None,
    check: Callable[[T], list[str]] | None = None,
    attempts: int = 3,
) -> T:
    model = get_model().with_structured_output(schema, method="json_schema", strict=True, include_raw=True)
    messages: list[BaseMessage] = [SystemMessage(system), *(history or []), HumanMessage(user)]
    last_error = ""
    for attempt in range(1, attempts + 1):
        out = await model.ainvoke(messages)
        parsed, error = out.get("parsed"), out.get("parsing_error")
        if parsed is not None and error is None:
            try:
                if isinstance(parsed, dict):
                    parsed = schema.model_validate(parsed)
                problems = check(parsed) if check else []
            except ValidationError as exc:
                problems = [str(exc)]
            if not problems:
                return parsed
            error = "; ".join(problems)
        last_error = str(error)
        log.warning("AI output rejected (attempt %d/%d): %s", attempt, attempts, last_error[:300])
        raw = out.get("raw")
        if raw is not None:
            messages.append(raw)
        messages.append(
            HumanMessage(f"That reply was not valid: {last_error}. Send the complete JSON again with this fixed.")
        )
    raise AIOutputError(f"The AI reply failed validation {attempts} times. Last problem: {last_error[:300]}")
