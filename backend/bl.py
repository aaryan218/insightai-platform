# Business logic layer
import io
import os
import time
import logging
from typing import Dict, Any, List
import uuid
from pathlib import Path

import pandas as pd
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError

from ml_workflow import train_models_workflow
from dal import (
    create_user, get_user, delete_user,
    insert_model_meta, save_model, load_model, list_models, get_latest_model,
    inc_user, inc_model, MODELS_DIR, DATASETS_DIR, upload_dataset, list_datasets, get_dataset, delete_dataset,
    get_latest_dataset_version, create_dataset_version, list_dataset_version_paths,
)

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
_passwords = PasswordHasher()
MAX_UPLOAD_BYTES = int(os.getenv("MAX_UPLOAD_SIZE_MB", "50")) * 1024 * 1024


def hash_password(password: str) -> str:
    return _passwords.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    try:
        return _passwords.verify(password_hash, password)
    except VerifyMismatchError:
        return False


def bl_signup(username: str, password: str) -> None:
    if get_user(username):
        raise ValueError("User exists")
    create_user(username, hash_password(password))
    logging.info("User %s registered", username)


def bl_login(username: str, password: str) -> bool:
    user = get_user(username)
    return bool(user and verify_password(user["password_hash"], password))


def bl_delete_user(username: str, password: str) -> None:
    user = get_user(username)
    if not user or not verify_password(user["password_hash"], password):
        raise ValueError("Bad credentials")
    
    for dataset in list_datasets(username):
        remove_user_dataset(username, dataset["id"])
    model_root = Path(MODELS_DIR).resolve()
    for model in list_models(username):
        artifact = Path(model["path"]).resolve()
        if model_root in artifact.parents:
            artifact.unlink(missing_ok=True)
    delete_user(username)
    logging.info("User %s deleted", username)


def df_from_upload(bytes_data: bytes, filename: str | None = None) -> pd.DataFrame:
    if len(bytes_data) > MAX_UPLOAD_BYTES:
        raise ValueError(f"Upload exceeds configured maximum size of {MAX_UPLOAD_BYTES // 1024 // 1024} MB")
    if not bytes_data:
        raise ValueError("Uploaded file is empty")

    suffix = Path(filename or "dataset.csv").suffix.lower()
    if suffix in {".xlsx", ".xlsm"}:
        if not bytes_data.startswith(b"PK"):
            raise ValueError("Excel content is invalid")
        try:
            df = pd.read_excel(io.BytesIO(bytes_data), engine="openpyxl")
        except Exception as exc:
            raise ValueError("Malformed or unreadable Excel file") from exc
    elif suffix == ".xls":
        raise ValueError("Legacy .xls files are not supported; save as .xlsx")
    else:
        if b"\x00" in bytes_data:
            raise ValueError("The uploaded file is not a valid text CSV")
        raw_header = None
        for encoding in ("utf-8-sig", "utf-16", "latin-1"):
            try:
                raw_header = bytes_data.splitlines()[0].decode(encoding)
                break
            except UnicodeDecodeError:
                continue
        if raw_header is not None:
            import csv
            try:
                header = next(csv.reader(io.StringIO(raw_header)))
            except Exception:
                header = []
            stripped_header = [name.strip() for name in header]
            if len(stripped_header) != len(set(stripped_header)):
                raise ValueError("Duplicate columns are not allowed")

        last_error = None
        for encoding in ("utf-8-sig", "utf-16", "latin-1"):
            try:
                df = pd.read_csv(io.BytesIO(bytes_data), encoding=encoding, nrows=250_001)
                last_error = None
                break
            except Exception as exc:
                last_error = exc
        if last_error is not None:
            raise ValueError("Malformed or unreadable CSV") from last_error

    if df.empty:
        raise ValueError("Dataset contains no data rows")
    if len(df) > 250_000:
        raise ValueError("Dataset exceeds the synchronous processing row limit")
    duplicate_columns = df.columns[df.columns.duplicated()].tolist()
    if duplicate_columns:
        raise ValueError("Duplicate columns are not allowed")
    df.columns = [str(column).strip() for column in df.columns]
    if any(not column for column in df.columns):
        raise ValueError("Column names cannot be empty")
    if len(df.columns) != len(set(df.columns)):
        raise ValueError("Column names must be unique after trimming whitespace")
    return df


def train_model(username: str, df: pd.DataFrame,
                model_name: str, features: List[str], label: str,
                model_params: Dict[str, Any] | None = None) -> Dict[str, Any]:
    workflow = train_models_workflow(
        df=df,
        feature_columns=features,
        target_column=label,
        task=None,
        model_names=[model_name],
        hyperparameters={model_name: model_params or {}},
    )

    task = workflow["task"]
    result = workflow["results"][0]
    fname = f"{username}_{model_name}_{int(time.time())}.pkl"
    fpath = os.path.join(MODELS_DIR, fname)

    # Rebuild and persist the fitted pipeline on the complete valid dataset.
    # The reported metrics still come exclusively from the held-out test split.
    import ml_workflow as mw
    X, y = mw._prepare_X_y(df, features, label, task)
    preprocessor = mw._build_preprocessor(X)
    estimator = mw._build_estimator(model_name, task, model_params)
    from sklearn.pipeline import Pipeline
    pipeline = Pipeline([("preprocessor", preprocessor), ("model", estimator)])
    pipeline.fit(X, y)
    save_model(fpath, pipeline)

    meta = insert_model_meta(username, model_name, task, features, label, fpath)
    logging.info("User %s trained %s (%s)", username, model_name, task)
    return {
        "status": "model trained",
        "model_name": model_name,
        "features": features,
        "label": label,
        "metrics": result["metrics"],
        "created_at": meta["created_at"],
    }


def predict_latest(username: str, model_name: str, payload: Dict[str, Any]) -> Dict[str, Any]:
    meta = get_latest_model(username, model_name)
    if not meta:
        raise ValueError("Model not found")
    model = load_model(meta["path"])
    features = meta["features"]

    missing = [feature for feature in features if feature not in payload]
    if missing:
        raise ValueError(f"Missing required features: {missing}")

    import pandas as pd
    frame = pd.DataFrame([{feature: payload[feature] for feature in features}], columns=features)
    prediction = model.predict(frame)
    value = prediction[0]

    probabilities = None
    if hasattr(model, "predict_proba"):
        probabilities_raw = model.predict_proba(frame)[0]
        probabilities = {str(label): float(prob) for label, prob in zip(model.classes_, probabilities_raw)}

    inc_user(username, "predict_count", 1)
    inc_model(meta["id"], "predict_count", 1)
    logging.info("User %s predicted with %s", username, model_name)

    if isinstance(value, (str, bool)):
        predicted = str(value)
    elif hasattr(value, "item"):
        predicted = value.item()
    else:
        predicted = value

    return {"prediction": predicted, "probabilities": probabilities}


def list_user_models(username: str) -> List[Dict[str, Any]]:
    return list_models(username)


def compute_eda(df: pd.DataFrame) -> Dict[str, Any]:
    numeric_columns = [column for column in df.columns if pd.api.types.is_numeric_dtype(df[column]) and not pd.api.types.is_bool_dtype(df[column])]
    categorical_columns = [column for column in df.columns if column not in numeric_columns]
    numeric = df[numeric_columns]
    categorical = df[categorical_columns]
    missing_cells = int(df.isna().sum().sum())
    total_cells = int(df.size)
    duplicate_rows = int(df.duplicated().sum())
    columns = []
    numeric_summary = {}
    categorical_summary = {}
    alerts = []

    for name in df.columns:
        series = df[name]
        null_count = int(series.isna().sum())
        null_pct = float(null_count / len(df) * 100) if len(df) else 0.0
        unique_count = int(series.nunique(dropna=True))
        is_numeric = bool(pd.api.types.is_numeric_dtype(series) and not pd.api.types.is_bool_dtype(series))
        columns.append({
            "name": str(name), "dtype": str(series.dtype), "non_null": int(series.notna().sum()),
            "null_count": null_count, "null_pct": round(null_pct, 2), "unique_count": unique_count,
            "unique_pct": round(unique_count / max(1, int(series.notna().sum())) * 100, 2),
            "is_numeric": is_numeric, "sample_values": [str(value) for value in series.dropna().head(4).tolist()],
        })
        if null_pct >= 30:
            alerts.append({"type": "warning", "message": f"Column '{name}' has {null_pct:.1f}% missing values."})
        if unique_count == 1 and len(df) > 1:
            alerts.append({"type": "danger", "message": f"Column '{name}' is constant and has no variance."})
        if unique_count > 50 and unique_count / max(1, len(df)) > 0.4:
            alerts.append({"type": "info", "message": f"Column '{name}' has high cardinality ({unique_count} unique values)."})

        if is_numeric:
            values = pd.to_numeric(series, errors="coerce").dropna()
            if not values.empty:
                q1, q3 = values.quantile([0.25, 0.75])
                iqr = float(q3 - q1)
                lower, upper = float(q1 - 1.5 * iqr), float(q3 + 1.5 * iqr)
                outliers = int(((values < lower) | (values > upper)).sum())
                numeric_summary[str(name)] = {
                    "count": int(values.count()), "mean": float(values.mean()), "std": float(values.std()) if len(values) > 1 else 0.0,
                    "min": float(values.min()), "q25": float(q1), "median": float(values.median()), "q75": float(q3),
                    "max": float(values.max()), "iqr": iqr,
                    "skew": float(values.skew()) if len(values) > 2 else 0.0,
                    "outliers_count": outliers,
                    "outliers_pct": round(outliers / len(values) * 100, 2),
                }
        else:
            values = series.dropna().astype(str)
            if not values.empty:
                counts = values.value_counts()
                categorical_summary[str(name)] = {
                    "count": int(values.count()), "unique": int(values.nunique()),
                    "top_value": str(counts.index[0]), "top_freq": int(counts.iloc[0]),
                    "top_pct": round(counts.iloc[0] / len(values) * 100, 2),
                    "distribution": [{"label": str(label), "count": int(count), "pct": round(count / len(values) * 100, 2)} for label, count in counts.head(10).items()],
                }

    correlation = {"columns": [], "matrix": [], "high_correlations": []}
    if len(numeric.columns) >= 2:
        varied = [name for name in numeric.columns if numeric[name].nunique(dropna=True) > 1]
        if len(varied) >= 2:
            matrix = numeric[varied].corr().fillna(0)
            correlation["columns"] = varied
            correlation["matrix"] = matrix.values.tolist()
            for i in range(len(varied)):
                for j in range(i + 1, len(varied)):
                    value = float(matrix.iloc[i, j])
                    if abs(value) >= 0.70:
                        correlation["high_correlations"].append({"col1": varied[i], "col2": varied[j], "correlation": round(value, 4), "type": "positive" if value >= 0 else "negative"})

    if duplicate_rows:
        alerts.append({"type": "warning", "message": f"Dataset contains {duplicate_rows} duplicate rows."})
    if not alerts:
        alerts.append({"type": "success", "message": "No major automated quality anomalies detected."})

    missing_pct = missing_cells / total_cells * 100 if total_cells else 0.0
    health_score = max(10, 100 - min(40, int(missing_pct * 1.5)) - min(20, int(duplicate_rows / max(1, len(df)) * 200)))
    memory_bytes = int(df.memory_usage(deep=True).sum())
    memory_formatted = f"{memory_bytes / (1024 * 1024):.2f} MB" if memory_bytes >= 1048576 else f"{memory_bytes / 1024:.1f} KB"

    return {
        "overview": {
            "num_rows": int(len(df)), "num_cols": int(len(df.columns)), "total_cells": total_cells,
            "missing_cells": missing_cells, "missing_pct": round(missing_pct, 2),
            "duplicate_rows": duplicate_rows, "duplicate_pct": round(duplicate_rows / max(1, len(df)) * 100, 2),
            "memory_bytes": memory_bytes, "memory_formatted": memory_formatted,
            "numeric_cols_count": len(numeric.columns), "categorical_cols_count": len(categorical.columns),
            "health_score": health_score, "quality_alerts": alerts,
        },
        "columns_summary": columns,
        "numeric_summary": numeric_summary,
        "categorical_summary": categorical_summary,
        "outliers_summary": [{"column": name, "outliers_count": values["outliers_count"]} for name, values in numeric_summary.items()],
        "correlation": correlation,
    }


def generate_eda_html_report(df: pd.DataFrame, eda: Dict[str, Any], dataset_name: str = "Uploaded Dataset") -> str:
    from html import escape
    overview = eda["overview"]
    safe_name = escape(str(dataset_name))
    alert_rows = "".join(
        f'<li><strong>{escape(str(alert["type"]).title())}:</strong> {escape(str(alert["message"]))}</li>'
        for alert in overview["quality_alerts"]
    )
    column_rows = "".join(
        f"<tr><td>{escape(str(column['name']))}</td><td>{escape(str(column['dtype']))}</td><td>{column['non_null']}</td><td>{column['null_count']}</td><td>{column['unique_count']}</td></tr>"
        for column in eda["columns_summary"]
    )
    preview = df.head(20).fillna("").to_html(index=False, escape=True, classes="preview")
    return f"""<!doctype html><html><head><meta charset='utf-8'><title>{safe_name} EDA Report</title>
    <style>body{{font-family:Arial,sans-serif;max-width:1100px;margin:auto;padding:24px;color:#1e293b}}table{{border-collapse:collapse;width:100%}}th,td{{border:1px solid #ddd;padding:8px;text-align:left}}h1{{color:#4f46e5}}.preview{{overflow:auto}}</style>
    </head><body><h1>InsightAI EDA Report</h1><h2>{safe_name}</h2>
    <p>Rows: {overview['num_rows']} | Columns: {overview['num_cols']} | Missing cells: {overview['missing_cells']} | Duplicate rows: {overview['duplicate_rows']}</p>
    <p><strong>Heuristic data-health score:</strong> {overview['health_score']}/100 (calculated from missing-cell and duplicate-row penalties; not an objective statistical measure).</p>
    <h2>Quality alerts</h2><ul>{alert_rows}</ul>
    <h2>Column overview</h2><table><thead><tr><th>Column</th><th>Type</th><th>Non-null</th><th>Missing</th><th>Unique</th></tr></thead><tbody>{column_rows}</tbody></table>
    <h2>Preview</h2>{preview}</body></html>"""


def save_user_dataset(username: str, filename: str, content: bytes) -> Dict[str, Any]:
    extension = Path(filename).suffix.lower()
    if extension not in {".csv", ".xlsx", ".xlsm"}:
        raise ValueError("Supported formats: CSV and Excel (.xlsx, .xlsm)")
    df = df_from_upload(content, filename)
    identifier = uuid.uuid4().hex
    artifact = (Path(DATASETS_DIR) / f"{identifier}{extension}").resolve()
    root = Path(DATASETS_DIR).resolve()
    if root not in artifact.parents:
        raise ValueError("Invalid storage path")
    artifact.write_bytes(content)
    try:
        metadata = compute_eda(df)
        created = upload_dataset(username, Path(filename).name[:255], str(artifact), metadata)
    except Exception:
        artifact.unlink(missing_ok=True)
        raise
    return {"id": created["id"], "dataset_name": Path(filename).name, "metadata": metadata, "created_at": created["created_at"]}


def user_datasets(username: str) -> List[Dict[str, Any]]:
    return list_datasets(username)


def owned_dataset(username: str, dataset_id: int) -> Dict[str, Any]:
    dataset = get_dataset(dataset_id)
    if not dataset or dataset["username"] != username:
        raise ValueError("Dataset not found")
    return dataset


def remove_user_dataset(username: str, dataset_id: int) -> None:
    dataset = owned_dataset(username, dataset_id)
    root = Path(DATASETS_DIR).resolve()
    paths = list_dataset_version_paths(dataset_id)
    if not paths and dataset.get("file_path"):
        paths.append(dataset["file_path"])
    checked_paths = []
    for raw_path in paths:
        path = Path(raw_path).resolve()
        if root not in path.parents:
            raise ValueError("Invalid stored dataset path")
        checked_paths.append(path)
    delete_dataset(dataset_id)
    for path in checked_paths:
        path.unlink(missing_ok=True)


def load_user_dataset_frame(username: str, dataset_id: int) -> tuple[Dict[str, Any], pd.DataFrame, Dict[str, Any]]:
    dataset = owned_dataset(username, dataset_id)
    version = get_latest_dataset_version(dataset_id)
    path = Path((version or {}).get("file_path", dataset["file_path"])).resolve()
    if Path(DATASETS_DIR).resolve() not in path.parents or not path.is_file():
        raise ValueError("Dataset artifact not found")
    return dataset, df_from_upload(path.read_bytes(), path.name), version or {"version": 1, "operations": []}


def apply_cleaning_operations(df: pd.DataFrame, operations: List[Dict[str, Any]]) -> tuple[pd.DataFrame, List[Dict[str, Any]]]:
    if not operations or len(operations) > 30:
        raise ValueError("Provide between 1 and 30 cleaning operations")
    result = df.copy(deep=True)
    history = []
    allowed = {"drop_duplicates", "drop_columns", "rename_columns", "fill_missing", "drop_missing", "convert_type", "clip_outliers"}
    for operation in operations:
        if not isinstance(operation, dict) or operation.get("type") not in allowed:
            raise ValueError("Unsupported cleaning operation")
        kind = operation["type"]
        applied = dict(operation)
        if kind == "drop_duplicates":
            before = len(result)
            result = result.drop_duplicates()
            applied["removed_rows"] = before - len(result)
        elif kind == "drop_missing":
            before = len(result)
            result = result.dropna()
            applied["removed_rows"] = before - len(result)
        elif kind == "drop_columns":
            columns = operation.get("columns")
            if not isinstance(columns, list) or not columns or any(col not in result.columns for col in columns):
                raise ValueError("drop_columns requires existing column names")
            if len(columns) >= len(result.columns):
                raise ValueError("At least one column must remain")
            result = result.drop(columns=columns)
        elif kind == "rename_columns":
            mapping = operation.get("mapping")
            if not isinstance(mapping, dict) or any(col not in result.columns for col in mapping):
                raise ValueError("rename_columns requires existing column names")
            names = [mapping.get(col, col) for col in result.columns]
            if any(not str(name).strip() for name in names) or len(names) != len(set(names)):
                raise ValueError("New column names must be non-empty and unique")
            result = result.rename(columns=mapping)
        else:
            column = operation.get("column")
            if column not in result.columns:
                raise ValueError("Cleaning operation references an unknown column")
            if kind == "fill_missing":
                strategy = operation.get("strategy", "median")
                if strategy == "drop_rows":
                    result = result.dropna(subset=[column])
                elif strategy in {"mean", "median", "mode", "constant"}:
                    if strategy == "mean":
                        fill = pd.to_numeric(result[column], errors="coerce").mean()
                    elif strategy == "median":
                        fill = pd.to_numeric(result[column], errors="coerce").median()
                    elif strategy == "mode":
                        modes = result[column].mode(dropna=True)
                        fill = modes.iloc[0] if not modes.empty else operation.get("value")
                    else:
                        fill = operation.get("value", "")
                    if pd.isna(fill):
                        raise ValueError("Cannot infer a missing-value replacement")
                    result[column] = result[column].fillna(fill)
                    applied["value"] = fill.item() if hasattr(fill, "item") else fill
                else:
                    raise ValueError("Unsupported missing-value strategy")
            elif kind == "convert_type":
                target = operation.get("to")
                if target == "number":
                    result[column] = pd.to_numeric(result[column], errors="raise")
                elif target in {"string", "category"}:
                    result[column] = result[column].astype(target)
                elif target == "datetime":
                    result[column] = pd.to_datetime(result[column], errors="raise")
                else:
                    raise ValueError("Supported types: number, string, category, datetime")
            elif kind == "clip_outliers":
                if not pd.api.types.is_numeric_dtype(result[column]) or pd.api.types.is_bool_dtype(result[column]):
                    raise ValueError("Outlier clipping requires a numeric column")
                q1, q3 = result[column].quantile([0.25, 0.75])
                spread = q3 - q1
                low, high = q1 - 1.5 * spread, q3 + 1.5 * spread
                result[column] = result[column].clip(low, high)
                applied.update({"lower_bound": float(low), "upper_bound": float(high)})
        if result.empty:
            raise ValueError("Cleaning operations would produce an empty dataset")
        history.append(applied)
    return result, history


def clean_dataset(username: str, dataset_id: int, operations: List[Dict[str, Any]], persist: bool = False) -> Dict[str, Any]:
    _, original, current = load_user_dataset_frame(username, dataset_id)
    cleaned, history = apply_cleaning_operations(original, operations)
    result = {
        "dataset_id": dataset_id, "base_version": current["version"],
        "before": {"rows": len(original), "columns": len(original.columns), "missing_cells": int(original.isna().sum().sum())},
        "after": {"rows": len(cleaned), "columns": len(cleaned.columns), "missing_cells": int(cleaned.isna().sum().sum())},
        "operations": history, "eda": compute_eda(cleaned),
        "preview": cleaned.head(20).astype(object).where(cleaned.head(20).notna(), None).to_dict(orient="records"),
    }
    if persist:
        path = (Path(DATASETS_DIR) / f"{uuid.uuid4().hex}.csv").resolve()
        if Path(DATASETS_DIR).resolve() not in path.parents:
            raise ValueError("Invalid storage path")
        cleaned.to_csv(path, index=False)
        try:
            version = create_dataset_version(dataset_id, str(path), history, compute_eda(cleaned))
        except Exception:
            path.unlink(missing_ok=True)
            raise
        result.update({"version": version["version"], "created_at": version["created_at"]})
    return result
