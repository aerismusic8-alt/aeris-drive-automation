#!/usr/bin/env python3
"""Gemini model catalogue and the analysis-first route table.

The menu order is stable in AiPASS; model items are shadow-DOM slots with no
accessible name, so the browser helpers select by this order. The routes come
from the 2026-12-16 matrix (8 models x 2 runs, docs/model-matrix/2026-12-16/).
"""
from __future__ import annotations

MODELS = [
    "Auto",
    "Gemini 4 Neon",
    "Gemini 4 Hydrogen",
    "Gemini 4 Carbon",
    "Gemini 4 Argon",
    "Gemini 3.8 Flash",
    "Gemini 3.5 Flash",
    "Gemini 3.1 Pro · Preview",
]
MODEL_INDEX = {name: i for i, name in enumerate(MODELS)}

# Auto is deliberately absent from the default routes: it was the fastest and
# most optimistic reviewer, and it drifted on a fact (called implemented
# slippage unresolved). It stays available for manual/benchmark use.
ROUTES = {
    "trading": {
        "model": "Gemini 3.1 Pro · Preview",
        "backup": "Gemini 3.5 Flash",
        "second_opinion": "Gemini 4 Carbon",
        "why": "skeptical 3.5/10 on trading; concise; no Auto drift",
    },
    "shopee": {
        "model": "Gemini 4 Neon",
        "backup": "Gemini 4 Carbon",
        "second_opinion": "Gemini 4 Carbon",
        "why": "harshest on 0 orders and conversion; protects revenue claims",
    },
    "social": {
        "model": "Gemini 3.8 Flash",
        "backup": "Gemini 3.5 Flash",
        "second_opinion": "Gemini 3.1 Pro · Preview",
        "why": "strong social score and ~42 s latency",
    },
    "system": {
        "model": "Gemini 3.1 Pro · Preview",
        "backup": "Gemini 4 Argon",
        "second_opinion": "Gemini 4 Argon",
        "why": "highest system score among concise models; no Auto drift",
    },
    "creative": {
        "model": "Gemini 3.5 Flash",
        "backup": "Gemini 3.8 Flash",
        "second_opinion": "Gemini 3.1 Pro · Preview",
        "why": "strong social/creative score and detail",
    },
    "routine": {
        "model": "Gemini 3.8 Flash",
        "backup": "Gemini 3.1 Pro · Preview",
        "second_opinion": "Gemini 3.1 Pro · Preview",
        "why": "fast, balanced, safer than Auto",
    },
}
DEFAULT_TASK_TYPE = "system"


def route(task_type: str) -> dict:
    key = (task_type or DEFAULT_TASK_TYPE).strip().lower()
    if key not in ROUTES:
        raise KeyError(f"unknown task type: {task_type}; choose {', '.join(ROUTES)}")
    return {"task_type": key, **ROUTES[key]}


def model_index(model: str) -> int:
    if model not in MODEL_INDEX:
        raise KeyError(f"unknown model: {model}; choose {', '.join(MODELS)}")
    return MODEL_INDEX[model]
