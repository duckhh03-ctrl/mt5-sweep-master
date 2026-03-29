"""
ML Breakout Filter — XGBoost classifier: real vs fake breakout
==============================================================
Train trên historical breakout data, predict confidence score
cho mỗi breakout/sweep signal.

Usage:
    # Training mode (trong backtest)
    ml = BreakoutMLFilter()
    ml.train(features_list, labels)

    # Prediction mode (live)
    ml = BreakoutMLFilter.load("model.joblib")
    confidence = ml.predict_confidence(features_dict)

Features: 25 features từ SessionBreakoutML._extract_features()
Label: 1 = trade đạt TP (hoặc profit > 0), 0 = hit SL
"""

import os
import json
import math
from typing import List, Dict, Optional, Tuple
from dataclasses import dataclass

try:
    import numpy as np
    _HAS_NUMPY = True
except ImportError:
    _HAS_NUMPY = False

try:
    from xgboost import XGBClassifier
    _HAS_XGB = True
except ImportError:
    _HAS_XGB = False

try:
    import joblib
    _HAS_JOBLIB = True
except ImportError:
    _HAS_JOBLIB = False


# Feature columns in fixed order
FEATURE_COLS = [
    "asian_range_atr_ratio",
    "range_position",
    "breakout_body_ratio",
    "breakout_upper_wick",
    "breakout_lower_wick",
    "breakout_range_vs_atr",
    "pin_bar_score",
    "momentum_score",
    "rejection_score",
    "engulfing_score",
    "doji_score",
    "ema_spread",
    "rsi",
    "atr_ratio_7_14",
    "high_touches",
    "low_touches",
    "hour",
    "day_of_week",
    "hour_sin",
    "hour_cos",
    "is_sweep",
    "is_breakout",
    "is_buy",
    "is_london",
]


@dataclass
class MLTrainResult:
    """Training result summary."""
    accuracy: float
    precision: float
    recall: float
    f1: float
    auc_roc: float
    feature_importance: Dict[str, float]
    n_samples: int
    n_positive: int


class BreakoutMLFilter:
    """
    XGBoost-based breakout quality filter.

    Không predict giá — chỉ classify: breakout signal này
    có khả năng thành công cao hay không.
    """

    def __init__(self, model_params: dict = None):
        if not _HAS_XGB:
            raise ImportError("xgboost chưa cài. Chạy: pip install xgboost")
        if not _HAS_NUMPY:
            raise ImportError("numpy chưa cài. Chạy: pip install numpy")

        self.params = model_params or {
            "n_estimators": 200,
            "max_depth": 4,
            "learning_rate": 0.05,
            "subsample": 0.8,
            "colsample_bytree": 0.8,
            "min_child_weight": 5,
            "gamma": 0.1,
            "reg_alpha": 0.1,
            "reg_lambda": 1.0,
            "scale_pos_weight": 1.0,  # Will be auto-calculated
            "eval_metric": "logloss",
            "random_state": 42,
            "use_label_encoder": False,
        }

        self.model: Optional[XGBClassifier] = None
        self.feature_cols = FEATURE_COLS
        self.train_result: Optional[MLTrainResult] = None

    def train(self, features_list: List[dict], labels: List[int],
              test_size: float = 0.2, verbose: bool = True) -> MLTrainResult:
        """
        Train XGBoost model on breakout feature data.

        Args:
            features_list: List of feature dicts from strategy
            labels: 1 = successful trade, 0 = failed
            test_size: Validation split ratio
            verbose: Print training progress
        """
        from sklearn.model_selection import train_test_split
        from sklearn.metrics import (accuracy_score, precision_score,
                                     recall_score, f1_score, roc_auc_score)

        if len(features_list) < 30:
            raise ValueError(f"Cần ít nhất 30 samples, có {len(features_list)}")

        # Convert to numpy arrays
        X = self._features_to_array(features_list)
        y = np.array(labels)

        # Auto balance classes
        n_pos = sum(labels)
        n_neg = len(labels) - n_pos
        if n_neg > 0:
            self.params["scale_pos_weight"] = n_neg / n_pos

        if verbose:
            print(f"\n{'='*60}")
            print(f"  ML TRAINING: {len(labels)} samples "
                  f"({n_pos} win / {n_neg} loss)")
            print(f"{'='*60}")

        # Split
        X_train, X_test, y_train, y_test = train_test_split(
            X, y, test_size=test_size, random_state=42, stratify=y
        )

        # Train
        self.model = XGBClassifier(**self.params)
        self.model.fit(
            X_train, y_train,
            eval_set=[(X_test, y_test)],
            verbose=False,
        )

        # Evaluate
        y_pred = self.model.predict(X_test)
        y_prob = self.model.predict_proba(X_test)[:, 1]

        accuracy = accuracy_score(y_test, y_pred)
        precision = precision_score(y_test, y_pred, zero_division=0)
        recall = recall_score(y_test, y_pred, zero_division=0)
        f1 = f1_score(y_test, y_pred, zero_division=0)
        auc = roc_auc_score(y_test, y_prob) if len(set(y_test)) > 1 else 0.0

        # Feature importance
        importance = dict(zip(
            self.feature_cols,
            self.model.feature_importances_
        ))
        importance = dict(sorted(importance.items(), key=lambda x: -x[1]))

        self.train_result = MLTrainResult(
            accuracy=round(accuracy, 4),
            precision=round(precision, 4),
            recall=round(recall, 4),
            f1=round(f1, 4),
            auc_roc=round(auc, 4),
            feature_importance=importance,
            n_samples=len(labels),
            n_positive=n_pos,
        )

        if verbose:
            print(f"  Accuracy:  {accuracy:.1%}")
            print(f"  Precision: {precision:.1%}")
            print(f"  Recall:    {recall:.1%}")
            print(f"  F1 Score:  {f1:.1%}")
            print(f"  AUC-ROC:   {auc:.3f}")
            print(f"\n  Top 5 Features:")
            for i, (feat, imp) in enumerate(list(importance.items())[:5]):
                print(f"    {i+1}. {feat}: {imp:.3f}")
            print(f"{'='*60}\n")

        return self.train_result

    def predict_confidence(self, features: dict) -> float:
        """
        Predict confidence score for a single breakout signal.
        Returns probability 0-1.
        """
        if self.model is None:
            return 1.0  # No model = no filter

        X = self._features_to_array([features])
        prob = self.model.predict_proba(X)[0][1]
        return float(prob)

    def predict_batch(self, features_list: List[dict]) -> List[float]:
        """Predict confidence for multiple signals."""
        if self.model is None:
            return [1.0] * len(features_list)

        X = self._features_to_array(features_list)
        probs = self.model.predict_proba(X)[:, 1]
        return probs.tolist()

    def save(self, filepath: str):
        """Save model to file."""
        if not _HAS_JOBLIB:
            raise ImportError("joblib chưa cài. Chạy: pip install joblib")
        if self.model is None:
            raise ValueError("Model chưa train")

        os.makedirs(os.path.dirname(filepath) or ".", exist_ok=True)
        data = {
            "model": self.model,
            "feature_cols": self.feature_cols,
            "params": self.params,
            "train_result": self.train_result,
        }
        joblib.dump(data, filepath)
        print(f"  Model saved → {filepath}")

    @classmethod
    def load(cls, filepath: str) -> "BreakoutMLFilter":
        """Load model from file."""
        if not _HAS_JOBLIB:
            raise ImportError("joblib chưa cài")
        if not os.path.exists(filepath):
            raise FileNotFoundError(f"Model file not found: {filepath}")

        data = joblib.load(filepath)
        instance = cls()
        instance.model = data["model"]
        instance.feature_cols = data["feature_cols"]
        instance.params = data["params"]
        instance.train_result = data.get("train_result")
        return instance

    # ── Internal ──────────────────────────────────────────────────────

    def _features_to_array(self, features_list: List[dict]) -> "np.ndarray":
        """Convert list of feature dicts to numpy array."""
        rows = []
        for f in features_list:
            row = [f.get(col, 0.0) for col in self.feature_cols]
            rows.append(row)
        return np.array(rows, dtype=np.float32)


class BreakoutDataCollector:
    """
    Thu thập dữ liệu training từ backtest.

    Chạy strategy KHÔNG có ML → ghi lại features + outcome
    → Dùng để train BreakoutMLFilter.
    """

    def __init__(self):
        self.records: List[dict] = []

    def record(self, features: dict, trade_profit: float, hit_tp: bool):
        """Record 1 trade outcome."""
        record = features.copy()
        record["_profit"] = trade_profit
        record["_label"] = 1 if hit_tp or trade_profit > 0 else 0
        self.records.append(record)

    def get_training_data(self) -> Tuple[List[dict], List[int]]:
        """Get features and labels for training."""
        features = []
        labels = []
        for r in self.records:
            label = r.pop("_label")
            r.pop("_profit", None)
            features.append(r)
            labels.append(label)
        return features, labels

    def save(self, filepath: str):
        """Save collected data to JSON."""
        os.makedirs(os.path.dirname(filepath) or ".", exist_ok=True)
        with open(filepath, "w") as f:
            json.dump(self.records, f, indent=2)
        print(f"  Saved {len(self.records)} records → {filepath}")

    @classmethod
    def load(cls, filepath: str) -> "BreakoutDataCollector":
        """Load collected data from JSON."""
        instance = cls()
        with open(filepath) as f:
            instance.records = json.load(f)
        return instance
