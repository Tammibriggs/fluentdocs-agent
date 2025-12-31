"""
Splits a document into meaningful chunks for embedding.
Chunks are created based on markdown headers and paragraph breaks.
"""

import re
from typing import List, Dict, TypedDict, Optional


class ChunkMetadata(TypedDict):
    """Metadata for a chunk"""
    content: str
    # The header this chunk belongs to (or None if top-level)
    header: Optional[str]
    # The level of the header (1-6, or None if top-level)
    header_level: Optional[int]
    # The position in the original document (for sorting)
    chunk_index: int


def chunk_document(content: str) -> List[ChunkMetadata]:
    """Split document into chunks based on markdown headers and code blocks.

    Returns a list of chunks with metadata including the header each chunk belongs to.
    """
    chunks: List[ChunkMetadata] = []

    # 1. Identify code blocks
    code_block_regex = r'```[\s\S]*?```'
    code_blocks = []
    for match in re.finditer(code_block_regex, content):
        code_blocks.append({
            'start': match.start(),
            'end': match.end(),
            'content': match.group(0)
        })

    # 2. Identify markdown headers (not inside code blocks)
    header_regex = r'^(#{1,6})\s+(.+)$'
    headers = []
    for match in re.finditer(header_regex, content, re.MULTILINE):
        is_inside_code_block = any(
            cb['start'] < match.start() < cb['end']
            for cb in code_blocks
        )
        if not is_inside_code_block:
            headers.append({
                'start': match.start(),
                'end': match.end(),
                'content': match.group(0),
                'level': len(match.group(1)),
                'title': match.group(2)
            })

    # 3. Sort all split points
    split_points = []
    for h in headers:
        split_points.append({**h, 'type': 'header'})
    for cb in code_blocks:
        split_points.append({**cb, 'type': 'code'})

    split_points.sort(key=lambda x: x['start'])

    # 4. Identify headers that have code blocks immediately after them
    headers_with_code = set()
    for i, point in enumerate(split_points):
        if point['type'] == 'header' and i + 1 < len(split_points):
            next_point = split_points[i + 1]
            if next_point['type'] == 'code':
                # Check if there's only whitespace between header and code block
                between_text = content[point['end']
                    :next_point['start']].strip()
                if not between_text:
                    headers_with_code.add(i)

    last_index = 0
    current_chunk = ""
    current_header: Optional[str] = None
    current_header_level: Optional[int] = None
    i = 0

    def push_current_chunk():
        nonlocal current_chunk
        if current_chunk.strip():
            chunks.append({
                'content': current_chunk.strip(),
                'header': current_header,
                'header_level': current_header_level,
                'chunk_index': len(chunks)
            })
            current_chunk = ""

    while i < len(split_points):
        point = split_points[i]

        # Add text before this point
        if point['start'] > last_index:
            current_chunk += content[last_index:point['start']]

        if point['type'] == 'header':
            # Finish previous chunk
            push_current_chunk()
            # Start new chunk with this header
            current_chunk = point['content'] + "\n"
            current_header = point['title']
            current_header_level = point['level']

            # Check if next point is a code block that should be in the same chunk
            if i in headers_with_code:
                # Add the whitespace and code block to the same chunk
                next_point = split_points[i + 1]
                between_text = content[point['end']:next_point['start']]
                current_chunk += between_text + next_point['content']
                last_index = next_point['end']
                i += 2
                continue
        else:
            # It's a code block (not preceded by a header)
            push_current_chunk()
            chunks.append({
                'content': point['content'],
                'header': current_header,
                'header_level': current_header_level,
                'chunk_index': len(chunks)
            })

        last_index = point['end']
        i += 1

    # Add remaining text
    if last_index < len(content):
        current_chunk += content[last_index:]
    push_current_chunk()

    # Filter out empty chunks
    filtered_chunks = [chunk for chunk in chunks if len(
        chunk['content'].strip()) > 0]
    return filtered_chunks


def join_small_chunks(chunks: List[ChunkMetadata], min_size: int = 100) -> List[ChunkMetadata]:
    """Join chunks that are smaller than min_size with adjacent chunks while preserving header metadata"""
    result: List[ChunkMetadata] = []
    current: Optional[ChunkMetadata] = None

    for chunk in chunks:
        if current is None:
            current = chunk
        elif len(current['content']) < min_size:
            # Merge with current chunk, keeping the header of the first chunk
            merged_content = current['content'] + "\n\n" + chunk['content']
            current = {
                'content': merged_content,
                'header': current['header'],
                'header_level': current['header_level'],
                'chunk_index': current['chunk_index']
            }
        else:
            result.append(current)
            current = chunk

    if current:
        result.append(current)

    return result


def merge_chunks_by_header(chunks: List[ChunkMetadata]) -> str:
    """Merge chunks back into a document, reconstructing the original structure.

    Sorts chunks by their position in the original document, then reconstructs
    the document with proper markdown formatting and hierarchy.

    Args:
        chunks: List of chunks with header metadata

    Returns:
        The reconstructed document as a string
    """
    if not chunks:
        return ""

    # Sort chunks by their original position to ensure correct document order
    sorted_chunks = sorted(chunks, key=lambda c: c['chunk_index'])

    result_parts: List[str] = []
    last_header: Optional[str] = None

    for chunk in sorted_chunks:
        header = chunk['header']
        header_level = chunk['header_level']
        content = chunk['content']

        # Handle top-level content (frontmatter, intro, or content after last header)
        if header is None:
            result_parts.append(content)
            last_header = None
        else:
            # If this chunk belongs to a different header, add the header first
            if header != last_header:
                # header_markdown = '#' * header_level + ' ' + header
                # result_parts.append(header_markdown)
                last_header = header

            # Add the chunk content
            result_parts.append(content)

    return '\n\n'.join(result_parts)
