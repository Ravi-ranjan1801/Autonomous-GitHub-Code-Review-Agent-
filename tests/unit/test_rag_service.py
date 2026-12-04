import pytest

from services.rag_service import chunk_markdown, is_indexable_markdown


class TestMarkdownChunking:
    def test_chunks_long_content_with_overlap(self) -> None:
        content = "A" * 60 + "\n\n" + "B" * 60 + "\n\n" + "C" * 60

        chunks = chunk_markdown(content, chunk_size=80, overlap=20)

        assert len(chunks) > 1
        assert all(len(chunk) <= 80 for chunk in chunks)
        assert "".join(chunk for chunk in chunks).count("B") >= 60

    def test_empty_content_has_no_chunks(self) -> None:
        assert chunk_markdown(" \n ") == []

    @pytest.mark.parametrize(
        ("chunk_size", "overlap"),
        [(0, 0), (10, -1), (10, 10)],
    )
    def test_rejects_invalid_chunk_parameters(self, chunk_size: int, overlap: int) -> None:
        with pytest.raises(ValueError):
            chunk_markdown("text", chunk_size=chunk_size, overlap=overlap)


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("README.md", True),
        ("CLAUDE.md", True),
        ("docs/guide.md", True),
        ("docs/nested/design.MD", True),
        ("src/README.md", False),
        ("docs/guide.rst", False),
        ("CONTRIBUTING.md", False),
    ],
)
def test_is_indexable_markdown(path: str, expected: bool) -> None:
    assert is_indexable_markdown(path) is expected
