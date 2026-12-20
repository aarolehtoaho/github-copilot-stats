DEFAULT_CONFIG = {
    "app": {"username": "your-github-username"},
    "data_source": {
        "provider": "personal_billing",
        "personal_billing": {
            "sync_interval": "6h",
            "include_premium_requests": True,
            "include_ai_credits": True,
        },
        "organisation": {
            "scope": "organisation",
            "organisation": None,
            "enterprise": None,
            "sync_interval": "24h",
            "backfill_days": 365,
        },
        "opentelemetry": {
            "enabled": False,
            "content_capture": False,
            "require_authentication": True,
            "accepted_clock_skew_seconds": 300,
            "retention_days": 0,
            "max_payload_bytes": 1_048_576,
            "requests_per_minute": 60,
        },
    },
    "stats": {"history": {"period": 30, "filters": {"include": [], "exclude": []}}},
    "card": {
        "theme": "dark",
        "layout": "default",
        "show_updated_at": True,
        "title": None,
        "footer": None,
        "number_format": "exact",
        "sections": {
            "models": True,
            "token_usage": True,
            "billing": True,
            "languages": True,
            "agent_activity": True,
        },
    },
    "api": {"public_json": {"enabled": True}, "cache_ttl_seconds": 300},
}
