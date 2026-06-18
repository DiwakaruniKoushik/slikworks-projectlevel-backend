# app/api/v1/admin.py
 
"""
Admin routes for managing per-feature email access.
 
Feature access is stored in MongoDB `feature_access` collection.
Only users whose email is in the ADMIN_EMAILS env var can manage access.
Non-admin users can check their own access via /feature-access/me.
 
Env var: ADMIN_EMAILS=
"""
 
import logging 
from datetime import datetime 
from typing import Annotated, List, Optional

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

from app.db import get_database
from app.config import settings
from app.middleware.auth import SupabaseUser, verify_supabase_token
from app.api.v1.websocket import get_connection_manager

logger = logging.getLogger(__name__)

router = APIRouter()

#------ Features -------

# Order matters — drives the order shown in the admin UI.
FEATURES = [
    "hara",
    "fmea",
    "fmeda",
    "hazop",
    "scenario_generation",
    "stpa",
    "fta",
    "requirements",
    "verification_review",
]

FEATURE_LABELS = {
    "hara":                "HARA",
    "fmea":                "FMEA",
    "fmeda":               "FMEDA",
    "stpa":                "STPA",
    "fta":                 "FTA",
    "hazop":               "HAZOP",
    "scenario_generation": "Scenario Generation",
    "requirements":        "Requirements",
    "verification_review": "Verification Review",
}

#------ Admin Check ------

def _get_admin_emails() -> list[str]:
    """Parse ADMIN_EMAILS from settings (comma-separated)"""
    raw = getattr(settings, "ADMIN_EMAILS", "") or ""
    return [e.strip().lower() for e in raw.split(",") if e.strip()]

def _is_admin(email: str) -> bool:
    return email.lower().strip() in _get_admin_emails()

async def require_admin(
    user: Annotated[SupabaseUser, Depends(verify_supabase_token)],
) -> SupabaseUser:
    """ Dependency: require the requesting user to be an admin."""
    if not _is_admin(user.email):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admin access required",
        )
    return user

#------ Models ------

class FeatureAccessUpdate(BaseModel):
    emails: List[str]
 
 
class FeatureAccessItem(BaseModel):
    feature:    str
    label:      str
    emails:     List[str]
    updatedAt:  Optional[str] = None
    updatedBy:  Optional[str] = None
 
 
class MyAccessResponse(BaseModel):
    """Per-feature boolean access for the current user."""
    hara:                bool = False
    fmea:                bool = False
    fmeda:               bool = False
    stpa:                bool = False
    fta:                 bool = False
    hazop:               bool = False
    scenarioGeneration:  bool = False
    requirements:        bool = False
    verificationReview:  bool = False
    isAdmin:             bool = False
 
 
# ── Public: check my own access ───────────────────────────────────────────────
 
@router.get("/feature-access/me", response_model=MyAccessResponse)
async def get_my_access(
    user: Annotated[SupabaseUser, Depends(verify_supabase_token)],
):
    """Returns which features the current user has access to."""
    logger.info(f"🔍 GET /feature-access/me — User: {user.email}")
 
    db = get_database()
    email = user.email.lower().strip()
    is_admin = _is_admin(email)
 
    # Load all feature access docs
    docs = await db.feature_access.find().to_list(None)
    access_map = {doc["feature"]: doc.get("emails", []) for doc in docs}
 
    result = {}
    for feat in FEATURES:
        if is_admin:
            result[feat] = True
        else:
            emails = [e.lower().strip() for e in access_map.get(feat, [])]
            result[feat] = email in emails
 
    # Map snake_case feature keys to camelCase response fields
    return MyAccessResponse(
        hara=result.get("hara", False),
        fmea=result.get("fmea", False),
        fmeda=result.get("fmeda", False),
        stpa=result.get("stpa", False),
        fta=result.get("fta", False),
        hazop=result.get("hazop", False),
        scenarioGeneration=result.get("scenario_generation", False),
        requirements=result.get("requirements", False),
        verificationReview=result.get("verification_review", False),
        isAdmin=is_admin,
    )
 
 
# ── Admin: list all feature access ────────────────────────────────────────────
 
@router.get("/admin/feature-access", response_model=List[FeatureAccessItem])
async def list_feature_access(
    user: Annotated[SupabaseUser, Depends(require_admin)],
):
    """Returns all feature access configurations. Admin only."""
    logger.info(f"📋 GET /admin/feature-access — Admin: {user.email}")
 
    db = get_database()
    docs = await db.feature_access.find().to_list(None)
    doc_map = {doc["feature"]: doc for doc in docs}
 
    result = []
    for feat in FEATURES:
        doc = doc_map.get(feat, {})
        result.append(FeatureAccessItem(
            feature=feat,
            label=FEATURE_LABELS.get(feat, feat),
            emails=doc.get("emails", []),
            updatedAt=doc.get("updated_at"),
            updatedBy=doc.get("updated_by"),
        ))
    return result
 
 
# ── Admin: update emails for a feature ────────────────────────────────────────
 
@router.patch("/admin/feature-access/{feature}")
@router.patch("/admin/feature-access/{feature}")
async def update_feature_access(
    feature: str,
    data:    FeatureAccessUpdate,
    user:    Annotated[SupabaseUser, Depends(require_admin)],
):
    """Update the email allowlist for a feature. Admin only."""
    logger.info(f"🔵 PATCH /admin/feature-access/{feature} — Admin: {user.email}")

    if feature not in FEATURES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unknown feature: {feature}. Valid: {FEATURES}",
        )

    db = get_database()

    # Get old email list before updating
    old_doc = await db.feature_access.find_one({"feature": feature})
    old_emails = set(e.lower().strip() for e in (old_doc or {}).get("emails", []))

    cleaned_emails = sorted(set(e.lower().strip() for e in data.emails if e.strip()))
    new_emails = set(cleaned_emails)

    await db.feature_access.update_one(
        {"feature": feature},
        {"$set": {
            "feature":    feature,
            "emails":     cleaned_emails,
            "updated_at": datetime.utcnow().isoformat(),
            "updated_by": user.email,
        }},
        upsert=True,
    )

    logger.info(f"✅ Feature access updated: {feature} → {len(cleaned_emails)} emails")

    # Notify only affected users (added or removed)
    affected = old_emails.symmetric_difference(new_emails)
    if affected:
        manager = get_connection_manager()
        for email in affected:
            await manager.send_to_user(email, {
                "type": "feature_access:updated",
                "data": {"feature": feature, "updatedBy": user.email},
            })
        logger.info(f"📡 Notified {len(affected)} affected user(s): {affected}")

    return {
        "success": True,
        "feature": feature,
        "emailCount": len(cleaned_emails),
    }
 
 
# ── Admin: seed from env vars (one-time migration) ────────────────────────────
 
@router.post("/admin/feature-access/seed-from-env")
async def seed_from_env(
    user: Annotated[SupabaseUser, Depends(require_admin)],
):
    """
    One-time migration: seed feature_access collection from NEXT_PUBLIC_*_EMAILS
    env vars. Only populates features that have no existing DB config.
    """
    import os
 
    logger.info(f"🌱 POST /admin/feature-access/seed-from-env — Admin: {user.email}")
 
    db = get_database()
 
    env_map = {
        "hara":                "NEXT_PUBLIC_HARA_EMAILS",
        "fmea":                "NEXT_PUBLIC_FMEA_EMAILS",
        "fmeda":               "NEXT_PUBLIC_FMEDA_EMAILS",
        "stpa":                "NEXT_PUBLIC_STPA_EMAILS",
        "hazop":               "NEXT_PUBLIC_HAZOP_EMAILS",
        "scenario_generation": "NEXT_PUBLIC_SCENARIO_GENERATION_EMAILS",
        "requirements":        "NEXT_PUBLIC_REQUIREMENTS_EMAILS",
        # fta and verification_review intentionally not in env_map — both
        # features post-date the env-var era; they were always DB-backed.
        # No env var exists to seed from. Admins grant access via the UI.
    }
 
    seeded = 0
    skipped = 0
 
    for feat, env_var in env_map.items():
        existing = await db.feature_access.find_one({"feature": feat})
        if existing and existing.get("emails"):
            skipped += 1
            continue
 
        raw = os.environ.get(env_var, "")
        emails = sorted(set(e.lower().strip() for e in raw.split(",") if e.strip()))
        if not emails:
            continue
 
        await db.feature_access.update_one(
            {"feature": feat},
            {"$set": {
                "feature":    feat,
                "emails":     emails,
                "updated_at": datetime.utcnow().isoformat(),
                "updated_by": user.email,
            }},
            upsert=True,
        )
        seeded += 1
        logger.info(f"  ✅ Seeded {feat}: {len(emails)} emails")
 
    logger.info(f"🌱 Seed complete: {seeded} seeded, {skipped} skipped")
 
    return {"seeded": seeded, "skipped": skipped}