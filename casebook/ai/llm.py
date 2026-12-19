"""OpenAI chat model access. Every AI call returns validated JSON.

`structured()` asks for a strict JSON schema built from a Pydantic model,
checks the result (schema plus an optional extra check), and on failure sends
the error back to the model and tries again.
"""

import logging
import re
from collections.abc import Callable
from typing import Any, TypeVar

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


# House style: no em or en dashes as punctuation in anything students or admins
# read. Models use them freely, so every reply is cleaned before it is saved.
STYLE_NOTE = (
    "\n\nWriting style for every text field: never use em dashes or en dashes. "
    "Use a full stop, a comma, a colon or brackets instead. Write number ranges as \"5 to 10\"."
)
_RANGE = re.compile(r"(?<=[\d%])\s*[\u2013\u2014]\s*(?=[\d₹])")
_DASH = re.compile(r"\s*[\u2013\u2014]\s*")


def no_dashes(text: str) -> str:
    """Turn em and en dashes into plain punctuation: ranges become "to",
    anything else a comma."""
    if "\u2013" not in text and "\u2014" not in text:
        return text
    text = _RANGE.sub(" to ", text)
    return _DASH.sub(", ", text)


def _clean(value: Any) -> Any:
    if isinstance(value, str):
        return no_dashes(value)
    if isinstance(value, list):
        return [_clean(v) for v in value]
    if isinstance(value, dict):
        return {k: _clean(v) for k, v in value.items()}
    if isinstance(value, BaseModel):
        for name in type(value).model_fields:
            setattr(value, name, _clean(getattr(value, name)))
        return value
    return value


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
    messages: list[BaseMessage] = [SystemMessage(system + STYLE_NOTE), *(history or []), HumanMessage(user)]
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
                return _clean(parsed)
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
