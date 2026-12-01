"""
Shared helpers for CSV/Excel bulk upload endpoints.
Keeps row-level validation messages consistent across modules.
"""
from __future__ import annotations

from typing import Any, Iterable, List, Optional, Sequence, Union

import pandas as pd
from rest_framework import status
from rest_framework.response import Response


def normalize_dataframe_columns(df: pd.DataFrame) -> pd.DataFrame:
    """Strip BOM/whitespace from headers so column lookups are reliable."""
    df = df.copy()
    df.columns = [
        str(c).replace("\ufeff", "").strip()
        for c in df.columns
    ]
    return df


def read_upload_dataframe(file_obj) -> pd.DataFrame:
    """
    Read CSV or Excel from an uploaded file.
    Raises ValueError with a user-friendly message on failure.
    """
    name = (getattr(file_obj, "name", "") or "").lower()
    if name.endswith(".csv"):
        df = pd.read_csv(file_obj)
    elif name.endswith(".xlsx") or name.endswith(".xls"):
        df = pd.read_excel(file_obj)
    else:
        raise ValueError(
            'Invalid file format. Please upload a CSV or Excel file. '
            'Use "Download Sample CSV" for the correct template.'
        )
    return normalize_dataframe_columns(df)


def missing_required_columns(df: pd.DataFrame, required: Sequence[str]) -> List[str]:
    return [col for col in required if col not in df.columns]


def cell_str(row, key: str) -> str:
    """Safe string from a dataframe row cell (treats NaN/None as empty)."""
    val = row.get(key, None) if hasattr(row, "get") else None
    if val is None:
        return ""
    try:
        if pd.isna(val):
            return ""
    except (TypeError, ValueError):
        pass
    text = str(val).strip()
    if text.lower() in ("nan", "none", "nat"):
        return ""
    return text


def parse_optional_date(row, *column_names):
    """
    Parse the first non-empty date from the given column names.
    Supports pandas Timestamps and common string formats (incl. DD-MM-YYYY).
    Returns a datetime.date or None. Raises ValueError on invalid non-empty values.
    """
    for key in column_names:
        raw = row.get(key) if hasattr(row, "get") else None
        text = cell_str(row, key)
        if not text:
            continue
        try:
            if isinstance(raw, pd.Timestamp):
                return raw.date()
            # dayfirst=True so "15-10-2026" parses as 15 Oct, not invalid/US-ambiguous
            return pd.to_datetime(text, dayfirst=True).date()
        except Exception as exc:
            raise ValueError(f'Invalid date "{text}" in column "{key}"') from exc
    return None


def bulk_error_response(
    errors: Iterable[Union[str, dict]],
    detail: str = "Bulk upload failed due to validation errors. Fix the rows below and re-upload.",
) -> Response:
    """
    Standard 400 payload for bulk upload failures.
    `errors` is a list of human-readable strings (and/or {row, field, message} dicts).
    """
    normalized: List[Any] = []
    for err in errors:
        if isinstance(err, dict):
            row = err.get("row")
            field = err.get("field")
            message = err.get("message") or err.get("detail") or str(err)
            parts = []
            if row is not None:
                parts.append(f"Row {row}")
            if field:
                parts.append(str(field))
            prefix = ": ".join(parts)
            normalized.append(f"{prefix}: {message}" if prefix else message)
        else:
            normalized.append(str(err))

    return Response(
        {
            "detail": detail,
            "errors": normalized,
        },
        status=status.HTTP_400_BAD_REQUEST,
    )


def format_validation_error(exc: Exception) -> str:
    """Turn DRF / Django validation errors into a single readable string."""
    detail = getattr(exc, "detail", None)
    if detail is None:
        return str(exc)
    if isinstance(detail, list):
        return "; ".join(str(x) for x in detail)
    if isinstance(detail, dict):
        parts = []
        for key, val in detail.items():
            if isinstance(val, (list, tuple)):
                parts.append(f"{key}: {'; '.join(str(v) for v in val)}")
            else:
                parts.append(f"{key}: {val}")
        return "; ".join(parts) if parts else str(exc)
    return str(detail)
