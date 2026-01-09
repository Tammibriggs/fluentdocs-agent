"""
API routes for processing change events
"""

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse
from qstash import Receiver
from database import get_db
from utils.doc_embedding_handler import handle_documentation_embedding, has_repository_embeddings
from utils.code_change_analyzer import analyze_code_changes_with_diffs
from utils.doc_outdatedness_detector import detect_outdated_documentation
from utils.file_history_tracker import get_file_history_final_state
from utils.sse_manager import sse_manager
from utils.doc_update_generator import generate_doc_updates
from utils.github_app import get_github_app
from utils.github_pr_manager import create_or_update_github_pr
from config import settings
from config.vector_search_index import (
    create_vector_search_index,
    verify_vector_search_index_ready,
)
from bson import ObjectId
from datetime import datetime, timezone
import json
import time
import asyncio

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
        # Get the raw body bytes
        body_bytes = await request.body()
        body_str = body_bytes.decode('utf-8')

        # Use the absolute URL as sent by QStash.
        # If behind a proxy, you might need to reconstruct this from headers
        # or use a configuration setting for the public URL.
        url = str(request.url)

        # Railway and other proxies forward HTTPS as HTTP internally.
        # Ensure the protocol matches what QStash sent (usually https).
        if request.headers.get("x-forwarded-proto") == "https":
            url = url.replace("http://", "https://", 1)

        print(f'Qstash returned URL {url}')

        # Some environments might change the protocol or host.
        # Ensure this matches the 'url' you configured in the QStash console.
        receiver.verify(
            body=body_str,
            signature=signature,
            url=url
        )
        return True

    except Exception as e:
        print(f"QStash signature verification failed: {e}")
        return False


async def process_change_event_handler(change_event_id: str, send_progress_func=None) -> dict:
    """
    Process a change event - handles embedding, analysis, and outdated doc detection
    """
    raised_error = ''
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
            # Send progress update
            if send_progress_func:
                await send_progress_func(
                    step="validation",
                    status="failed",
                    message="Repository not found",
                )
            await change_events_coll.update_one(
                {'_id': ObjectId(change_event_id)},
                {'$set': {'status': 'failed', 'summary': 'Repository not found'}}
            )
            raise HTTPException(status_code=404, detail="Repository not found")

        # Fetch the installation
        installations_coll = db['installations']
        installation = await installations_coll.find_one(
            {'_id': ObjectId(str(repository['installationId']))}
        )

        if not installation:
            # Send progress update
            if send_progress_func:
                await send_progress_func(
                    step="validation",
                    status="failed",
                    message="Installation not found",
                )
            await change_events_coll.update_one(
                {'_id': ObjectId(change_event_id)},
                {'$set': {'status': 'failed', 'summary': 'Installation not found'}}
            )
            raise HTTPException(
                status_code=404, detail="Installation not found")

        installation_id = installation['githubInstallationId']
        workspace_id = str(change_event['workspaceId'])

        # Fetch workspace and user for credit check
        workspaces_coll = db['workspaces']
        workspace = await workspaces_coll.find_one({'_id': ObjectId(workspace_id)})
        if not workspace:
            raise HTTPException(status_code=404, detail="Workspace not found")

        users_coll = db['users']
        user = await users_coll.find_one({'_id': ObjectId(str(workspace['userId']))})
        if not user:
            raise HTTPException(status_code=404, detail="User not found")

        # Get user's LLM API key
        llm_settings = user.get('llmSettings', {})
        user_api_key = llm_settings.get('apiKey')

        if not user_api_key:
            if send_progress_func:
                await send_progress_func(
                    step="validation",
                    status="failed",
                    message="LLM API key not found. Please configure your LLM settings.",
                )
            await change_events_coll.update_one(
                {'_id': ObjectId(change_event_id)},
                {'$set': {'status': 'failed', 'summary': 'LLM API key not found'}}
            )
            return {'status': 'failed', 'message': 'LLM API key not found'}

        # Check if user has credits
        if user.get('scanCredits') <= 0:
            if send_progress_func:
                await send_progress_func(
                    step="init",
                    status="failed",
                    message="Insufficient scan credits. Please upgrade your plan.",
                )
            await change_events_coll.update_one(
                {'_id': ObjectId(change_event_id)},
                {'$set': {'status': 'failed', 'summary': 'Insufficient scan credits'}}
            )
            return {'status': 'failed', 'message': 'Insufficient scan credits'}

        print(f'This is the installation id {installation_id}')

        # Ensure installation_id is an integer
        if isinstance(installation_id, str):
            installation_id = int(installation_id)

        # Compute original code changes for the current change event only
        original_file_history = get_file_history_final_state(
            change_event['commits'])
        original_code_changes = {
            "added": original_file_history['filesAdded'],
            "modified": original_file_history['filesModified'],
            "deleted": original_file_history['filesRemoved']
        }

        # Check for failed 'doc-only' events in this workspace to include their files
        failed_doc_only_events = await change_events_coll.find({
            'workspaceId': ObjectId(workspace_id),
            'type': 'doc-only',
            'status': 'failed'
        }).to_list(length=100)

        all_commits = list(change_event['commits'])
        if failed_doc_only_events:
            print(
                f"Found {len(failed_doc_only_events)} failed doc-only events. Including their commits.")
            for failed_event in failed_doc_only_events:
                all_commits.extend(failed_event.get('commits', []))

        # Track file history to determine final state (excludes added-then-removed files)
        file_history = get_file_history_final_state(all_commits)
        files_added = file_history['filesAdded']
        files_modified = file_history['filesModified']
        files_removed = file_history['filesRemoved']

        # Send progress update with original code changes
        if send_progress_func:
            await send_progress_func(
                step="init",
                status="processing",
                message=f"Push request has started processing...",
                details={
                    "codeChanges": original_code_changes
                }
            )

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

                # Send progress update
                if send_progress_func:
                    await send_progress_func(
                        step="embedding",
                        status="processing",
                        message="Embedding documentation...",
                    )

                await handle_documentation_embedding(
                    workspace_id,
                    repository,
                    all_changed_files,
                    installation_id,
                )

                # If we successfully embedded, mark failed doc-only events as completed/skipped
                if failed_doc_only_events:
                    await change_events_coll.update_many(
                        {'_id': {'$in': [e['_id']
                                         for e in failed_doc_only_events]}},
                        {'$set': {'status': 'completed',
                                  'summary': 'Processed as part of a subsequent change event'}}
                    )

                elapsed = time.time() - start_time
                print(f"Embedding completed in {elapsed:.2f}s")

            except Exception as embed_error:
                print(
                    f"Error handling documentation embedding for {repository['name']}: {embed_error}"
                )
                if send_progress_func:
                    await send_progress_func(
                        step="embedding",
                        status="failed",
                        message=f"Embedding failed: {str(embed_error)}"
                    )

                raised_error = "Documentation embedding failed"
                raise

        else:
            print(
                f"Skipping embedding for {repository['name']} - no doc files changed and embeddings already exist"
            )

        # Create vector search index if it doesn't exist
        try:
            if send_progress_func:
                await send_progress_func(
                    step="vector_index",
                    status="processing",
                    message="Creating vector search index..."
                )

            doc_embeddings_coll = db['docembeddings']
            await create_vector_search_index(doc_embeddings_coll)
            await verify_vector_search_index_ready(doc_embeddings_coll)

        except Exception as error:
            print(f"Error creating or verifying vector search index: {error}")
            if send_progress_func:
                await send_progress_func(
                    step="vector_index",
                    status="failed",
                    message=f"Vector index creation failed: {str(error)}"
                )
            raised_error = "Vector index creation failed"
            raise

        # Analyze code changes if non-doc files changed and embeddings exist
        non_doc_changed_files = [
            f for f in all_changed_files
            if not any(f.startswith(doc_path) or f == doc_path for doc_path in repository.get('docsPath', []))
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
                    if send_progress_func:
                        await send_progress_func(
                            step="code_analysis",
                            status="processing",
                            message=f"Analyzing {len(non_doc_changed_files)} code file changes..."
                        )

                    analysis = await analyze_code_changes_with_diffs({
                        'owner': repository['githubOwner'],
                        'repo': repository['name'],
                        'installation_id': installation_id,
                        'commits': commit_infos,
                        'api_key': user_api_key,
                    })

                    print(
                        f"Code change summary: {analysis['summary'][:50]}...")

                    # Find potentially outdated documentation
                    if send_progress_func:
                        await send_progress_func(
                            step="outdated_detection",
                            status="processing",
                            message="Detecting potentially outdated documentation..."
                        )

                    outdated_result = await detect_outdated_documentation(
                        workspace_id,
                        analysis['embedding'],
                        analysis['summary'],
                        0.65
                    )

                    if outdated_result['matches']:
                        # Group matches by file path (keep ALL chunks per file)
                        fileMatches = {}
                        for match in outdated_result['matches']:
                            filePath = match['file_path']
                            if filePath not in fileMatches:
                                fileMatches[filePath] = []
                            fileMatches[filePath].append(match)

                        potentiallyOutdatedDocs = list(fileMatches.keys())

                        # Check if user has enough credits for these potential docs
                        credit_cost = len(potentiallyOutdatedDocs)
                        if user.get('scanCredits') < credit_cost:
                            if send_progress_func:
                                await send_progress_func(
                                    step="outdated_detection",
                                    status="failed",
                                    message=f"Insufficient credits to process {credit_cost} potential documentation updates.",
                                )
                            await change_events_coll.update_one(
                                {'_id': ObjectId(change_event_id)},
                                {'$set': {
                                    'status': 'failed', 'summary': 'Insufficient credits for detected updates'}}
                            )
                            return {'status': 'failed', 'message': 'Insufficient credits'}

                        actualOutdatedDocs = []

                        # Print grouped results
                        for filePath, matches in fileMatches.items():
                            print(
                                f"  File: {filePath} ({len(matches)} outdated sections)")
                            for match in matches:
                                print(
                                    f"    - Chunk {match['chunk_index']}: score {match['score']:.3f}")

                        # Create DocChange records and trigger update suggestions
                        docChangesColl = db['docchanges']
                        created_doc_changes = []

                        # 1. Fetch full content from GitHub
                        githubApp = get_github_app()
                        client = await githubApp.get_github_client(installation_id)
                        repo = client.get_repo(
                            f"{repository['githubOwner']}/{repository['name']}")

                        if send_progress_func:
                            await send_progress_func(
                                step="update_suggestion",
                                status="processing",
                                message=f"Determining if detected docs are outdated and generating updates..."
                            )

                        for filePath, matches in fileMatches.items():
                            try:
                                fileContent = repo.get_contents(
                                    filePath).decoded_content.decode()

                                # 2. Generate updates (pass ALL matches for this file)
                                updateResult = await generate_doc_updates(
                                    filePath,
                                    fileContent,
                                    matches,  # Pass all outdated chunks for this file
                                    analysis['summary'],
                                    user_api_key,
                                    analysis.get('diff_context', '')
                                )

                                if updateResult['status'] == 'success':
                                    actualOutdatedDocs.append(filePath)
                                    # 3. Store the suggested change
                                    query = {
                                        'changeEventId': ObjectId(change_event_id),
                                        'workspaceId': ObjectId(workspace_id),
                                        'filePath': filePath
                                    }

                                    doc_change_data = {
                                        'originalContent': fileContent,
                                        'suggestedContent': updateResult['updated_content'],
                                        'diffSummary': updateResult['summary'],
                                        'patches': updateResult['patches'],
                                        'affectedChunks': [m['chunk_index'] for m in matches],
                                        'status': 'pending',
                                        'updatedAt': datetime.now(timezone.utc)
                                    }

                                    existing_doc_change = await docChangesColl.find_one(query)

                                    if existing_doc_change:
                                        await docChangesColl.update_one(
                                            {'_id': existing_doc_change['_id']},
                                            {'$set': doc_change_data}
                                        )
                                        # Update the object for the list
                                        doc_change_data.update(query)
                                        doc_change_data['_id'] = existing_doc_change['_id']
                                        doc_change_data['createdAt'] = existing_doc_change.get(
                                            'createdAt')
                                    else:
                                        doc_change_data.update(query)
                                        doc_change_data['createdAt'] = datetime.now(
                                            timezone.utc)
                                        result = await docChangesColl.insert_one(doc_change_data)
                                        doc_change_data['_id'] = result.inserted_id

                                    created_doc_changes.append(doc_change_data)
                                    print(
                                        f"Successfully generated updates for {filePath} ({len(matches)} sections)")
                                elif updateResult['status'] == 'no_changes':
                                    print(
                                        f"No changes needed for {filePath} after AI review.")
                                else:
                                    print(
                                        f"Failed to generate updates for {filePath}: {updateResult.get('message', 'Unknown error')}")

                            except Exception as e:
                                print(
                                    f"Error generating updates for {filePath}: {e}")

                        if send_progress_func:
                            await send_progress_func(
                                step="processing",
                                status="processing",
                                message=analysis['summary'],
                                details={
                                    "codeChanges": original_code_changes,
                                    "potentiallyOutdatedDocs": potentiallyOutdatedDocs,
                                    "outdatedDocs": actualOutdatedDocs
                                }
                            )

                        # Deduct credits
                        await users_coll.update_one(
                            {'_id': user['_id']},
                            {'$inc': {'scanCredits': -
                                      len(potentiallyOutdatedDocs)}}
                        )

                        # Update ChangeEvent status
                        await change_events_coll.update_one(
                            {'_id': ObjectId(change_event_id)},
                            {'$set': {
                                'summary': analysis['summary'],
                                'potentiallyOutdatedDocs': potentiallyOutdatedDocs,
                                'outdatedDocs': actualOutdatedDocs
                            }}
                        )

                        pr_result = None
                        # If automationMode is 'pull-request', we need to trigger PR creation
                        if change_event.get('automationMode') == 'pull-request' and actualOutdatedDocs:
                            print(
                                f"Automation mode is pull-request for {change_event_id}. Creating/Updating PR...")
                            try:
                                if send_progress_func:
                                    await send_progress_func(
                                        step="pr_creation",
                                        status="processing",
                                        message="Creating/Updating Pull Request on GitHub..."
                                    )

                                pr_result = await create_or_update_github_pr(
                                    repository,
                                    installation_id,
                                    change_event,
                                    created_doc_changes
                                )

                            except Exception as pr_error:
                                print(
                                    f"Error creating PR in automation mode: {pr_error}")
                                if send_progress_func:
                                    await send_progress_func(
                                        step="pr_creation",
                                        status="failed",
                                        message=f"Failed to create PR: {str(pr_error)}"
                                    )

                        # Prepare update and progress data
                        update_fields = {'status': 'completed'}
                        progress_params = {
                            'step': "processing",
                            'status': "completed",
                            'message': analysis['summary'],
                            'details': {
                                "codeChanges": original_code_changes,
                                "potentiallyOutdatedDocs": potentiallyOutdatedDocs,
                                "outdatedDocs": actualOutdatedDocs
                            }
                        }

                        if pr_result and pr_result.get('prUrl'):
                            update_fields['pullRequestUrl'] = pr_result['prUrl']
                            progress_params[
                                'message'] = f"Pull Request created/updated: {pr_result['prUrl']}"
                            progress_params['details'] = {
                                "codeChanges": original_code_changes,
                                "potentiallyOutdatedDocs": potentiallyOutdatedDocs,
                                "outdatedDocs": actualOutdatedDocs,
                                "pullRequestUrl": pr_result['prUrl']
                            }

                        if send_progress_func:
                            await send_progress_func(**progress_params)

                        await change_events_coll.update_one(
                            {'_id': ObjectId(change_event_id)},
                            {'$set': update_fields}
                        )

                    else:
                        print("No potentially outdated documentation detected.")
                        if send_progress_func:
                            await send_progress_func(
                                step="outdated_detection",
                                status="completed",
                                message="No outdated documentation detected",
                                details={
                                    "codeChanges": original_code_changes,
                                    "potentiallyOutdatedDocs": [],
                                    "outdatedDocs": []
                                }
                            )
                        await change_events_coll.update_one(
                            {'_id': ObjectId(change_event_id)},
                            {'$set': {
                                'status': 'completed',
                                'summary': analysis['summary'],
                                'potentiallyOutdatedDocs': [],
                                'outdatedDocs': []
                            }}
                        )

                    print(
                        f"ChangeEvent {change_event_id} completed successfully")

                else:
                    if send_progress_func:
                        await send_progress_func(
                            step="processing",
                            status="completed",
                            message="No code changes to analyze",
                        )

                    # No commits to analyze, mark as skipped
                    await change_events_coll.update_one(
                        {'_id': ObjectId(change_event_id)},
                        {'$set': {'status': 'completed',
                                  'summary': 'No code changes to analyze'}}
                    )

                    print(
                        f"ChangeEvent {change_event_id} skipped - no code files to analyze"
                    )

            except Exception as update_suggestion_error:
                print(
                    f"Error processing code changes for {repository['name']}: {update_suggestion_error}"
                )
                if send_progress_func:
                    await send_progress_func(
                        step="update_suggestion",
                        status="failed",
                        message=f"Analysis failed: {str(update_suggestion_error)}"
                    )
                await change_events_coll.update_one(
                    {'_id': ObjectId(change_event_id)},
                    {'$set': {'status': 'failed',
                              'summary': f'Analysis failed: {str(update_suggestion_error)}'}}
                )
                raised_error = f"Analysis failed: {str(update_suggestion_error)}"
                raise

        elif len(non_doc_changed_files) == 0:

            if send_progress_func:
                await send_progress_func(
                    step="update_suggestion",
                    status="completed",
                    message="No new AI suggestions. Only documentation files were changed."
                )
            # Only doc files changed, mark as completed
            await change_events_coll.update_one(
                {'_id': ObjectId(change_event_id)},
                {'$set': {'status': 'completed',
                          'summary': 'No new AI suggestions. Only documentation files were changed.'}}
            )
            print(
                f"ChangeEvent {change_event_id} completed - only documentation files changed"
            )

        else:
            if send_progress_func:
                await send_progress_func(
                    step="update_suggestion",
                    status="skipped",
                    message="no embeddings available for analysis."
                )
            # No embeddings exist after processing, mark as skipped
            await change_events_coll.update_one(
                {'_id': ObjectId(change_event_id)},
                {'$set': {'status': 'skipped',
                          'summary': 'no embeddings available for analysis'}}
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
        raise HTTPException(
            status_code=500, detail=raised_error if raised_error else str(e))


@router.post("/process-change-event")
async def process_change_event(request: Request):
    """
    Main endpoint for processing change events from QStash
    Publishes workspace notifications and starts processing
    """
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

            # Fetch change event and workspace info for notification
            db = get_db()
            change_events_coll = db['changeevents']
            change_event = await change_events_coll.find_one({'_id': ObjectId(change_event_id)})

            if change_event:
                # Set change event state to pending again in cases of RETRYs from Qstash
                await change_events_coll.update_one(
                    {'_id': ObjectId(change_event_id)},
                    {'$set': {'status': 'pending'}}
                )
                workspace_id = str(change_event['workspaceId'])
                # Publish workspace notification that a new change event started
                # Only send if not doc-only
                if change_event.get('type') != 'doc-only':
                    await sse_manager.send_workspace_notification(
                        workspace_id,
                        notification_type="new_change_event",
                        data={
                            "changeEventId": change_event_id,
                            "status": "pending",
                            "type": change_event.get('type', 'unknown')
                        }
                    )

            # Create a progress callback that emits via SSE manager
            async def emit_progress(step, status, message, details={}, **kwargs):
                # Don't send progress for doc-only events
                if change_event and change_event.get('type') == 'doc-only':
                    return

                if kwargs:
                    details.update(kwargs)
                await sse_manager.send_progress(change_event_id, step, status, message, details)

            result = await process_change_event_handler(change_event_id, send_progress_func=emit_progress)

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


@router.post("/retry-change-event/{change_event_id}")
async def retry_change_event(change_event_id: str):
    """
    Retry a failed change event
    """
    db = get_db()
    change_events_coll = db['changeevents']
    change_event = await change_events_coll.find_one({'_id': ObjectId(change_event_id)})

    if not change_event:
        raise HTTPException(status_code=404, detail="Change event not found")

    if change_event['status'] != 'failed':
        raise HTTPException(
            status_code=400, detail="Only failed change events can be retried")

    # Reset status to pending
    await change_events_coll.update_one(
        {'_id': ObjectId(change_event_id)},
        {'$set': {'status': 'pending', 'summary': 'Retrying processing...'}}
    )

    # Create a progress callback that emits via SSE manager
    async def emit_progress(step, status, message, details={}, **kwargs):
        if kwargs:
            details.update(kwargs)
        await sse_manager.send_progress(change_event_id, step, status, message, details)

    # Start processing in the background (or just call the handler)
    # For simplicity in this route, we'll call it directly
    try:
        # We don't await it here if we want it to be truly background,
        # but for a retry triggered by user, they might want to see it start.
        import asyncio
        asyncio.create_task(process_change_event_handler(
            change_event_id, send_progress_func=emit_progress))

        return {"message": "Retry started", "status": "processing"}
    except Exception as e:
        print(f"Error starting retry: {e}")
        raise HTTPException(status_code=500, detail=str(e))


async def generate_changeevent_sse(change_event_id: str, request: Request):
    """
    Generate SSE stream for change event progress updates
    Sends current snapshot on connect, then streams live updates
    """
    queue: asyncio.Queue = asyncio.Queue()

    async def send_cb(payload: dict):
        try:
            await queue.put(payload)
        except Exception as e:
            print(f"Error queueing SSE message: {e}")

    # Register for live updates
    sse_manager.register_changeevent(change_event_id, send_cb)

    try:
        # Send current snapshot if available (for late joiners)
        snapshot = sse_manager.get_changeevent_snapshot(change_event_id)
        if snapshot:
            yield f"data: {json.dumps({'snapshot': True, 'payload': snapshot})}\n\n"

        # Stream live updates with heartbeat
        while True:
            try:
                # Wait for message with 15s timeout for heartbeat
                payload = await asyncio.wait_for(queue.get(), timeout=15.0)
                yield f"data: {json.dumps({'snapshot': False, 'payload': payload})}\n\n"
            except asyncio.TimeoutError:
                # Send heartbeat comment (keeps connection alive)
                yield ": ping\n\n"

            # Check if client disconnected
            if await request.is_disconnected():
                print(
                    f"Client disconnected from changeevent stream: {change_event_id}")
                break

    except Exception as e:
        print(f"Error in SSE stream: {e}")
        yield f"data: {json.dumps({'error': str(e)})}\n\n"
    finally:
        sse_manager.unregister_changeevent(change_event_id, send_cb)


@router.get("/events/changeevent/{change_event_id}")
async def changeevent_stream(change_event_id: str, request: Request):
    """
    SSE endpoint for streaming change event progress updates
    Clients connect here to receive real-time progress of a change event
    """

    # TODO: Add authentication/authorization to verify user can access this change event
    return StreamingResponse(
        generate_changeevent_sse(change_event_id, request),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        }
    )


async def generate_workspace_sse(workspace_id: str, request: Request):
    """
    Generate SSE stream for workspace notifications
    Sends current snapshot on connect, then streams live updates
    """
    queue: asyncio.Queue = asyncio.Queue()

    async def send_cb(payload: dict):
        try:
            await queue.put(payload)
        except Exception as e:
            print(f"Error queueing workspace SSE message: {e}")

    # Register for workspace notifications
    sse_manager.register_workspace(workspace_id, send_cb)

    try:
        # Send current snapshot if available (for late joiners)
        snapshot = sse_manager.get_workspace_snapshot(workspace_id)
        if snapshot:
            yield f"data: {json.dumps({'snapshot': True, 'payload': snapshot})}\n\n"

        # Stream notifications with heartbeat
        while True:
            try:
                # Wait for message with 15s timeout for heartbeat
                payload = await asyncio.wait_for(queue.get(), timeout=15.0)
                yield f"data: {json.dumps({'snapshot': False, 'payload': payload})}\n\n"
            except asyncio.TimeoutError:
                # Send heartbeat comment
                yield ": ping\n\n"

            # Check if client disconnected
            if await request.is_disconnected():
                print(
                    f"Client disconnected from workspace stream: {workspace_id}")
                break

    except Exception as e:
        print(f"Error in workspace SSE stream: {e}")
        yield f"data: {json.dumps({'error': str(e)})}\n\n"
    finally:
        sse_manager.unregister_workspace(workspace_id, send_cb)


@router.get("/events/workspace/{workspace_id}")
async def workspace_stream(workspace_id: str, request: Request):
    """
    SSE endpoint for workspace notifications
    Clients connect here to be notified of new change events and processing status
    """
    # TODO: Add authentication/authorization to verify user owns/is member of this workspace
    return StreamingResponse(
        generate_workspace_sse(workspace_id, request),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        }
    )
