# app/models/member.py

"""
Member-related Pydantic models for request/response validation
"""

from datetime import datetime
from typing import Optional, Literal
from pydantic import BaseModel, EmailStr, Field


class MemberBase(BaseModel):
    """Base member fields"""
    email: EmailStr
    role: Literal['admin', 'editor', 'reviewer']


class AddMemberRequest(MemberBase):
    """Request model for adding a member"""
    pass


class Member(MemberBase):
    """Response model for a member"""
    userId: Optional[str] = None
    invitedAt: Optional[datetime] = None
    invitedBy: Optional[str] = None
    acceptedAt: Optional[datetime] = None
    status: Literal['pending', 'accepted', 'rejected']
    invitationId: Optional[str] = None


class MembersListResponse(BaseModel):
    """Response model for list of members"""
    members: list[Member]
    total: int
    maxMembers: int = 5


class ChangeMemberRoleRequest(BaseModel):
    """Request model for changing a member's role"""
    newRole: Literal['admin', 'editor', 'reviewer']


class RemoveMemberResponse(BaseModel):
    """Response model for removing a member"""
    success: bool
    message: str


class ChangeMemberRoleResponse(BaseModel):
    """Response model for changing member role"""
    success: bool
    message: str
    email: str
    newRole: str