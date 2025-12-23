"""
Detects outdated documentation using vector search
"""

from typing import List, Dict, Optional
from database import get_db
from bson import ObjectId

VECTOR_SEARCH_INDEX_NAME = "doc_embedding_vector_index"


class OutdatedDocMatch:
    def __init__(self, file_path: str, chunk_index: int, chunk_content: str, score: float):
        self.file_path = file_path
        self.chunk_index = chunk_index
        self.chunk_content = chunk_content
        self.score = score

    def to_dict(self) -> dict:
        return {
            'file_path': self.file_path,
            'chunk_index': self.chunk_index,
            'chunk_content': self.chunk_content,
            'score': self.score,
        }


async def find_outdated_documentation(
    workspace_id: str,
    code_change_embedding: List[float],
    similarity_threshold: float = 0.5
) -> List[OutdatedDocMatch]:
    """
    Find potentially outdated documentation using MongoDB Atlas Vector Search

    Args:
        workspace_id: ID of the workspace
        code_change_embedding: Embedding vector of code changes
        similarity_threshold: Minimum similarity score (0.0-1.0)

    Returns:
        List of OutdatedDocMatch objects
    """
    db = get_db()
    collection = db['docembeddings']

    workspace_oid = ObjectId(workspace_id)

    pipeline = [
        {
            '$vectorSearch': {
                'index': VECTOR_SEARCH_INDEX_NAME,
                'queryVector': code_change_embedding,
                'path': 'embedding',
                'filter': {
                    'workspaceId': workspace_oid,
                },
                'limit': 1000,
                'numCandidates': 1500,
            }
        },
        {
            '$project': {
                '_id': 0,
                'filePath': 1,
                'chunkIndex': 1,
                'chunkContent': 1,
                'score': {'$meta': 'vectorSearchScore'},
            }
        },
        {
            '$match': {
                'score': {'$gte': similarity_threshold},
            }
        },
        {
            '$sort': {'score': -1},
        }
    ]

    try:
        results = await collection.aggregate(pipeline).to_list(None)

        if not results:
            print(
                f"No matching doc embeddings found for workspace {workspace_id}")
            return []

        print(f"Found {len(results)} potentially outdated doc sections")

        return [
            OutdatedDocMatch(
                file_path=doc['filePath'],
                chunk_index=doc['chunkIndex'],
                chunk_content=doc['chunkContent'],
                score=doc['score']
            )
            for doc in results
        ]

    except Exception as e:
        if "InvalidPipelineOperator" in str(e) or "$vectorSearch" in str(e):
            print(
                f"Vector search index not found. Please create index '{VECTOR_SEARCH_INDEX_NAME}'")
        raise


def group_matches_by_file(matches: List[OutdatedDocMatch]) -> Dict[str, List[OutdatedDocMatch]]:
    """Group outdated doc matches by file path"""
    grouped = {}
    for match in matches:
        if match.file_path not in grouped:
            grouped[match.file_path] = []
        grouped[match.file_path].append(match)
    return grouped


async def detect_outdated_documentation(
    workspace_id: str,
    code_change_embedding: List[float],
    code_change_summary: str,
    similarity_threshold: float = 0.5
) -> Dict:
    """
    Main function to detect outdated documentation

    Args:
        workspace_id: ID of the workspace
        code_change_embedding: Embedding of code changes
        code_change_summary: Summary of code changes
        similarity_threshold: Minimum similarity threshold

    Returns:
        Dictionary with matches and summary
    """
    matches = await find_outdated_documentation(
        workspace_id,
        code_change_embedding,
        similarity_threshold
    )

    return {
        'matches': [m.to_dict() for m in matches],
        'codeChangeSummary': code_change_summary,
    }
