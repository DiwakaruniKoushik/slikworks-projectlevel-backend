# app/api/v1/invitations.py

"""
Invitations API Routes
Handles invitation acceptance and rejection with WebSocket broadcasts
"""

import logging
from datetime import datetime
from typing import Annotated

from bson import ObjectId
from fastapi import APIRouter, Depends, HTTPException, status

from app.db import get_database
from app.middleware.auth import SupabaseUser, verify_supabase_token, get_mongo_user_id
from app.api.v1.websocket import get_connection_manager

logger = logging.getLogger(__name__)

router = APIRouter()


@router.post("/{invitation_id}/accept")
async def accept_invitation(
    invitation_id: str,
    user: Annotated[SupabaseUser, Depends(verify_supabase_token)]
):
    """
    Accept a project invitation
    Updates member status to 'accepted' and broadcasts to all project members
    """
    logger.info(f"🔵 POST /invitations/{invitation_id}/accept - User: {user.email}")
    
    db = get_database()
    mongo_user_id = await get_mongo_user_id(user, db)
    
    # Find invitation
    invitation = await db.invitations.find_one({"invitationId": invitation_id})
    
    if not invitation:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Invitation not found"
        )
    
    # Verify invitation is for this user
    if invitation["email"] != user.email:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This invitation is not for you"
        )
    
    # Check if already processed
    if invitation["status"] != "pending":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invitation already {invitation['status']}"
        )
    
    # Check if expired
    if datetime.utcnow() > invitation["expiresAt"]:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invitation has expired"
        )
    
    project_id = invitation["projectId"]
    
    # Update project: set userId and acceptedAt for this member
    now = datetime.utcnow()
    result = await db.projects.update_one(
        {
            "_id": ObjectId(project_id),
            "members.invitationId": invitation_id
        },
        {
            "$set": {
                "members.$.userId": mongo_user_id,
                "members.$.acceptedAt": now,
                "members.$.status": "accepted"
            }
        }
    )
    
    if result.modified_count == 0:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Invitation not found in project"
        )
    
    # Update invitation status
    await db.invitations.update_one(
        {"invitationId": invitation_id},
        {
            "$set": {
                "status": "accepted",
                "acceptedAt": now
            }
        }
    )
    
    logger.info(f"✅ Invitation accepted: {user.email} joined project {project_id}")
    
    # ✅ BROADCAST WEBSOCKET EVENT
    manager = get_connection_manager()
    await manager.broadcast_to_project(
        project_id,
        {
            "type": "member:accepted",
            "data": {
                "projectId": project_id,
                "email": user.email,
                "role": invitation["role"]
            }
        }
    )
    
    return {
        "success": True,
        "message": "Invitation accepted",
        "projectId": project_id
    }


@router.post("/{invitation_id}/reject")
async def reject_invitation(
    invitation_id: str,
    user: Annotated[SupabaseUser, Depends(verify_supabase_token)]
):
    """
    Reject a project invitation
    Removes member from project and broadcasts to all project members
    """
    logger.info(f"🔵 POST /invitations/{invitation_id}/reject - User: {user.email}")
    
    db = get_database()
    mongo_user_id = await get_mongo_user_id(user, db)
    
    # Find invitation
    invitation = await db.invitations.find_one({"invitationId": invitation_id})
    
    if not invitation:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Invitation not found"
        )
    
    # Verify invitation is for this user
    if invitation["email"] != user.email:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This invitation is not for you"
        )
    
    # Check if already processed
    if invitation["status"] != "pending":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invitation already {invitation['status']}"
        )
    
    project_id = invitation["projectId"]
    
    # Remove member from project
    await db.projects.update_one(
        {"_id": ObjectId(project_id)},
        {"$pull": {"members": {"invitationId": invitation_id}}}
    )
    
    # Update invitation status
    now = datetime.utcnow()
    await db.invitations.update_one(
        {"invitationId": invitation_id},
        {
            "$set": {
                "status": "rejected",
                "rejectedAt": now
            }
        }
    )
    
    logger.info(f"✅ Invitation rejected: {user.email} declined project {project_id}")
    
    # ✅ BROADCAST WEBSOCKET EVENT
    manager = get_connection_manager()
    await manager.broadcast_to_project(
        project_id,
        {
            "type": "member:rejected",
            "data": {
                "projectId": project_id,
                "email": user.email
            }
        }
    )
    
    return {
        "success": True,
        "message": "Invitation rejected"
    }

# app/api/v1/invitations.py (ADD THIS ENDPOINT)

@router.get("")
async def get_pending_invitations(
    user: Annotated[SupabaseUser, Depends(verify_supabase_token)]
):
    """
    Get all pending invitations for the current user
    """
    logger.info(f"🔵 GET /invitations - User: {user.email}")
    
    db = get_database()
    
    # Find all pending invitations for this user's email
    cursor = db.invitations.find({
        "email": user.email,
        "status": "pending"
    }).sort("createdAt", -1)  # Most recent first
    
    invitations = await cursor.to_list(length=100)
    
    # Format invitations for frontend
    formatted_invitations = []
    for invitation in invitations:
        # Check if expired
        is_expired = datetime.utcnow() > invitation.get("expiresAt", datetime.utcnow())
        
        if not is_expired:
            formatted_invitations.append({
                "_id": str(invitation["_id"]),
                "invitationId": invitation["invitationId"],
                "projectId": invitation["projectId"],
                "projectName": invitation["projectName"],
                "inviterName": invitation["inviterName"],
                "inviterEmail": invitation["inviterEmail"],
                "role": invitation["role"],
                "createdAt": invitation["createdAt"].isoformat(),
                "expiresAt": invitation["expiresAt"].isoformat(),
                "status": invitation["status"]
            })
    
    logger.info(f"✅ Found {len(formatted_invitations)} pending invitations for {user.email}")
    
    return {
        "invitations": formatted_invitations
    }