# app/api/v1/projects.py (UPDATE)

"""
Projects API Routes
Handles project CRUD operations with real-time WebSocket broadcasts
"""

import logging
from datetime import datetime
from typing import Annotated

from bson import ObjectId
from fastapi import APIRouter, Depends, HTTPException, status

from app.db import get_database
from app.middleware.auth import SupabaseUser, verify_supabase_token, get_mongo_user_id
from app.models.project import (
    Project,
    ProjectCreate,
    ProjectUpdate,
    ProjectListResponse,
    ProjectResponse,
    HasAnalysis,
)
from app.api.v1.websocket import get_connection_manager  # ← ADD THIS

logger = logging.getLogger(__name__)

router = APIRouter()


def format_project(project: dict, mongo_user_id: str) -> dict:
    """
    Format MongoDB project document to API response format
    
    Args:
        project: MongoDB project document
        mongo_user_id: Current user's MongoDB ID
        
    Returns:
        Formatted project dict
    """
    is_owner = str(project.get("userId")) == mongo_user_id
    
    # Check if user is in members array
    members = project.get("members", [])
    member = next(
        (m for m in members if m.get("userId") == mongo_user_id and m.get("status") == "accepted"),
        None
    )
    
    # Determine user role
    user_role = member["role"] if member else ("admin" if is_owner else "reviewer")
    
    return {
        "id": str(project["_id"]),
        "name": project["name"],
        "description": project.get("description", ""),
        "ownerId": str(project.get("userId", "")),
        "createdAt": project.get("createdAt", datetime.utcnow()).isoformat(),
        "updatedAt": project.get("updatedAt", datetime.utcnow()).isoformat(),
        "hasAnalysis": {
            "fmea": project.get("hasAnalysis", {}).get("fmea", False),
            "fmeda": project.get("hasAnalysis", {}).get("fmeda", False),
            "fta": project.get("hasAnalysis", {}).get("fta", False),
            "sotif": project.get("hasAnalysis", {}).get("sotif", False),
            "hara": project.get("hasAnalysis", {}).get("hara", False),
        },
        "userRole": user_role,
        "isOwner": is_owner,
    }


@router.get("", response_model=ProjectListResponse)
async def get_all_projects(
    user: Annotated[SupabaseUser, Depends(verify_supabase_token)]
):
    """
    Get all projects for authenticated user
    Returns projects where user is owner or accepted member
    """
    logger.info(f"📋 GET /projects - User: {user.email}")
    
    db = get_database()
    mongo_user_id = await get_mongo_user_id(user, db)
    
    # Find projects where user is owner OR accepted member
    projects_cursor = db.projects.find({
        "$or": [
            {"userId": ObjectId(mongo_user_id)},
            {
                "members": {
                    "$elemMatch": {
                        "userId": mongo_user_id,
                        "status": "accepted"
                    }
                }
            }
        ]
    }).sort("createdAt", -1)
    
    projects = await projects_cursor.to_list(length=None)
    
    formatted_projects = [
        format_project(project, mongo_user_id)
        for project in projects
    ]
    
    logger.info(f"✅ Found {len(formatted_projects)} projects")
    
    return {
        "projects": formatted_projects,
        "total": len(formatted_projects)
    }


@router.get("/{project_id}", response_model=ProjectResponse)
async def get_project(
    project_id: str,
    user: Annotated[SupabaseUser, Depends(verify_supabase_token)]
):
    """
    Get a single project by ID
    User must be owner or accepted member
    """
    logger.info(f"📋 GET /projects/{project_id} - User: {user.email}")
    
    db = get_database()
    mongo_user_id = await get_mongo_user_id(user, db)
    
    # Find project
    try:
        project = await db.projects.find_one({"_id": ObjectId(project_id)})
    except Exception as e:
        logger.error(f"❌ Invalid project ID format: {project_id}")
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid project ID"
        )
    
    if not project:
        logger.error(f"❌ Project not found: {project_id}")
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Project not found"
        )
    
    # Check access
    is_owner = str(project.get("userId")) == mongo_user_id
    members = project.get("members", [])
    is_member = any(
        m.get("userId") == mongo_user_id and m.get("status") == "accepted"
        for m in members
    )
    
    if not is_owner and not is_member:
        logger.error(f"❌ Access denied for user {user.email} to project {project_id}")
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied"
        )
    
    formatted_project = format_project(project, mongo_user_id)
    
    logger.info(f"✅ Project retrieved: {project['name']}")
    
    return {"project": formatted_project}


@router.post("", response_model=Project, status_code=status.HTTP_201_CREATED)
async def create_project(
    project_data: ProjectCreate,
    user: Annotated[SupabaseUser, Depends(verify_supabase_token)]
):
    """
    Create a new project
    Owner is automatically added as admin member
    """
    logger.info(f"🔵 POST /projects - User: {user.email}, Name: {project_data.name}")
    
    db = get_database()
    mongo_user_id = await get_mongo_user_id(user, db)
    
    now = datetime.utcnow()
    
    # Create new project with owner as admin member
    new_project = {
        "name": project_data.name,
        "description": project_data.description or "",
        "userId": ObjectId(mongo_user_id),
        "members": [
            {
                "userId": mongo_user_id,
                "email": user.email,
                "role": "admin",
                "status": "accepted",
                "invitedAt": now,
                "acceptedAt": now,
            }
        ],
        "createdAt": now,
        "updatedAt": now,
        "hasAnalysis": {
            "fmea": False,
            "fmeda": False,
            "fta": False,
            "sotif": False,
            "hara": False,
        }
    }
    
    result = await db.projects.insert_one(new_project)
    
    logger.info(f"✅ Project created: {result.inserted_id}")
    
    # Return formatted project
    new_project["_id"] = result.inserted_id
    return format_project(new_project, mongo_user_id)


@router.patch("/{project_id}", response_model=ProjectResponse)
async def update_project(
    project_id: str,
    updates: ProjectUpdate,
    user: Annotated[SupabaseUser, Depends(verify_supabase_token)]
):
    """
    Update project name and/or description
    Only admin or editor can update
    Broadcasts update to all connected users
    """
    logger.info(f"🔵 PATCH /projects/{project_id} - User: {user.email}")
    
    db = get_database()
    mongo_user_id = await get_mongo_user_id(user, db)
    
    # Find project
    try:
        project = await db.projects.find_one({"_id": ObjectId(project_id)})
    except Exception:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid project ID"
        )
    
    if not project:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Project not found"
        )
    
    # Check permissions (admin or editor)
    members = project.get("members", [])
    member = next(
        (m for m in members if m.get("userId") == mongo_user_id and m.get("status") == "accepted"),
        None
    )
    
    if not member or member["role"] not in ["admin", "editor"]:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only admin or editor can update project"
        )
    
    # Prepare updates
    update_fields = {"updatedAt": datetime.utcnow()}
    
    if updates.name is not None:
        update_fields["name"] = updates.name
    
    if updates.description is not None:
        update_fields["description"] = updates.description
    
    # Update project
    await db.projects.update_one(
        {"_id": ObjectId(project_id)},
        {"$set": update_fields}
    )
    
    # Fetch updated project
    updated_project = await db.projects.find_one({"_id": ObjectId(project_id)})
    
    logger.info(f"✅ Project updated: {project_id}")
    
    # ✅ BROADCAST WEBSOCKET EVENT
    manager = get_connection_manager()
    logger.info(f"📡 Broadcasting project:updated to project {project_id}")
    logger.info(f"📡 Active rooms: {list(manager.project_rooms.keys())}")
    logger.info(f"📡 Connections in this room: {len(manager.project_rooms.get(project_id, []))}")

    await manager.broadcast_to_project(
        project_id,
        {
            "type": "project:updated",
            "data": {
                "projectId": project_id,
                "name": updated_project["name"],
                "description": updated_project.get("description", ""),
                "updatedBy": user.email,
                "updatedAt": updated_project["updatedAt"].isoformat()
            }
        }
    )
    logger.info(f"✅ Broadcast complete for project {project_id}")
    
    return {"project": format_project(updated_project, mongo_user_id)}


@router.delete("/{project_id}")
async def delete_project(
    project_id: str,
    user: Annotated[SupabaseUser, Depends(verify_supabase_token)]
):
    """
    Delete a project
    Only owner can delete
    Broadcasts deletion to all connected users
    """
    logger.info(f"🔴 DELETE /projects/{project_id} - User: {user.email}")
    
    db = get_database()
    mongo_user_id = await get_mongo_user_id(user, db)
    
    # Find project
    try:
        project = await db.projects.find_one({"_id": ObjectId(project_id)})
    except Exception:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid project ID"
        )
    
    if not project:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Project not found"
        )
    
    # Check if user is owner
    if str(project.get("userId")) != mongo_user_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only project owner can delete project"
        )
    
    # Delete project
    await db.projects.delete_one({"_id": ObjectId(project_id)})
    
    logger.info(f"✅ Project deleted: {project_id}")
    
    # ✅ BROADCAST WEBSOCKET EVENT
    manager = get_connection_manager()
    await manager.broadcast_to_project(
        project_id,
        {
            "type": "project:deleted",
            "data": {
                "projectId": project_id,
                "deletedBy": user.email
            }
        }
    )
    
    return {"success": True, "message": "Project deleted successfully"}