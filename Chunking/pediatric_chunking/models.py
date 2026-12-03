"""Typed contracts. Input extensions remain in the unmodified source snapshot."""

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class InputModel(BaseModel):
    model_config = ConfigDict(strict=True, extra="allow")


class Block(InputModel):
    type: Literal["paragraph", "list", "table", "callout", "image", "document_link"]
    text: str | None = None
    img_text: str | None = None
    url: str | None = None
    linked_doc_id: str | None = None
    lead_in: str | None = None
    caption: str | None = None
    footnotes: list[str] = Field(default_factory=list)
    links: list[dict[str, str]] = Field(default_factory=list)
    image_id: str | None = None
    image_url: str | None = None
    alt_text: str | None = None
    text_description: str | None = None

    @model_validator(mode="after")
    def image_identity(self):
        if self.type != "image" and self.text is None:
            raise ValueError("non-image blocks require text")
        if self.type == "image" and (not self.image_id or not self.image_url):
            raise ValueError("image blocks require image_id and image_url")
        if self.type == "document_link" and (not self.url or not self.url.startswith(("https://", "http://"))):
            raise ValueError("document_link blocks require an HTTP(S) url")
        return self


class Section(InputModel):
    section_id: str = Field(min_length=1)
    order: int = Field(ge=0)
    level: int = Field(ge=1, le=6)
    heading: str
    heading_path: list[str] = Field(min_length=1)
    parent_section_id: str | None
    blocks: list[Block]


class Document(InputModel):
    record_type: Literal["document"]
    schema_version: Literal["1.0"]
    doc_id: str = Field(min_length=1)
    source_id: str = Field(min_length=1)
    publisher: str = Field(min_length=1)
    title: str = Field(min_length=1)
    canonical_url: str
    document_type: str
    language: str | None
    permission_status: str
    content_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    extraction_success: bool
    sections: list[Section]
    images: list[dict[str, Any]] = Field(default_factory=list)
    references: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def hierarchy(self):
        seen = {}
        for index, section in enumerate(self.sections):
            if section.order != index or section.section_id in seen:
                raise ValueError("sections require unique IDs and consecutive source order")
            if section.heading_path[0] != self.title:
                raise ValueError("heading_path must begin with document title")
            if section.parent_section_id is not None:
                parent = seen.get(section.parent_section_id)
                if parent is None or parent.level >= section.level:
                    raise ValueError("section parent must precede child at a shallower level")
                if section.heading_path[:-1] != parent.heading_path:
                    raise ValueError("heading_path does not match parent hierarchy")
            seen[section.section_id] = section
        if not self.canonical_url.startswith(("https://", "http://")):
            raise ValueError("canonical_url must be an HTTP(S) URL")
        return self


class SourceSpan(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    json_pointer: str
    char_start: int = Field(ge=0)
    char_end: int = Field(ge=0)
    role: Literal["body", "context", "overlap", "alias"] = "body"
    # Formatting between exact source substrings; never supplies source words.
    separator: Literal["", "\n", "\n\n"] | None = None

    @model_validator(mode="after")
    def ordered(self):
        if self.char_end <= self.char_start:
            raise ValueError("source spans must be nonempty and end-exclusive")
        return self


class Issue(BaseModel):
    severity: Literal["info", "warning", "error"]
    code: str
    message: str
    doc_id: str | None = None
    section_id: str | None = None
    json_pointer: str | None = None
    file: str | None = None
    line: int | None = None


class Chunk(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    record_type: Literal["chunk"] = "chunk"
    chunk_schema_version: str = "1.2"
    chunk_id: str
    doc_id: str
    document_version: str
    source_content_sha256: str
    chunker_version: str
    chunk_config_hash: str
    source_id: str
    publisher: str
    canonical_url: str
    document_title: str
    document_type: str
    language: str | None
    published_at: str | None = None
    published_at_on_page: str | None = None
    updated_at: str | None = None
    reaffirmed_at: str | None = None
    retrieved_at: str | None = None
    section_id: str
    section_key: str
    parent_section_id: str | None
    heading_path: list[str]
    chunk_index: int
    chunk_type: str
    previous_chunk_id: str | None = None
    next_chunk_id: str | None = None
    text: str
    embedding_text: str
    token_count: int = Field(gt=0)
    content_sha256: str
    source_spans: list[SourceSpan] = Field(min_length=1)
    table_rows: list[int] | None = None
    table_columns: list[int] | None = None
    table_group_id: str | None = None
    required_context_chunk_ids: list[str] = Field(default_factory=list)
    image_ids: list[str] = Field(default_factory=list)
    links: list[dict[str, str]] = Field(default_factory=list)
    page_start: int | None = None
    page_end: int | None = None
    permission_status: str
    registry_permission_status: str | None = None
    permission_evidence: str | None = None
    document_status: str
    jurisdiction: str | None = None
    age_group: str | None = None
    index_eligible: bool
    review_flags: list[str] = Field(default_factory=list)
    processing_notes: list[str] = Field(default_factory=list)


class ChunkingResult(BaseModel):
    chunks: list[Chunk] = Field(default_factory=list)
    issues: list[Issue] = Field(default_factory=list)
