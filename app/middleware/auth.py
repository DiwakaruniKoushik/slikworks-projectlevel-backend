# app/middleware/auth.py

"""
Supabase JWT Authentication Middleware
Verifies Supabase tokens and extracts user information
"""

import logging
from typing import Optional

import httpx
from fastapi import Header, HTTPException, status
from jose import JWTError, jwt

from app.config import settings

logger = logging.getLogger(__name__)


class SupabaseUser:
    """Represents an authenticated Supabase user"""
    
    def __init__(self, user_id: str, email: str, token: str):
        self.id = user_id
        self.email = email
        self.token = token


async def verify_supabase_token(authorization: str = Header(None)) -> SupabaseUser:
    """
    Verify Supabase JWT token from Authorization header
    
    Args:
        authorization: Authorization header (Bearer token)
        
    Returns:
        SupabaseUser: Authenticated user information
        
    Raises:
        HTTPException: If token is invalid or missing
    """
    if not authorization:
        logger.warning("❌ No authorization header provided")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authorization header required",
            headers={"WWW-Authenticate": "Bearer"},
        )
    
    if not authorization.startswith("Bearer "):
        logger.warning("❌ Invalid authorization header format")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid authorization header format",
            headers={"WWW-Authenticate": "Bearer"},
        )
    
    token = authorization.replace("Bearer ", "")
    
    try:
        # Verify token using Supabase API
        async with httpx.AsyncClient() as client:
            response = await client.get(
                f"{settings.SUPABASE_URL}/auth/v1/user",
                headers={
                    "Authorization": f"Bearer {token}",
                    "apikey": settings.SUPABASE_ANON_KEY,
                }
            )
            
            if response.status_code != 200:
                logger.warning(f"❌ Supabase token verification failed: {response.status_code}")
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="Invalid or expired token",
                )
            
            user_data = response.json()
            
            logger.info(f"✅ User authenticated: {user_data.get('email')}")
            
            return SupabaseUser(
                user_id=user_data["id"],
                email=user_data["email"],
                token=token
            )
            
    except httpx.RequestError as e:
        logger.error(f"❌ Error connecting to Supabase: {e}")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Authentication service unavailable",
        )
    except KeyError as e:
        logger.error(f"❌ Invalid user data structure: {e}")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid token payload",
        )
    except Exception as e:
        logger.error(f"❌ Unexpected error during authentication: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Authentication error",
        )


# async def get_mongo_user_id(supabase_user: SupabaseUser, db) -> str:
#     """
#     Get or create MongoDB user ID from Supabase user
    
#     Args:
#         supabase_user: Authenticated Supabase user
#         db: MongoDB database instance
        
#     Returns:
#         str: MongoDB user ID
        
#     Raises:
#         HTTPException: If user creation fails
#     """
#     # Try to find existing user by Supabase ID
#     user = await db.users.find_one({"supabaseId": supabase_user.id})
    
#     if user:
#         return str(user["_id"])
    
#     # User doesn't exist, create new user
#     logger.info(f"👤 Creating new MongoDB user for: {supabase_user.email}")
    
#     from datetime import datetime
#     from bson import ObjectId
    
#     new_user = {
#         "supabaseId": supabase_user.id,
#         "email": supabase_user.email,
#         "createdAt": datetime.utcnow(),
#         "updatedAt": datetime.utcnow(),
#         "privacyPolicyAccepted": False,
#         "privacyPolicyAcceptedAt": None,
#     }
    
#     result = await db.users.insert_one(new_user)
    
#     logger.info(f"✅ New MongoDB user created: {result.inserted_id}")
    
#     return str(result.inserted_id)

async def get_mongo_user_id(supabase_user: SupabaseUser, db) -> str:
    from datetime import datetime

    # 1. Already fully linked
    user = await db.users.find_one({"supabaseId": supabase_user.id})
    if user:
        return str(user["_id"])

    # 2. Old googleSub user — just stamp supabaseId onto them, data stays intact
    old_user = await db.users.find_one({
        "email": supabase_user.email,
        "supabaseId": {"$exists": False}
    })

    if old_user:
        await db.users.update_one(
            {"_id": old_user["_id"]},
            {"$set": {"supabaseId": supabase_user.id, "migratedAt": datetime.utcnow()}}
        )
        logger.info(f"✅ Linked old user {old_user['_id']} to Supabase {supabase_user.id}")
        return str(old_user["_id"])

    # 3. Truly new user
    result = await db.users.insert_one({
        "supabaseId": supabase_user.id,
        "email": supabase_user.email,
        "createdAt": datetime.utcnow(),
        "updatedAt": datetime.utcnow(),
        "privacyPolicyAccepted": False,
        "privacyPolicyAcceptedAt": None,
    })
    logger.info(f"✅ New MongoDB user created: {result.inserted_id}")
    return str(result.inserted_id)