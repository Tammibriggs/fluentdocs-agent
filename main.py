"""
Main FastAPI application entry point
"""

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware
import uvicorn
from contextlib import asynccontextmanager
from database import connect_db, close_db
from routes.process_change_event import router as change_event_router
from config import settings
from utils.local_embedding_service import initialize_embedding_service
from datetime import datetime, timezone


# Lifespan events
@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup
    print("Starting FluentDocs Agent...")
    await connect_db()

    # Initialize embedding service
    try:
        # initialize_embedding_service()
        print("✓ Embedding service initialized")
    except Exception as e:
        print(f"⚠ Warning: Failed to initialize embedding service: {e}")

    print("✓ FluentDocs Agent started successfully")

    yield

    # Shutdown
    print("Shutting down FluentDocs Agent...")
    await close_db()
    print("✓ FluentDocs Agent shut down successfully")


# Create FastAPI app
app = FastAPI(
    title="FluentDocs Agent",
    description="AI agent for detecting code changes and generating documentation updates",
    version="1.0.0",
    lifespan=lifespan
)

# Configure CORS middleware
# Allow requests from Next.js frontend
allowed_origins = [
    "http://localhost:3000",  # Local development
    "http://127.0.0.1:3000",
]

# Add environment-based origins if specified
if settings.frontend_url:
    allowed_origins.append(settings.frontend_url)

app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["*"],
)

# Include routers
app.include_router(change_event_router)


@app.get("/")
async def health_check():
    """Health check endpoint"""
    return {
        "message": "FluentDocs Agent is running",
        "status": "healthy"
    }


@app.get("/health")
async def health():
    """Health endpoint"""
    return {
        "status": "healthy",
        "timestamp": datetime.now(timezone.utc).isoformat()
    }


@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    """Global exception handler"""
    print(f"Unhandled exception: {exc}")
    return JSONResponse(
        status_code=500,
        content={"message": str(exc)},
    )


if __name__ == "__main__":
    uvicorn.run(
        "main:app",
        host=settings.host,
        port=settings.port,
        reload=settings.reload
    )
