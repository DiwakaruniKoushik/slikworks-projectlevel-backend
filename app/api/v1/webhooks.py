#app/api/v1/webhooks.py

"""
Webhook Endpoints
Allows other backends (FMEA, FMEDA) to trigger WebSocket broadcasts
"""

import logging
from typing import Literal, Optional
from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel  

from app.api.v1.websocket import get_connection_manager

logger = logging.getLogger(__name__)

router = APIRouter()

class FMEAUpdatedWebhook(BaseModel):
    """Request model for FMEA update webhook"""
    projectId: str
    updatedBy: str

class FMEDAUpdatedWebhook(BaseModel):
    """Request model for FMEDA update webhook"""
    projectId: str
    fmedaId: str
    updatedBy: str

class HAZOPUpdatedWebhook(BaseModel):
    """Request model for HAZOP update webhook"""
    projectId: str
    updatedBy: str
    updateType: Literal[
        "architecture",
        "data_setup",      # ✅ CHANGED: Unified type for functions/guidewords/hazards
        "worksheet",
        "general"
    ]
    hazopId: Optional[str] = None  # ✅ ADDED: Optional HAZOP ID


@router.post("/fmea-updated")
async def fmea_updated_webhook(data: FMEAUpdatedWebhook):
    """
    Webhook called by FMEA backend after FMEA data is updated
    Broadcasts WebSocket event to all users viewing the project
    """
    logger.info(f"📡 Webhook: FMEA updated for project {data.projectId} by {data.updatedBy}")

    manager = get_connection_manager()

    await manager.broadcast_to_project(
        data.projectId,
        {
            "type":"fmea:updated",
            "data": {
                "projectId": data.projectId,
                "updatedBy": data.updatedBy
            }
        }
    )

    logger.info(f"✅ Broadcast fmea:updated to project {data.projectId}")
    
    return {"success": True, "message": "FMEA update broadcasted"}


@router.post("/fmeda-updated")
async def fmeda_updated_webhook(data: FMEDAUpdatedWebhook):
    """
    Webhook called by FMEDA backend after FMEDA data is updated
    Broadcasts WebSocket event to all users viewing the project
    """
    logger.info(f"📡 Webhook: FMEDA {data.fmedaId} updated for project {data.projectId} by {data.updatedBy}")
    
    manager = get_connection_manager()
    
    await manager.broadcast_to_project(
        data.projectId,
        {
            "type": "fmeda:updated",
            "data": {
                "projectId": data.projectId,
                "fmedaId": data.fmedaId,
                "updatedBy": data.updatedBy
            }
        }
    )
    
    logger.info(f"✅ Broadcast fmeda:updated to project {data.projectId}")
    
    return {"success": True, "message": "FMEDA update broadcasted"}

@router.post("/hazop-updated")
async def hazop_updated_webhook(data: HAZOPUpdatedWebhook):
    """
    Webhook called by HAZOP backend after HAZOP data is updated
    Broadcasts WebSocket event to all users viewing the project
    """
    logger.info(
        f"📡 Webhook: HAZOP updated for project {data.projectId} "
        f"by {data.updatedBy}, type: {data.updateType}, hazopId: {data.hazopId}"
    )
    
    manager = get_connection_manager()
    
    # ✅ UPDATED: Include hazopId in broadcast data
    await manager.broadcast_to_project(
        data.projectId,
        {
            "type": "hazop:updated",
            "data": {
                "projectId": data.projectId,
                "updatedBy": data.updatedBy,
                "updateType": data.updateType,
                "hazopId": data.hazopId  # ✅ ADDED
            }
        }
    )
    
    logger.info(f"✅ Broadcast hazop:updated to project {data.projectId}")
    
    return {"success": True, "message": "HAZOP update broadcasted"}