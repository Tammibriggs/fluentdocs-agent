"""
API routes for processing change events
"""

from fastapi import APIRouter, HTTPException, Request
from qstash import Receiver
from database import get_db
from utils.doc_embedding_handler import handle_documentation_embedding, has_repository_embeddings
from utils.code_change_analyzer import analyze_code_changes_with_diffs
from utils.doc_outdatedness_detector import detect_outdated_documentation
from utils.file_history_tracker import get_file_history_final_state
from config import settings
from config.vector_search_index import (
    create_vector_search_index,
    verify_vector_search_index_ready,
)
from bson import ObjectId
import json
import time

router = APIRouter()
receiver = Receiver(
    current_signing_key=settings.qstash_current_signing_key,
    next_signing_key=settings.qstash_next_signing_key,
)


async def verify_qstash_signature(request: Request, signature: str) -> bool:
    """Verify QStash signature on incoming request"""
    if not signature:
        return False

    try:
        body = await request.body()
        receiver.verify(
            body=body.decode(),
            signature=signature,
            url=str(request.url)
        )
        return True

    except Exception as e:
        print(f"QStash signature verification failed: {e}")
        return False


async def process_change_event_handler(change_event_id: str) -> dict:
    """
    Process a change event - handles embedding, analysis, and outdated doc detection
    """
    db = get_db()

    # Fetch the change event
    change_events_coll = db['changeevents']
    change_event = await change_events_coll.find_one({'_id': ObjectId(change_event_id)})

    if not change_event:
        raise HTTPException(
            status_code=404, detail=f"ChangeEvent {change_event_id} not found")

    # Update status to processing
    await change_events_coll.update_one(
        {'_id': ObjectId(change_event_id)},
        {'$set': {'status': 'processing'}}
    )

    try:
        # Fetch the repository
        repos_coll = db['repositories']
        repository = await repos_coll.find_one({'_id': ObjectId(str(change_event['repoId']))})

        if not repository:
            await change_events_coll.update_one(
                {'_id': ObjectId(change_event_id)},
                {'$set': {'status': 'failed'}}
            )
            raise HTTPException(status_code=404, detail="Repository not found")

        # Fetch the installation
        installations_coll = db['installations']
        installation = await installations_coll.find_one(
            {'_id': ObjectId(str(repository['installationId']))}
        )

        if not installation:
            await change_events_coll.update_one(
                {'_id': ObjectId(change_event_id)},
                {'$set': {'status': 'failed'}}
            )
            raise HTTPException(
                status_code=404, detail="Installation not found")

        installation_id = installation['githubInstallationId']
        workspace_id = str(change_event['workspaceId'])

        print(f'This is the installation id {installation_id}')

        # Ensure installation_id is an integer
        if isinstance(installation_id, str):
            installation_id = int(installation_id)

        # Track file history to determine final state (excludes added-then-removed files)
        file_history = get_file_history_final_state(change_event['commits'])
        files_added = file_history['filesAdded']
        files_modified = file_history['filesModified']
        files_removed = file_history['filesRemoved']

        all_changed_files = files_added + files_modified + files_removed

        # Check if any changed file is in docsPath
        changed_doc_files = [
            f for f in all_changed_files
            if any(f.startswith(doc_path) or f == doc_path for doc_path in repository.get('docsPath', []))
        ]

        # Check if embeddings exist
        embeddings_exist = await has_repository_embeddings(workspace_id)

        # Trigger embedding if doc files changed OR embeddings don't exist
        should_trigger_embedding = len(
            changed_doc_files) > 0 or not embeddings_exist

        if should_trigger_embedding:
            print(
                f"Processing embeddings for repository: {repository['name']} ({len(all_changed_files)} changed files)"
            )

            try:
                start_time = time.time()
                await handle_documentation_embedding(
                    workspace_id,
                    repository,
                    all_changed_files,
                    installation_id
                )
                elapsed = time.time() - start_time
                print(f"Embedding completed in {elapsed:.2f}s")
            except Exception as embed_error:
                print(
                    f"Error handling documentation embedding for {repository['name']}: {embed_error}"
                )
                # Continue with analysis even if embedding fails

        else:
            print(
                f"Skipping embedding for {repository['name']} - no doc files changed and embeddings already exist"
            )

        # Create vector search index if it doesn't exist
        try:
            doc_embeddings_coll = db['docembeddings']
            await create_vector_search_index(doc_embeddings_coll)
            await verify_vector_search_index_ready(doc_embeddings_coll)
        except Exception as error:
            print(f"Error creating or verifying vector search index: {error}")
            raise

        # Analyze code changes if non-doc files changed and embeddings exist
        non_doc_changed_files = [
            f for f in all_changed_files
            if not any(f.startswith(doc_path) or f == doc_path for doc_path in repository.get('docs_path', []))
        ]

        # Re-check embeddings after potential embedding
        embeddings_exist_now = await has_repository_embeddings(workspace_id)

        if len(non_doc_changed_files) > 0 and embeddings_exist_now:
            print(
                f"Analyzing {len(non_doc_changed_files)} code file changes to detect outdated documentation..."
            )

            try:
                # Build commit infos from the change event with per-commit files
                # Filter each commit's files to only include non-doc files
                commit_infos = []
                for commit in change_event['commits']:
                    added = [f for f in commit.get(
                        'added', []) if f in non_doc_changed_files]
                    modified = [f for f in commit.get(
                        'modified', []) if f in non_doc_changed_files]
                    removed = [f for f in commit.get(
                        'removed', []) if f in non_doc_changed_files]

                    commit_infos.append({
                        'message': commit['message'],
                        'sha': commit['sha'],
                        'added': added,
                        'modified': modified,
                        'removed': removed,
                    })

                # Check if any commit has files to analyze
                has_files_to_analyze = any(
                    info['added'] or info['modified'] or info['removed']
                    for info in commit_infos
                )

                if has_files_to_analyze:
                    # Analyze code changes by fetching actual diffs from GitHub
                    analysis = await analyze_code_changes_with_diffs({
                        'owner': repository['githubOwner'],
                        'repo': repository['name'],
                        'installation_id': installation_id,
                        'commits': commit_infos,
                    })

                    print(
                        f"Code change summary: {analysis['summary'][:50]}...")

                    # Find potentially outdated documentation
                    outdated_result = await detect_outdated_documentation(
                        workspace_id,
                        analysis['embedding'],
                        analysis['summary'],
                        0.7
                    )

                    if outdated_result['matches']:
                        print(
                            f"Found {len(outdated_result['matches'])} potentially outdated doc section(s):"
                        )

                        # Deduplicate by file path, keeping highest score per file
                        unique_files = {}
                        for match in outdated_result['matches']:
                            file_path = match['file_path']
                            if file_path not in unique_files:
                                unique_files[file_path] = match

                        # Print deduplicated results
                        for file_path, match in unique_files.items():
                            print(
                                f"  - {match['file_path']} (chunk {match['chunk_index']}): score {match['score']:.3f}"
                            )

                        # TODO: Create DocChange records and trigger update suggestions
                    else:
                        print("No potentially outdated documentation detected.")

                    # Update ChangeEvent status to completed
                    await change_events_coll.update_one(
                        {'_id': ObjectId(change_event_id)},
                        {'$set': {'status': 'completed'}}
                    )
                    print(
                        f"ChangeEvent {change_event_id} completed successfully")

                else:
                    # No commits to analyze, mark as skipped
                    await change_events_coll.update_one(
                        {'_id': ObjectId(change_event_id)},
                        {'$set': {'status': 'skipped'}}
                    )
                    print(
                        f"ChangeEvent {change_event_id} skipped - no code files to analyze"
                    )

            except Exception as analysis_error:
                print(
                    f"Error analyzing code changes for {repository['name']}: {analysis_error}"
                )
                await change_events_coll.update_one(
                    {'_id': ObjectId(change_event_id)},
                    {'$set': {'status': 'failed'}}
                )
                raise

        elif len(non_doc_changed_files) == 0:
            # Only doc files changed, mark as completed
            await change_events_coll.update_one(
                {'_id': ObjectId(change_event_id)},
                {'$set': {'status': 'completed'}}
            )
            print(
                f"ChangeEvent {change_event_id} completed - only documentation files changed"
            )

        else:
            # No embeddings exist after processing, mark as skipped
            await change_events_coll.update_one(
                {'_id': ObjectId(change_event_id)},
                {'$set': {'status': 'skipped'}}
            )
            print(
                f"ChangeEvent {change_event_id} skipped - no embeddings available for analysis"
            )

        return {
            'status': 'completed',
            'message': 'Change event processed successfully'
        }

    except Exception as e:
        print(f"Error processing change event: {e}")
        await change_events_coll.update_one(
            {'_id': ObjectId(change_event_id)},
            {'$set': {'status': 'failed'}}
        )
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/process-change-event")
async def process_change_event(request: Request):
    """
    Main endpoint for processing change events from QStash
    """
    print('reached')
    try:
        # Verify QStash signature
        signature = request.headers.get('upstash-signature', '')

        if not await verify_qstash_signature(request, signature):
            raise HTTPException(
                status_code=401, detail="Invalid QStash signature")

        # Parse request body
        try:
            body = await request.json()
            change_event_id = body.get('changeEventId')

            if not change_event_id:
                raise HTTPException(
                    status_code=422, detail="changeEventId is required")

            print(f"Processing ChangeEvent: {change_event_id}")

            # Process the change event
            result = await process_change_event_handler(change_event_id)

            return {
                'message': 'Change event processed successfully',
                'status': 'completed'
            }

        except json.JSONDecodeError:
            raise HTTPException(status_code=400, detail="Invalid JSON")

    except HTTPException:
        raise
    except Exception as e:
        print(f"Error processing change event: {e}")
        raise HTTPException(status_code=500, detail=str(e))
