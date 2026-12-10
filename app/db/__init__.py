"""Database infrastructure and the central ORM model registry."""

from app.db import models as models
from app.db.base import Base

__all__ = ["Base", "models"]
