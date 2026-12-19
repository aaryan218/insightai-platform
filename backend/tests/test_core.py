import io
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bl import df_from_upload, compute_eda, hash_password, verify_password
from ml_workflow import train_models_workflow


def test_upload_validation():
    assert df_from_upload(b"age,income,label\n20,30000,0\n30,50000,1\n").shape == (2, 3)
    try:
        df_from_upload(b"")
        assert False, "empty CSV should fail"
    except ValueError:
        pass


def test_duplicate_columns_rejected():
    try:
        df_from_upload(b"age,age\n1,2\n")
        assert False, "duplicate columns should fail"
    except ValueError:
        pass


def test_eda_is_structured():
    df = pd.DataFrame({"age": [20, 21, 22, 23, None], "churn": [0, 1, 0, 1, 0]})
    result = compute_eda(df)
    assert result["overview"]["num_rows"] == 5
    assert "age" in result["numeric_summary"]
    assert "health_score" in result["overview"]


def test_argon2_password_roundtrip():
    digest = hash_password("a-strong-test-password")
    assert digest != "a-strong-test-password"
    assert verify_password(digest, "a-strong-test-password")
    assert not verify_password(digest, "wrong-password")


def test_regression_uses_held_out_split():
    df = pd.DataFrame({
        "x1": range(40),
        "x2": [value * 2 for value in range(40)],
        "target": [value * 3 + 1 for value in range(40)],
    })
    result = train_models_workflow(df, ["x1", "x2"], "target", "regression", ["linear_regression"])
    assert result["task"] == "regression"
    assert "mae" in result["results"][0]["metrics"]
    assert result["results"][0]["test_size"] == 0.2


def test_classification_metrics():
    df = pd.DataFrame({
        "x1": [i % 5 for i in range(30)],
        "x2": [i % 3 for i in range(30)],
        "target": ["yes" if i % 2 else "no" for i in range(30)],
    })
    result = train_models_workflow(df, ["x1", "x2"], "target", "classification", ["logistic_regression"])
    metrics = result["results"][0]["metrics"]
    assert {"accuracy", "precision", "recall", "f1"}.issubset(metrics)
