"""
Splits a document into meaningful chunks for embedding.
Chunks are created based on markdown headers and paragraph breaks.
"""

import re
from typing import List


def chunk_document(content: str) -> List[str]:
    """Split document into chunks based on markdown headers and code blocks"""
    chunks: List[str] = []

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
                'content': match.group(0)
            })

    # 3. Sort all split points
    split_points = []
    for h in headers:
        split_points.append({**h, 'type': 'header'})
    for cb in code_blocks:
        split_points.append({**cb, 'type': 'code'})

    split_points.sort(key=lambda x: x['start'])

    last_index = 0
    current_chunk = ""

    def push_current_chunk():
        nonlocal current_chunk
        if current_chunk.strip():
            chunks.append(current_chunk.strip())
            current_chunk = ""

    for point in split_points:
        # Add text before this point
        if point['start'] > last_index:
            current_chunk += content[last_index:point['start']]

        if point['type'] == 'header':
            # Finish previous chunk
            push_current_chunk()
            # Start new chunk with this header
            current_chunk = point['content'] + "\n"
        else:
            # It's a code block
            push_current_chunk()
            chunks.append(point['content'])

        last_index = point['end']

    # Add remaining text
    if last_index < len(content):
        current_chunk += content[last_index:]
    push_current_chunk()

    # Filter out empty chunks and join very small chunks
    filtered_chunks = [chunk.strip()
                       for chunk in chunks if len(chunk.strip()) > 0]
    # Minimum 100 characters per chunk
    return join_small_chunks(filtered_chunks, 100)


def join_small_chunks(chunks: List[str], min_size: int = 100) -> List[str]:
    """Join chunks that are smaller than min_size with adjacent chunks"""
    result: List[str] = []
    current = ""

    for chunk in chunks:
        if len(current) < min_size:
            if current:
                current = current + "\n\n" + chunk
            else:
                current = chunk
        else:
            if current:
                result.append(current)
            current = chunk

    if current:
        result.append(current)

    return result
