"""
Analyzes code changes and generates summaries using LLM AI models
"""

from typing import List, Dict, TypedDict
from utils.local_embedding_service import generate_embeddings
from utils.file_history_tracker import track_file_history, determine_file_change_type
from utils.github_app import get_github_app
from utils.llm_provider import call_llm, LLMProviderError


class CodeChange:
    def __init__(self, file_path: str, change_type: str, patch: str = ""):
        self.file_path = file_path
        self.change_type = change_type  # added, modified, removed
        self.patch = patch


class AnalysisResult(TypedDict):
    summary: str
    diff_context: str
    embedding: List[float]
    changedFiles: List[str]


async def fetch_commit_diff(
    owner: str,
    repo: str,
    sha: str,
    installation_id: int
) -> Dict:
    """Fetch the diff/patch for a specific commit from GitHub"""
    github_app = get_github_app()
    g = await github_app.get_github_client(installation_id)

    try:
        repository = g.get_repo(f"{owner}/{repo}")
        commit = repository.get_commit(sha)

        return {
            'files': [
                {
                    'filename': f.filename,
                    'patch': f.patch,
                    'status': f.status
                }
                for f in commit.files
            ]
        }
    except Exception as e:
        print(f"Error fetching commit diff for {sha}: {e}")
        raise


async def generate_code_change_summary_with_diffs(
    commits: List[Dict],
    code_changes: List[CodeChange],
    api_key: str
) -> str:
    """
    Generate a summary of code changes using LLM AI with fallback support.

    Args:
        commits: List of commit information dictionaries
        code_changes: List of CodeChange objects with actual diffs
        api_key: The user's API key

    Returns:
        Summary string describing the changes
    """
    commit_context = "\n".join(
        f"Commit {i + 1}: {commit['message']}"
        for i, commit in enumerate(commits)
    )

    # Build diff context
    diff_context_parts = []
    for change in code_changes:
        if change.patch:
            diff_text = f"File: {change.file_path} ({change.change_type})\nDiff:\n{change.patch}"
            diff_context_parts.append(diff_text)

    diff_context = "\n\n---\n\n".join(
        diff_context_parts) if diff_context_parts else ""

    # List files without patches
    files_without_patches = ", ".join(
        f"{change.file_path} ({change.change_type})"
        for change in code_changes
        if not change.patch
    )

    prompt = f"""You are analyzing code changes in a repository. Based on the commit messages and actual code diffs below, provide a concise technical summary that describes:
1. What functionality was added, modified, or removed
2. What concepts, APIs, or features are affected

Commit Messages:
{commit_context}

Code Diffs:
{diff_context or "No diff content available"}

{f"Other changed files (no diff available): {files_without_patches}" if files_without_patches else ""}

Please produce a focused technical summary with the following structure and constraints:
- Start with one concise sentence that clearly states the primary functional impact of the changes.
- Follow with 4-7 additional sentences (total 5-8 sentences) that elaborate on the impact, affected components, and why documentation should be updated.
- In those sentences explicitly mention specific code elements observed in the diffs (file paths, function or class names, method signatures, API names, constants) where applicable.
- To improve downstream vector search/embedding recall, repeat each important identifier or concept at least twice across the summary using slightly different phrasing (for example: "The change updates Foo.bar() in src/foo.py — Foo.bar() now returns X.").
- Provide a final single-line, comma-separated "Key terms:" list of the most important identifiers and phrases extracted from the diffs (file names, function names, classes, APIs).
- Keep the content factual, refrain from speculation, and avoid including code snippets or full diffs.

This summary will be used to find related documentation that may need updating, so focus on naming and repeating the concrete code changes seen in the diffs."""

    result = await call_llm(prompt, api_key)
    print(result)
    return result


def generate_fallback_summary(commits: List[Dict], code_changes: List[CodeChange]) -> str:
    """
    Generate a basic summary without LLM when all AI providers are unavailable.

    Args:
        commits: List of commit information dictionaries
        code_changes: List of CodeChange objects

    Returns:
        A simple summary based on file statistics
    """
    change_counts = {"added": 0, "modified": 0, "removed": 0}
    for change in code_changes:
        change_counts[change.change_type] = change_counts.get(
            change.change_type, 0) + 1

    parts = [f"{len(commits)} commit(s)"]
    for change_type in ["added", "modified", "removed"]:
        if change_counts[change_type] > 0:
            parts.append(f"{change_counts[change_type]} {change_type}")

    summary_parts = [f"Code changes detected: {', '.join(parts)}."]

    # Add commit messages as context
    if commits:
        messages = [c.get('message', '').split('\n')[0]
                    for c in commits if c.get('message')]
        if messages:
            summary_parts.append(f"Commits: {'; '.join(messages[:3])}")

    return " ".join(summary_parts)


async def analyze_code_changes_with_diffs(options: Dict) -> AnalysisResult:
    """
    Main function: Analyzes code changes by fetching diffs and generating embeddings
    """
    owner = options['owner']
    repo = options['repo']
    installation_id = options['installation_id']
    commits = options['commits']
    api_key = options['api_key']

    # Track file history and get file states with patches array
    file_states = track_file_history(commits)

    # Supply file patch
    for commit in commits:
        try:
            commit_data = await fetch_commit_diff(
                owner,
                repo,
                commit['sha'],
                installation_id
            )

            for file in commit_data['files']:
                state = file_states.get(file['filename'])
                if state and file.get('patch'):
                    state.patches.append(file['patch'])
        except Exception as error:
            print(f"Failed to fetch diff for commit {commit['sha']}: {error}")

    code_changes: List[CodeChange] = []
    included_files: List[str] = []
    excluded_count = 0

    for file_path, state in file_states.items():
        change_type = determine_file_change_type(state)

        if change_type is None:
            excluded_count += 1
            continue

        included_files.append(file_path)
        code_changes.append(CodeChange(
            file_path=file_path,
            change_type=change_type,
            patch="\n\n".join(state.patches)
        ))

    # Build diff context for the update generator
    diff_context_parts = []
    for change in code_changes:
        if change.patch:
            diff_text = f"File: {change.file_path} ({change.change_type})\nDiff:\n{change.patch}"
            diff_context_parts.append(diff_text)

    diff_context = "\n\n---\n\n".join(
        diff_context_parts) if diff_context_parts else ""

    removed_count = len([f for f in included_files if any(
        c.file_path == f and c.change_type == "removed"
        for c in code_changes
    )])

    print(
        f"Analyzing {len(code_changes)} files ({removed_count} removed, excluded {excluded_count} added-then-removed files)"
    )

    summary = await generate_code_change_summary_with_diffs(commits, code_changes, api_key)
    embedding_batch = generate_embeddings([summary])
    embedding = embedding_batch[0]

    return {
        'summary': summary,
        'diff_context': diff_context,
        'embedding': embedding,
        'changedFiles': included_files,
    }
