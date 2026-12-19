from fastapi import (
    FastAPI,
    UploadFile,
    File,
    Form,
    Depends,
    HTTPException,
    status,
    Response,
)
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from contextlib import asynccontextmanager
from typing import Optional, Dict, Any
import json
import logging
import os

from models import (
    DeleteUserRequest,
    LoginRequest,
    PredictResponse,
    SignupRequest,
    create_jwt,
    decode_jwt,
    parse_features,
)
from dal import init_storage
from bl import (
    bl_delete_user,
    bl_login,
    bl_signup,
    compute_eda,
    df_from_upload,
    generate_eda_html_report,
    list_user_models,
    predict_latest,
    train_model,
)


# ============================================================
# LOGGING
# ============================================================

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
)


# ============================================================
# APPLICATION LIFESPAN
# ============================================================

@asynccontextmanager
async def lifespan(app: FastAPI):
    environment = os.getenv("ENVIRONMENT", "development")
    if environment == "production" and not os.getenv("JWT_SECRET"):
        raise RuntimeError("JWT_SECRET must be configured in production")
    if not os.getenv("JWT_SECRET"):
        os.environ["JWT_SECRET"] = "development-only-secret-change-before-production"
    init_storage()
    logging.info("Application started environment=%s", environment)
    yield


app = FastAPI(
    title="InsightAI API",
    description="Secure dataset analysis and machine learning platform",
    version="1.1.0",
    lifespan=lifespan,
)


# ============================================================
# CORS
# ============================================================

allowed_origins = [origin.strip() for origin in os.getenv("CORS_ORIGINS", "http://localhost:5173").split(",") if origin.strip()] 
app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "DELETE", "PATCH", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type"],
)


# ============================================================
# AUTHENTICATION
# ============================================================

bearer_scheme = HTTPBearer(auto_error=True)


def get_current_username(
    credentials: HTTPAuthorizationCredentials = Depends(bearer_scheme),
) -> str:

    token = credentials.credentials

    try:
        payload = decode_jwt(token)
        username = payload.get("sub")
        if not username:
            raise ValueError("Missing subject")
        return str(username)
    except Exception:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired token",
        )


def upload_csv(file: UploadFile) -> bytes:
    if not file.filename or not file.filename.lower().endswith(".csv"):
        raise HTTPException(status_code=400, detail="Only CSV uploads are supported")
    return file


# ============================================================
# HEALTH
# ============================================================

@app.get("/health")
@app.get("/api/v1/health")
def health():
    return {"status": "ok", "service": "InsightAI API"}


# ============================================================
# USER AUTHENTICATION
# ============================================================

@app.post("/api/v1/auth/register", status_code=201)
@app.post("/signup", include_in_schema=False)
def register(req: SignupRequest):
    try:
        bl_signup(req.username, req.password)
        return {"status": "ok", "message": "User created successfully"}
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))


@app.post("/api/v1/auth/login")
@app.post("/login", include_in_schema=False)
def login(req: LoginRequest):
    if not bl_login(req.username, req.password):
        raise HTTPException(status_code=401, detail="Bad credentials")
    return {"access_token": create_jwt(req.username), "token_type": "bearer"}


@app.delete("/api/v1/users/me")
@app.delete("/remove_user", include_in_schema=False)
def delete_me(req: DeleteUserRequest, current_user: str = Depends(get_current_username)):
    try:
        bl_delete_user(current_user, req.password)
        return {"status": "deleted"}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


# ============================================================
# TOKENS
# ============================================================

@app.get("/tokens/{username}")
def tokens(
    username: str,
    current_user: str = Depends(get_current_username),
):

    raise HTTPException(
        status_code=status.HTTP_410_GONE,
        detail="Usage tokens are no longer supported",
    )


@app.post("/api/v1/tokens")
@app.post("/add_tokens")
def add_tokens(current_user: str = Depends(get_current_username)):
    raise HTTPException(
        status_code=status.HTTP_410_GONE,
        detail="Usage token purchases and credits are not supported",
    )


# ============================================================
# EXPLORATORY DATA ANALYSIS (EDA)
# ============================================================

@app.post("/api/v1/eda")
@app.post("/eda", include_in_schema=False)
async def eda(file: UploadFile = File(...), current_user: str = Depends(get_current_username)):
    if not file.filename or not file.filename.lower().endswith(".csv"):
        raise HTTPException(status_code=400, detail="Only CSV uploads are supported")
    content = await file.read()
    try:
        df = df_from_upload(content)
        return compute_eda(df)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/v1/reports/eda")
@app.post("/eda/report", include_in_schema=False)
async def eda_report(file: UploadFile = File(...), current_user: str = Depends(get_current_username)):
    if not file.filename or not file.filename.lower().endswith(".csv"):
        raise HTTPException(status_code=400, detail="Only CSV uploads are supported")
    content = await file.read()
    try:
        df = df_from_upload(content)
        report = generate_eda_html_report(df, compute_eda(df), file.filename or "dataset.csv")
        return {"html": report}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


# ============================================================
# TRAIN MODEL
# ============================================================

@app.post("/api/v1/models/train")
@app.post("/train", include_in_schema=False)
async def train(
    model_name: str = Form(...),
    features: str = Form(...),
    label: str = Form(...),
    file: UploadFile = File(...),
    model_params: Optional[str] = Form(None),
    current_user: str = Depends(get_current_username),
):
    if not file.filename or not file.filename.lower().endswith(".csv"):
        raise HTTPException(status_code=400, detail="Only CSV uploads are supported")
    content = await file.read()
    try:
        df = df_from_upload(content)
        feats = parse_features(features)
        params: Dict[str, Any] = json.loads(model_params) if model_params else {}
        if not isinstance(params, dict):
            raise ValueError("model_params must be a JSON object")
        return train_model(current_user, df, model_name, feats, label, params)
    except json.JSONDecodeError:
        raise HTTPException(status_code=400, detail="Invalid model_params JSON")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


# ============================================================
# LIST USER MODELS
# ============================================================

@app.get("/api/v1/models")
@app.get("/models", include_in_schema=False)
def models(current_user: str = Depends(get_current_username)):
    return {"models": list_user_models(current_user)}


# ============================================================
# PREDICT
# ============================================================

@app.post("/api/v1/predictions/{model_name}", response_model=PredictResponse)
@app.post("/predict/{model_name}", response_model=PredictResponse, include_in_schema=False)
def predict(model_name: str, body: Dict[str, Any], current_user: str = Depends(get_current_username)):
    try:
        return predict_latest(current_user, model_name, body)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))