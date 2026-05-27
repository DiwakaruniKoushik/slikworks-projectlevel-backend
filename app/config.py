# app/config.py

import os
from typing import List
from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    """
    Collaboration Backend Configuration.

    All secrets and production URLs MUST come from environment variables.
    Only localhost fallbacks remain for local development convenience.
    """

    # ==========================================================================
    # ENVIRONMENT DETECTION
    # ==========================================================================
    ENVIRONMENT: str = os.getenv("ENVIRONMENT", "local")
    RAILWAY_ENVIRONMENT: str = os.getenv("RAILWAY_ENVIRONMENT", "")

    # ==========================================================================
    # MONGODB CONFIGURATION
    # ==========================================================================
    MONGODB_URI: str = os.getenv(
        "MONGODB_URI",
        os.getenv("MONGOURL", "mongodb://localhost:27017"),
    )
    MONGODB_DATABASE: str = os.getenv("MONGODB_DATABASE", "fmea_db")

    # ==========================================================================
    # SUPABASE CONFIGURATION (all from env — no hardcoded defaults)
    # ==========================================================================
    SUPABASE_URL: str = os.getenv("SUPABASE_URL", "")
    SUPABASE_JWT_SECRET: str = os.getenv("SUPABASE_JWT_SECRET", "")
    SUPABASE_ANON_KEY: str = os.getenv("SUPABASE_ANON_KEY", "")

    # ==========================================================================
    # EMAIL SERVICE (Resend)
    # ==========================================================================
    RESEND_API_KEY: str = os.getenv("RESEND_API_KEY", "")

    # ==========================================================================
    # ADMIN CONFIGURATION
    # ==========================================================================
    ADMIN_EMAILS: str = os.getenv("ADMIN_EMAILS", "")
    
    # ==========================================================================
    # CORS ORIGINS
    # Set CORS_ORIGINS env var as comma-separated list for production/preview.
    # ==========================================================================
    @property
    def cors_origins(self) -> List[str]:
        origins = [
            "http://localhost:3000",
            "http://localhost:3001",
            "http://127.0.0.1:3000",
            "http://127.0.0.1:3001",
        ]
        
         # Detect environment (Railway sets RAILWAY_ENVIRONMENT automatically)
        env = (self.RAILWAY_ENVIRONMENT or self.ENVIRONMENT).lower()

        # Production origins — always included when env is production
        if env == "production":
            origins.extend([
                "https://slikworks.app",
                "https://www.slikworks.app",
            ])

        # Additional origins from env var (comma-separated)
        custom = os.getenv("CORS_ORIGINS", "")
        if custom:
            origins.extend([o.strip() for o in custom.split(",") if o.strip()])

        # De-duplicate while preserving order
        seen = set()
        return [o for o in origins if not (o in seen or seen.add(o))]
        

    CORS_ORIGINS: List[str] = []

    # ==========================================================================
    # SERVER CONFIGURATION
    # ==========================================================================
    PORT: int = int(os.getenv("PORT", "5002"))
    HOST: str = os.getenv("HOST", "0.0.0.0")

    class Config:
        env_file = ".env"
        case_sensitive = True
        env_ignore_empty = True

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.CORS_ORIGINS = self.cors_origins

        env = self.RAILWAY_ENVIRONMENT or self.ENVIRONMENT
        print("Collaboration Backend Configuration:")
        print(f"   Environment: {env}")
        print(f"   MongoDB URI: {self._mask_uri(self.MONGODB_URI)}")
        print(f"   Database: {self.MONGODB_DATABASE}")
        print(f"   Port: {self.PORT}")
        print(f"   CORS Origins: {len(self.CORS_ORIGINS)} configured")

        self._warn_if_missing_required()

    def _warn_if_missing_required(self) -> None:
        env = self.RAILWAY_ENVIRONMENT or self.ENVIRONMENT
        if env == "local":
            return
        required = {
            "SUPABASE_URL": self.SUPABASE_URL,
            "SUPABASE_JWT_SECRET": self.SUPABASE_JWT_SECRET,
            "SUPABASE_ANON_KEY": self.SUPABASE_ANON_KEY,
        }
        missing = [k for k, v in required.items() if not v]
        if missing:
            print(f"⚠️  Collaboration Backend: missing required env vars in {env}: {missing}")

    @staticmethod
    def _mask_uri(uri: str) -> str:
        if "mongodb://" not in uri:
            return uri
        parts = uri.split("@")
        if len(parts) > 1:
            return f"mongodb://***@{parts[1]}"
        return "mongodb://localhost:27017"


settings = Settings()
