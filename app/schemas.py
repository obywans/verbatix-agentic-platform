import re
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator, model_validator

NAME = r"^[A-Za-z0-9][A-Za-z0-9 _.-]{0,79}$"
KEY = r"^[a-z0-9][a-z0-9_-]{0,39}$"
Role = Literal["admin", "operator", "approver", "viewer"]
Provider = Literal["anthropic", "ollama", "test"]


class ORM(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class LoginIn(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=200)


class UserIn(BaseModel):
    email: EmailStr
    password: str = Field(min_length=12, max_length=200)
    role: Role


class UserOut(ORM):
    id: int
    email: str
    role: str


class AgentIn(BaseModel):
    name: str = Field(pattern=NAME)
    instructions: str = Field(min_length=1, max_length=8000)
    provider: Provider
    model: str = Field(min_length=1, max_length=100)
    allowed_tools: list[str] = []
    allowed_collections: list[str] = []
    max_steps: int = Field(8, ge=1, le=50)
    timeout_seconds: int = Field(120, ge=1, le=3600)


class AgentOut(AgentIn, ORM):
    id: int


class ToolOut(ORM):
    name: str
    description: str
    input_schema: dict
    kind: str
    requires_approval: bool


class ToolPatch(BaseModel):
    requires_approval: bool


class McpIn(BaseModel):
    name: str = Field(pattern=r"^[a-z0-9_]{1,30}$")
    command: str = Field(min_length=1, max_length=200)
    args: list[str] = Field(default=[], max_length=20)


class McpOut(ORM):
    id: int
    name: str
    command: str
    args: list


class CollectionIn(BaseModel):
    name: str = Field(pattern=NAME)


class CollectionOut(ORM):
    id: int
    name: str


class DocumentIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    text: str = Field(min_length=1, max_length=500_000)


class DocumentOut(ORM):
    id: int
    collection_id: int
    title: str
    char_count: int


class RunIn(BaseModel):
    input: str = Field(min_length=1, max_length=20_000)


class RunOut(ORM):
    id: int
    agent_id: int
    input: str
    status: str
    output: str | None
    error: str | None
    steps_taken: int
    tokens_in: int
    tokens_out: int
    active_seconds: float
    attempt: int
    workflow_run_id: int | None
    step_key: str | None
    created_at: datetime
    finished_at: datetime | None


class EventOut(ORM):
    id: int
    run_id: int
    seq: int
    type: str
    tool_name: str | None
    status: str
    input: str | None
    output: str | None
    latency_ms: float | None
    tokens_in: int | None
    tokens_out: int | None
    created_at: datetime


class ApprovalOut(ORM):
    id: int
    run_id: int
    tool_name: str
    arguments: dict
    status: str
    requested_at: datetime
    decided_by: int | None
    decided_at: datetime | None
    comment: str | None


class DecisionIn(BaseModel):
    approve: bool
    comment: str | None = Field(None, max_length=1000)


class StepDef(BaseModel):
    key: str = Field(pattern=KEY)
    agent: str
    prompt: str = Field(min_length=1, max_length=20_000)
    depends_on: list[str] = []
    max_retries: int = Field(0, ge=0, le=10)
    backoff_seconds: float = Field(1.0, ge=0, le=3600)
    backoff_factor: float = Field(2.0, ge=1, le=10)
    timeout_seconds: int | None = Field(None, ge=1, le=3600)
    requires_approval: bool = False


class WorkflowIn(BaseModel):
    name: str = Field(pattern=NAME)
    steps: list[StepDef] = Field(min_length=1, max_length=30)

    @model_validator(mode="after")
    def _graph(self):
        seen: set[str] = set()
        for s in self.steps:  # definition order must already be a topological order: this also rules out cycles
            if s.key in seen:
                raise ValueError(f"duplicate step key '{s.key}'")
            for d in s.depends_on:
                if d not in seen:
                    raise ValueError(f"step '{s.key}' depends on '{d}', which must be defined before it")
            for ref in re.findall(r"\{\{\s*steps\.([a-z0-9_-]+)\.output\s*\}\}", s.prompt):
                if ref not in s.depends_on:
                    raise ValueError(f"step '{s.key}' uses steps.{ref}.output but does not list it in depends_on")
            seen.add(s.key)
        return self


class WorkflowOut(ORM):
    id: int
    name: str
    definition: dict


class WorkflowStepOut(ORM):
    key: str
    status: str
    attempts: int
    run_id: int | None
    output: str | None
    error: str | None


class WorkflowRunOut(ORM):
    id: int
    workflow_id: int
    input: str
    status: str
    error: str | None
    created_at: datetime
    finished_at: datetime | None


class WorkflowRunDetail(WorkflowRunOut):
    steps: list[WorkflowStepOut]


Criterion = dict


class EvalCaseIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    input: str = Field(min_length=1, max_length=20_000)
    criteria: list[dict] = Field(min_length=1, max_length=20)

    @field_validator("criteria")
    @classmethod
    def _check(cls, v: list[dict]) -> list[dict]:
        for c in v:
            t = c.get("type")
            if t in ("contains", "not_contains", "regex", "tool_used", "tool_not_used"):
                if not isinstance(c.get("value"), str) or not c["value"]:
                    raise ValueError(f"criterion '{t}' needs a non-empty string 'value'")
                if t == "regex":
                    try:
                        re.compile(c["value"])
                    except re.error as e:
                        raise ValueError(f"invalid regex: {e}") from e
            elif t == "max_steps":
                if not isinstance(c.get("value"), int) or c["value"] < 1:
                    raise ValueError("criterion 'max_steps' needs an integer 'value' >= 1")
            else:
                raise ValueError(f"unknown criterion type '{t}'")
        return v


class EvalCaseOut(ORM):
    id: int
    agent_id: int
    name: str
    input: str
    criteria: list


class EvalResultOut(ORM):
    case_id: int
    run_id: int | None
    passed: bool
    details: list
    latency_ms: float
    tokens: int


class EvalRunOut(ORM):
    id: int
    agent_id: int
    status: str
    total: int
    passed: int
    success_rate: float | None
    avg_latency_ms: float | None
    total_tokens: int
    created_at: datetime


class EvalRunDetail(EvalRunOut):
    results: list[EvalResultOut]
