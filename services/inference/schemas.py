from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class Candidate(Strict):
    value: str = Field(min_length=1, max_length=128)
    context: str = Field(min_length=1, max_length=8192)


class Document(Strict):
    text: str = Field(min_length=1, max_length=16384)
    candidates: list[Candidate] = Field(max_length=32)

    @model_validator(mode="after")
    def bound(self):
        if any(c.value not in c.context or c.context not in self.text for c in self.candidates):
            raise ValueError("Invalid candidate")
        return self


class Preparation(Strict):
    documents: list[Document] = Field(min_length=1, max_length=4)

    @model_validator(mode="after")
    def budget(self):
        if sum(len(doc.candidates) for doc in self.documents) > 48:
            raise ValueError("Too many candidates")
        return self


class Message(Strict):
    role: Literal["system", "user", "assistant"]
    content: str = Field(min_length=1, max_length=131072)


class Chat(Strict):
    model: str
    messages: list[Message] = Field(min_length=1, max_length=8)
    stream: Literal[False] = False


class Template(Strict):
    enable_thinking: Literal[False] = False


class Schema(Strict):
    name: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,64}$")
    definition: dict = Field(alias="schema")
    strict: bool | None = None


class Format(Strict):
    type: Literal["json_schema"]
    json_schema: Schema


class Completion(Chat):
    temperature: float = Field(default=0, ge=0, le=1)
    max_tokens: int = Field(default=1500, ge=1, le=4096)
    chat_template_kwargs: Template = Field(default_factory=Template)
    response_format: Format | None = None

    def ollama(self):
        schema = self.response_format.json_schema if self.response_format else None
        demo = schema and schema.name == "dossier_evidence"
        return NativeChat(
            model=self.model,
            messages=self.messages,
            format=schema.definition if schema else None,
            options=Options(
                temperature=self.temperature,
                num_predict=min(1200, self.max_tokens) if demo else self.max_tokens,
                num_ctx=8192 if demo else 16384,
            ),
        )


class Options(Strict):
    seed: int = Field(default=42, ge=0, lt=2**31)
    temperature: float = Field(default=0, ge=0, le=1)
    num_ctx: int = Field(default=8192, ge=1024, le=16384)
    num_predict: int = Field(default=1200, ge=1, le=4096)


class NativeChat(Chat):
    think: Literal[False] = False
    options: Options = Field(default_factory=Options)
    format: dict | None = None
    keep_alive: Literal["30m"] | None = None
