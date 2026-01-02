import re
from datetime import datetime
from typing import List, Dict, Optional
from utils.github_app import get_github_app
from config import settings


async def create_or_update_github_pr(
    repository: Dict,
    installation_id: int,
    change_event: Dict,
    doc_changes: List[Dict]
) -> Dict:
    """
    Creates or updates a GitHub Pull Request with the suggested documentation changes.
    """
    github_app = get_github_app()
    client = await github_app.get_github_client(installation_id)
    repo = client.get_repo(f"{repository['githubOwner']}/{repository['name']}")

    activity_id = str(change_event['_id'])

    # 1. Check if a PR already exists and is open
    existing_pr = None
    if change_event.get('pullRequestUrl'):
        pr_match = re.search(r'/pull/(\d+)$', change_event['pullRequestUrl'])
        if pr_match:
            pr_num = int(pr_match.group(1))
            try:
                pr = repo.get_pull(pr_num)
                if pr.state == 'open':
                    existing_pr = pr
            except Exception as e:
                print(f"Error fetching existing PR: {e}")

    # 2. Determine branch name
    branch_name = None
    if existing_pr:
        branch_name = existing_pr.head.ref
    else:
        timestamp = datetime.now().strftime("%Y-%m-%d-%H-%M-%S")
        branch_name = f"docs/ai-suggestions-{timestamp}"

        # Create new branch from default branch
        base_branch = repository.get('defaultBranch', 'main')
        try:
            sb = repo.get_branch(base_branch)
            repo.create_git_ref(
                ref=f"refs/heads/{branch_name}", sha=sb.commit.sha)
        except Exception as e:
            print(f"Error creating branch {branch_name}: {e}")
            # Fallback to main if defaultBranch is not set or fails
            if base_branch != 'main':
                sb = repo.get_branch('main')
                repo.create_git_ref(
                    ref=f"refs/heads/{branch_name}", sha=sb.commit.sha)
            else:
                raise e

    # 3. Create commits for each doc change
    for dc in doc_changes:
        content = dc.get('finalContent') or dc.get('suggestedContent')
        path = dc['filePath']
        summary = dc.get('diffSummary', '')
        truncated_summary = (
            summary[:200] + '...') if len(summary) > 200 else summary

        commit_message = f"docs: update {path} with AI suggestions\n\n{truncated_summary}"

        try:
            # Check if file exists in the branch to get its SHA for update
            file_obj = repo.get_contents(path, ref=branch_name)
            repo.update_file(
                path=path,
                message=commit_message,
                content=content,
                sha=file_obj.sha,
                branch=branch_name
            )
        except Exception:
            # File doesn't exist in the branch, create it
            repo.create_file(
                path=path,
                message=commit_message,
                content=content,
                branch=branch_name
            )

    # 4. Prepare PR body
    table_rows = "\n".join([
        f"| `{dc['filePath']}` | {dc.get('diffSummary', '')} |"
        for dc in doc_changes
    ])

    frontend_url = settings.frontend_url or "http://localhost:3000"
    diff_editor_url = f"{frontend_url}/diff/{activity_id}"

    commits_list = "\n".join([
        f"- [{c['sha'][:7]}](https://github.com/{repository['githubOwner']}/{repository['name']}/commit/{c['sha']}): {c['message']}"
        for c in change_event.get('commits', [])
    ])

    pr_body = f"""## AI-Generated Documentation Updates by FluentDocs

This PR contains documentation updates suggested by **FluentDocs** based on recent code changes in the following commits:
{commits_list}

### Updated Documentation
| File Path | Summary of Changes |
| :--- | :--- |
{table_rows}

---
### 💡 Review & Edit Suggestions
You can review these suggestions and make manual edits before merging by visiting the [FluentDocs Diff Editor]({diff_editor_url}).

Please review and merge if the suggestions are appropriate."""

    # 5. Create or update the PR
    if existing_pr:
        existing_pr.edit(body=pr_body)
        return {
            "prUrl": existing_pr.html_url,
            "prNumber": existing_pr.number,
            "branchName": branch_name
        }
    else:
        new_pr = repo.create_pull(
            title="Documentation updates from AI suggestions",
            body=pr_body,
            head=branch_name,
            base=change_event.get('branch', 'main')
        )
        return {
            "prUrl": new_pr.html_url,
            "prNumber": new_pr.number,
            "branchName": branch_name
        }
