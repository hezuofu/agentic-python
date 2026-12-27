from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from .artifacts import FileView

KnowledgeDocumentSource = Literal["created", "upload", "link", "artifact"]


class KnowledgeFolderView(BaseModel):
    id: str
    parent_id: str | None
    name: str
    document_count: int = 0
    created_at: str


class KnowledgeDocumentView(BaseModel):
    id: str
    folder_id: str | None
    name: str
    media_type: str
    size: int
    uri: str | None
    etag: str | None = None
    source: KnowledgeDocumentSource
    url: str | None
    favorite: bool
    created_at: str
    updated_at: str
    opened_at: str


class KnowledgeDocumentDetail(KnowledgeDocumentView):
    text: str


class KnowledgeTaskGroup(BaseModel):
    key: str
    run_id: str
    session_id: str | None
    title: str
    artifacts: list[FileView]


class KnowledgeFolderCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    name: str = Field(min_length=1, max_length=100)
    parent_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")


class KnowledgeFolderUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    name: str | None = Field(default=None, min_length=1, max_length=100)
    parent_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")


class KnowledgeDocumentCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    name: str = Field(min_length=1, max_length=200)
    content: str = Field(default="", max_length=200_000)
    folder_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")


class KnowledgeDocumentUpload(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    name: str = Field(min_length=1, max_length=200)
    content_base64: str = Field(min_length=1, max_length=4_000_000)
    folder_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")


class KnowledgeLinkCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    url: str = Field(min_length=1, max_length=2000)
    name: str | None = Field(default=None, min_length=1, max_length=200)
    folder_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")


class KnowledgeDocumentUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    name: str | None = Field(default=None, min_length=1, max_length=200)
    folder_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")
    favorite: bool | None = None


class KnowledgeDocumentContent(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    content: str = Field(default="", max_length=200_000)


class KnowledgeArtifactSave(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    folder_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")
