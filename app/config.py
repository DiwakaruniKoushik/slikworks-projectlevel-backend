# app/config.py

import os
from typing import List
from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    """
    Environment-aware configuration for Collaboration Backend
    
    Automatically detects:
    - PRODUCTION: When RAILWAY_ENVIRONMENT=production or ENVIRONMENT=production
    - PREVIEW: When RAILWAY_ENVIRONMENT=preview or ENVIRONMENT=preview
    - LOCAL: When running locally (no Railway env vars)
    """
    
    # ==========================================================================
    # ENVIRONMENT DETECTION
    # ==========================================================================
    ENVIRONMENT: str = os.getenv("ENVIRONMENT", "local")
    RAILWAY_ENVIRONMENT: str = os.getenv("RAILWAY_ENVIRONMENT", "")
    
    # ==========================================================================
    # MONGODB CONFIGURATION (Environment-specific)
    # ==========================================================================
    MONGODB_URI: str = os.getenv(
        "MONGODB_URI",
        os.getenv("MONGOURL", "mongodb://localhost:27017")
    )
    MONGODB_DATABASE: str = os.getenv("MONGODB_DATABASE", "fmea_db")
    
    # ==========================================================================
    # SUPABASE CONFIGURATION
    # ==========================================================================
    SUPABASE_URL: str = os.getenv(
        "SUPABASE_URL",
        "https://vtrfekobfljbubletozj.supabase.co"
    )
    SUPABASE_JWT_SECRET: str = os.getenv(
        "SUPABASE_JWT_SECRET",
        "p8AufPuxhyhrFImptlAq/wlW7O9YgA7GqhMV95InOPjqLu2VN3uhXbVaz0ueHZBV6cJay2Tk7VKM7NYX/fQsXQ=="
    )
    SUPABASE_ANON_KEY: str = os.getenv(
        "SUPABASE_ANON_KEY",
        "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJpc3MiOiJzdXBhYmFzZSIsInJlZiI6InZ0cmZla29iZmxqYnVibGV0b3pqIiwicm9sZSI6ImFub24iLCJpYXQiOjE3Njc3MjM5OTcsImV4cCI6MjA4MzI5OTk5N30.DNwHFVvNP_RNfhedE8PtZYlrIHA_L4rG9ELby9cwjys"
    )
    
    # ==========================================================================
    # EMAIL SERVICE (Resend)
    # ==========================================================================
    RESEND_API_KEY: str = os.getenv("RESEND_API_KEY", "")
    
    # ==========================================================================
    # CORS ORIGINS (Environment-specific)
    # ==========================================================================
    @property
    def cors_origins(self) -> List[str]:
        """Dynamically generate CORS origins based on environment"""
        env = self.RAILWAY_ENVIRONMENT or self.ENVIRONMENT
        
        # Base origins for all environments
        origins = [
            "http://localhost:3000",
            "http://localhost:3001",
            "http://127.0.0.1:3000",
            "http://127.0.0.1:3001",
        ]
        
        # Production origins
        if env == "production":
            origins.extend([
                "https://slikworks.app",
                "https://www.slikworks.app",
            ])
        
        # Preview origins
        elif env == "preview":
            origins.extend([
                "https://slikworks-frontend.vercel.app",
                "https://slikworks-frontend-git-develop-*.vercel.app",
                "https://*.vercel.app",
                "https://slikworks-frontend-bfq2pxqf8-safe-link-innovations.vercel.app"
            ])
        
        # LOCAL DEVELOPMENT - explicitly add again to be safe
        if env == "local":
            origins.extend([
                "http://localhost:3000",
                "http://localhost:3001",
            ])
        # Custom CORS origins from env var (allows override)
        custom_origins = os.getenv("CORS_ORIGINS", "")
        if custom_origins:
            origins.extend([origin.strip() for origin in custom_origins.split(",")])
        
        return origins
    
    CORS_ORIGINS: List[str] = []
    
    # ==========================================================================
    # SERVER CONFIGURATION
    # ==========================================================================
    PORT: int = int(os.getenv("PORT", "5002"))
    HOST: str = os.getenv("HOST", "0.0.0.0")

    class Config:
        env_file = ".env"
        case_sensitive = True
    
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        # Populate CORS_ORIGINS after initialization
        self.CORS_ORIGINS = self.cors_origins
        
        # Log configuration on startup
        env = self.RAILWAY_ENVIRONMENT or self.ENVIRONMENT
        print(f"🔧 Collaboration Backend Configuration:")
        print(f"   Environment: {env}")
        print(f"   MongoDB URI: {self._mask_uri(self.MONGODB_URI)}")
        print(f"   Database: {self.MONGODB_DATABASE}")
        print(f"   Port: {self.PORT}")
        print(f"   CORS Origins: {len(self.CORS_ORIGINS)} configured")
    
    @staticmethod
    def _mask_uri(uri: str) -> str:
        """Mask sensitive parts of MongoDB URI for logging"""
        if "mongodb://" not in uri:
            return uri
        parts = uri.split("@")
        if len(parts) > 1:
            return f"mongodb://***@{parts[1]}"
        return "mongodb://localhost:27017"


settings = Settings()