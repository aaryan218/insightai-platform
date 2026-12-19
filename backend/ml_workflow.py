import io
import json
import os
import pickle
import tempfile
from typing import Any, Dict, List, Optional, Tuple

import joblib
import matplotlib # type: ignore
import nbformat as nbf  # type: ignore
import numpy as np     # type: ignore
import pandas as pd    # type: ignore
from sklearn.compose import ColumnTransformer   
from sklearn.ensemble import (
    GradientBoostingClassifier,
    GradientBoostingRegressor,
    RandomForestClassifier,
    RandomForestRegressor,
)
from sklearn.impute import SimpleImputer
from sklearn.linear_model import Lasso, LinearRegression, LogisticRegression, Ridge
from sklearn.metrics import (
    accuracy_score,
    confusion_matrix,
    f1_score,
    mean_absolute_error,
    mean_squared_error,
    precision_recall_curve,
    precision_score,
    r2_score,
    recall_score,
    roc_auc_score,
    roc_curve,
)
from sklearn.model_selection import GridSearchCV, RandomizedSearchCV, KFold, StratifiedKFold, train_test_split
from sklearn.naive_bayes import GaussianNB
from sklearn.neighbors import KNeighborsClassifier
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler
from sklearn.svm import SVC, SVR
from sklearn.tree import DecisionTreeClassifier, DecisionTreeRegressor

matplotlib.use("Agg")

MODEL_CATALOG: Dict[str, Dict[str, Any]] = {
    "linear_regression": {
        "label": "Linear Regression",
        "task": "regression",
        "default_params": {"fit_intercept": True, "positive": False},
        "search_space": {"fit_intercept": [True, False], "positive": [False, True]},
        "supports_feature_importance": False,
        "estimator": LinearRegression,
    },
    "ridge": {
        "label": "Ridge Regression",
        "task": "regression",
        "default_params": {"alpha": 1.0, "fit_intercept": True},
        "search_space": {"alpha": [0.1, 1.0, 10.0], "fit_intercept": [True, False]},
        "supports_feature_importance": False,
        "estimator": Ridge,
    },
    "lasso": {
        "label": "Lasso Regression",
        "task": "regression",
        "default_params": {"alpha": 1.0, "max_iter": 1000},
        "search_space": {"alpha": [0.01, 0.1, 1.0], "max_iter": [1000, 5000]},
        "supports_feature_importance": False,
        "estimator": Lasso,
    },
    "decision_tree_regressor": {
        "label": "Decision Tree Regressor",
        "task": "regression",
        "default_params": {"max_depth": None, "random_state": 42},
        "search_space": {"max_depth": [None, 3, 5, 10], "min_samples_leaf": [1, 2, 5]},
        "supports_feature_importance": True,
        "estimator": DecisionTreeRegressor,
    },
    "random_forest_regressor": {
        "label": "Random Forest Regressor",
        "task": "regression",
        "default_params": {"n_estimators": 200, "max_depth": None, "random_state": 42},
        "search_space": {"n_estimators": [100, 200, 500], "max_depth": [None, 5, 10]},
        "supports_feature_importance": True,
        "estimator": RandomForestRegressor,
    },
    "gradient_boosting_regressor": {
        "label": "Gradient Boosting Regressor",
        "task": "regression",
        "default_params": {"n_estimators": 200, "learning_rate": 0.05, "max_depth": 3, "random_state": 42},
        "search_space": {"n_estimators": [100, 200], "learning_rate": [0.03, 0.05, 0.1], "max_depth": [2, 3]},
        "supports_feature_importance": True,
        "estimator": GradientBoostingRegressor,
    },
    "svr": {
        "label": "SVR",
        "task": "regression",
        "default_params": {"kernel": "rbf", "C": 1.0, "epsilon": 0.1},
        "search_space": {"C": [0.1, 1.0, 10.0], "epsilon": [0.01, 0.1, 0.5], "kernel": ["rbf", "linear"]},
        "supports_feature_importance": False,
        "estimator": SVR,
    },
    "logistic_regression": {
        "label": "Logistic Regression",
        "task": "classification",
        "default_params": {"max_iter": 1000, "random_state": 42},
        "search_space": {"C": [0.1, 1.0, 10.0], "max_iter": [500, 1000]},
        "supports_feature_importance": False,
        "estimator": LogisticRegression,
    },
    "decision_tree_classifier": {
        "label": "Decision Tree Classifier",
        "task": "classification",
        "default_params": {"max_depth": None, "random_state": 42},
        "search_space": {"max_depth": [None, 3, 5, 10], "min_samples_leaf": [1, 2, 5]},
        "supports_feature_importance": True,
        "estimator": DecisionTreeClassifier,
    },
    "random_forest_classifier": {
        "label": "Random Forest Classifier",
        "task": "classification",
        "default_params": {"n_estimators": 200, "max_depth": None, "random_state": 42},
        "search_space": {"n_estimators": [100, 200, 500], "max_depth": [None, 5, 10]},
        "supports_feature_importance": True,
        "estimator": RandomForestClassifier,
    },
    "gradient_boosting_classifier": {
        "label": "Gradient Boosting Classifier",
        "task": "classification",
        "default_params": {"n_estimators": 200, "learning_rate": 0.05, "max_depth": 3, "random_state": 42},
        "search_space": {"n_estimators": [100, 200], "learning_rate": [0.03, 0.05, 0.1], "max_depth": [2, 3]},
        "supports_feature_importance": True,
        "estimator": GradientBoostingClassifier,
    },
    "knn": {
        "label": "KNN",
        "task": "classification",
        "default_params": {"n_neighbors": 5, "weights": "uniform"},
        "search_space": {"n_neighbors": [3, 5, 9], "weights": ["uniform", "distance"]},
        "supports_feature_importance": False,
        "estimator": KNeighborsClassifier,
    },
    "svc": {
        "label": "SVC",
        "task": "classification",
        "default_params": {"kernel": "rbf", "C": 1.0, "gamma": "scale"},
        "search_space": {"C": [0.1, 1.0, 10.0], "kernel": ["rbf", "linear"], "gamma": ["scale", "auto"]},
        "supports_feature_importance": False,
        "estimator": SVC,
    },
    "gaussian_nb": {
        "label": "Gaussian Naive Bayes",
        "task": "classification",
        "default_params": {},
        "search_space": {},
        "supports_feature_importance": False,
        "estimator": GaussianNB,
    },
}

MODEL_KEYS = sorted(MODEL_CATALOG.keys())


def _as_dict(value):
    if isinstance(value, (np.integer, np.floating, np.bool_)):
        return value.item()
    if isinstance(value, np.ndarray):
        return value.tolist()
    if isinstance(value, (list, tuple)):
        return [ _as_dict(v) for v in value ]
    if isinstance(value, dict):
        return {k: _as_dict(v) for k, v in value.items()}
    return value


def infer_ml_task(df: pd.DataFrame, target_column: str, override: Optional[str] = None) -> str:
    if override and override.lower() in {"classification", "regression"}:
        return override.lower()
    if target_column not in df.columns:
        raise ValueError(f"Target column '{target_column}' not found in dataset.")
    target = df[target_column]
    if pd.api.types.is_object_dtype(target) or pd.api.types.is_string_dtype(target) or pd.api.types.is_categorical_dtype(target):
        return "classification"
    unique_count = int(target.nunique(dropna=True))
    if pd.api.types.is_numeric_dtype(target) and unique_count <= 15:
        return "classification"
    return "regression"


def _fractional_to_float(value: Any, default: float = 0.2) -> float:
    try:
        if isinstance(value, str):
            val = float(value)
        else:
            val = float(value)
        if not np.isfinite(val):
            return default
        return val
    except Exception:
        return default


def _safe_grid_search(model_name: str, estimator, X_train: pd.DataFrame, y_train: pd.Series, tuning: Dict[str, Any]) -> Any:
    if tuning.get("method") == "grid":
        params = tuning.get("params") or MODEL_CATALOG[model_name]["search_space"]
        return GridSearchCV(estimator, params, cv=tuning.get("cv", 5), n_jobs=tuning.get("n_jobs", 1), scoring=tuning.get("scoring"))
    if tuning.get("method") == "random":
        params = tuning.get("params") or MODEL_CATALOG[model_name]["search_space"]
        return RandomizedSearchCV(estimator, params, n_iter=tuning.get("n_iter", 10), cv=tuning.get("cv", 5), random_state=tuning.get("random_state", 42), n_jobs=tuning.get("n_jobs", 1), scoring=tuning.get("scoring"))
    return None


def _build_preprocessor(X: pd.DataFrame) -> ColumnTransformer:
    numeric_cols = [col for col in X.columns if pd.api.types.is_numeric_dtype(X[col])]
    categorical_cols = [col for col in X.columns if col not in numeric_cols]

    transformers = []
    if numeric_cols:
        transformers.append(("numeric", Pipeline([("imputer", SimpleImputer(strategy="median")), ("scaler", StandardScaler())]), numeric_cols))
    if categorical_cols:
        transformers.append(("categorical", Pipeline([("imputer", SimpleImputer(strategy="most_frequent")), ("onehot", OneHotEncoder(handle_unknown="ignore"))]), categorical_cols))

    return ColumnTransformer(transformers=transformers, remainder="drop")


def _prepare_X_y(df: pd.DataFrame, feature_columns: List[str], target_column: str, task: str) -> Tuple[pd.DataFrame, pd.Series]:
    if not feature_columns:
        raise ValueError("At least one feature column must be selected.")
    missing = [col for col in feature_columns + [target_column] if col not in df.columns]
    if missing:
        raise ValueError(f"Missing required columns: {missing}")
    if target_column in feature_columns:
        raise ValueError("Target leakage detected: target column is included in feature columns.")

    X = df[feature_columns].copy()
    y = df[target_column].copy()

    if task == "classification":
        y = y.astype(str)
    else:
        y = pd.to_numeric(y, errors="coerce")
        X = X.copy()
        for col in X.columns:
            if pd.api.types.is_object_dtype(X[col]) or pd.api.types.is_string_dtype(X[col]):
                X[col] = X[col].astype(str)

    X = X.replace([np.inf, -np.inf], np.nan)
    y = y.replace([np.inf, -np.inf], np.nan)

    X = X.dropna(axis=1, how="all")
    combined = pd.concat([X, y], axis=1)
    cleaned = combined.dropna()
    if cleaned.empty:
        raise ValueError("No valid rows remain after dropping missing values and invalid target values.")

    if task == "classification":
        if cleaned[target_column].nunique() < 2:
            raise ValueError("Classification target must have at least two classes.")
    else:
        if cleaned[target_column].nunique() < 2:
            raise ValueError("Regression target must have variability.")

    return cleaned[feature_columns], cleaned[target_column]


def _metric_key_for_task(task: str) -> str:
    return "roc_auc" if task == "classification" else "r2"


def _build_estimator(model_name: str, task: str, params: Optional[Dict[str, Any]] = None):
    metadata = MODEL_CATALOG[model_name]
    estimator_cls = metadata["estimator"]
    defaults = metadata.get("default_params", {}).copy()
    if params:
        defaults.update(params)
    return estimator_cls(**defaults)


def _classification_metrics(y_true, y_pred, y_proba=None):
    metrics = {
        "accuracy": float(accuracy_score(y_true, y_pred)),
        "precision": float(precision_score(y_true, y_pred, average="weighted", zero_division=0)),
        "recall": float(recall_score(y_true, y_pred, average="weighted", zero_division=0)),
        "f1": float(f1_score(y_true, y_pred, average="weighted", zero_division=0)),
    }
    if y_proba is not None and len(np.unique(y_true)) > 2:
        try:
            metrics["roc_auc"] = float(roc_auc_score(y_true, y_proba, multi_class="ovr", average="weighted"))
        except Exception:
            pass
    elif y_proba is not None and len(np.unique(y_true)) == 2:
        try:
            metrics["roc_auc"] = float(roc_auc_score(y_true, y_proba[:, 1] if y_proba.ndim > 1 else y_proba))
        except Exception:
            pass
    metrics["confusion_matrix"] = confusion_matrix(y_true, y_pred).tolist()
    return metrics


def _regression_metrics(y_true, y_pred):
    return {
        "mae": float(mean_absolute_error(y_true, y_pred)),
        "mse": float(mean_squared_error(y_true, y_pred)),
        "rmse": float(np.sqrt(mean_squared_error(y_true, y_pred))),
        "r2": float(r2_score(y_true, y_pred)),
    }


def _feature_importance(model, feature_names: List[str]) -> List[Dict[str, Any]]:
    if hasattr(model, "feature_importances_"):
        importance = model.feature_importances_
        values = [
            {"feature": feature, "importance": float(value)}
            for feature, value in zip(feature_names, importance)
        ]
        return sorted(values, key=lambda item: item["importance"], reverse=True)
    if hasattr(model, "coef_") and model.coef_ is not None:
        coef = np.abs(np.asarray(model.coef_)).ravel()
        values = [
            {"feature": feature, "importance": float(value)}
            for feature, value in zip(feature_names, coef)
        ]
        return sorted(values, key=lambda item: item["importance"], reverse=True)
    return []


def _serialize_predictions(y_true, y_pred):
    return {
        "actual": _as_dict(np.asarray(y_true).tolist()),
        "predicted": _as_dict(np.asarray(y_pred).tolist()),
    }


def train_single_model(
    df: pd.DataFrame,
    feature_columns: List[str],
    target_column: str,
    task: str,
    model_name: str,
    hyperparameters: Optional[Dict[str, Any]] = None,
    tuning_config: Optional[Dict[str, Any]] = None,
    split_config: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    if model_name not in MODEL_CATALOG:
        raise ValueError(f"Unsupported model '{model_name}'")

    X, y = _prepare_X_y(df, feature_columns, target_column, task)

    split_cfg = {
        "test_size": 0.2,
        "random_state": 42,
        "stratify": task == "classification",
    }
    if split_config:
        split_cfg.update({k: v for k, v in split_config.items() if v is not None})

    test_size = float(split_cfg.get("test_size", 0.2))
    random_state = int(split_cfg.get("random_state", 42))
    stratify = y if split_cfg.get("stratify", task == "classification") and task == "classification" else None

    X_train, X_test, y_train, y_test = train_test_split(
        X,
        y,
        test_size=max(0.1, min(test_size, 0.5)),
        random_state=random_state,
        stratify=stratify,
    )

    if task == "classification":
        if len(np.unique(y_train)) < 2:
            raise ValueError("Training data must have at least two classes for classification.")

    preprocessor = _build_preprocessor(X_train)
    estimator = _build_estimator(model_name, task, hyperparameters)
    pipeline = Pipeline([("preprocessor", preprocessor), ("model", estimator)])

    tuning = tuning_config or {}
    search_obj = _safe_grid_search(model_name, pipeline, X_train, y_train, tuning)
    if search_obj is not None:
        search_obj.fit(X_train, y_train)
        best_model = search_obj.best_estimator_
    else:
        pipeline.fit(X_train, y_train)
        best_model = pipeline

    y_pred = best_model.predict(X_test)

    if task == "classification":
        if hasattr(best_model, "predict_proba"):
            proba = best_model.predict_proba(X_test)
        else:
            proba = None
        metrics = _classification_metrics(y_test, y_pred, proba)
        metric_rank = metrics.get("roc_auc", metrics.get("f1", metrics.get("accuracy", 0.0)))
    else:
        metrics = _regression_metrics(y_test, y_pred)
        metric_rank = metrics.get("r2", 0.0)

    feature_importance = _feature_importance(best_model.named_steps.get("model", best_model), feature_columns)
    training_summary = {
        "model": model_name,
        "task": task,
        "label": MODEL_CATALOG[model_name]["label"],
        "metrics": metrics,
        "test_size": float(test_size),
        "random_state": random_state,
        "best_score": float(metric_rank),
        "feature_importance": feature_importance,
        "predictions": _serialize_predictions(y_test, y_pred),
    }
    return training_summary


def train_models_workflow(
    df: pd.DataFrame,
    feature_columns: List[str],
    target_column: str,
    task: Optional[str] = None,
    model_names: Optional[List[str]] = None,
    hyperparameters: Optional[Dict[str, Dict[str, Any]]] = None,
    tuning_config: Optional[Dict[str, Any]] = None,
    split_config: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    resolved_task = infer_ml_task(df, target_column, override=task)
    if model_names is None or not model_names:
        raise ValueError("Select at least one model to train.")
    valid_models = [name for name in model_names if name in MODEL_CATALOG]
    if not valid_models:
        raise ValueError("No valid models selected.")

    if resolved_task == "classification":
        valid_models = [name for name in valid_models if MODEL_CATALOG[name]["task"] == "classification"]
    else:
        valid_models = [name for name in valid_models if MODEL_CATALOG[name]["task"] == "regression"]
    if not valid_models:
        raise ValueError(f"No {resolved_task} models selected for this target.")

    results = []
    for model_name in valid_models:
        params = (hyperparameters or {}).get(model_name, {}) if hyperparameters else {}
        result = train_single_model(
            df,
            feature_columns,
            target_column,
            resolved_task,
            model_name,
            hyperparameters=params,
            tuning_config=tuning_config,
            split_config=split_config,
        )
        results.append(result)

    if resolved_task == "classification":
        leaderboard = sorted(results, key=lambda item: item["metrics"].get("roc_auc", item["metrics"].get("f1", item["metrics"].get("accuracy", 0.0))), reverse=True)
    else:
        leaderboard = sorted(results, key=lambda item: item["metrics"].get("r2", float("-inf")), reverse=True)

    best_model = leaderboard[0]
    return {
        "task": resolved_task,
        "target_column": target_column,
        "feature_columns": feature_columns,
        "selected_models": [item["model"] for item in results],
        "results": results,
        "leaderboard": leaderboard,
        "best_model": best_model,
    }


def generate_notebook_from_workflow(
    dataset_name: str,
    feature_columns: List[str],
    target_column: str,
    task: str,
    model_names: List[str],
    hyperparameters: Optional[Dict[str, Dict[str, Any]]] = None,
    tuning_config: Optional[Dict[str, Any]] = None,
    split_config: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    nb = nbf.v4.new_notebook()
    cells = []

    cells.append(nbf.v4.new_markdown_cell("# ML Training Notebook\n\nThis notebook reproduces the selected workflow for the uploaded dataset."))
    cells.append(nbf.v4.new_code_cell("import json\nimport pandas as pd\nimport numpy as np\nfrom sklearn.compose import ColumnTransformer\nfrom sklearn.impute import SimpleImputer\nfrom sklearn.pipeline import Pipeline\nfrom sklearn.preprocessing import OneHotEncoder, StandardScaler\nfrom sklearn.model_selection import train_test_split, GridSearchCV, RandomizedSearchCV\nfrom sklearn.metrics import accuracy_score, precision_score, recall_score, f1_score, roc_auc_score, mean_absolute_error, mean_squared_error, r2_score\n"))
    cells.append(nbf.v4.new_code_cell(f"dataset_name = {dataset_name!r}\nfeature_columns = {feature_columns!r}\ntarget_column = {target_column!r}\ntask = {task!r}\nmodel_names = {model_names!r}\nhyperparameters = {json.dumps(hyperparameters or {})!r}\n"))
    cells.append(nbf.v4.new_code_cell("df = pd.read_csv(dataset_name)\ndf.head()"))
    cells.append(nbf.v4.new_code_cell("df.info()\ndf.isna().sum()"))
    cells.append(nbf.v4.new_code_cell("numeric_cols = [c for c in feature_columns if pd.api.types.is_numeric_dtype(df[c])]\ncategorical_cols = [c for c in feature_columns if c not in numeric_cols]\nprint(f'Numeric: {numeric_cols}')\nprint(f'Categorical: {categorical_cols}')"))
    cells.append(nbf.v4.new_code_cell("X = df[feature_columns].copy()\ny = df[target_column].copy()\nX = X.replace([np.inf, -np.inf], np.nan)\ny = y.replace([np.inf, -np.inf], np.nan)\nX = X.dropna(axis=1, how='all')\nclean_df = pd.concat([X, y], axis=1).dropna()\nX = clean_df[feature_columns]\ny = clean_df[target_column]"))
    cells.append(nbf.v4.new_code_cell("preprocessor = ColumnTransformer(\n    transformers=[\n        ('numeric', Pipeline([('imputer', SimpleImputer(strategy='median')), ('scaler', StandardScaler())]), [c for c in feature_columns if pd.api.types.is_numeric_dtype(clean_df[c])]),\n        ('categorical', Pipeline([('imputer', SimpleImputer(strategy='most_frequent')), ('onehot', OneHotEncoder(handle_unknown='ignore'))]), [c for c in feature_columns if c not in [c for c in feature_columns if pd.api.types.is_numeric_dtype(clean_df[c])]]),\n    ],\n    remainder='drop'\n)"))
    cells.append(nbf.v4.new_code_cell("X_train, X_test, y_train, y_test = train_test_split(X, y, test_size=0.2, random_state=42, stratify=y if task == 'classification' else None)"))
    cells.append(nbf.v4.new_code_cell("results = []\nfor model_name in model_names:\n    estimator = None\n    if model_name == 'linear_regression':\n        from sklearn.linear_model import LinearRegression\n        estimator = LinearRegression(**(hyperparameters.get(model_name, {}) if hyperparameters else {}))\n    elif model_name == 'ridge':\n        from sklearn.linear_model import Ridge\n        estimator = Ridge(**(hyperparameters.get(model_name, {}) if hyperparameters else {}))\n    elif model_name == 'logistic_regression':\n        from sklearn.linear_model import LogisticRegression\n        estimator = LogisticRegression(**(hyperparameters.get(model_name, {}) if hyperparameters else {}))\n    elif model_name == 'random_forest_classifier':\n        from sklearn.ensemble import RandomForestClassifier\n        estimator = RandomForestClassifier(**(hyperparameters.get(model_name, {}) if hyperparameters else {}))\n    elif model_name == 'random_forest_regressor':\n        from sklearn.ensemble import RandomForestRegressor\n        estimator = RandomForestRegressor(**(hyperparameters.get(model_name, {}) if hyperparameters else {}))\n    elif model_name == 'decision_tree_classifier':\n        from sklearn.tree import DecisionTreeClassifier\n        estimator = DecisionTreeClassifier(**(hyperparameters.get(model_name, {}) if hyperparameters else {}))\n    elif model_name == 'decision_tree_regressor':\n        from sklearn.tree import DecisionTreeRegressor\n        estimator = DecisionTreeRegressor(**(hyperparameters.get(model_name, {}) if hyperparameters else {}))\n    elif model_name == 'svr':\n        from sklearn.svm import SVR\n        estimator = SVR(**(hyperparameters.get(model_name, {}) if hyperparameters else {}))\n    elif model_name == 'svc':\n        from sklearn.svm import SVC\n        estimator = SVC(**(hyperparameters.get(model_name, {}) if hyperparameters else {}))\n    elif model_name == 'gaussian_nb':\n        from sklearn.naive_bayes import GaussianNB\n        estimator = GaussianNB()\n    elif model_name == 'knn':\n        from sklearn.neighbors import KNeighborsClassifier\n        estimator = KNeighborsClassifier(**(hyperparameters.get(model_name, {}) if hyperparameters else {}))\n    elif model_name == 'gradient_boosting_regressor':\n        from sklearn.ensemble import GradientBoostingRegressor\n        estimator = GradientBoostingRegressor(**(hyperparameters.get(model_name, {}) if hyperparameters else {}))\n    elif model_name == 'gradient_boosting_classifier':\n        from sklearn.ensemble import GradientBoostingClassifier\n        estimator = GradientBoostingClassifier(**(hyperparameters.get(model_name, {}) if hyperparameters else {}))\n    if estimator is None:\n        continue\n    pipe = Pipeline([('preprocessor', preprocessor), ('model', estimator)])\n    pipe.fit(X_train, y_train)\n    pred = pipe.predict(X_test)\n    if task == 'classification':\n        score = accuracy_score(y_test, pred)\n        results.append({'model': model_name, 'accuracy': float(score)})\n    else:\n        score = r2_score(y_test, pred)\n        results.append({'model': model_name, 'r2': float(score)})\nresults"))
    cells.append(nbf.v4.new_code_cell("import matplotlib.pyplot as plt\nif task == 'classification':\n    from sklearn.metrics import confusion_matrix, ConfusionMatrixDisplay, roc_curve, precision_recall_curve\n    cm = confusion_matrix(y_test, pred)\n    ConfusionMatrixDisplay(cm).plot()\n    plt.show()\nelse:\n    residuals = y_test - pred\n    plt.scatter(pred, residuals)\n    plt.axhline(0, color='black', linestyle='--')\n    plt.title('Residual Plot')\n    plt.show()"))
    cells.append(nbf.v4.new_code_cell("import pandas as pd\nresults_df = pd.DataFrame(results)\nresults_df"))
    cells.append(nbf.v4.new_code_cell("if task == 'classification':\n    from sklearn.metrics import classification_report\n    print(classification_report(y_test, pred))\nelse:\n    print(f'MAE: {mean_absolute_error(y_test, pred)}')\n    print(f'RMSE: {mean_squared_error(y_test, pred) ** 0.5}')\n    print(f'R2: {r2_score(y_test, pred)}')"))
    cells.append(nbf.v4.new_code_cell("import joblib\nmodel_path = 'trained_model.pkl'\njoblib.dump(pipe, model_path)\nprint(f'Model exported to {model_path}')"))

    nb.cells = cells
    notebook_bytes = nbf.writes(nb)
    return {"content": notebook_bytes, "filename": f"ml_workflow_{task}_{dataset_name.split('.')[0]}.ipynb"}


def read_csv_from_bytes(content: bytes) -> pd.DataFrame:
    return pd.read_csv(io.BytesIO(content))


def model_registry_payload() -> List[Dict[str, Any]]:
    payload = []
    for key, metadata in MODEL_CATALOG.items():
        payload.append({
            "name": key,
            "label": metadata["label"],
            "task": metadata["task"],
            "default_params": metadata.get("default_params", {}),
            "search_space": metadata.get("search_space", {}),
            "supports_feature_importance": bool(metadata.get("supports_feature_importance", False)),
        })
    return payload


def task_detection_payload(df: pd.DataFrame, target_column: str, override: Optional[str] = None) -> Dict[str, Any]:
    task = infer_ml_task(df, target_column, override)
    return {"target_column": target_column, "task": task, "override": override}
