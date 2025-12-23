# FluentDocs Agent - FastAPI Version

An AI agent that connects to GitHub repositories, detects code changes on each push event, identifies potentially outdated documentation, generates suggested updates with an LLM, and either auto-creates pull requests or suggests documentation updates.

## Overview

The FluentDocs Agent is a backend service built with FastAPI that:

1. **Detects Code Changes**: Monitors GitHub push events and analyzes what code has changed
2. **Analyzes Impact**: Uses Gemini AI to generate summaries of code changes and their impact on documentation
3. **Finds Outdated Docs**: Uses vector search to identify documentation sections that may be affected by code changes
4. **Generates Suggestions**: Creates documentation update suggestions based on code changes
5. **Provides Dashboard**: Integrates with the main FluentDocs dashboard for review and approval

## Architecture

### Core Components

- **FastAPI Application**: REST API for handling change events and queries
- **MongoDB**: Stores repositories, installations, change events, and embeddings
- **Vector Search**: MongoDB Atlas Vector Search for finding related documentation
- **GitHub Integration**: Uses GitHub App for secure repository access
- **Gemini AI**: Generates code change summaries and documentation suggestions
- **Embedding Service**: External service for generating text embeddings

### Data Models

- **ChangeEvent**: Represents a push event with commits and file changes
- **Repository**: GitHub repository configuration with documentation paths
- **Installation**: GitHub App installation information
- **DocEmbedding**: Vector embeddings of documentation chunks
- **DocChange**: Suggested documentation changes
- **Workspace**: Logical grouping of repositories

## Setup

### Prerequisites

- Python 3.8+
- MongoDB Atlas (with Vector Search enabled)
- GitHub App credentials
- Gemini API key
- Embedding service running (e.g., sentence-transformers)

### Installation

```bash
# Clone the repository
cd fluentdocs-agent-fastapi

# Create virtual environment
python -m venv venv
source venv/bin/activate  # On Windows: venv\Scripts\activate

# Install dependencies
pip install -r requirements.txt

# Copy environment template
cp .env.example .env

# Edit .env with your credentials
nano .env
```

### Environment Variables

```env
# MongoDB connection string
MONGODB_URI=mongodb+srv://user:password@cluster.mongodb.net/database

# Gemini AI API key
GEMINI_API_KEY=your_api_key

# External embedding service URL
EMBEDDING_SERVICE_URL=http://localhost:5000

# GitHub App credentials
GITHUB_APP_ID=your_app_id
GITHUB_PRIVATE_KEY=your_private_key

# QStash webhook verification keys
QSTASH_CURRENT_SIGNING_KEY=your_key
QSTASH_NEXT_SIGNING_KEY=your_key

# Server configuration
PORT=3001
HOST=0.0.0.0
```

## Running the Application

### Development

```bash
# Install development dependencies
pip install uvicorn[standard]

# Run with auto-reload
uvicorn main:app --reload --port 3001
```

### Production

```bash
# Run with Gunicorn (recommended for production)
gunicorn -w 4 -k uvicorn.workers.UvicornWorker main:app --bind 0.0.0.0:3001
```

## API Endpoints

### Health Check

```
GET /
GET /health
```

### Process Change Event

```
POST /api/process-change-event
```

Request body:
```json
{
  "changeEventId": "mongodb_object_id"
}
```

Header:
```
upstash-signature: <QStash signature>
```

## Project Structure

```
fluentdocs-agent-fastapi/
├── main.py                 # FastAPI application entry point
├── config.py              # Configuration and settings
├── database.py            # MongoDB connection
├── models.py              # Pydantic data models
├── requirements.txt       # Python dependencies
├── .env.example          # Environment template
├── routes/
│   └── process_change_event.py  # Change event processing endpoint
└── utils/
    ├── github_app.py                 # GitHub App authentication
    ├── embedding_service.py           # Embedding service client
    ├── chunk_document.py              # Document chunking
    ├── code_change_analyzer.py        # Code analysis with Gemini
    ├── doc_embedding_handler.py       # Documentation embedding
    ├── doc_outdatedness_detector.py   # Vector search for outdated docs
    └── file_history_tracker.py        # File change tracking
```

## Key Features

### Code Change Analysis

The agent analyzes code changes using:
- Commit messages
- Actual code diffs
- File change tracking across commits
- Gemini AI for intelligent summarization

### Documentation Detection

Uses MongoDB Atlas Vector Search to find documentation sections related to code changes:
- 384-dimensional embeddings (Sentence Transformers)
- Cosine similarity scoring
- Filtered by workspace for multi-tenancy

### File Handling

Properly handles complex file histories:
- Files added then removed in same push
- File modifications across multiple commits
- Binary vs text files
- Large files with truncated diffs

## Integration with Main Application

The agent integrates with the main FluentDocs dashboard:
- Change events are created by the webhook integration
- Documentation suggestions appear in the dashboard
- Users can review and apply changes through the UI
- Applied changes can be auto-committed to GitHub

## Security

- GitHub App provides secure repository access (no personal tokens)
- QStash signature verification for webhook requests
- JWT tokens for GitHub API authentication
- Private key stored in environment variables
- MongoDB authentication for data access

## Performance Considerations

- Batch processing of embeddings (5 texts per request)
- Async/await throughout for concurrency
- Indexed MongoDB queries
- Vector search with numCandidates optimization
- Connection pooling for external services

## Troubleshooting

### Vector Search Not Found

If you see "Invalid PipelineOperator" errors, ensure:
1. MongoDB Atlas cluster is M10+ tier (Vector Search requires paid tier)
2. Vector search index is created on the doc_embeddings collection
3. Index name matches `doc_embedding_vector_index`

### Embedding Service Errors

Ensure the embedding service is running:
```bash
# Check health
curl http://localhost:5000/health
```

### GitHub Authentication Issues

Verify:
- GitHub App ID is correct
- Private key is properly formatted with newlines
- Installation has access to the repository

## Contributing

When adding new features:
1. Follow the existing code structure
2. Add type hints for all functions
3. Handle errors gracefully with logging
4. Test with real GitHub data when possible
5. Update documentation

## License

ISC
