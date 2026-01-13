# app/main.py (UPDATE)

"""
Main FastAPI application for Collaboration Backend
Handles projects, members, and real-time updates via WebSockets
"""

import logging
import re
from contextlib import asynccontextmanager

from fastapi import FastAPI, Response
from fastapi.middleware.cors import CORSMiddleware

from app.config import settings
from app.db import close_mongo_connection, connect_to_mongo
from app.api.v1 import projects, members, websocket  # ← ADD websocket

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
# app.add_middleware(
#     CORSMiddleware,
#     allow_origins=settings.CORS_ORIGINS,
#     allow_credentials=True,
#     allow_methods=["*"],
#     allow_headers=["*"],
#     expose_headers=["Set-Cookie"],
# )
def is_origin_allowed(origin: str) -> bool:
    """
    Check if origin is allowed using pattern matching
    Supports wildcards like *.vercel.app
    """
    allowed_patterns = [
        r"^http://localhost:\d+$",  # localhost with any port
        r"^http://127\.0\.0\.1:\d+$",  # 127.0.0.1 with any port
        r"^https://slikworks\.app$",  # Production domain
        r"^https://www\.slikworks\.app$",  # Production www
        r"^https://.*\.vercel\.app$",  # ANY Vercel deployment
        r"^https://slikworks-frontend.*\.vercel\.app$",  # Your specific Vercel deployments
    ]
    
    for pattern in allowed_patterns:
        if re.match(pattern, origin):
            return True
    
    return False

# Custom CORS middleware with wildcard support
@app.middleware("http")
async def cors_middleware(request, call_next):
    origin = request.headers.get("origin")
    
    response = await call_next(request)
    
    if origin and is_origin_allowed(origin):
        response.headers["Access-Control-Allow-Origin"] = origin
        response.headers["Access-Control-Allow-Credentials"] = "true"
        response.headers["Access-Control-Allow-Methods"] = "*"
        response.headers["Access-Control-Allow-Headers"] = "*"
        response.headers["Access-Control-Expose-Headers"] = "Set-Cookie"
    
    return response

# Handle preflight requests
@app.options("/{path:path}")
async def preflight_handler(request):
    origin = request.headers.get("origin")
    
    if origin and is_origin_allowed(origin):
        return Response(
            status_code=200,
            headers={
                "Access-Control-Allow-Origin": origin,
                "Access-Control-Allow-Credentials": "true",
                "Access-Control-Allow-Methods": "*",
                "Access-Control-Allow-Headers": "*",
                "Access-Control-Max-Age": "3600",
            }
        )
    
    return Response(status_code=403)

# Register API routes
app.include_router(projects.router, prefix="/api/v1/projects", tags=["projects"])
app.include_router(members.router, prefix="/api/v1/projects", tags=["members"])
app.include_router(websocket.router, prefix="/api/v1/projects", tags=["websocket"])  # ← ADD THIS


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