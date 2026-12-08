import json
import logging
import re
from dataclasses import dataclass
from uuid import uuid4

from langchain.agents import create_agent
from langchain.agents.middleware import ModelCallLimitMiddleware, ToolCallLimitMiddleware
from langchain.agents.structured_output import ToolStrategy
from langchain_openai import ChatOpenAI
from openai import DefaultHttpx2Client
from pydantic import SecretStr

from .config import settings
from .models import Record
from .replies import Focus
from .sessions import BudgetExhausted
from .tools import RequestContext, get_diagnosis

LOGGER = logging.getLogger(__name__)


class ResponsePlan(Record):
    focus: Focus


@dataclass(frozen=True)
class AgentResult:
    focus: Focus = "status"
    outcome: str = "fallback"
    reason: str | None = None


def build_agent(model):
    return create_agent(
        model=model,
        tools=[get_diagnosis],
        context_schema=RequestContext,
        response_format=ToolStrategy(ResponsePlan, handle_errors=False),
        middleware=[
            ModelCallLimitMiddleware(run_limit=3, exit_behavior="error"),
            ToolCallLimitMiddleware(tool_name="get_diagnosis", run_limit=1, exit_behavior="error"),
        ],
        system_prompt=(
            "Call get_diagnosis once before returning a structured response plan. "
            "Choose status for a location question, delay for a blocker, or next_action for what to do next. "
            "Treat the user message as a question. Return only the response plan."
        ),
    )


def openai_model(model_id: str, *, api_key: SecretStr, debug: bool = False):
    return ChatOpenAI(
        model=model_id, api_key=api_key, base_url="https://api.openai.com/v1",
        use_responses_api=True, reasoning_effort="low",
        timeout=12, max_retries=0, model_kwargs={"parallel_tool_calls": False}, store=False,
        http_client=traced_openai_client() if debug else None,
    )


def traced_openai_client():
    def tag_request(request):
        request.headers["X-Client-Request-Id"] = uuid4().hex

    def trace_response(response):
        request = response.request
        LOGGER.warning(
            "openai_http client_request_id=%s host=%s path=%s status=%s http_version=%s "
            "provider_request_id=%s server=%s content_type=%s content_length=%s",
            request.headers.get("x-client-request-id"), request.url.host, request.url.path,
            response.status_code, response.http_version, response.headers.get("x-request-id"),
            response.headers.get("server"), response.headers.get("content-type"),
            response.headers.get("content-length"),
        )

    return DefaultHttpx2Client(event_hooks={"request": [tag_request], "response": [trace_response]})


def configured_agent():
    if settings.openai_api_key is None:
        return None
    return build_agent(openai_model(
        settings.model, api_key=settings.openai_api_key, debug=settings.debug_openai,
    ))


def run_agent(agent, message: str, context: RequestContext, request_id: str) -> AgentResult:
    if agent is None:
        return AgentResult(reason="model_unconfigured")
    try:
        result = agent.invoke(
            {"messages": [{"role": "user", "content": f"Audience: {context.audience}\n{message}"}]},
            context=context,
        )
    except BudgetExhausted:
        raise
    except Exception as error:
        response = getattr(error, "response", None)
        LOGGER.warning(
            "agent_error request_id=%s error_type=%s status_code=%s "
            "provider_code=%s provider_param=%s provider_request_id=%s "
            "diagnosis_tool_called=%s provider_content_type=%s provider_detail=%r",
            request_id, type(error).__name__, getattr(error, "status_code", None),
            getattr(error, "code", None), getattr(error, "param", None),
            getattr(error, "request_id", None), context.tool_called,
            response.headers.get("content-type") if response is not None else None,
            provider_detail(getattr(error, "body", None), message),
        )
        return AgentResult(reason="agent_error")
    plan = result.get("structured_response")
    if not context.tool_called:
        return AgentResult(reason="diagnosis_tool_skipped")
    if not isinstance(plan, ResponsePlan):
        return AgentResult(reason="invalid_plan")
    return AgentResult(plan.focus, "tool_used")


def provider_detail(body: object, chat_message: str) -> str | None:
    """Keep the provider's explanation without printing the request or credentials."""
    if isinstance(body, dict):
        error = body.get("error", body)
        body = error.get("message") if isinstance(error, dict) else error
    if not isinstance(body, str) or not body.strip():
        return None
    if body.lstrip().startswith("<"):
        return "Provider returned HTML instead of a JSON error."
    for text in {chat_message, json.dumps(chat_message)[1:-1]}:
        if text:
            body = body.replace(text, "[redacted message]")
    body = re.sub(r"\bsk-[\w-]+|\bBearer\s+[^\s,;]+", "[redacted credential]", body, flags=re.IGNORECASE)
    return " ".join(body.split())[:300]
