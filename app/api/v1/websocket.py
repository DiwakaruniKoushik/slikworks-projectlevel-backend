# app/api/v1/websocket.py

"""
WebSocket Manager for Real-time Collaboration
Handles WebSocket connections and broadcasts events to connected clients
"""

import logging
import json
from typing import Dict, Set

import httpx
from bson import ObjectId
from fastapi import APIRouter, WebSocket, WebSocketDisconnect, Query

from app.config import settings
from app.db import get_database
from app.middleware.auth import get_mongo_user_id

logger = logging.getLogger(__name__)


class ConnectionManager:
    """
    Manages WebSocket connections and rooms (projects)
    """
    
    def __init__(self):
        # Map of project_id -> set of WebSocket connections
        self.project_rooms: Dict[str, Set[WebSocket]] = {}
        # Map of WebSocket -> user info
        self.connection_info: Dict[WebSocket, dict] = {}
    
    async def connect(self, websocket: WebSocket, project_id: str, user_email: str, user_id: str):
        """
        Accept WebSocket connection and add to project room
        
        Args:
            websocket: WebSocket connection
            project_id: Project ID to join
            user_email: User's email
            user_id: User's MongoDB ID
        """
        await websocket.accept()
        
        # Add to project room
        if project_id not in self.project_rooms:
            self.project_rooms[project_id] = set()
        
        self.project_rooms[project_id].add(websocket)
        
        # Store connection info
        self.connection_info[websocket] = {
            "project_id": project_id,
            "user_email": user_email,
            "user_id": user_id
        }
        
        logger.info(f"✅ WebSocket connected: {user_email} joined project {project_id}")
        logger.info(f"📊 Project {project_id} now has {len(self.project_rooms[project_id])} connections")
    
    def disconnect(self, websocket: WebSocket):
        """
        Remove WebSocket connection from all rooms
        
        Args:
            websocket: WebSocket connection to remove
        """
        if websocket not in self.connection_info:
            return
        
        connection_info = self.connection_info[websocket]
        project_id = connection_info["project_id"]
        user_email = connection_info["user_email"]
        
        # Remove from project room
        if project_id in self.project_rooms:
            self.project_rooms[project_id].discard(websocket)
            
            # Remove empty rooms
            if len(self.project_rooms[project_id]) == 0:
                del self.project_rooms[project_id]
                logger.info(f"🗑️ Removed empty room: {project_id}")
        
        # Remove connection info
        del self.connection_info[websocket]
        
        logger.info(f"👋 WebSocket disconnected: {user_email} left project {project_id}")
        
    async def send_to_user(self, email: str, message: dict):
        """Send a message to all connections beloging to a specific user email."""
        email_lower = email.lower().strip()
        message_json = json.dumps(message)
        failed = []
        
        for ws, info in self.connection_info.items():
            if info.get("user_email", "").lower().strip() == email_lower:
                try:
                    await ws.send_text(message_json)
                except Exception as e:
                    logger.error(f"Failed to send to {email_lower}: {e}")
                    failed.append(ws)
                    
        for ws in failed:
            self.disconnect(ws)
    
    async def broadcast_to_project(self, project_id: str, message: dict, exclude: WebSocket = None):
        """
        Broadcast a message to all connections in a project room
        
        Args:
            project_id: Project ID to broadcast to
            message: Message dict to send
            exclude: Optional WebSocket to exclude from broadcast
        """
        if project_id not in self.project_rooms:
            logger.warning(f"⚠️ No connections in project {project_id} to broadcast to")
            return
        
        # Convert message to JSON
        message_json = json.dumps(message)
        
        # Get all connections in room
        connections = self.project_rooms[project_id].copy()
        
        # Remove failed connections
        failed_connections = []
        
        for connection in connections:
            if connection == exclude:
                continue
            
            try:
                await connection.send_text(message_json)
            except Exception as e:
                logger.error(f"❌ Failed to send message to connection: {e}")
                failed_connections.append(connection)
        
        # Clean up failed connections
        for connection in failed_connections:
            self.disconnect(connection)

        successful_count = len(connections) - len(failed_connections) - (1 if exclude else 0)
        logger.info(f"📤 Broadcasted to {successful_count} connections in project {project_id}")
    
    async def send_to_connection(self, websocket: WebSocket, message: dict):
        """
        Send a message to a specific WebSocket connection
        
        Args:
            websocket: WebSocket connection
            message: Message dict to send
        """
        try:
            message_json = json.dumps(message)
            await websocket.send_text(message_json)
        except Exception as e:
            logger.error(f"❌ Failed to send message: {e}")
            self.disconnect(websocket)


# Global connection manager instance
manager = ConnectionManager()


def get_connection_manager() -> ConnectionManager:
    """Get the global connection manager instance"""
    return manager


# ============================================================================
# WebSocket Routes
# ============================================================================

router = APIRouter()


async def verify_websocket_token(token: str) -> dict:
    """
    Verify Supabase token for WebSocket connection
    
    Args:
        token: JWT token
        
    Returns:
        User data dict
        
    Raises:
        Exception: If token is invalid
    """
    try:
        async with httpx.AsyncClient() as client:
            response = await client.get(
                f"{settings.SUPABASE_URL}/auth/v1/user",
                headers={
                    "Authorization": f"Bearer {token}",
                    "apikey": settings.SUPABASE_ANON_KEY,
                }
            )
            
            if response.status_code != 200:
                raise Exception("Invalid token")
            
            return response.json()
    except Exception as e:
        logger.error(f"❌ WebSocket token verification failed: {e}")
        raise


@router.websocket("/ws/{project_id}")
async def websocket_endpoint(
    websocket: WebSocket,
    project_id: str,
    token: str = Query(..., description="Supabase JWT token")
):
    """
    WebSocket endpoint for real-time collaboration
    
    Query params:
        token: Supabase JWT token for authentication
    
    Events sent to client:
        - connection:success - Successfully connected
        - project:updated - Project name/description changed
        - member:added - New member invited
        - member:removed - Member removed
        - member:role_changed - Member role updated
        - member:accepted - Member accepted invitation
        - pong - Response to ping (keepalive)
    """
    try:
        # Verify token
        user_data = await verify_websocket_token(token)
        user_email = user_data["email"]
        supabase_user_id = user_data["id"]
        
        logger.info(f"🔐 WebSocket auth verified for: {user_email}")
        
        # Get MongoDB user ID
        db = get_database()
        
        # Create a simple user object for get_mongo_user_id
        class SimpleUser:
            def __init__(self, user_id, email):
                self.id = user_id
                self.email = email
        
        simple_user = SimpleUser(supabase_user_id, user_email)
        mongo_user_id = await get_mongo_user_id(simple_user, db)
        
        # Verify user has access to project
        try:
            project = await db.projects.find_one({"_id": ObjectId(project_id)})
        except Exception:
            logger.error(f"❌ Invalid project ID: {project_id}")
            await websocket.close(code=1003, reason="Invalid project ID")
            return
        
        if not project:
            logger.error(f"❌ Project not found: {project_id}")
            await websocket.close(code=1003, reason="Project not found")
            return
        
        # Check if user has access
        is_owner = str(project.get("userId")) == mongo_user_id
        members = project.get("members", [])
        is_member = any(
            m.get("userId") == mongo_user_id and m.get("status") == "accepted"
            for m in members
        )
        
        if not is_owner and not is_member:
            logger.error(f"❌ Access denied for {user_email} to project {project_id}")
            await websocket.close(code=1003, reason="Access denied")
            return
        
        # Connect to project room
        await manager.connect(websocket, project_id, user_email, mongo_user_id)
        
        # Send connection success message
        await manager.send_to_connection(websocket, {
            "type": "connection:success",
            "data": {
                "project_id": project_id,
                "message": "Connected to project"
            }
        })
        
        # Keep connection alive and handle incoming messages
        try:
            while True:
                # Wait for messages from client (heartbeat, etc.)
                data = await websocket.receive_text()
                
                # Handle ping/pong for keepalive
                message = json.loads(data)
                if message.get("type") == "ping":
                    await manager.send_to_connection(websocket, {
                        "type": "pong",
                        "timestamp": message.get("timestamp")
                    })
                
        except WebSocketDisconnect:
            manager.disconnect(websocket)
            logger.info(f"👋 Client disconnected: {user_email}")
        except Exception as e:
            logger.error(f"❌ WebSocket error: {e}")
            manager.disconnect(websocket)
    
    except Exception as e:
        logger.error(f"❌ WebSocket connection error: {e}")
        try:
            await websocket.close(code=1011, reason="Internal error")
        except:
            pass