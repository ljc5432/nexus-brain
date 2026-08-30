from __future__ import annotations

from dataclasses import dataclass

from langchain_core.runnables import RunnableConfig

ACTION_GRAPH_NAMESPACE = "action"
ACTION_GRAPH_RECURSION_DEPTH = 1
ACTION_GRAPH_RECURSION_LIMIT = 64


@dataclass(frozen=True, slots=True)
class ActionCheckpointIdentity:
    run_id: str

    @property
    def thread_id(self) -> str:
        return f"{ACTION_GRAPH_NAMESPACE}:{self.run_id}"


def checkpoint_config(run_id: str) -> RunnableConfig:
    identity = ActionCheckpointIdentity(run_id=run_id)
    config: RunnableConfig = {
        "configurable": {"thread_id": identity.thread_id},
        "recursion_limit": ACTION_GRAPH_RECURSION_LIMIT,
    }
    return config
