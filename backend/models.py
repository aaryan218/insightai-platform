from pydantic import BaseModel, Field, field_validator
from typing import List, Dict, Any
import time, os, json, jwt      # type: ignore
from pathlib import Path


def _jwt_secret() -> str:
    secret = os.getenv("JWT_SECRET") or os.getenv("APP_SECRET_KEY")
    secret_file = os.getenv("JWT_SECRET_FILE")
    if not secret and secret_file:
        secret = Path(secret_file).read_text(encoding="utf-8").strip()
    if not secret:
        raise RuntimeError("JWT_SECRET or JWT_SECRET_FILE must be configured")
    return secret

# ===== JWT =====
def create_jwt(username: str) -> str:
    secret = _jwt_secret()
    now = int(time.time())
    payload = {"sub": username, "iat": now, "exp": now + int(os.getenv("ACCESS_TOKEN_EXPIRE_MINUTES", "30")) * 60, "type": "access"}
    return jwt.encode(payload, secret, algorithm=os.getenv("JWT_ALGORITHM", "HS256"))


def decode_jwt(token: str) -> dict:
    secret = _jwt_secret()
    payload = jwt.decode(token, secret, algorithms=[os.getenv("JWT_ALGORITHM", "HS256")])
    if payload.get("type") != "access":
        raise jwt.InvalidTokenError("Invalid token type")
    return payload

class SignupRequest(BaseModel):
    username: str = Field(min_length=3, max_length=64)
    password: str = Field(min_length=12, max_length=128)

    @field_validator("username")
    @classmethod
    def validate_username(cls, value: str) -> str:
        if not value.replace("_", "").replace("-", "").isalnum():
            raise ValueError("Username may contain only letters, numbers, underscores, and hyphens")
        return value

class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=128)

class DeleteUserRequest(BaseModel):
    password: str = Field(min_length=1, max_length=128)


class CleaningRequest(BaseModel):
    operations: List[Dict[str, Any]] = Field(min_length=1, max_length=30)

class TrainResponse(BaseModel):
    status: str
    model_name: str
    features: List[str]
    label: str
    metrics: Dict[str, float]
    created_at: str

class PredictResponse(BaseModel):
    prediction: float | int | str
    probabilities: Dict[str, float] | None = None

# ===== Utilities =====
def parse_features(raw: str | List[str]) -> List[str]:
    if isinstance(raw, list):
        return [str(value).strip() for value in raw if str(value).strip()]
    value = str(raw).strip()
    try:
        parsed = json.loads(value)
        if isinstance(parsed, list):
            return [str(item).strip() for item in parsed if str(item).strip()]
    except json.JSONDecodeError:
        pass
    return [item.strip().strip('"').strip("'") for item in value.split(",") if item.strip()]
