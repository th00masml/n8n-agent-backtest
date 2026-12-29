"""Provider-neutral form of a recorded execution."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel


class ToolSpec(BaseModel):
    name: str  # the name the model saw
    node_name: str  # the n8n node behind it
    description: str
    parameters: dict  # JSON Schema
    provenance: Literal["declared", "inferred"]


class ToolCall(BaseModel):
    id: str | None
    name: str
    arguments: dict


class Message(BaseModel):
    role: Literal["system", "user", "assistant", "tool"]
    content: str | None = None
    tool_calls: list[ToolCall] = []
    tool_call_id: str | None = None
    name: str | None = None  # n8n names the tool in results that come from chat memory


class Usage(BaseModel):
    input_tokens: int
    output_tokens: int
    estimated: bool


class Step(BaseModel):
    index: int  # model call number inside the execution
    context: list[Message]  # everything the model saw before it answered
    expected: Message  # what the recorded model answered
    tool_choice: str | None = None
    own_system_text: bool = True  # false if a first system message comes from the history
    usage: Usage | None = None


class Trajectory(BaseModel):
    schema_version: int = 1
    execution_id: str
    workflow_id: str
    workflow_version_id: str | None
    agent_node: str
    agent_type_version: float
    recorded_model: str | None
    mode: str
    started_at: datetime
    tools: list[ToolSpec]
    steps: list[Step]
    fidelity: Literal["exact", "approx"]
    fidelity_notes: list[str] = []
