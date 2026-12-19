# Business logic layer
import io
import os
import time
import logging
from typing import Dict, Any, List

import pandas as pd
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError

from ml_workflow import train_models_workflow, infer_ml_task
from dal import (
    create_user, get_user, delete_user,
    insert_model_meta, save_model, load_model, list_models, get_latest_model,
    inc_user, inc_model, MODELS_DIR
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
    delete_user(username)
    logging.info("User %s deleted", username)


def df_from_upload(bytes_data: bytes) -> pd.DataFrame:
    if len(bytes_data) > MAX_UPLOAD_BYTES:
        raise ValueError(f"CSV exceeds the configured maximum size of {MAX_UPLOAD_BYTES // 1024 // 1024} MB")
    if not bytes_data:
        raise ValueError("Uploaded file is empty")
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
            df = pd.read_csv(io.BytesIO(bytes_data), encoding=encoding)
            last_error = None
            break
        except Exception as exc:
            last_error = exc
    if last_error is not None:
        raise ValueError("Malformed or unreadable CSV")

    if df.empty:
        raise ValueError("CSV contains no data rows")
    if len(df.columns) == 0:
        raise ValueError("CSV contains no columns")
    duplicate_columns = df.columns[df.columns.duplicated()].tolist()
    if duplicate_columns:
        raise ValueError(f"Duplicate columns are not allowed: {duplicate_columns}")
    if len(df.columns) != len(set(str(column) for column in df.columns)):
        raise ValueError("Column names must be unique")
    if len(df) > 250_000:
        raise ValueError("CSV contains too many rows for synchronous processing")
    df.columns = [str(column).strip() for column in df.columns]
    if any(not column for column in df.columns):
        raise ValueError("Column names cannot be empty")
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
    numeric = df.select_dtypes(include="number")
    categorical = df.select_dtypes(exclude="number")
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
        is_numeric = bool(pd.api.types.is_numeric_dtype(series))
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
