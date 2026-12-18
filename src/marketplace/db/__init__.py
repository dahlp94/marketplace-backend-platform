"""Shared SQLAlchemy metadata for marketplace models."""

from marketplace.db.base import MARKETPLACE_SCHEMA, Base, register_models

__all__ = ["MARKETPLACE_SCHEMA", "Base", "register_models"]
