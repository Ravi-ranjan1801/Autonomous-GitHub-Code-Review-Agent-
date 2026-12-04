import hashlib
import logging
from dataclasses import dataclass

import psycopg
from langchain_openai import OpenAIEmbeddings
from pgvector import Vector
from pgvector.psycopg import register_vector

from config.settings import settings

logger = logging.getLogger(__name__)

_DEFAULT_CHUNK_SIZE = 1200
_DEFAULT_CHUNK_OVERLAP = 180
_RRF_K = 60


@dataclass(frozen=True)
class RetrievedChunk:
    path: str
    content: str
    score: float


def is_indexable_markdown(path: str) -> bool:
    """Return whether a repository path is in the supported documentation set."""
    normalized = path.strip("/")
    lower_path = normalized.lower()
    return lower_path in {"readme.md", "claude.md"} or (lower_path.startswith("docs/") and lower_path.endswith(".md"))


def chunk_markdown(
    content: str,
    chunk_size: int = _DEFAULT_CHUNK_SIZE,
    overlap: int = _DEFAULT_CHUNK_OVERLAP,
) -> list[str]:
    """Split Markdown into bounded, overlapping character chunks."""
    if chunk_size < 1:
        raise ValueError("chunk_size must be positive")
    if overlap < 0 or overlap >= chunk_size:
        raise ValueError("overlap must be non-negative and smaller than chunk_size")

    text = content.strip()
    if not text:
        return []

    chunks: list[str] = []
    start = 0
    while start < len(text):
        end = min(start + chunk_size, len(text))
        if end < len(text):
            boundary = max(
                text.rfind("\n\n", start + chunk_size // 2, end),
                text.rfind("\n", start + chunk_size // 2, end),
                text.rfind(" ", start + chunk_size // 2, end),
            )
            if boundary > start:
                end = boundary

        chunk = text[start:end].strip()
        if chunk:
            chunks.append(chunk)
        if end == len(text):
            break
        start = max(start + 1, end - overlap)

    return chunks


class RAGService:
    """Indexes repository Markdown and retrieves relevant chunks with hybrid search."""

    def __init__(
        self,
        database_url: str | None = None,
        embedding_api_key: str | None = None,
        embedding_base_url: str | None = None,
        embedding_model: str | None = None,
    ) -> None:
        self._database_url = database_url if database_url is not None else settings.rag_database_url
        api_key = embedding_api_key or settings.rag_embedding_api_key or settings.litellm_api_key
        base_url = embedding_base_url or settings.rag_embedding_base_url or settings.litellm_api_base
        model = embedding_model or settings.rag_embedding_model
        self._embedding_model_name = model
        self._enabled = bool(self._database_url and api_key)
        self._embeddings = (
            OpenAIEmbeddings(
                model=model,
                api_key=api_key,
                base_url=base_url or None,
            )
            if self._enabled
            else None
        )

    @property
    def enabled(self) -> bool:
        return self._enabled

    def index_documents(self, repo_name: str, head_sha: str, documents: dict[str, str]) -> None:
        """Upsert changed document chunks and remove stale chunks for this snapshot."""
        self._require_enabled()
        self._ensure_schema()

        desired: dict[tuple[str, int], tuple[str, str]] = {}
        for path, content in documents.items():
            if not is_indexable_markdown(path):
                continue
            for chunk_index, chunk in enumerate(chunk_markdown(content)):
                digest = hashlib.sha256(f"{self._embedding_model_name}\0{chunk}".encode()).hexdigest()
                desired[(path, chunk_index)] = (chunk, digest)

        with self._connect() as conn, conn.cursor() as cursor:
            cursor.execute(
                """
                SELECT path, chunk_index, content_hash
                FROM repository_markdown_chunks
                WHERE repo_name = %s AND head_sha = %s
                """,
                (repo_name, head_sha),
            )
            existing = {(path, chunk_index): content_hash for path, chunk_index, content_hash in cursor.fetchall()}

            stale = set(existing) - set(desired)
            for path, chunk_index in stale:
                cursor.execute(
                    """
                    DELETE FROM repository_markdown_chunks
                    WHERE repo_name = %s AND head_sha = %s AND path = %s AND chunk_index = %s
                    """,
                    (repo_name, head_sha, path, chunk_index),
                )

            changed = [
                (path, chunk_index, chunk, digest)
                for (path, chunk_index), (chunk, digest) in desired.items()
                if existing.get((path, chunk_index)) != digest
            ]
            if not changed:
                return

            vectors = self._embedding_model().embed_documents([item[2] for item in changed])
            for (path, chunk_index, chunk, digest), vector in zip(changed, vectors, strict=True):
                cursor.execute(
                    """
                    INSERT INTO repository_markdown_chunks
                        (repo_name, head_sha, path, chunk_index, content, content_hash, embedding, search_vector)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, to_tsvector('english', %s))
                    ON CONFLICT (repo_name, head_sha, path, chunk_index)
                    DO UPDATE SET
                        content = EXCLUDED.content,
                        content_hash = EXCLUDED.content_hash,
                        embedding = EXCLUDED.embedding,
                        search_vector = EXCLUDED.search_vector
                    """,
                    (
                        repo_name,
                        head_sha,
                        path,
                        chunk_index,
                        chunk,
                        digest,
                        Vector(vector),
                        chunk,
                    ),
                )
        logger.info("Indexed %d Markdown chunks for %s@%s", len(changed), repo_name, head_sha[:7])

    def search(
        self,
        repo_name: str,
        head_sha: str,
        query: str,
        top_k: int = 5,
    ) -> list[RetrievedChunk]:
        """Retrieve chunks using reciprocal-rank fusion of vector and text search."""
        self._require_enabled()
        if top_k < 1:
            raise ValueError("top_k must be positive")

        query_vector = Vector(self._embedding_model().embed_query(query))
        self._ensure_schema()
        with self._connect() as conn, conn.cursor() as cursor:
            cursor.execute(
                """
                WITH query_data AS (
                    SELECT %s::vector AS embedding, plainto_tsquery('english', %s) AS terms
                ),
                vector_matches AS (
                    SELECT d.id, row_number() OVER (ORDER BY d.embedding <=> q.embedding, d.id) AS rank
                    FROM repository_markdown_chunks AS d
                    CROSS JOIN query_data AS q
                    WHERE d.repo_name = %s AND d.head_sha = %s
                    ORDER BY d.embedding <=> q.embedding, d.id
                    LIMIT %s
                ),
                text_matches AS (
                    SELECT d.id, row_number() OVER (
                        ORDER BY ts_rank_cd(d.search_vector, q.terms) DESC, d.id
                    ) AS rank
                    FROM repository_markdown_chunks AS d
                    CROSS JOIN query_data AS q
                    WHERE d.repo_name = %s
                      AND d.head_sha = %s
                      AND d.search_vector @@ q.terms
                    ORDER BY ts_rank_cd(d.search_vector, q.terms) DESC, d.id
                    LIMIT %s
                ),
                fused AS (
                    SELECT id, 1.0 / (%s + rank) AS score FROM vector_matches
                    UNION ALL
                    SELECT id, 1.0 / (%s + rank) AS score FROM text_matches
                )
                SELECT d.path, d.content, SUM(f.score) AS score
                FROM fused AS f
                JOIN repository_markdown_chunks AS d ON d.id = f.id
                GROUP BY d.id, d.path, d.content
                ORDER BY score DESC, d.path, d.id
                LIMIT %s
                """,
                (
                    query_vector,
                    query,
                    repo_name,
                    head_sha,
                    top_k,
                    repo_name,
                    head_sha,
                    top_k,
                    _RRF_K,
                    _RRF_K,
                    top_k,
                ),
            )
            return [
                RetrievedChunk(path=path, content=content, score=float(score))
                for path, content, score in cursor.fetchall()
            ]

    def _ensure_schema(self) -> None:
        with psycopg.connect(self._database_url) as conn, conn.cursor() as cursor:
            cursor.execute("CREATE EXTENSION IF NOT EXISTS vector")
            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS repository_markdown_chunks (
                    id BIGSERIAL PRIMARY KEY,
                    repo_name TEXT NOT NULL,
                    head_sha TEXT NOT NULL,
                    path TEXT NOT NULL,
                    chunk_index INTEGER NOT NULL,
                    content TEXT NOT NULL,
                    content_hash TEXT NOT NULL,
                    embedding vector NOT NULL,
                    search_vector tsvector NOT NULL,
                    UNIQUE (repo_name, head_sha, path, chunk_index)
                )
                """
            )
            cursor.execute(
                """
                CREATE INDEX IF NOT EXISTS repository_markdown_chunks_embedding_idx
                ON repository_markdown_chunks USING hnsw (embedding vector_cosine_ops)
                """
            )
            cursor.execute(
                """
                CREATE INDEX IF NOT EXISTS repository_markdown_chunks_search_idx
                ON repository_markdown_chunks USING gin (search_vector)
                """
            )

    def _connect(self) -> psycopg.Connection:
        conn = psycopg.connect(self._database_url)
        register_vector(conn)
        return conn

    def _embedding_model(self) -> OpenAIEmbeddings:
        if self._embeddings is None:
            raise RuntimeError("RAG is disabled: configure RAG_DATABASE_URL and an embedding API key")
        return self._embeddings

    def _require_enabled(self) -> None:
        if not self._enabled:
            raise RuntimeError("RAG is disabled: configure RAG_DATABASE_URL and an embedding API key")
