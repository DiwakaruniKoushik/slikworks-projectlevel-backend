# app/models/project.py

"""
Project-related Pydantic models for request/response validation
"""

from datetime import datetime
from typing import Optional
from pydantic import BaseModel, Field


class HasAnalysis(BaseModel):
    """Analysis flags for different analysis types"""
    fmea: bool = False
    fmeda: bool = False
    fta: bool = False
    sotif: bool = False
    hara: bool = False


class ProjectBase(BaseModel):
    """Base project fields"""
    name: str = Field(..., min_length=1, max_length=200)
    description: Optional[str] = Field(None, max_length=1000)


class ProjectCreate(ProjectBase):
    """Request model for creating a project"""
    pass


class ProjectUpdate(BaseModel):
    """Request model for updating a project (partial updates)"""
    name: Optional[str] = Field(None, min_length=1, max_length=200)
    description: Optional[str] = Field(None, max_length=1000)


class Project(ProjectBase):
    """Response model for a project"""
    id: str
    ownerId: str
    createdAt: str
    updatedAt: str
    hasAnalysis: HasAnalysis
    userRole: str  # 'admin', 'editor', 'reviewer'
    isOwner: bool
    
    class Config:
        from_attributes = True


class ProjectListResponse(BaseModel):
    """Response model for list of projects"""
    projects: list[Project]
    total: int


class ProjectResponse(BaseModel):
    """Response model for single project"""
    project: Project