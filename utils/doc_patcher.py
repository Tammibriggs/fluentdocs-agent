import re
from difflib import SequenceMatcher
from typing import List, Tuple, Optional, TypedDict

# Constants
MIN_MATCH_SCORE = 0.9


class PatchBlock(TypedDict):
    search: str
    replace: str


class PatchResult(TypedDict):
    status: str  # 'success', 'ambiguous', 'overlap', 'not_found'
    message: str
    updatedContent: Optional[str] = None


def normalizeText(text: str) -> str:
    """Standardizes line endings and strips trailing whitespace from each line."""
    return "\n".join(line.rstrip() for line in text.strip().splitlines())


def get_fuzzy_ratio(text1: str, text2: str) -> float:
    """Returns the fuzzy match ratio between two strings."""
    return SequenceMatcher(None, text1, text2).ratio()


def findExactMatches(document: str, searchBlock: str) -> List[Tuple[int, int]]:
    """
    Performs an exact match search that is whitespace-insensitive.
    Returns a list of (start, end) tuples.
    """
    # Normalize the search block to create a flexible regex pattern
    lines = [re.escape(line.strip())
             for line in searchBlock.strip().splitlines() if line.strip()]
    if not lines:
        return []

    # Create a pattern that allows for variable whitespace/newlines between lines
    pattern = r'\s*'.join(lines)
    matches = []
    for m in re.finditer(pattern, document, re.MULTILINE):
        matches.append((m.start(), m.end()))
    return matches


def findFuzzyMatches(document: str, searchBlock: str, threshold: float = MIN_MATCH_SCORE) -> List[Tuple[int, int, float]]:
    """Finds occurrences using a sliding window fuzzy match."""
    normSearch = normalizeText(searchBlock)
    searchLen = len(normSearch)
    docLen = len(document)
    matches = []

    # Use a sliding window to find the best fuzzy matches
    step = max(1, searchLen // 4)
    for i in range(0, docLen - searchLen + 1, step):
        window = document[i: i + searchLen]
        score = get_fuzzy_ratio(normSearch, normalizeText(window))

        if score >= threshold:
            # Refine to find local maximum
            bestScore, bestIdx = score, i
            for offset in range(-step, step):
                idx = i + offset
                if 0 <= idx <= docLen - searchLen:
                    s = get_fuzzy_ratio(normSearch, normalizeText(
                        document[idx: idx + searchLen]))
                    if s > bestScore:
                        bestScore, bestIdx = s, idx

            if not matches or bestIdx > matches[-1][1]:
                matches.append((bestIdx, bestIdx + searchLen, bestScore))

    return matches


def applyDocumentationPatches(content: str, patches: List[PatchBlock]) -> PatchResult:
    """
    Applies patches by trying exact match first, then falling back to fuzzy.
    Validates for ambiguity and overlaps.
    """
    appliedPatches = []

    for patch in patches:
        # 1. Try Exact Match (Normalized)
        matches = findExactMatches(content, patch['search'])
        matchType = "exact"

        # # 2. Fallback to Fuzzy Match
        # if not matches:
        #     fuzzyMatches = findFuzzyMatches(content, patch['search'])
        #     matches = [(m[0], m[1]) for m in fuzzyMatches]
        #     matchType = "fuzzy"

        if not matches:
            return {"status": "not_found", "message": f"No match found for block: {patch['search'][:50]}..."}

        if len(matches) > 1:
            return {
                "status": "ambiguous",
                "message": f"Multiple {matchType} matches ({len(matches)}) found. Add more context to the SEARCH block."
            }

        start, end = matches[0]
        appliedPatches.append({
            "start": start,
            "end": end,
            "replace": patch['replace']
        })

    # 3. Check for Overlaps
    appliedPatches.sort(key=lambda x: x['start'])
    for i in range(len(appliedPatches) - 1):
        if appliedPatches[i]['end'] > appliedPatches[i+1]['start']:
            return {
                "status": "overlap",
                "message": "Detected overlapping search blocks. Please combine them."
            }

    # 4. Apply replacements in reverse order
    updatedContent = content
    for patch in reversed(appliedPatches):
        updatedContent = updatedContent[:patch['start']] + \
            patch['replace'] + updatedContent[patch['end']:]

    return {
        "status": "success",
        "message": "Success",
        "updatedContent": updatedContent
    }
