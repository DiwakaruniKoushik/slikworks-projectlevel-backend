# app/api/v1/members.py

"""
Members API Routes
Handles project member management (invite, remove, change roles)
With real-time WebSocket broadcasts
"""

import logging
from datetime import datetime, timedelta
from secrets import token_urlsafe
from typing import Annotated
from urllib.parse import quote

from bson import ObjectId
from fastapi import APIRouter, Depends, HTTPException, status

from app.db import get_database
from app.middleware.auth import SupabaseUser, verify_supabase_token, get_mongo_user_id
from app.models.member import (
    AddMemberRequest,
    Member,
    MembersListResponse,
    ChangeMemberRoleRequest,
    ChangeMemberRoleResponse,
    RemoveMemberResponse,
)
from app.api.v1.websocket import get_connection_manager  # ← ADD THIS

logger = logging.getLogger(__name__)

router = APIRouter()

MAX_MEMBERS = 5


def format_member(member: dict) -> dict:
    """
    Format MongoDB member document to API response format
    
    Args:
        member: MongoDB member document
        
    Returns:
        Formatted member dict
    """
    return {
        "email": member["email"],
        "userId": member.get("userId"),
        "role": member["role"],
        "invitedAt": member.get("invitedAt"),
        "invitedBy": member.get("invitedBy"),  # ← Changed from member["invitedBy"]
        "acceptedAt": member.get("acceptedAt"),
        "status": member.get("status", "pending"),
        "invitationId": member.get("invitationId"),
    }


@router.get("/{project_id}/members", response_model=MembersListResponse)
async def get_project_members(
    project_id: str,
    user: Annotated[SupabaseUser, Depends(verify_supabase_token)]
):
    """
    Get all members of a project
    User must have access to the project
    """
    logger.info(f"📋 GET /projects/{project_id}/members - User: {user.email}")
    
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
    
    # Check if user has access (owner or member)
    is_owner = str(project.get("userId")) == mongo_user_id
    members = project.get("members", [])
    is_member = any(
        m.get("userId") == mongo_user_id
        for m in members
    )
    
    if not is_owner and not is_member:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied - You do not have access to this project"
        )
    
    # Format members
    formatted_members = [format_member(m) for m in members]
    
    logger.info(f"✅ Found {len(formatted_members)} members")
    
    return {
        "members": formatted_members,
        "total": len(formatted_members),
        "maxMembers": MAX_MEMBERS
    }


@router.post("/{project_id}/members", response_model=Member, status_code=status.HTTP_201_CREATED)
async def add_project_member(
    project_id: str,
    member_data: AddMemberRequest,
    user: Annotated[SupabaseUser, Depends(verify_supabase_token)]
):
    """
    Add a new member to a project (send invitation)
    Only admins can add members
    Broadcasts event to all connected users
    """
    logger.info(f"🔵 POST /projects/{project_id}/members - User: {user.email}, Inviting: {member_data.email}")
    
    db = get_database()
    mongo_user_id = await get_mongo_user_id(user, db)
    
    # Validate role
    if member_data.role not in ["editor", "reviewer"]:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Role must be editor or reviewer"
        )
    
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
    
    # Check if user is admin
    members = project.get("members", [])
    current_user_member = next(
        (m for m in members if m.get("userId") == mongo_user_id and m.get("status") == "accepted"),
        None
    )
    
    if not current_user_member or current_user_member["role"] != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only project admins can add members"
        )
    
    # Check max members limit
    if len(members) >= MAX_MEMBERS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Maximum {MAX_MEMBERS} members allowed per project"
        )
    
    # Check if email already exists
    if any(m["email"] == member_data.email for m in members):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="This user is already a member of the project"
        )
    
    # Generate invitation ID
    invitation_id = token_urlsafe(32)
    
    now = datetime.utcnow()
    
    # Create new member
    new_member = {
        "email": member_data.email,
        "userId": None,
        "role": member_data.role,
        "invitedAt": now,
        "invitedBy": mongo_user_id,
        "acceptedAt": None,
        "invitationId": invitation_id,
        "status": "pending"
    }
    
    # Add member to project
    await db.projects.update_one(
        {"_id": ObjectId(project_id)},
        {"$push": {"members": new_member}}
    )
    
    # Get inviter info for email
    inviter = await db.users.find_one({"_id": ObjectId(mongo_user_id)})
    inviter_name = inviter.get("name") or inviter.get("email") or "A team member"
    
    # Create invitation document
    invitation_doc = {
        "invitationId": invitation_id,
        "projectId": project_id,
        "projectName": project["name"],
        "inviterName": inviter_name,
        "inviterEmail": inviter.get("email"),
        "email": member_data.email,
        "role": member_data.role,
        "createdAt": now,
        "expiresAt": now + timedelta(days=7),
        "status": "pending"
    }
    
    await db.invitations.insert_one(invitation_doc)
    
    # TODO: Send email invitation
    # await send_invitation_email(...)
    
    logger.info(f"✅ Member invited: {member_data.email}")
    
    # ✅ BROADCAST WEBSOCKET EVENT
    # manager = get_connection_manager()
    # await manager.broadcast_to_project(
    #     project_id,
    #     {
    #         "type": "member:added",
    #         "data": {
    #             "projectId": project_id,
    #             "member": format_member(new_member),
    #             "invitedBy": user.email
    #         }
    #     }
    # )

    manager = get_connection_manager()
    formatted_member = format_member(new_member)
    # Convert datetime objects to ISO strings for JSON serialization
    formatted_member["invitedAt"] = formatted_member["invitedAt"].isoformat() if formatted_member.get("invitedAt") else None
    formatted_member["acceptedAt"] = formatted_member["acceptedAt"].isoformat() if formatted_member.get("acceptedAt") else None

    await manager.broadcast_to_project(
        project_id,
        {
            "type": "member:added",
            "data": {
                "projectId": project_id,
                "member": formatted_member,
                "invitedBy": user.email
            }
        }
    )
    
    return format_member(new_member)


@router.delete("/{project_id}/members/{email}", response_model=RemoveMemberResponse)
async def remove_project_member(
    project_id: str,
    email: str,
    user: Annotated[SupabaseUser, Depends(verify_supabase_token)]
):
    """
    Remove a member from a project
    Only admins can remove members
    Cannot remove the last admin
    Broadcasts event to all connected users
    """
    logger.info(f"🔴 DELETE /projects/{project_id}/members/{email} - User: {user.email}")
    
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
    
    # Check if current user is admin
    members = project.get("members", [])
    current_user_member = next(
        (m for m in members if m.get("userId") == mongo_user_id and m.get("status") == "accepted"),
        None
    )
    
    if not current_user_member or current_user_member["role"] != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only project admins can remove members"
        )
    
    # Find member to remove
    member_to_remove = next((m for m in members if m["email"] == email), None)
    
    if not member_to_remove:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Member not found in project"
        )
    
    # Check if removing an admin - ensure not the last admin
    if member_to_remove["role"] == "admin":
        admin_count = sum(
            1 for m in members
            if m["role"] == "admin" and m.get("status") == "accepted"
        )
        
        if admin_count <= 1:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Cannot remove the last admin. Promote another member to admin first."
            )
    
    # Remove member
    result = await db.projects.update_one(
        {"_id": ObjectId(project_id)},
        {"$pull": {"members": {"email": email}}}
    )
    
    if result.modified_count == 0:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Member not found in project"
        )
    
    logger.info(f"✅ Member removed: {email}")
    
    # ✅ BROADCAST WEBSOCKET EVENT
    manager = get_connection_manager()
    await manager.broadcast_to_project(
        project_id,
        {
            "type": "member:removed",
            "data": {
                "projectId": project_id,
                "email": email,
                "removedBy": user.email
            }
        }
    )
    
    return {
        "success": True,
        "message": f"Removed {email} from project"
    }


@router.patch("/{project_id}/members/{email}", response_model=ChangeMemberRoleResponse)
async def change_member_role(
    project_id: str,
    email: str,
    role_data: ChangeMemberRoleRequest,
    user: Annotated[SupabaseUser, Depends(verify_supabase_token)]
):
    """
    Change a member's role
    Only admins can change roles
    Cannot demote the last admin
    Broadcasts event to all connected users
    """
    logger.info(f"🔵 PATCH /projects/{project_id}/members/{email} - User: {user.email}, New Role: {role_data.newRole}")
    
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
    
    # Check if current user is admin
    members = project.get("members", [])
    current_user_member = next(
        (m for m in members if m.get("userId") == mongo_user_id and m.get("status") == "accepted"),
        None
    )
    
    if not current_user_member or current_user_member["role"] != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only admins can change member roles"
        )
    
    # Find member to update
    member_to_update = next((m for m in members if m["email"] == email), None)
    
    if not member_to_update:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Member not found in project"
        )
    
    # Check if demoting from admin - ensure not the last admin
    if member_to_update["role"] == "admin" and role_data.newRole != "admin":
        admin_count = sum(
            1 for m in members
            if m["role"] == "admin" and m.get("status") == "accepted"
        )
        
        if admin_count <= 1:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Cannot demote the last admin. Promote another member to admin first."
            )
    
    # Update member's role
    result = await db.projects.update_one(
        {
            "_id": ObjectId(project_id),
            "members.email": email
        },
        {
            "$set": {
                "members.$.role": role_data.newRole,
                "members.$.updatedAt": datetime.utcnow()
            }
        }
    )
    
    if result.modified_count == 0:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to update member role"
        )
    
    logger.info(f"✅ Member role updated: {email} → {role_data.newRole}")
    
    # ✅ BROADCAST WEBSOCKET EVENT
    manager = get_connection_manager()
    await manager.broadcast_to_project(
        project_id,
        {
            "type": "member:role_changed",
            "data": {
                "projectId": project_id,
                "email": email,
                "newRole": role_data.newRole,
                "changedBy": user.email
            }
        }
    )
    
    return {
        "success": True,
        "message": f"Role updated to {role_data.newRole}",
        "email": email,
        "newRole": role_data.newRole
    }