import logging

from agents.context_selector import MAX_CONTEXT_FILES, run_context_selector
from prompts.dependency import DEPENDENCY_CONTEXT_TEMPLATE, NO_DEPENDENCIES_MESSAGE
from services.github import GitHubService
from services.rag_service import RAGService
from state.models import SingleFileState

logger = logging.getLogger(__name__)

_CONTENT_TRUNCATE = 600
_RAG_TOP_K = 5


def context_node(state: SingleFileState) -> dict:
    """LangGraph node: select and fetch relevant context files for a file diff.

    Replaces dependency_node. Uses the repo file tree (fetched once by
    fetch_tree_node) and a lightweight LLM to pick the files most relevant
    to this diff, then fetches their content from GitHub.
    """
    if not state.diff or not state.repo_tree:
        return {"dependency_context": ""}

    github: GitHubService | None = None
    full_repo = f"{state.owner}/{state.repo_name}"
    parts: list[str] = []

    try:
        github = GitHubService(token=state.github_token or None)
        selected_paths = run_context_selector(
            filename=state.filename,
            diff=state.diff,
            repo_tree=state.repo_tree,
        )

        for path in selected_paths[:MAX_CONTEXT_FILES]:
            content = github.fetch_file_content(full_repo, path, ref=state.head_sha)
            if not content.startswith("[Error"):
                parts.append(
                    DEPENDENCY_CONTEXT_TEMPLATE.format(
                        path=path,
                        content=content[:_CONTENT_TRUNCATE],
                    )
                )
    except Exception as exc:
        logger.error("Tree context selection failed for %s: %s", state.filename, exc)

    try:
        rag = RAGService()
        if rag.enabled:
            chunks = rag.search(
                repo_name=full_repo,
                head_sha=state.head_sha,
                query=f"Changed file: {state.filename}\nPatch:\n{state.diff}",
                top_k=_RAG_TOP_K,
            )
            if chunks:
                rag_context = "\n\n".join(f"### {chunk.path}\n{chunk.content}" for chunk in chunks)
                parts.append(f"### Relevant repository documentation\n{rag_context}")
    except Exception as exc:
        logger.warning("RAG context retrieval failed for %s: %s", state.filename, exc)

    return {"dependency_context": "\n\n".join(parts) if parts else NO_DEPENDENCIES_MESSAGE}
