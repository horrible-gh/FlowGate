"""FlowGate authentication package."""
from flowgate.account.identity.auth.password import hash_password, verify_password, validate_password
from flowgate.account.identity.auth.jwt_service import (
    create_access_token,
    create_refresh_token,
    create_temp_token,
    decode_token,
    decode_token_no_verify_exp,
    ACCESS_TOKEN_EXPIRE_MINUTES,
    REFRESH_TOKEN_EXPIRE_DAYS,
)
from flowgate.account.identity.auth.middleware import get_current_user, optional_current_user
from flowgate.account.identity.auth.routes import router

__all__ = [
    "hash_password",
    "verify_password",
    "validate_password",
    "create_access_token",
    "create_refresh_token",
    "create_temp_token",
    "decode_token",
    "decode_token_no_verify_exp",
    "ACCESS_TOKEN_EXPIRE_MINUTES",
    "REFRESH_TOKEN_EXPIRE_DAYS",
    "get_current_user",
    "optional_current_user",
    "router",
]
