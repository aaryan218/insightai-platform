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
from fastapi.responses import FileResponse
from starlette.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from contextlib import asynccontextmanager
from typing import Optional, Dict, Any
import json
import logging
import os
from pathlib import Path
from uuid import uuid4
from fastapi import Request

from models import (
    DeleteUserRequest,
    CleaningRequest,
    LoginRequest,
    PredictResponse,
    SignupRequest,
    create_jwt,
    decode_jwt,
    parse_features,
    _jwt_secret,
)
from dal import close_connection_pool, init_storage, get_user, get_connection_pool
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
    save_user_dataset,
    user_datasets,
    owned_dataset,
    remove_user_dataset,
    clean_dataset,
)
from dal import get_latest_dataset_version, list_dataset_versions, DATASETS_DIR


# ============================================================
# LOGGING
# ============================================================

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
)

__all__ = ["app"]


# ============================================================
# APPLICATION LIFESPAN
# ============================================================

@asynccontextmanager
async def lifespan(_app: FastAPI):
    environment = os.getenv("ENVIRONMENT", "development")
    _app.state.environment = environment
    if environment == "production":
        if not (os.getenv("JWT_SECRET") or os.getenv("JWT_SECRET_FILE")):
            raise RuntimeError("JWT_SECRET or JWT_SECRET_FILE must be configured in production")
        if len(_jwt_secret()) < 32:
            raise RuntimeError("Production JWT secret must contain at least 32 characters")
    if environment != "production" and not (os.getenv("JWT_SECRET") or os.getenv("JWT_SECRET_FILE")):
        os.environ["JWT_SECRET"] = "development-only-secret-change-before-production"
    if environment != "production":
        # Production schema changes are applied explicitly by Alembic before
        # the API starts; development retains convenience bootstrap behavior.
        init_storage()
    logging.info("Application started environment=%s", environment)
    try:
        yield
    finally:
        close_connection_pool()


app = FastAPI(
    title="InsightAI API",
    description="Secure dataset analysis and machine learning platform",
    version="1.1.0",
    lifespan=lifespan,
)


@app.middleware("http")
async def add_request_id(request: Request, call_next):
    request_id = request.headers.get("X-Request-ID") or str(uuid4())
    request.state.request_id = request_id
    response = await call_next(request)
    response.headers["X-Request-ID"] = request_id
    return response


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
MAX_UPLOAD_BYTES = int(os.getenv("MAX_UPLOAD_SIZE_MB", "50")) * 1024 * 1024


async def read_upload_limited(file: UploadFile) -> bytes:
    suffix = Path(file.filename or "").suffix.lower()
    if suffix not in {".csv", ".xlsx", ".xlsm"}:
        raise HTTPException(status_code=400, detail="Only CSV and Excel (.xlsx, .xlsm) files are supported")
    chunks = []
    total = 0
    while chunk := await file.read(1024 * 1024):
        total += len(chunk)
        if total > MAX_UPLOAD_BYTES:
            raise HTTPException(status_code=413, detail="Upload exceeds the configured maximum size")
        chunks.append(chunk)
    if total == 0:
        raise HTTPException(status_code=400, detail="Uploaded file is empty")
    return b"".join(chunks)


def get_current_username(
    credentials: HTTPAuthorizationCredentials = Depends(bearer_scheme),
) -> str:

    token = credentials.credentials

    try:
        payload = decode_jwt(token)
    except Exception:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired token",
        )
    username = payload.get("sub")
    if not username or not get_user(str(username)):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or expired token")
    return str(username)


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


@app.get("/api/v1/ready")
def readiness():
    try:
        pool = get_connection_pool()
        connection = pool.getconn()
        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT 1")
        finally:
            pool.putconn(connection)
    except Exception:
        raise HTTPException(status_code=503, detail="Database is not ready")
    return {"status": "ready"}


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
    # Keep both the legacy path parameter and auth check until this endpoint is removed.
    _ = username, current_user

    raise HTTPException(
        status_code=status.HTTP_410_GONE,
        detail="Usage tokens are no longer supported",
    )


@app.post("/api/v1/tokens")
@app.post("/add_tokens")
def add_tokens(current_user: str = Depends(get_current_username)):
    _ = current_user
    raise HTTPException(
        status_code=status.HTTP_410_GONE,
        detail="Usage token purchases and credits are not supported",
    )


# ============================================================
# EXPLORATORY DATA ANALYSIS (EDA)
# ============================================================

@app.post("/api/v1/datasets", status_code=201)
async def upload_dataset(file: UploadFile = File(...), current_user: str = Depends(get_current_username)):
    try:
        content = await read_upload_limited(file)
        return await run_in_threadpool(save_user_dataset, current_user, file.filename or "dataset.csv", content)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.get("/api/v1/datasets")
def datasets(current_user: str = Depends(get_current_username)):
    items = user_datasets(current_user)
    for item in items:
        item.pop("file_path", None)
    return {"datasets": items}


@app.get("/api/v1/datasets/{dataset_id}/preview")
def dataset_preview(dataset_id: int, limit: int = 100, current_user: str = Depends(get_current_username)):
    try:
        dataset = owned_dataset(current_user, dataset_id)
        path = Path(dataset["file_path"]).resolve()
        if not path.is_file():
            raise HTTPException(status_code=404, detail="Dataset artifact not found")
        df = df_from_upload(path.read_bytes(), path.name)
        limit = max(1, min(limit, 500))
        preview = df.head(limit).astype(object).where(df.head(limit).notna(), None)
        return {"id": dataset_id, "dataset_name": dataset["dataset_name"], "columns": list(df.columns), "rows": preview.to_dict(orient="records"), "total_rows": len(df)}
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@app.delete("/api/v1/datasets/{dataset_id}", status_code=204)
def delete_dataset(dataset_id: int, current_user: str = Depends(get_current_username)):
    try:
        remove_user_dataset(current_user, dataset_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    return Response(status_code=204)


@app.get("/api/v1/datasets/{dataset_id}/versions")
def dataset_versions(dataset_id: int, current_user: str = Depends(get_current_username)):
    try:
        owned_dataset(current_user, dataset_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    return {"versions": list_dataset_versions(dataset_id)}


@app.get("/api/v1/datasets/{dataset_id}/download")
def download_dataset(dataset_id: int, current_user: str = Depends(get_current_username)):
    try:
        dataset = owned_dataset(current_user, dataset_id)
        version = get_latest_dataset_version(dataset_id)
        path = Path((version or {}).get("file_path", dataset["file_path"])).resolve()
        if Path(DATASETS_DIR).resolve() not in path.parents or not path.is_file():
            raise HTTPException(status_code=404, detail="Dataset artifact not found")
        download_name = Path(dataset["dataset_name"]).stem + path.suffix
        return FileResponse(path, filename=download_name)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@app.post("/api/v1/cleaning/{dataset_id}/preview")
def preview_cleaning(dataset_id: int, req: CleaningRequest, current_user: str = Depends(get_current_username)):
    try:
        return clean_dataset(current_user, dataset_id, req.operations, persist=False)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/v1/cleaning/{dataset_id}/apply")
def apply_cleaning(dataset_id: int, req: CleaningRequest, current_user: str = Depends(get_current_username)):
    try:
        return clean_dataset(current_user, dataset_id, req.operations, persist=True)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

@app.post("/api/v1/eda")
@app.post("/eda", include_in_schema=False)
async def eda(file: UploadFile = File(...), _current_user: str = Depends(get_current_username)):
    _ = _current_user
    try:
        content = await read_upload_limited(file)
        df = df_from_upload(content, file.filename)
        return await run_in_threadpool(compute_eda, df)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/v1/reports/eda")
@app.post("/eda/report", include_in_schema=False)
async def eda_report(file: UploadFile = File(...), _current_user: str = Depends(get_current_username)):
    _ = _current_user
    try:
        content = await read_upload_limited(file)
        df = df_from_upload(content, file.filename)
        results = await run_in_threadpool(compute_eda, df)
        report = await run_in_threadpool(generate_eda_html_report, df, results, file.filename or "dataset.csv")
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
    try:
        content = await read_upload_limited(file)
        df = df_from_upload(content, file.filename)
        feats = parse_features(features)
        params: Dict[str, Any] = json.loads(model_params) if model_params else {}
        if not isinstance(params, dict):
            raise ValueError("model_params must be a JSON object")
        return await run_in_threadpool(train_model, current_user, df, model_name, feats, label, params)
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
    items = list_user_models(current_user)
    for item in items:
        item.pop("path", None)
    return {"models": items}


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