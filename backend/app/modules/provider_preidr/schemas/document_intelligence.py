from pydantic import BaseModel, ConfigDict, Field, model_validator

from backend.app.modules.provider_preidr.services.A09_document_intelligence.retrieval_scope import (
    validate_retrieval_scope,
)


class RAGQuestionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: str = Field(min_length=1, max_length=2000)
    limit: int = Field(default=2, ge=1, le=10)
    document_id: str | None = None
    dispute_id: str | None = None

    @model_validator(mode="after")
    def validate_scope(self):
        self.document_id, self.dispute_id = validate_retrieval_scope(
            self.document_id,
            self.dispute_id,
        )
        return self
