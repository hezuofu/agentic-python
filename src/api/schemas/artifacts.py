from typing import Literal

from pydantic import BaseModel

ArtifactMediaType = Literal["text/plain", "application/json", "image/png", "image/jpeg"]


class ArtifactView(BaseModel):
    id: str
    run_id: str
    name: str
    media_type: ArtifactMediaType
    size: int


class FileView(ArtifactView):
    uri: str | None = None
    etag: str | None = None
