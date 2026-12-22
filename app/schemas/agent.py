from pydantic import BaseModel, ConfigDict, Field


class AgentChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    message: str = Field(min_length=1, max_length=4_000)
    session_key: str = Field(default="default", min_length=1, max_length=255)


class AgentSourceRef(BaseModel):
    model_config = ConfigDict(extra="ignore")
    title: str
    url: str
    source_name: str | None = None
    published_at: str | None = None
    category: str | None = None


class AgentChatResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    content: str
    conversation_id: str | None = None
    tool_calls: list[dict[str, object]] = Field(default_factory=list)
    sources: list[AgentSourceRef] = Field(default_factory=list)


class AgentConversationSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    session_key: str
    title: str
    message_count: int
    created_at: str | None = None
    updated_at: str | None = None


class AgentChatMessageView(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    role: str
    content: str
    tool_calls: list[dict[str, object]] = Field(default_factory=list)
    sources: list[AgentSourceRef] = Field(default_factory=list)
    created_at: str | None = None


class AgentConversationDetail(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    session_key: str
    title: str
    messages: list[AgentChatMessageView] = Field(default_factory=list)
    created_at: str | None = None
    updated_at: str | None = None
