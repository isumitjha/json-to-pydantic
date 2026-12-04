from typing import Any

from pydantic import BaseModel, RootModel


class Author(BaseModel):
    name: str
    url: str


class Author2(BaseModel):
    name: str
    url: str | None


class Comment(BaseModel):
    author: Author2
    body: str
    edited: bool | None = None


class Metadata(BaseModel):
    views: int
    featured: bool | None = None


class ModelItem(BaseModel):
    id: int
    title: str
    author: Author
    comments: list[Comment]
    score: float
    metadata: Metadata
    attachments: list[Any]
    deleted_at: Any
    categories: list[int | str]
    pinned: bool | None = None


class Model(RootModel):
    root: list[ModelItem]
