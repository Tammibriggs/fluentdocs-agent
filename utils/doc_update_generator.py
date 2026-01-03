import re
from typing import List, Dict
from datetime import datetime
from utils.llm_provider import call_llm
from utils.doc_patcher import applyDocumentationPatches, PatchBlock, normalizeText, get_fuzzy_ratio
from utils.chunk_document import chunk_document, merge_chunks_by_header

# Constants
MIN_CHUNK_MATCH_SCORE = 0.85


def parse_llm_patches(text: str) -> Dict:
    """Parses the diff summary and SEARCH/REPLACE blocks from LLM output."""
    patches = []
    summary = ""

    # Extract summary from DIFF_SUMMARY block
    summary_match = re.search(
        r"<<<<<<< DIFF_SUMMARY\n(.*?)\n>>>>>>>", text, re.DOTALL)
    if summary_match:
        summary = summary_match.group(1).strip()
    else:
        # Fallback: Extract everything before the first SEARCH block and clean up prefix
        summary_match = re.search(
            r"(.*?)(?=<<<<<<< SEARCH|$)", text, re.DOTALL)
        if summary_match:
            summary = summary_match.group(1).strip()
            summary = re.sub(r"^DIFF SUMMARY:\s*", "", summary,
                             flags=re.IGNORECASE).strip()

    pattern = r"<<<<<<< SEARCH\n(.*?)\n=======\n(.*?)\n>>>>>>> REPLACE"
    matches = re.finditer(pattern, text, re.DOTALL)

    for m in matches:
        patches.append({
            "search": m.group(1),
            "replace": m.group(2)
        })
    return {"summary": summary, "patches": patches}


def find_actual_chunk_index(target_content: str, all_chunks: List[Dict], suggested_index: int) -> int:
    """
    Verifies the chunk at suggested_index. If it doesn't match,
    searches all chunks for the best fuzzy match.
    """
    normalized_target = normalizeText(target_content)

    # 1. Try the suggested index first
    if suggested_index < len(all_chunks):
        current_chunk_content = normalizeText(
            all_chunks[suggested_index]['content'])
        if get_fuzzy_ratio(normalized_target, current_chunk_content) > 0.95:
            return suggested_index

    # 2. Fallback: Fuzzy search all chunks to find where the content moved
    best_match_index = -1
    highest_score = 0

    for i, chunk in enumerate(all_chunks):
        score = get_fuzzy_ratio(
            normalized_target, normalizeText(chunk['content']))
        if score > highest_score:
            highest_score = score
            best_match_index = i

    return best_match_index if highest_score >= MIN_CHUNK_MATCH_SCORE else -1


async def generate_doc_updates(
    file_path: str,
    full_content: str,
    outdated_matches: List[Dict],
    code_summary: str,
    api_key: str,
    diff_context: str = ""
) -> Dict:
    """
    Generates and validates documentation updates using an LLM.
    Includes robust chunk matching and retry logic.
    """
    # 1. Prepare context: Group outdated chunks by their headers
    all_chunks = chunk_document(full_content)

    # Find headers for outdated chunks and merge relevant sections
    relevant_sections = []
    seen_headers = set()

    # Ensure we process chunks in document order to avoid ambiguities
    outdated_matches_sorted = sorted(
        outdated_matches, key=lambda m: m.get('chunk_index', 0))

    for match in outdated_matches_sorted:
        # Verify and find the actual index in the current file content
        actual_index = find_actual_chunk_index(
            match['chunk_content'],
            all_chunks,
            match['chunk_index']
        )

        if actual_index != -1:
            chunk = all_chunks[actual_index]
            header_key = (chunk['header'], chunk['header_level'])
            if header_key not in seen_headers:
                # Get all chunks under this header for full context
                header_chunks = [
                    c for c in all_chunks if c['header'] == chunk['header']]
                section_text = merge_chunks_by_header(header_chunks)

                # Construct clear section label
                if chunk['header'] is None:
                    section_label = "Top-Level Content (No Header):"
                else:
                    section_label = f"Section: {chunk['header']}"

                relevant_sections.append(f"{section_text}")
                seen_headers.add(header_key)

    if not relevant_sections:
        return {"status": "failed", "message": "Could not locate outdated sections in current file content."}

    # Use a clear separator to indicate gaps in the document
    OMISSION_MARKER = "\n\n[... SOME CONTENT OMITTED ...]\n\n"
    context_text = OMISSION_MARKER.join(relevant_sections)

    print('LLM Context:', context_text)

    prompt = f"""
You are a Technical Writer. Your task is to minimally update outdated parts of the documentation based on recent code changes. 
The provided documentation might not be outdated due to wrong discovery. So first, determine if it's actually outdated by checking if it contains any code example of references to the recent code changes.

CODE CHANGE SUMMARY:
{code_summary}

CODE DIFF CONTEXT:
{diff_context}

DOCUMENTATION FILE: {file_path}

RELEVANT SECTIONS:
{context_text}

IMPORTANT: The "RELEVANT SECTIONS" above contains snippets from the file. Gaps between non-contiguous sections are marked with "{OMISSION_MARKER.strip()}".

INSTRUCTIONS:
1. Verify if the documentation is actually outdated. If it's still accurate and no changes are needed, do not provide any SEARCH/REPLACE blocks.
2. Identify the specific parts of the documentation that are now outdated.
3. Provide a brief "DIFF SUMMARY" explaining what is being changed and why, wrapped in a DIFF_SUMMARY block.
4. Provide updates using the SEARCH/REPLACE block format.
5. The SEARCH block must match the text in "RELEVANT SECTIONS" EXACTLY.
6. CRITICAL: A single SEARCH block MUST be contained entirely within ONE snippet. It CANNOT span across the "{OMISSION_MARKER.strip()}" marker.
7. If you need to update text in two different snippets, use two separate SEARCH/REPLACE blocks.
8. Provide enough context in the SEARCH block to make it unique within the file.

STRICT OUTPUT RULE (READ CAREFULLY):
- If the documentation is outdated, and you are ABSOLUTELY sure, output the DIFF_SUMMARY block followed by the SEARCH/REPLACE blocks in the exact FORMAT below and NOTHING ELSE — no explanations outside the summary, no commentary, no additional text or JSON.
- If the documentation is NOT outdated, output NOTHING (an empty response); do not output any message, explanation, or tokens.

FORMAT:
<<<<<<< DIFF_SUMMARY
[Brief Diff Summary]
>>>>>>>

<<<<<<< SEARCH
[exact existing text]
=======
[new updated text]
>>>>>>> REPLACE
"""

    last_error = "Unknown error"
    for attempt in range(2):  # Allow one retry for overlaps/ambiguity
        response_text = await call_llm(prompt, api_key)
        parsed_output = parse_llm_patches(response_text)
        patches = parsed_output["patches"]
        summary = parsed_output["summary"]

        print('LLM RESPONSE TEXT:', response_text)

        if not patches:
            return {"status": "no_changes", "patches": [], "summary": ""}

        result = applyDocumentationPatches(full_content, patches)

        if result['status'] == 'success':
            return {
                "status": "success",
                "patches": patches,
                "summary": summary,
                "updated_content": result['updatedContent']
            }

        last_error = result['message']
        # If failed, adjust prompt for retry
        prompt += f"\n\nERROR FROM PREVIOUS ATTEMPT: {last_error}\nPlease try again, ensuring search blocks are unique and do not overlap."

    return {"status": "failed", "message": f"Failed after retries. Last error: {last_error}"}
