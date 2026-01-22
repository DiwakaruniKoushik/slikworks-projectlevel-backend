# app/main.py (UPDATE)

"""
Main FastAPI application for Collaboration Backend
Handles projects, members, and real-time updates via WebSockets
"""

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.config import settings
from app.db import close_mongo_connection, connect_to_mongo
from app.api.v1 import invitations, projects, members, users, websocket, webhooks

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Startup and shutdown events"""
    logger.info("🚀 Collaboration Backend starting up...")
    await connect_to_mongo()
    logger.info("✅ MongoDB connected")
    yield
    logger.info("👋 Collaboration Backend shutting down...")
    await close_mongo_connection()
    logger.info("✅ MongoDB disconnected")


app = FastAPI(
    title="SLIKWORKS Collaboration API",
    description="Handles authentication, projects, members, and real-time collaboration",
    version="1.0.0",
    lifespan=lifespan,
)

# CORS configuration
app.add_middleware(
    CORSMiddleware,
    allow_origin_regex=r"https://.*\.vercel\.app",  # Matches ANY Vercel URL
    allow_origins=[
        "http://localhost:3000",
        "http://localhost:3001", 
        "http://127.0.0.1:3000",
        "http://127.0.0.1:3001",
        "https://slikworks.app",
        "https://www.slikworks.app",
        "https://slikworks-frontend.vercel.app",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["Set-Cookie"],
)

# Register API routes
app.include_router(projects.router, prefix="/api/v1/projects", tags=["projects"])
app.include_router(members.router, prefix="/api/v1/projects", tags=["members"])
app.include_router(websocket.router, prefix="/api/v1/projects", tags=["websocket"])  
app.include_router(invitations.router, prefix="/api/v1/invitations", tags=["invitations"])
app.include_router(webhooks.router, prefix="/api/v1/webhooks", tags=["webhooks"])
app.include_router(users.router, prefix="/api/v1/users", tags=["users"])

@app.get("/")
async def root():
    """Root endpoint"""
    return {
        "message": "SLIKWORKS Collaboration API",
        "status": "running",
        "version": "1.0.0"
    }


@app.get("/health")
async def health_check():
    """Health check endpoint"""
    return {"status": "healthy"}