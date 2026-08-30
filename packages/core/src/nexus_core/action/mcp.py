from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any, ClassVar, Protocol, Self, cast

from pydantic import BaseModel, ConfigDict, Field, create_model, model_validator

from nexus_core.action.contracts import ToolContract, ToolInvocationContext
from nexus_core.action.registry import ToolRegistry
from nexus_core.action.schemas import ToolIdempotencyMode, ToolRisk
from nexus_core.errors import ApiError

MCP_INVOKE = "mcp:invoke"
_NAME_RE = re.compile(r"[^A-Za-z0-9_.-]+")


class McpToolDefinition(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=160)
    description: str = Field(default="External MCP tool.", max_length=1200)
    input_schema: dict[str, Any] = Field(default_factory=dict)


class McpCallResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    content: list[dict[str, Any]] = Field(default_factory=list)
    structured_content: dict[str, Any] | None = None
    is_error: bool = False


class McpToolOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    server_id: str
    tool_name: str
    content: list[dict[str, Any]] = Field(default_factory=list)
    structured_content: dict[str, Any] | None = None
    is_error: bool = False


class McpClient(Protocol):
    async def call_tool(self, name: str, arguments: dict[str, object]) -> McpCallResult: ...


class _McpArgumentsBase(BaseModel):
    model_config = ConfigDict(extra="forbid")
    _schema: ClassVar[dict[str, Any]] = {}

    @model_validator(mode="after")
    def _validate_against_schema(self) -> Self:
        _validate_object(self.model_dump(mode="python", exclude_none=True), self._schema, path="$")
        return self


class _McpToolHandler:
    def __init__(self, *, client: McpClient, server_id: str, definition: McpToolDefinition) -> None:
        self.client = client
        self.server_id = server_id
        self.definition = definition

    async def invoke(self, payload: BaseModel, context: ToolInvocationContext) -> BaseModel:
        del context
        arguments = {
            str(key): value
            for key, value in payload.model_dump(mode="python", exclude_unset=True).items()
        }
        result = await self.client.call_tool(self.definition.name, arguments)
        if result.is_error:
            raise ApiError(
                code="MCP_TOOL_ERROR",
                message="The MCP tool returned an error result.",
                status_code=502,
                details={"server_id": self.server_id, "tool_name": self.definition.name},
            )
        return McpToolOutput(
            server_id=self.server_id,
            tool_name=self.definition.name,
            content=result.content,
            structured_content=result.structured_content,
            is_error=False,
        )


class McpAdapter:
    """Normalize MCP tool definitions into the same Nexus Registry/Policy execution path."""

    def __init__(self, *, server_id: str, client: McpClient) -> None:
        normalized = _normalize_name(server_id)
        if not normalized:
            raise ValueError("MCP server id must contain at least one safe character")
        self.server_id = normalized
        self.client = client

    def register_tools(
        self,
        registry: ToolRegistry,
        definitions: Sequence[McpToolDefinition],
    ) -> list[str]:
        registered: list[str] = []
        for definition in definitions:
            tool_segment = _normalize_name(definition.name)
            if not tool_segment:
                raise ApiError(
                    code="MCP_TOOL_SCHEMA_INVALID",
                    message="MCP tool name cannot be normalized safely.",
                    status_code=422,
                    details={"server_id": self.server_id, "tool_name": definition.name},
                )
            nexus_name = f"mcp.{self.server_id}.{tool_segment}"
            input_model = _input_model_for(nexus_name, definition.input_schema)
            registry.register(
                ToolContract(
                    name=nexus_name,
                    description=definition.description or f"MCP tool {definition.name}.",
                    input_model=input_model,
                    output_model=McpToolOutput,
                    risk=ToolRisk.EXTERNAL,
                    permissions=frozenset({MCP_INVOKE}),
                    timeout_seconds=60,
                    idempotency=ToolIdempotencyMode.NONE,
                    handler=_McpToolHandler(
                        client=self.client,
                        server_id=self.server_id,
                        definition=definition,
                    ),
                    source="mcp",
                    provider=self.server_id,
                )
            )
            registered.append(nexus_name)
        return registered


def _input_model_for(name: str, schema: Mapping[str, Any]) -> type[BaseModel]:
    raw_type = schema.get("type", "object")
    if raw_type != "object":
        raise ApiError(
            code="MCP_TOOL_SCHEMA_UNSUPPORTED",
            message="MCP tool input schema must be a JSON object.",
            status_code=422,
            details={"tool_name": name},
        )
    properties = schema.get("properties", {})
    if not isinstance(properties, Mapping):
        raise ApiError(
            code="MCP_TOOL_SCHEMA_INVALID",
            message="MCP tool properties must be a JSON object.",
            status_code=422,
            details={"tool_name": name},
        )
    required_raw = schema.get("required", [])
    if not isinstance(required_raw, Sequence) or isinstance(required_raw, (str, bytes)):
        raise ApiError(
            code="MCP_TOOL_SCHEMA_INVALID",
            message="MCP tool required must be a JSON array.",
            status_code=422,
            details={"tool_name": name},
        )
    required = {str(item) for item in required_raw}
    fields: dict[str, Any] = {}
    for key, subschema in properties.items():
        if not isinstance(key, str) or not isinstance(subschema, Mapping):
            raise ApiError(
                code="MCP_TOOL_SCHEMA_INVALID",
                message="MCP tool properties contain an invalid field definition.",
                status_code=422,
                details={"tool_name": name},
            )
        annotation = _annotation_for(subschema)
        if key in required:
            fields[key] = (annotation, _field_for(subschema, required=True))
        else:
            fields[key] = (annotation | None, _field_for(subschema, required=False))

    class_name = "McpInput_" + re.sub(r"[^A-Za-z0-9]", "_", name)
    model = cast(
        type[_McpArgumentsBase],
        create_model(class_name, __base__=_McpArgumentsBase, **fields),
    )
    model._schema = dict(schema)
    return model


def _annotation_for(schema: Mapping[str, Any]) -> Any:
    kind = schema.get("type")
    if kind == "string":
        return str
    if kind == "integer":
        return int
    if kind == "number":
        return float
    if kind == "boolean":
        return bool
    if kind == "array":
        return list[object]
    if kind == "object":
        return dict[str, object]
    if kind is None:
        return object
    raise ApiError(
        code="MCP_TOOL_SCHEMA_UNSUPPORTED",
        message="MCP tool schema contains an unsupported JSON type.",
        status_code=422,
        details={"type": str(kind)},
    )


def _field_for(schema: Mapping[str, Any], *, required: bool) -> Any:
    kwargs: dict[str, Any] = {}
    if isinstance(schema.get("description"), str):
        kwargs["description"] = schema["description"]
    if isinstance(schema.get("minLength"), int):
        kwargs["min_length"] = schema["minLength"]
    if isinstance(schema.get("maxLength"), int):
        kwargs["max_length"] = schema["maxLength"]
    if isinstance(schema.get("minimum"), (int, float)):
        kwargs["ge"] = schema["minimum"]
    if isinstance(schema.get("maximum"), (int, float)):
        kwargs["le"] = schema["maximum"]
    if isinstance(schema.get("pattern"), str):
        kwargs["pattern"] = schema["pattern"]
    if required:
        return Field(..., **kwargs)
    if "default" in schema:
        return Field(default=schema["default"], **kwargs)
    return Field(default=None, **kwargs)


def _validate_object(value: Mapping[str, Any], schema: Mapping[str, Any], *, path: str) -> None:
    properties = schema.get("properties", {})
    if not isinstance(properties, Mapping):
        raise ValueError(f"{path}: properties must be an object")
    required = schema.get("required", [])
    if isinstance(required, Sequence) and not isinstance(required, (str, bytes)):
        for key in required:
            if str(key) not in value:
                raise ValueError(f"{path}.{key}: required field is missing")
    unknown = sorted(set(value) - {str(key) for key in properties})
    if unknown:
        raise ValueError(f"{path}: undeclared fields are not allowed: {unknown}")
    for key, item in value.items():
        child = properties.get(key)
        if isinstance(child, Mapping):
            _validate_value(item, child, path=f"{path}.{key}")


def _validate_value(value: Any, schema: Mapping[str, Any], *, path: str) -> None:
    enum = schema.get("enum")
    if isinstance(enum, Sequence) and not isinstance(enum, (str, bytes)) and value not in enum:
        raise ValueError(f"{path}: value is outside the declared enum")
    kind = schema.get("type")
    if kind == "string" and not isinstance(value, str):
        raise ValueError(f"{path}: expected string")
    if kind == "integer" and (not isinstance(value, int) or isinstance(value, bool)):
        raise ValueError(f"{path}: expected integer")
    if kind == "number" and (not isinstance(value, (int, float)) or isinstance(value, bool)):
        raise ValueError(f"{path}: expected number")
    if kind == "boolean" and not isinstance(value, bool):
        raise ValueError(f"{path}: expected boolean")
    if kind == "object":
        if not isinstance(value, Mapping):
            raise ValueError(f"{path}: expected object")
        _validate_object(value, schema, path=path)
    if kind == "array":
        if not isinstance(value, list):
            raise ValueError(f"{path}: expected array")
        item_schema = schema.get("items")
        if isinstance(item_schema, Mapping):
            for index, item in enumerate(value):
                _validate_value(item, item_schema, path=f"{path}[{index}]")


def _normalize_name(value: str) -> str:
    return _NAME_RE.sub("_", value.strip()).strip("._-")[:80]
