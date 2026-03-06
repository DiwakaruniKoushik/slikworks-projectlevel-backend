# app/api/v1/users.py

"""
User management routes
"""

import logging
from datetime import datetime
from typing import Optional

from bson import ObjectId
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel

from app.middleware.auth import SupabaseUser, verify_supabase_token
from app.db import get_database

logger = logging.getLogger(__name__)

router = APIRouter(tags=["users"])


class UserResponse(BaseModel):
    """User data response model"""
    id: str
    email: str
    supabaseId: str
    privacyPolicyAccepted: bool
    privacyPolicyAcceptedAt: Optional[str] = None
    createdAt: str
    updatedAt: str


class PrivacyPolicyResponse(BaseModel):
    """Privacy policy acceptance response"""
    message: str
    acceptedAt: str


# @router.get("/me", response_model=UserResponse)
# async def get_current_user_profile(
#     current_user: SupabaseUser = Depends(verify_supabase_token),
#     db=Depends(get_database),
# ):
#     """
#     Get current authenticated user's profile
#     Auto-creates user in MongoDB if not exists
#     """
#     try:
#         # Find user by Supabase ID
#         user = await db.users.find_one({"supabaseId": current_user.id})
        
#         # ✅ AUTO-CREATE if not found (for new users)
#         if not user:
#             logger.info(f"👤 Creating new MongoDB user for: {current_user.email}")
            
#             new_user = {
#                 "supabaseId": current_user.id,
#                 "email": current_user.email,
#                 "createdAt": datetime.utcnow(),
#                 "updatedAt": datetime.utcnow(),
#                 "privacyPolicyAccepted": False,
#                 "privacyPolicyAcceptedAt": None,
#             }
            
#             result = await db.users.insert_one(new_user)
#             logger.info(f"✅ New MongoDB user created: {result.inserted_id}")
            
#             # Fetch the newly created user
#             user = await db.users.find_one({"_id": result.inserted_id})
        
#         return UserResponse(
#             id=str(user["_id"]),
#             email=user["email"],
#             supabaseId=user["supabaseId"],
#             privacyPolicyAccepted=user.get("privacyPolicyAccepted", False),
#             privacyPolicyAcceptedAt=user.get("privacyPolicyAcceptedAt").isoformat() if user.get("privacyPolicyAcceptedAt") else None,
#             createdAt=user["createdAt"].isoformat(),
#             updatedAt=user["updatedAt"].isoformat(),
#         )
    
#     except HTTPException:
#         raise
#     except Exception as e:
#         logger.error(f"❌ Error fetching user profile: {e}")
#         raise HTTPException(
#             status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
#             detail="Failed to fetch user profile"
#         )

@router.get("/me", response_model=UserResponse)
async def get_current_user_profile(
    current_user: SupabaseUser = Depends(verify_supabase_token),
    db=Depends(get_database),
):
    try:
        # 1. Find by supabaseId first
        user = await db.users.find_one({"supabaseId": current_user.id})

        if not user:
            # 2. Check for old googleSub user with same email
            old_user = await db.users.find_one({
                "email": current_user.email,
                "supabaseId": {"$exists": False}
            })

            if old_user:
                # Stamp supabaseId onto old user — preserves all their data
                now = datetime.utcnow()
                await db.users.update_one(
                    {"_id": old_user["_id"]},
                    {"$set": {"supabaseId": current_user.id, "migratedAt": now, "updatedAt": now}}
                )
                user = await db.users.find_one({"_id": old_user["_id"]})
                logger.info(f"✅ Linked old user {old_user['_id']} to Supabase {current_user.id}")
            else:
                # 3. Truly new user
                logger.info(f"👤 Creating new MongoDB user for: {current_user.email}")
                now = datetime.utcnow()
                new_user = {
                    "supabaseId": current_user.id,
                    "email": current_user.email,
                    "createdAt": now,
                    "updatedAt": now,
                    "privacyPolicyAccepted": False,
                    "privacyPolicyAcceptedAt": None,
                }
                result = await db.users.insert_one(new_user)
                user = await db.users.find_one({"_id": result.inserted_id})
                logger.info(f"✅ New MongoDB user created: {result.inserted_id}")

        # Helper to safely convert str or datetime to isoformat string
        def to_iso(val):
            if val is None:
                return datetime.utcnow().isoformat()
            if isinstance(val, str):
                return val
            return val.isoformat()

        return UserResponse(
            id=str(user["_id"]),
            email=user["email"],
            supabaseId=user["supabaseId"],
            privacyPolicyAccepted=user.get("privacyPolicyAccepted", False),
            privacyPolicyAcceptedAt=to_iso(user.get("privacyPolicyAcceptedAt")) if user.get("privacyPolicyAcceptedAt") else None,
            createdAt=to_iso(user.get("createdAt")),
            updatedAt=to_iso(user.get("updatedAt")),
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"❌ Error fetching user profile: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to fetch user profile"
        )

@router.post("/accept-privacy", response_model=PrivacyPolicyResponse)
async def accept_privacy_policy(
    current_user: SupabaseUser = Depends(verify_supabase_token),
    db=Depends(get_database),
):
    """
    Mark that the current user has accepted the privacy policy
    """
    try:
        now = datetime.utcnow()
        
        # Update user in MongoDB
        result = await db.users.update_one(
            {"supabaseId": current_user.id},
            {
                "$set": {
                    "privacyPolicyAccepted": True,
                    "privacyPolicyAcceptedAt": now,
                    "updatedAt": now,
                }
            }
        )
        
        if result.matched_count == 0:
            logger.error(f"❌ User not found for privacy policy update: {current_user.id}")
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="User not found"
            )
        
        if result.modified_count == 0:
            logger.warning(f"⚠️ Privacy policy already accepted: {current_user.email}")
            # Still return success if already accepted
            user = await db.users.find_one({"supabaseId": current_user.id})
            return PrivacyPolicyResponse(
                message="Privacy policy already accepted",
                acceptedAt=user.get("privacyPolicyAcceptedAt").isoformat()
            )
        
        logger.info(f"✅ Privacy policy accepted by: {current_user.email}")
        
        return PrivacyPolicyResponse(
            message="Privacy policy accepted successfully",
            acceptedAt=now.isoformat()
        )
    
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"❌ Error accepting privacy policy: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to accept privacy policy"
        )