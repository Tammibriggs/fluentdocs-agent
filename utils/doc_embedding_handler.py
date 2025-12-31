"""
Handles documentation embedding and vector storage
"""

from typing import List
from database import get_db
from utils.chunk_document import chunk_document
from utils.local_embedding_service import generate_embeddings
from utils.github_app import get_github_app
from bson import ObjectId
from datetime import datetime, timezone


async def has_repository_embeddings(workspace_id: str) -> bool:
    """Check if embeddings already exist for a workspace"""
    db = get_db()
    collection = db['docembeddings']
    count = await collection.count_documents({'workspaceId': ObjectId(workspace_id)})
    return count > 0


async def fetch_file_from_github(
    installation_id: int,
    owner: str,
    repo: str,
    file_path: str
) -> str:
    """Fetch a file's content from GitHub using PyGithub"""
    github_app = get_github_app()
    g = await github_app.get_github_client(installation_id)

    try:
        repository = g.get_repo(f"{owner}/{repo}")
        content_file = repository.get_contents(file_path)

        if isinstance(content_file, list):
            raise ValueError(f"Path {file_path} is a directory, not a file")

        return content_file.decoded_content.decode('utf-8')
    except Exception as e:
        print(f"Error fetching file {file_path}: {e}")
        raise


async def fetch_files_from_path(
    installation_id: int,
    owner: str,
    repo: str,
    path: str
) -> List[str]:
    """Recursively fetch all files from a directory path in GitHub using PyGithub"""
    github_app = get_github_app()
    g = await github_app.get_github_client(installation_id)
    files: List[str] = []

    try:
        repository = g.get_repo(f"{owner}/{repo}")
        contents = repository.get_contents(path)

        if isinstance(contents, list):
            for item in contents:
                if item.type == "file":
                    files.append(item.path)
                elif item.type == "dir":
                    sub_files = await fetch_files_from_path(
                        installation_id,
                        owner,
                        repo,
                        item.path
                    )
                    files.extend(sub_files)
        else:
            if contents.type == "file":
                files.append(contents.path)

        return files
    except Exception as error:
        print(f"Error fetching files from path {path} on GitHub: {error}")
        raise


async def delete_file_embeddings(workspace_id: str, file_paths: List[str]) -> int:
    """Delete existing embeddings for specific files"""
    db = get_db()
    collection = db['docembeddings']
    result = await collection.delete_many({
        'workspaceId': ObjectId(workspace_id),
        'filePath': {'$in': file_paths},
    })
    return result.deleted_count


async def store_embeddings(
    workspace_id: str,
    file_path: str,
    chunks: List[dict],
    embeddings: List[List[float]]
) -> List[dict]:
    """Store embeddings in the database with chunk metadata for reconstruction"""
    db = get_db()
    collection = db['docembeddings']

    embedding_docs = [
        {
            'workspaceId': ObjectId(workspace_id),
            'filePath': file_path,
            'chunkContent': chunk['content'],
            'embedding': embeddings[i],
            'header': chunk['header'],
            'headerLevel': chunk['header_level'],
            'chunkIndex': chunk['chunk_index'],
            'createdAt': datetime.now(timezone.utc)
        }
        for i, chunk in enumerate(chunks)
    ]

    result = await collection.insert_many(embedding_docs)
    return embedding_docs


async def process_and_embed_doc_file(
    workspace_id: str,
    repository: dict,
    file_path: str,
    installation_id: int
) -> None:
    """Process and embed a single documentation file"""
    try:
        # Fetch file content
        file_content = await fetch_file_from_github(
            installation_id,
            repository['githubOwner'],
            repository['name'],
            file_path
        )

        # Chunk the document
        chunks = chunk_document(file_content)

        if not chunks:
            print(f"No content chunks found for {file_path}")
            return

        # Generate embeddings from chunk content
        chunk_contents = [chunk['content'] for chunk in chunks]
        embeddings = generate_embeddings(chunk_contents)

        # Store in database
        await store_embeddings(workspace_id, file_path, chunks, embeddings)
        print(f"✓ Embedded {len(chunks)} chunks from {file_path}")

    except Exception as e:
        print(f"Error processing {file_path}: {e}")
        raise


async def handle_documentation_embedding(
    workspace_id: str,
    repository: dict,
    changed_files: List[str],
    installation_id: int
) -> None:
    """
    Handle documentation embedding for a repository.
    If no embeddings exist, embeds entire docs.
    If embeddings exist, only re-embeds changed files.
    """
    embeddings_exist = await has_repository_embeddings(workspace_id)

    all_doc_files = []
    for doc_path in repository.get('docsPath', []):
        try:
            files = await fetch_files_from_path(
                installation_id,
                repository['githubOwner'],
                repository['name'],
                doc_path
            )
            all_doc_files.extend(files)
        except Exception as e:
            print(f"Error fetching files from {doc_path}: {e}")

    if not embeddings_exist:
        print(
            f"No existing embeddings found for workspace. Embedding entire documentation ({len(all_doc_files)} files)."
        )

        for file_path in all_doc_files:
            await process_and_embed_doc_file(
                workspace_id,
                repository,
                file_path,
                installation_id
            )

        print(
            f"Successfully embedded all documentation for repository {repository['name']}"
        )
    else:
        changed_doc_files = [
            f for f in changed_files if f in all_doc_files
        ]

        print(changed_doc_files)

        if len(changed_doc_files) == 0:
            print(
                "No documentation files changed in this push. Skipping embedding update."
            )
            return

        print(
            f"Updating embeddings for {len(changed_doc_files)} changed documentation file(s)."
        )

        deleted_count = await delete_file_embeddings(workspace_id, changed_doc_files)
        print(f"Deleted {deleted_count} old embedding entries")

        for file_path in changed_doc_files:
            await process_and_embed_doc_file(
                workspace_id,
                repository,
                file_path,
                installation_id
            )

        print(
            f"Successfully updated embeddings for {len(changed_doc_files)} file(s)"
        )
