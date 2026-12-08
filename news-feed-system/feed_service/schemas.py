from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, HttpUrl, StringConstraints, field_validator

DEFAULT_IMAGE_URL = "/assets/default-news.png"


class PostSummary(BaseModel):
    id: UUID
    headline: str
    image_url: HttpUrl | Literal["/assets/default-news.png"] = DEFAULT_IMAGE_URL
    image_attribution: str | None
    owner_id: UUID
    owner_name: str
    published_at: AwareDatetime


class FeedCard(PostSummary):
    is_owner: bool


class FeedPage(BaseModel):
    items: list[FeedCard]
    next_cursor: str | None


class NewsSource(BaseModel):
    title: str
    url: HttpUrl
    source_type: Literal["article", "youtube"]
    published_at: AwareDatetime | None
    publisher: str | None


class Comment(BaseModel):
    id: UUID
    parent_id: UUID | None
    author_id: UUID | None
    author_name: str
    body: str
    created_at: AwareDatetime
    deleted: bool
    has_replies: bool


class CommentPage(BaseModel):
    items: list[Comment]
    next_cursor: str | None


class CommentCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    body: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]
    parent_id: UUID | None = None

    @field_validator("body")
    @classmethod
    def no_null_characters(cls, value: str) -> str:
        if "\x00" in value:
            raise ValueError("Comment contains an unsupported character")
        return value


class ArticleContent(PostSummary):
    body_markdown: str
    sources: list[NewsSource]


class NewsDetail(ArticleContent):
    is_owner: bool
    comments: list[Comment]
    next_comments_cursor: str | None
