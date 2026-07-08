# tests/unit/test_config_cors.py

"""
Unit tests for app.config.Settings — CORS origin assembly, URI masking, and the
missing-required-var warning. No DB, no network, no Docker.

Why this file exists / why config.py is NOT in .coveragerc omit:
cors_origins has real branch logic (production gate, custom-origins present/
absent, order-preserving dedup) plus _mask_uri's two branches and
_warn_if_missing_required's local-vs-deployed gate. These are worth pinning.

Construction note: Settings.__init__ snapshots CORS_ORIGINS = self.cors_origins
at build time, and cors_origins reads os.getenv("CORS_ORIGINS") live. So every
test builds a FRESH Settings(...) with env set beforehand — mutating the shared
singleton would not re-run the property.

BUG #4 (custom-origins path unreachable via env): CORS_ORIGINS is declared as a
List[str] MODEL FIELD on Settings. pydantic-settings v2 therefore reads an env
var of that exact name as a COMPLEX type and json.loads() it at construction —
BEFORE the cors_origins property (which does a plain comma-split via
os.getenv("CORS_ORIGINS")) ever runs. So a comma-separated CORS_ORIGINS env var
raises SettingsError at boot. This is a genuine production footgun: the config's
own comment tells operators to set CORS_ORIGINS as a comma list, which would
crash the app on startup. The custom-origins branch of the property is thus
unreachable through the documented mechanism. Captured as a strict xfail below;
fix later (e.g. give the field a different env alias so the property owns that
env var, or drop the field and let the property be the sole source).
"""

import pytest

from app.config import Settings


# ── helpers ───────────────────────────────────────────────────────────────────

def build(monkeypatch, *, cors_env: str | None = None, **kwargs) -> Settings:
    """
    Construct a fresh Settings with CORS_ORIGINS env set (or cleared) first.
    kwargs go straight to Settings(...) (e.g. ENVIRONMENT, RAILWAY_ENVIRONMENT,
    SUPABASE_URL, MONGODB_URI).
    """
    if cors_env is None:
        monkeypatch.delenv("CORS_ORIGINS", raising=False)
    else:
        monkeypatch.setenv("CORS_ORIGINS", cors_env)
    return Settings(**kwargs)


LOCAL_ORIGINS = {
    "http://localhost:3000",
    "http://localhost:3001",
    "http://127.0.0.1:3000",
    "http://127.0.0.1:3001",
}
PROD_ORIGINS = {"https://slikworks.app", "https://www.slikworks.app"}


# ── cors_origins: base / local ─────────────────────────────────────────────────

def test_local_env_has_only_localhost_origins(monkeypatch):
    s = build(monkeypatch, ENVIRONMENT="local", RAILWAY_ENVIRONMENT="")
    assert set(s.CORS_ORIGINS) == LOCAL_ORIGINS
    # No production origins leak into local.
    assert not (PROD_ORIGINS & set(s.CORS_ORIGINS))


def test_snapshot_matches_property(monkeypatch):
    # CORS_ORIGINS field is a faithful snapshot of the cors_origins property.
    s = build(monkeypatch, ENVIRONMENT="local", RAILWAY_ENVIRONMENT="")
    assert s.CORS_ORIGINS == s.cors_origins


# ── cors_origins: production gate ──────────────────────────────────────────────

def test_production_via_environment_adds_prod_origins(monkeypatch):
    s = build(monkeypatch, ENVIRONMENT="production", RAILWAY_ENVIRONMENT="")
    assert PROD_ORIGINS <= set(s.CORS_ORIGINS)
    assert LOCAL_ORIGINS <= set(s.CORS_ORIGINS)


def test_production_via_railway_env_adds_prod_origins(monkeypatch):
    # RAILWAY_ENVIRONMENT takes precedence in the (self.RAILWAY_ENVIRONMENT or
    # self.ENVIRONMENT) resolution — production detected even if ENVIRONMENT=local.
    s = build(monkeypatch, ENVIRONMENT="local", RAILWAY_ENVIRONMENT="production")
    assert PROD_ORIGINS <= set(s.CORS_ORIGINS)


def test_production_detection_is_case_insensitive(monkeypatch):
    # env.lower() == "production" — uppercase must still trip the gate.
    s = build(monkeypatch, ENVIRONMENT="PRODUCTION", RAILWAY_ENVIRONMENT="")
    assert PROD_ORIGINS <= set(s.CORS_ORIGINS)


def test_non_production_env_excludes_prod_origins(monkeypatch):
    # A named-but-not-production env (e.g. "preview") gets no prod origins.
    s = build(monkeypatch, ENVIRONMENT="preview", RAILWAY_ENVIRONMENT="")
    assert not (PROD_ORIGINS & set(s.CORS_ORIGINS))


# ── cors_origins: custom origins from env (BUG #4 — see module docstring) ──────
# These three exercise the custom-origins branch of the cors_origins property.
# They cannot pass today: the CORS_ORIGINS model field intercepts the env var as
# a complex/JSON type and json.loads() fails on a comma string → SettingsError at
# construction, before the property runs. Each asserts the CORRECT post-fix
# behavior and is strict-xfail; when bug #4 is fixed (field no longer shadows the
# env var), they flip to XPASS-fail and the markers come off.

@pytest.mark.xfail(
    strict=True,
    reason="BUG #4: CORS_ORIGINS model field shadows the env var; pydantic v2 "
           "json.loads() a comma string → SettingsError at boot. Fix: alias the "
           "field off the CORS_ORIGINS env name (or remove the field) so the "
           "cors_origins property owns it. Then delete this marker.",
)
def test_custom_origins_appended(monkeypatch):
    s = build(
        monkeypatch,
        ENVIRONMENT="local",
        RAILWAY_ENVIRONMENT="",
        cors_env="https://a.example.com,https://b.example.com",
    )
    assert "https://a.example.com" in s.CORS_ORIGINS
    assert "https://b.example.com" in s.CORS_ORIGINS


@pytest.mark.xfail(
    strict=True,
    reason="BUG #4 (same defect): comma env var → SettingsError at construction. "
           "See test_custom_origins_appended.",
)
def test_custom_origins_whitespace_and_blanks_stripped(monkeypatch):
    # "o.strip() for o in split(',') if o.strip()" — surrounding spaces trimmed,
    # empty segments (trailing comma, double comma) dropped.
    s = build(
        monkeypatch,
        ENVIRONMENT="local",
        RAILWAY_ENVIRONMENT="",
        cors_env="  https://a.example.com  , ,https://b.example.com,",
    )
    assert "https://a.example.com" in s.CORS_ORIGINS
    assert "https://b.example.com" in s.CORS_ORIGINS
    assert "" not in s.CORS_ORIGINS


@pytest.mark.xfail(
    strict=True,
    reason="BUG #4 (same defect): comma env var → SettingsError at construction. "
           "See test_custom_origins_appended.",
)
def test_dedup_preserves_order_and_drops_repeats(monkeypatch):
    # Custom list repeats a base origin and itself — dedup keeps first occurrence,
    # preserves insertion order (base origins first, then custom).
    s = build(
        monkeypatch,
        ENVIRONMENT="local",
        RAILWAY_ENVIRONMENT="",
        cors_env="http://localhost:3000,https://dup.example.com,https://dup.example.com",
    )
    origins = s.CORS_ORIGINS
    # No duplicates at all.
    assert len(origins) == len(set(origins))
    # localhost:3000 appears once, at its original base position (index 0).
    assert origins.count("http://localhost:3000") == 1
    assert origins[0] == "http://localhost:3000"
    # The custom origin appears exactly once despite being listed twice.
    assert origins.count("https://dup.example.com") == 1
    # Base origins precede the custom one (order preserved).
    assert origins.index("http://localhost:3001") < origins.index("https://dup.example.com")


# ── cors_origins: empty custom env (NOT bug #4) ────────────────────────────────
# Empty string is valid: pydantic with env_ignore_empty=True ignores it, the
# field defaults to [], and the property's os.getenv returns "" → the `if custom:`
# branch is skipped. No json.loads on an empty value → no SettingsError. So this
# one passes and stays a normal test.

def test_empty_custom_origins_env_is_noop(monkeypatch):
    s = build(monkeypatch, ENVIRONMENT="local", RAILWAY_ENVIRONMENT="", cors_env="")
    assert set(s.CORS_ORIGINS) == LOCAL_ORIGINS


# ── _mask_uri: both branches ───────────────────────────────────────────────────

def test_mask_uri_with_credentials_hides_userinfo():
    masked = Settings._mask_uri("mongodb://user:secret@cluster.mongodb.net/db")
    assert "secret" not in masked
    assert "user" not in masked
    assert masked.startswith("mongodb://***@")
    assert "cluster.mongodb.net/db" in masked


def test_mask_uri_without_credentials_returns_localhost_form():
    # No "@" → the len(parts) > 1 branch is false → localhost fallback string.
    masked = Settings._mask_uri("mongodb://localhost:27017")
    assert masked == "mongodb://localhost:27017"


def test_mask_uri_non_mongodb_scheme_passthrough():
    # "mongodb://" not in uri → returned unchanged (first branch).
    assert Settings._mask_uri("postgres://x") == "postgres://x"


# ── _warn_if_missing_required: gate + warning ──────────────────────────────────

def test_local_env_never_warns(monkeypatch, capsys):
    build(
        monkeypatch,
        ENVIRONMENT="local",
        RAILWAY_ENVIRONMENT="",
        SUPABASE_URL="", SUPABASE_JWT_SECRET="", SUPABASE_ANON_KEY="",
    )
    out = capsys.readouterr().out
    # The early `if env == "local": return` short-circuits before any warning.
    assert "missing required env vars" not in out


def test_deployed_env_warns_on_missing_supabase_vars(monkeypatch, capsys):
    build(
        monkeypatch,
        ENVIRONMENT="production",
        RAILWAY_ENVIRONMENT="",
        SUPABASE_URL="", SUPABASE_JWT_SECRET="", SUPABASE_ANON_KEY="",
    )
    out = capsys.readouterr().out
    assert "missing required env vars" in out
    # All three names surface in the warning list.
    assert "SUPABASE_URL" in out
    assert "SUPABASE_JWT_SECRET" in out
    assert "SUPABASE_ANON_KEY" in out


def test_deployed_env_no_warning_when_all_present(monkeypatch, capsys):
    build(
        monkeypatch,
        ENVIRONMENT="production",
        RAILWAY_ENVIRONMENT="",
        SUPABASE_URL="https://x.supabase.co",
        SUPABASE_JWT_SECRET="jwt",
        SUPABASE_ANON_KEY="anon",
    )
    out = capsys.readouterr().out
    # missing == [] → the `if missing:` branch is skipped.
    assert "missing required env vars" not in out