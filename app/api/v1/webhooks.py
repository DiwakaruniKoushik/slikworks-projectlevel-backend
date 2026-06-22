# app/api/v1/webhooks.py

"""
Webhook Endpoints
Allows other backends (FMEA, FMEDA) to trigger WebSocket broadcasts
"""

import logging
from typing import Literal, Optional, List
from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel  

from app.api.v1.websocket import get_connection_manager

logger = logging.getLogger(__name__)

router = APIRouter()

class FMEAUpdatedWebhook(BaseModel):
    """
    Request model for FMEA update webhook.
    ...
    """
    projectId:  str
    updatedBy:  str
    fmeaId:     Optional[str] = None
    updateType: Optional[Literal[
        "form_sheet",
        "form_sheet_partial",   # ← ADD THIS — streamed per-component updates
        "effects",
        "architecture",
        "assumptions",
        "fmea_lifecycle",
        "general",
    ]] = "general"
    metadata:   Optional[dict] = None
class FMEDATemplatesUpdatedWebhook(BaseModel):
    """Request model for FMEDA templates update webhook - no project scope"""
    pass

class FMEDAUpdatedWebhook(BaseModel):
    """Request model for FMEDA update webhook"""
    projectId: str
    fmedaId: str
    updatedBy: str

class HAZOPUpdatedWebhook(BaseModel):
    """Request model for HAZOP update webhook"""
    projectId:        str
    updatedBy:        str
    updateType:       Literal["architecture", "data_setup", "worksheet", "general"]
    hazopId:          Optional[str]        = None
    changeType:       Optional[str]        = None
    affectedMappings: Optional[List[str]]  = None
    emptyMappings:    Optional[List[str]]  = None
    affectedCombos:   Optional[List[dict]] = None
    functionIds:      Optional[List[str]]  = None   # ✅ function_add
    functionId:       Optional[str]        = None   # ✅ function_edit
    hazardId:         Optional[str]        = None   # ✅ hazard_edit / hazard_delete
    oldHazardId:      Optional[str]        = None   # ✅ hazard_id_rename
    newHazardId:      Optional[str]        = None   # ✅ hazard_id_rename


class STPAUpdatedWebhook(BaseModel):
    """Request model for STPA update webhook"""
    projectId: str
    updatedBy: str
    updateType: Literal[
        "lhc",
        "architecture",
        "uca",
        "cause",
        "general",
    ]
    analysisId: Optional[str] = None
    
class HARAUpdatedWebhook(BaseModel):
    projectId:         str
    updatedBy:         str
    updateType:        Literal["architecture", "data_setup", "mapping", "risk_assessment","hazard_locked","hazard_unlocked","vehicle_information","machine_information","machine_limits","banner_dismissed","acceptance_criteria","general"]
    haraId:            Optional[str] = None
    changeType:        Optional[str] = None
    count:             Optional[int] = None
    scenarioId:        Optional[str] = None
    hazardId:          Optional[str] = None
    sourceHazopStudyId: Optional[str] = None
    bannerType:         Optional[str] = None


class ScenarioUpdatedWebhook(BaseModel):
    """Request model for scenario-generation update webhook."""
    projectId:  str
    updatedBy:  str
    updateType: Literal[
        "field",
        "template",
        "bulk_fill",
        "fill_from_description",
        "backfill",
        "generation_started",
        "generation_complete",
        "regenerate",
        "comment_added",
        "comment_edited",
        "comment_deleted",
        "status_changed", 
    ]
    batchId:    Optional[str] = None
    scenarioId: Optional[str] = None
    commentId:  Optional[str] = None


class FTAUpdatedWebhook(BaseModel):
    """Request model for FTA update webhook"""
    projectId: str
    updatedBy: str
    updateType: Literal["architecture", "hazards", "tree", "general"]
    analysisId: Optional[str] = None


class VerificationReviewUpdatedWebhook(BaseModel):
    """
    Request model for verification-review update webhook.

    Fired by the verification backend after any mutation to a verification
    review or its results. The project-level backend broadcasts the event
    to all WebSocket clients in the project's room as
    `verification_review:updated`, and frontend clients refetch.

    updateType taxonomy is the union of every mutation kind. Frontend
    handlers can filter on it; unknown values are treated as "general".
    """
    projectId:   str
    reviewId:    str
    updatedBy:   str
    updateType:  Literal[
        "started",
        "completed",
        "uncompleted",
        "rename",
        "question_added",
        "question_updated",
        "question_deleted",
        "question_regenerated",
        "row_regenerated",
        "override_applied",
        "override_cleared",
        "job_progress",
        "general",
    ]
    # Optional metadata for finer-grained frontend filtering. All optional
    # because not every mutation kind needs them.
    changeType:  Optional[str] = None
    questionId:  Optional[str] = None
    criterionId: Optional[str] = None
    rowKey:      Optional[str] = None
    jobId:       Optional[str] = None
    jobKind:     Optional[str] = None
    jobStatus:   Optional[str] = None
    verdict:     Optional[str] = None


@router.post("/fmea-updated")
async def fmea_updated_webhook(data: FMEAUpdatedWebhook):
    logger.info(
        f"📡 Webhook: FMEA updated for project {data.projectId} "
        f"by {data.updatedBy}, type: {data.updateType}, fmeaId: {data.fmeaId}"
    )
 
    manager = get_connection_manager()
 
    broadcast_data: dict = {
        "projectId":  data.projectId,
        "updatedBy":  data.updatedBy,
        "updateType": data.updateType,
        "fmeaId":     data.fmeaId,
    }
 
    # Flatten metadata into the broadcast payload so frontend WebSocket
    # listeners can read fields at top level (e.g. event.data.changeType
    # instead of event.data.metadata.changeType). Mirrors how HARA forwards
    # changeType/count/etc.
    if data.metadata:
        for key, value in data.metadata.items():
            if value is not None and key not in broadcast_data:
                broadcast_data[key] = value
 
    await manager.broadcast_to_project(
        data.projectId,
        {
            "type": "fmea:updated",
            "data": broadcast_data,
        },
    )
 
    logger.info(f"✅ Broadcast fmea:updated to project {data.projectId}")
    return {"success": True, "message": "FMEA update broadcasted"}

@router.post("/fmeda-updated")
async def fmeda_updated_webhook(data: FMEDAUpdatedWebhook):
    logger.info(f"📡 Webhook: FMEDA {data.fmedaId} updated for project {data.projectId} by {data.updatedBy}")
    manager = get_connection_manager()
    await manager.broadcast_to_project(
        data.projectId,
        {
            "type": "fmeda:updated",
            "data": {
                "projectId": data.projectId,
                "fmedaId":   data.fmedaId,
                "updatedBy": data.updatedBy,
            },
        },
    )
    logger.info(f"✅ Broadcast fmeda:updated to project {data.projectId}")
    return {"success": True, "message": "FMEDA update broadcasted"}


@router.post("/hazop-updated")
async def hazop_updated_webhook(data: HAZOPUpdatedWebhook):
    logger.info(
        f"📡 Webhook: HAZOP updated for project {data.projectId} "
        f"by {data.updatedBy}, type: {data.updateType}, hazopId: {data.hazopId}, "
        f"changeType: {data.changeType}"
    )

    manager = get_connection_manager()

    # Start with the always-present fields
    broadcast_data: dict = {
        "projectId":  data.projectId,
        "updatedBy":  data.updatedBy,
        "updateType": data.updateType,
        "hazopId":    data.hazopId,
    }

    # ✅ Forward every optional metadata field if the sender included it.
    # Previously only changeType/affectedMappings/emptyMappings/affectedCombos
    # were forwarded — oldHazardId, newHazardId, hazardId, functionIds, functionId
    # were silently dropped because they weren't on the model or the builder.
    optional_fields = [
        "changeType",
        "affectedMappings",
        "emptyMappings",
        "affectedCombos",
        "functionIds",       # function_add
        "functionId",        # function_edit
        "hazardId",          # hazard_edit / hazard_delete
        "oldHazardId",       # hazard_id_rename  ← was missing
        "newHazardId",       # hazard_id_rename  ← was missing
    ]
    for field in optional_fields:
        value = getattr(data, field, None)
        if value is not None or field == "changeType":  # include changeType even if null to indicate no changeType
            broadcast_data[field] = value

    await manager.broadcast_to_project(
        data.projectId,
        {
            "type": "hazop:updated",
            "data": broadcast_data,
        },
    )

    logger.info(f"✅ Broadcast hazop:updated to project {data.projectId}")
    return {"success": True, "message": "HAZOP update broadcasted"}


@router.post("/stpa-updated")
async def stpa_updated_webhook(data: STPAUpdatedWebhook):
    """
    Webhook called by STPA backend after STPA data is updated.
    Broadcasts WebSocket event to all users viewing the project.
    """
    logger.info(
        f"📡 Webhook: STPA updated for project {data.projectId} "
        f"by {data.updatedBy}, type: {data.updateType}, analysisId: {data.analysisId}"
    )

    manager = get_connection_manager()

    await manager.broadcast_to_project(
        data.projectId,
        {
            "type": "stpa:updated",
            "data": {
                "projectId": data.projectId,
                "updatedBy": data.updatedBy,
                "updateType": data.updateType,
                "analysisId": data.analysisId,
            }
        }
    )

    logger.info(f"✅ Broadcast stpa:updated to project {data.projectId}")

    return {"success": True, "message": "STPA update broadcasted"}


@router.post("/hara-updated")
async def hara_updated_webhook(data: HARAUpdatedWebhook):
    logger.info(
        f"📡 Webhook: HARA updated for project {data.projectId} "
        f"by {data.updatedBy}, type: {data.updateType}, haraId: {data.haraId}"
    )

    manager = get_connection_manager()

    broadcast_data: dict = {
        "projectId":  data.projectId,
        "updatedBy":  data.updatedBy,
        "updateType": data.updateType,
        "haraId":     data.haraId,
    }

    optional_fields = [
        "changeType",
        "count",
        "scenarioId",
        "hazardId",
        "sourceHazopStudyId",
        "bannerType",
    ]
    for field in optional_fields:
        value = getattr(data, field, None)
        if value is not None:
            broadcast_data[field] = value

    await manager.broadcast_to_project(
        data.projectId,
        {"type": "hara:updated", "data": broadcast_data},
    )
    
    return {"success": True, "message": "HARA update broadcasted"}
    
    
@router.post("/fmeda-templates-updated")
async def fmeda_templates_updated_webhook(data: FMEDATemplatesUpdatedWebhook):
    logger.info("📡 Webhook: FMEDA templates updated - broadcasting globally")
    manager = get_connection_manager()
    await manager.broadcast_to_all(
        {
            "type": "fmeda:templates_updated",
            "data": {},
        },
    )
    logger.info("✅ Broadcast fmeda:templates_updated globally")
    return {"success": True, "message": "FMEDA templates update broadcasted"}


@router.post("/scenario-updated")
async def scenario_updated_webhook(data: ScenarioUpdatedWebhook):
    logger.info(
        f"📡 Webhook: scenario updated for project {data.projectId} "
        f"by {data.updatedBy}, type: {data.updateType}, "
        f"batchId: {data.batchId}, scenarioId: {data.scenarioId}"
    )
    manager = get_connection_manager()

    broadcast_data: dict = {
        "projectId":  data.projectId,
        "updatedBy":  data.updatedBy,
        "updateType": data.updateType,
    }
    for field in ("batchId", "scenarioId", "commentId"):
        value = getattr(data, field, None)
        if value is not None:
            broadcast_data[field] = value

    await manager.broadcast_to_project(
        data.projectId,
        {"type": "scenario:updated", "data": broadcast_data},
    )
    logger.info(f"✅ Broadcast scenario:updated to project {data.projectId}")
    return {"success": True, "message": "Scenario update broadcasted"}


@router.post("/fta-updated")
async def fta_updated_webhook(data: FTAUpdatedWebhook):
    logger.info(
        f"📡 Webhook: FTA updated for project {data.projectId} "
        f"by {data.updatedBy}, type: {data.updateType}, analysisId: {data.analysisId}"
    )
    manager = get_connection_manager()
    await manager.broadcast_to_project(
        data.projectId,
        {
            "type": "fta:updated",
            "data": {
                "projectId": data.projectId,
                "updatedBy": data.updatedBy,
                "updateType": data.updateType,
                "analysisId": data.analysisId,
            },
        },
    )
    logger.info(f"✅ Broadcast fta:updated to project {data.projectId}")
    return {"success": True, "message": "FTA update broadcasted"}


@router.post("/verification-review-updated")
async def verification_review_updated_webhook(data: VerificationReviewUpdatedWebhook):
    """
    Webhook called by the verification-review backend after any mutation
    to a verification review or its results. Broadcasts a
    `verification_review:updated` event to every WebSocket client in the
    affected project's room. Frontend clients viewing that review refetch
    on receipt.
    """
    logger.info(
        f"📡 Webhook: verification review updated for project {data.projectId} "
        f"review {data.reviewId} by {data.updatedBy}, type: {data.updateType}"
    )
    manager = get_connection_manager()

    broadcast_data: dict = {
        "projectId":  data.projectId,
        "reviewId":   data.reviewId,
        "updatedBy":  data.updatedBy,
        "updateType": data.updateType,
    }

    optional_fields = [
        "changeType",
        "questionId",
        "criterionId",
        "rowKey",
        "jobId",
        "jobKind",
        "jobStatus",
        "verdict",
    ]
    for field in optional_fields:
        value = getattr(data, field, None)
        if value is not None:
            broadcast_data[field] = value

    await manager.broadcast_to_project(
        data.projectId,
        {"type": "verification_review:updated", "data": broadcast_data},
    )
    logger.info(f"✅ Broadcast verification_review:updated to project {data.projectId}")
    return {"success": True, "message": "Verification review update broadcasted"}