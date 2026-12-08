from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult


class ScriptedModel(BaseChatModel):
    mode: str = "normal"

    @property
    def _llm_type(self) -> str:
        return "scripted-testing"

    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        has_diagnosis = any(isinstance(msg, ToolMessage) and msg.name == "get_diagnosis" for msg in messages)
        if has_diagnosis or self.mode == "skip":
            question = str(next(msg.content for msg in messages if msg.type == "human")).lower()
            focus = "delay" if "why" in question else ("next_action" if "do next" in question else "status")
            name, arguments = "ResponsePlan", {"focus": "invalid" if self.mode == "invalid" else focus}
        else:
            name, arguments = "get_diagnosis", {}
        message = AIMessage(content="", tool_calls=[{"name": name, "args": arguments, "id": f"test-{name}"}])
        return ChatResult(generations=[ChatGeneration(message=message)])
