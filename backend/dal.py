# data access layer
import os
import joblib
import psycopg2
from psycopg2 import pool
from contextlib import contextmanager
from typing import List, Dict, Any, Optional
from datetime import datetime, timezone
from pathlib import Path
import json
import threading

_database_url_file = os.environ.get("DATABASE_URL_FILE")
DATABASE_URL = (
    Path(_database_url_file).read_text(encoding="utf-8").strip()
    if _database_url_file
    else os.environ.get("DATABASE_URL", "postgresql://localhost:5432/mlworkbench")
)
MODELS_DIR = os.environ.get("APP_MODELS_DIR", "models_storage")
DATASETS_DIR = os.environ.get("APP_DATASETS_DIR", "datasets_storage")
Path(MODELS_DIR).mkdir(parents=True, exist_ok=True)
Path(DATASETS_DIR).mkdir(parents=True, exist_ok=True)

# Connection pool for PostgreSQL
_pool: Optional[pool.ThreadedConnectionPool] = None
_pool_lock = threading.Lock()


def get_connection_pool() -> pool.ThreadedConnectionPool:
    global _pool
    if _pool is None:
        with _pool_lock:
            if _pool is None:
                # FastAPI executes synchronous handlers in a thread pool, so a
                # SimpleConnectionPool is unsafe under concurrent requests.
                _pool = pool.ThreadedConnectionPool(minconn=1, maxconn=20, dsn=DATABASE_URL)
    return _pool


def close_connection_pool() -> None:
    global _pool
    with _pool_lock:
        if _pool is not None:
            _pool.closeall()
            _pool = None


@contextmanager
def get_db_cursor(commit: bool = False):
    p = get_connection_pool()
    conn = p.getconn()
    try:
        with conn.cursor() as cur:
            yield cur
        if commit:
            conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        p.putconn(conn)


def init_storage() -> None:
    """
    Initializes PostgreSQL tables: users and models.
    """
    with get_db_cursor(commit=True) as cur:
        cur.execute("""
        CREATE TABLE IF NOT EXISTS users (
            username VARCHAR(255) PRIMARY KEY,
            password_hash VARCHAR(255) NOT NULL,
            models_count INTEGER NOT NULL DEFAULT 0,
            train_count INTEGER NOT NULL DEFAULT 0,
            predict_count INTEGER NOT NULL DEFAULT 0,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );
        """)
        cur.execute("""
        CREATE TABLE IF NOT EXISTS models (
            id SERIAL PRIMARY KEY,
            username VARCHAR(255) NOT NULL REFERENCES users(username) ON DELETE CASCADE,
            model_name VARCHAR(255) NOT NULL,
            model_type VARCHAR(100) NOT NULL,
            features TEXT NOT NULL,
            label VARCHAR(255) NOT NULL,
            path TEXT NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            train_count INTEGER NOT NULL DEFAULT 0,
            predict_count INTEGER NOT NULL DEFAULT 0
        );
        """)
        cur.execute("""
        CREATE INDEX IF NOT EXISTS idx_models_username_name 
        ON models(username, model_name, created_at DESC);
        """)
        cur.execute("""
        CREATE TABLE IF NOT EXISTS datasets (
            id SERIAL PRIMARY KEY,
            username VARCHAR(255) NOT NULL REFERENCES users(username) ON DELETE CASCADE,
            dataset_name VARCHAR(255) NOT NULL,
            file_path TEXT NOT NULL,
            metadata JSONB,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );
        """)
        cur.execute("""
        CREATE INDEX IF NOT EXISTS idx_datasets_username_name 
        ON datasets(username, dataset_name, created_at DESC);
        """)
        cur.execute("""
        CREATE TABLE IF NOT EXISTS dataset_versions (
            id SERIAL PRIMARY KEY,
            dataset_id INTEGER NOT NULL REFERENCES datasets(id) ON DELETE CASCADE,
            version_number INTEGER NOT NULL,
            file_path TEXT NOT NULL,
            operations JSONB NOT NULL DEFAULT '[]'::jsonb,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            UNIQUE(dataset_id, version_number)
        );
        """)
        cur.execute("CREATE INDEX IF NOT EXISTS idx_dataset_versions_latest ON dataset_versions(dataset_id, version_number DESC);")


# ===== Users =====
def create_user(username: str, password_hash: str) -> None:
    try:
        with get_db_cursor(commit=True) as cur:
            cur.execute(
                """INSERT INTO users(username, password_hash, created_at)
                   VALUES(%s, %s, %s)""",
                (username, password_hash, datetime.now(timezone.utc)),
            )
    except psycopg2.errors.UniqueViolation as exc:
        raise ValueError("User exists") from exc


def get_user(username: str) -> Optional[Dict[str, Any]]:
    with get_db_cursor() as cur:
        cur.execute(
            """SELECT username, password_hash, models_count, train_count, predict_count, created_at
               FROM users WHERE username = %s""",
            (username,)
        )
        r = cur.fetchone()
        if not r:
            return None
        return {
            "username": r[0],
            "password_hash": r[1],
            "models_count": r[2],
            "train_count": r[3],
            "predict_count": r[4],
            "created_at": r[5].isoformat() if hasattr(r[5], "isoformat") else str(r[5])
        }


def delete_user(username: str) -> None:
    with get_db_cursor(commit=True) as cur:
        # ON DELETE CASCADE handles deleting child models automatically
        cur.execute("DELETE FROM users WHERE username = %s", (username,))


def inc_user(username: str, field: str, delta: int = 1) -> None:
    valid_fields = {"models_count", "train_count", "predict_count"}
    if field not in valid_fields:
        raise ValueError(f"Invalid field: {field}")
    with get_db_cursor(commit=True) as cur:
        cur.execute(
            f"UPDATE users SET {field} = {field} + %s WHERE username = %s",
            (delta, username)
        )


def list_users_simple() -> List[Dict[str, Any]]:
    with get_db_cursor() as cur:
        cur.execute(
            """SELECT username, models_count, train_count, predict_count, created_at
               FROM users ORDER BY username"""
        )
        rows = cur.fetchall()
        return [
            {
                "username": r[0],
                "models_count": r[1],
                "train_count": r[2],
                "predict_count": r[3],
                "created_at": r[4].isoformat() if hasattr(r[4], "isoformat") else str(r[4])
            }
            for r in rows
        ]


# ===== Models =====
def save_model(path: str, obj) -> None:
    artifact = Path(path).resolve()
    root = Path(MODELS_DIR).resolve()
    if root not in artifact.parents:
        raise ValueError("Invalid model storage path")
    temp = artifact.with_suffix(artifact.suffix + ".tmp")
    joblib.dump(obj, temp)
    temp.replace(artifact)


def load_model(path: str):
    artifact = Path(path).resolve()
    root = Path(MODELS_DIR).resolve()
    if root not in artifact.parents or not artifact.is_file():
        raise ValueError("Model artifact not found")
    return joblib.load(artifact)


def insert_model_meta(
    username: str,
    model_name: str,
    model_type: str,
    features: List[str],
    label: str,
    path: str
) -> Dict[str, Any]:
    created = datetime.now(timezone.utc)
    with get_db_cursor(commit=True) as cur:
        cur.execute(
            """INSERT INTO models(username, model_name, model_type, features, label, path, created_at, train_count, predict_count)
               VALUES(%s, %s, %s, %s, %s, %s, %s, 1, 0)
               RETURNING id, created_at""",
            (username, model_name, model_type, ",".join(features), label, path, created)
        )
        row = cur.fetchone()
        created_at_val = row[1].isoformat() if hasattr(row[1], "isoformat") else str(row[1])

    inc_user(username, "models_count", 1)
    inc_user(username, "train_count", 1)
    return {"created_at": created_at_val}


def list_models(username: str) -> List[Dict[str, Any]]:
    with get_db_cursor() as cur:
        cur.execute(
            """SELECT id, model_name, model_type, features, label, path, created_at, train_count, predict_count
               FROM models WHERE username = %s ORDER BY created_at DESC""",
            (username,)
        )
        rows = cur.fetchall()
        return [
            {
                "id": r[0],
                "model_name": r[1],
                "model_type": r[2],
                "features": r[3].split(","),
                "label": r[4],
                "path": r[5],
                "created_at": r[6].isoformat() if hasattr(r[6], "isoformat") else str(r[6]),
                "train_count": r[7],
                "predict_count": r[8],
            }
            for r in rows
        ]


def get_latest_model(username: str, model_name: str) -> Optional[Dict[str, Any]]:
    with get_db_cursor() as cur:
        cur.execute(
            """SELECT id, model_type, features, label, path
               FROM models
               WHERE username = %s AND model_name = %s
               ORDER BY created_at DESC LIMIT 1""",
            (username, model_name)
        )
        r = cur.fetchone()
        if not r:
            return None
        return {
            "id": r[0],
            "model_type": r[1],
            "features": r[2].split(","),
            "label": r[3],
            "path": r[4]
        }


def inc_model(model_id: int, field: str, delta: int = 1) -> None:
    valid_fields = {"train_count", "predict_count"}
    if field not in valid_fields:
        raise ValueError(f"Invalid field: {field}")
    with get_db_cursor(commit=True) as cur:
        cur.execute(
            f"UPDATE models SET {field} = {field} + %s WHERE id = %s",
            (delta, model_id)
        )


# ===== Datasets =====
def upload_dataset(username: str, dataset_name: str, file_path: str, metadata: dict) -> Dict[str, Any]:
    created = datetime.now(timezone.utc)
    with get_db_cursor(commit=True) as cur:
        cur.execute(
            """INSERT INTO datasets(username, dataset_name, file_path, metadata, created_at)
               VALUES(%s, %s, %s, %s::jsonb, %s)
               RETURNING id, created_at""",
            (username, dataset_name, file_path, json.dumps(metadata), created)
        )
        row = cur.fetchone()
        cur.execute(
            "INSERT INTO dataset_versions(dataset_id, version_number, file_path, operations) VALUES(%s, 1, %s, '[]'::jsonb)",
            (row[0], file_path),
        )
    return {"id": row[0], "created_at": row[1].isoformat() if hasattr(row[1], "isoformat") else str(row[1])}


def list_datasets(username: str) -> List[Dict[str, Any]]:
    with get_db_cursor() as cur:
        cur.execute(
            """SELECT id, dataset_name, file_path, metadata, created_at
               FROM datasets WHERE username = %s ORDER BY created_at DESC""",
            (username,),
        )
        rows = cur.fetchall()
    return [
        {
            "id": row[0],
            "dataset_name": row[1],
            "file_path": row[2],
            "metadata": row[3] if isinstance(row[3], dict) else json.loads(row[3] or "{}"),
            "created_at": row[4].isoformat() if hasattr(row[4], "isoformat") else str(row[4]),
        }
        for row in rows
    ]


def get_dataset(dataset_id: int) -> Optional[Dict[str, Any]]:
    with get_db_cursor() as cur:
        cur.execute(
            """SELECT id, username, dataset_name, file_path, metadata, created_at
               FROM datasets WHERE id = %s""",
            (dataset_id,),
        )
        row = cur.fetchone()
    if not row:
        return None
    return {
        "id": row[0], "username": row[1], "dataset_name": row[2], "file_path": row[3],
        "metadata": row[4] if isinstance(row[4], dict) else json.loads(row[4] or "{}"),
        "created_at": row[5].isoformat() if hasattr(row[5], "isoformat") else str(row[5]),
    }


def delete_dataset(dataset_id: int) -> None:
    with get_db_cursor(commit=True) as cur:
        cur.execute("DELETE FROM datasets WHERE id = %s", (dataset_id,))


def get_latest_dataset_version(dataset_id: int) -> Optional[Dict[str, Any]]:
    with get_db_cursor() as cur:
        cur.execute(
            "SELECT version_number, file_path, operations, created_at FROM dataset_versions WHERE dataset_id = %s ORDER BY version_number DESC LIMIT 1",
            (dataset_id,),
        )
        row = cur.fetchone()
    if not row:
        return None
    operations = row[2] if isinstance(row[2], list) else json.loads(row[2] or "[]")
    return {"version": row[0], "file_path": row[1], "operations": operations, "created_at": row[3].isoformat() if hasattr(row[3], "isoformat") else str(row[3])}


def create_dataset_version(dataset_id: int, file_path: str, operations: list, metadata: Optional[dict] = None) -> Dict[str, Any]:
    with get_db_cursor(commit=True) as cur:
        cur.execute("SELECT id FROM datasets WHERE id = %s FOR UPDATE", (dataset_id,))
        if not cur.fetchone():
            raise ValueError("Dataset not found")
        cur.execute("SELECT COALESCE(MAX(version_number), 0) + 1 FROM dataset_versions WHERE dataset_id = %s", (dataset_id,))
        version = int(cur.fetchone()[0])
        cur.execute(
            "INSERT INTO dataset_versions(dataset_id, version_number, file_path, operations) VALUES(%s, %s, %s, %s::jsonb) RETURNING created_at",
            (dataset_id, version, file_path, json.dumps(operations)),
        )
        created_at = cur.fetchone()[0]
        if metadata is not None:
            cur.execute("UPDATE datasets SET metadata = %s::jsonb WHERE id = %s", (json.dumps(metadata), dataset_id))
    return {"version": version, "created_at": created_at.isoformat() if hasattr(created_at, "isoformat") else str(created_at)}


def list_dataset_versions(dataset_id: int) -> List[Dict[str, Any]]:
    with get_db_cursor() as cur:
        cur.execute("SELECT version_number, operations, created_at FROM dataset_versions WHERE dataset_id = %s ORDER BY version_number DESC", (dataset_id,))
        rows = cur.fetchall()
    return [
        {"version": row[0], "operations": row[1] if isinstance(row[1], list) else json.loads(row[1] or "[]"), "created_at": row[2].isoformat() if hasattr(row[2], "isoformat") else str(row[2])}
        for row in rows
    ]


def list_dataset_version_paths(dataset_id: int) -> List[str]:
    with get_db_cursor() as cur:
        cur.execute("SELECT file_path FROM dataset_versions WHERE dataset_id = %s", (dataset_id,))
        return [row[0] for row in cur.fetchall()]
