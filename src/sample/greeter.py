"""Minimal starter library for template smoke tests."""

from __future__ import annotations


def greet(name: str) -> str:
    cleaned = name.strip()
    if not cleaned:
        return "Hello, world!"
    return f"Hello, {cleaned}!"
