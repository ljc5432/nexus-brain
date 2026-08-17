from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from nexus_core.storage.models import (
    ModelProfileModel,
    ModelProviderModel,
    ModelSettingsModel,
    utc_now,
)


class ModelProviderRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def list(self) -> list[ModelProviderModel]:
        statement = select(ModelProviderModel).order_by(ModelProviderModel.created_at.asc())
        return list(self.session.scalars(statement))

    def get(self, provider_id: str) -> ModelProviderModel | None:
        return self.session.get(ModelProviderModel, provider_id)

    def add(self, provider: ModelProviderModel) -> None:
        self.session.add(provider)

    def delete(self, provider: ModelProviderModel) -> None:
        self.session.delete(provider)


class ModelProfileRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def list(self, provider_id: str | None = None) -> list[ModelProfileModel]:
        statement = select(ModelProfileModel)
        if provider_id is not None:
            statement = statement.where(ModelProfileModel.provider_id == provider_id)
        statement = statement.order_by(ModelProfileModel.created_at.asc())
        return list(self.session.scalars(statement))

    def get(self, model_id: str) -> ModelProfileModel | None:
        return self.session.get(ModelProfileModel, model_id)

    def add(self, model: ModelProfileModel) -> None:
        self.session.add(model)

    def delete(self, model: ModelProfileModel) -> None:
        self.session.delete(model)

    def count_for_provider(self, provider_id: str) -> int:
        statement = (
            select(func.count())
            .select_from(ModelProfileModel)
            .where(ModelProfileModel.provider_id == provider_id)
        )
        return int(self.session.scalar(statement) or 0)


class ModelSettingsRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def state(self) -> ModelSettingsModel:
        state = self.session.get(ModelSettingsModel, 1)
        if state is None:
            state = ModelSettingsModel(
                id=1,
                default_generation_model_id=None,
                default_embedding_model_id=None,
                updated_at=utc_now(),
            )
            self.session.add(state)
            self.session.flush()
        return state
