import logging

from services.github import GitHubService
from services.rag_service import RAGService, is_indexable_markdown
from state.models import PRReviewState

logger = logging.getLogger(__name__)


def fetch_tree_node(state: PRReviewState) -> dict:
    """LangGraph node: fetch the full repository file tree at the PR head SHA.

    Runs once per PR review (before fan-out). Stores all blob paths in
    state.repo_tree so every parallel context_node can filter and select
    relevant files without making additional tree API calls.
    """
    try:
        github = GitHubService(token=state.github_token or None)
        full_repo = f"{state.owner}/{state.repo_name}"
        tree = github.fetch_repo_tree(full_repo, state.head_sha)
        try:
            rag = RAGService()
            if rag.enabled:
                documentation_paths = [path for path in tree if is_indexable_markdown(path)]
                documents: dict[str, str] = {}
                for path in documentation_paths:
                    content = github.fetch_file_content(full_repo, path, ref=state.head_sha)
                    if content.startswith("[Error"):
                        logger.warning("Skipping unavailable RAG document %s: %s", path, content)
                    else:
                        documents[path] = content
                rag.index_documents(full_repo, state.head_sha, documents)
        except Exception as exc:
            logger.warning("RAG document indexing failed for %s: %s", full_repo, exc)
        return {"repo_tree": tree}
    except Exception as exc:
        logger.error("fetch_tree_node failed: %s", exc)
        return {"repo_tree": []}
