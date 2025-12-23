"""
Tracks file history across multiple commits to determine final state
"""

from typing import List, Dict, Optional


class FileState:
    def __init__(self, initial_action: str, was_removed: bool = False):
        self.initial_action = initial_action  # "added", "modified", "removed"
        self.was_removed = was_removed
        self.patches: List[str] = []


def track_file_history(commits: List[Dict]) -> Dict[str, FileState]:
    """
    Track file history across commits to determine final state.
    Returns a dictionary mapping file paths to their state.
    """
    file_states: Dict[str, FileState] = {}

    for commit in commits:
        for file in commit.get('added', []):
            if file not in file_states:
                file_states[file] = FileState(
                    initial_action="added", was_removed=False)
            else:
                # File is being added back after being removed
                file_states[file].was_removed = False

        for file in commit.get('modified', []):
            if file not in file_states:
                file_states[file] = FileState(
                    initial_action="modified", was_removed=False)

        for file in commit.get('removed', []):
            if file in file_states:
                file_states[file].was_removed = True
            else:
                # File was removed without being added/modified in this push
                file_states[file] = FileState(
                    initial_action="removed", was_removed=True)

    return file_states


def determine_file_change_type(state: FileState) -> Optional[str]:
    """Determines the final change type for a file based on its history across commits"""
    if state.initial_action == "added" and state.was_removed:
        return None  # Skip files that were added then removed

    if state.was_removed:
        return "removed"

    if state.initial_action == "added":
        return "added"

    return "modified"


def get_file_history_final_state(commits: List[Dict]) -> Dict[str, List[str]]:
    """
    Get the final state of file changes across all commits.
    Excludes files that were added then removed.
    """
    file_states = track_file_history(commits)

    files_added: List[str] = []
    files_modified: List[str] = []
    files_removed: List[str] = []

    for file, state in file_states.items():
        change_type = determine_file_change_type(state)

        if change_type is None:
            continue

        if change_type == "added":
            files_added.append(file)
        elif change_type == "modified":
            files_modified.append(file)
        elif change_type == "removed":
            files_removed.append(file)

    return {
        'filesAdded': files_added,
        'filesModified': files_modified,
        'filesRemoved': files_removed,
    }
