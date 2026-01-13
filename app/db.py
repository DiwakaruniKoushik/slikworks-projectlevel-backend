# app/db.py

"""
MongoDB connection management using Motor (async MongoDB driver)
"""

import logging
from motor.motor_asyncio import AsyncIOMotorClient, AsyncIOMotorDatabase

from app.config import settings

logger = logging.getLogger(__name__)

# Global MongoDB client and database
mongo_client: AsyncIOMotorClient | None = None
database: AsyncIOMotorDatabase | None = None


async def connect_to_mongo():
    """
    Connect to MongoDB on application startup
    """
    global mongo_client, database
    
    try:
        logger.info(f"🔌 Connecting to MongoDB: {settings._mask_uri(settings.MONGODB_URI)}")
        
        mongo_client = AsyncIOMotorClient(
            settings.MONGODB_URI,
            serverSelectionTimeoutMS=5000,
            maxPoolSize=50,
            minPoolSize=10,
        )
        
        # Verify connection
        await mongo_client.admin.command('ping')
        
        database = mongo_client[settings.MONGODB_DATABASE]
        
        logger.info(f"✅ Connected to MongoDB database: {settings.MONGODB_DATABASE}")
        
    except Exception as e:
        logger.error(f"❌ Failed to connect to MongoDB: {e}")
        raise


async def close_mongo_connection():
    """
    Close MongoDB connection on application shutdown
    """
    global mongo_client
    
    if mongo_client:
        logger.info("👋 Closing MongoDB connection...")
        mongo_client.close()
        logger.info("✅ MongoDB connection closed")


def get_database() -> AsyncIOMotorDatabase:
    """
    Get the MongoDB database instance
    
    Returns:
        AsyncIOMotorDatabase: The database instance
        
    Raises:
        RuntimeError: If database is not initialized
    """
    if database is None:
        raise RuntimeError("Database not initialized. Call connect_to_mongo() first.")
    return database