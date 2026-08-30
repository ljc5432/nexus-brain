from __future__ import annotations

from pydantic import BaseModel, ValidationError

from nexus_core.action.contracts import ToolContract
from nexus_core.action.schemas import ToolDescriptorRead
from nexus_core.errors import ApiError


class ToolRegistry:
    """Authoritative allow-list for every executable Nexus tool."""

    def __init__(self) -> None:
        self._tools: dict[str, ToolContract] = {}

    def register(self, contract: ToolContract) -> None:
        if contract.name in self._tools:
            raise ValueError(f"Tool already registered: {contract.name}")
        if not contract.name or contract.name.strip() != contract.name:
            raise ValueError("Tool names must be non-empty and normalized")
        if contract.timeout_seconds < 1 or contract.timeout_seconds > 600:
            raise ValueError("Tool timeout must be between 1 and 600 seconds")
        self._tools[contract.name] = contract

    def require(self, name: str) -> ToolContract:
        contract = self._tools.get(name)
        if contract is None:
            raise ApiError(
                code="TOOL_NOT_REGISTERED",
                message="The requested tool is not registered.",
                status_code=404,
                details={"tool_name": name},
            )
        return contract

    def list_descriptors(self) -> list[ToolDescriptorRead]:
        return [self._descriptor(self._tools[name]) for name in sorted(self._tools)]

    def validate_input(self, name: str, payload: dict[str, object]) -> BaseModel:
        contract = self.require(name)
        unknown = sorted(set(payload) - set(contract.input_model.model_fields))
        if unknown:
            raise ApiError(
                code="TOOL_ARGUMENTS_INVALID",
                message="Tool arguments contain fields outside the registered input schema.",
                status_code=422,
                details={"tool_name": name, "unknown_fields": unknown},
            )
        try:
            return contract.input_model.model_validate(payload)
        except ValidationError as error:
            raise ApiError(
                code="TOOL_ARGUMENTS_INVALID",
                message="Tool arguments do not match the registered input schema.",
                status_code=422,
                details={
                    "tool_name": name,
                    "errors": [
                        {
                            "type": item["type"],
                            "loc": list(item["loc"]),
                            "msg": item["msg"],
                        }
                        for item in error.errors(include_url=False, include_input=False)
                    ],
                },
            ) from error

    def validate_output(self, name: str, payload: BaseModel | dict[str, object]) -> BaseModel:
        contract = self.require(name)
        try:
            if isinstance(payload, BaseModel):
                return contract.output_model.model_validate(payload.model_dump(mode="python"))
            return contract.output_model.model_validate(payload)
        except ValidationError as error:
            raise ApiError(
                code="TOOL_OUTPUT_INVALID",
                message="Tool output violated the registered output schema.",
                status_code=500,
                details={"tool_name": name},
            ) from error

    @staticmethod
    def _descriptor(contract: ToolContract) -> ToolDescriptorRead:
        return ToolDescriptorRead(
            name=contract.name,
            source="mcp" if contract.source == "mcp" else "builtin",
            provider=contract.provider,
            description=contract.description,
            risk=contract.risk,
            permissions=sorted(contract.permissions),
            timeout_seconds=contract.timeout_seconds,
            idempotency=contract.idempotency,
            input_schema=contract.input_model.model_json_schema(),
            output_schema=contract.output_model.model_json_schema(),
        )
