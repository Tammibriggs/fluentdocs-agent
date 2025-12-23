"""
Vector search index configuration and utilities for MongoDB Atlas
"""

import asyncio
from pymongo.operations import SearchIndexModel

# sentence-transformers/all-MiniLM-L6-v2 produces 384-dimensional embeddings
EMBEDDING_DIMENSIONS = 384
VECTOR_SEARCH_INDEX_NAME = "doc_embedding_vector_index"


def get_vector_search_index_definition() -> dict:
    """Get the vector search index definition for MongoDB Atlas"""
    return {
        "fields": [
            {
                "type": "vector",
                "path": "embedding",
                "similarity": "cosine",
                "numDimensions": EMBEDDING_DIMENSIONS,
            },
            {
                "type": "filter",
                "path": "workspaceId",
            },
        ],
    }


async def create_vector_search_index(collection) -> str:
    """
    Creates a MongoDB Atlas Vector Search index for the DocEmbedding collection

    Args:
        collection: Motor async collection object from DocEmbedding model

    Returns:
        str: The index name

    Raises:
        Exception: If index creation fails
    """
    try:
        # Check if index already exists
        existing_indexes = await collection.list_search_indexes().to_list(None)
        index_exists = any(
            index.get("name") == VECTOR_SEARCH_INDEX_NAME
            for index in existing_indexes
        )

        if index_exists:
            print(
                f'Vector search index "{VECTOR_SEARCH_INDEX_NAME}" already exists.'
            )
            return VECTOR_SEARCH_INDEX_NAME

        # Get the index definition
        index_definition = get_vector_search_index_definition()

        print("Creating vector search index...")

        # Create the search index using a raw command to ensure type is correctly handled
        # This avoids issues with pymongo versions < 4.7 not supporting the 'type' argument in SearchIndexModel
        await collection.database.command(
            "createSearchIndexes",
            collection.name,
            indexes=[
                {
                    "name": VECTOR_SEARCH_INDEX_NAME,
                    "definition": index_definition,
                    "type": "vectorSearch",
                }
            ]
        )
        print(f"✅ Vector search index created: {VECTOR_SEARCH_INDEX_NAME}")

        return VECTOR_SEARCH_INDEX_NAME

    except Exception as error:
        if hasattr(error, "code") and error.code == "CommandNotSupported":
            raise Exception(
                "Vector Search is not supported on this MongoDB deployment. "
                "Vector Search requires MongoDB Atlas M10+ cluster."
            )
        raise error


async def verify_vector_search_index_ready(
    collection, max_retries: int = 30, retry_delay_ms: int = 2000
) -> bool:
    """
    Verifies that the vector search index is ready for use

    Args:
        collection: Motor async collection object from DocEmbedding model
        max_retries: Maximum number of retry attempts (default: 30)
        retry_delay_ms: Delay between retries in milliseconds (default: 2000)

    Returns:
        bool: True when index is ready

    Raises:
        Exception: If index is not found or fails to become ready
    """
    attempts = 0

    while attempts < max_retries:
        try:
            indexes = await collection.list_search_indexes().to_list(None)
            index = next(
                (idx for idx in indexes if idx.get(
                    "name") == VECTOR_SEARCH_INDEX_NAME),
                None,
            )

            if not index:
                raise Exception(
                    f'Vector search index "{VECTOR_SEARCH_INDEX_NAME}" not found'
                )

            if index.get("status") == "READY":
                print(
                    f'✅ Vector search index "{VECTOR_SEARCH_INDEX_NAME}" is ready for use'
                )
                return True

            print(
                f"Index status: {index.get('status')} (attempt {attempts + 1}/{max_retries})"
            )
            attempts += 1

            if attempts < max_retries:
                await asyncio.sleep(retry_delay_ms / 1000)

        except Exception as error:
            print(f"Error checking index status: {error}")
            raise error

    raise Exception(
        f"Vector search index did not become ready within "
        f"{(max_retries * retry_delay_ms) / 1000} seconds"
    )
