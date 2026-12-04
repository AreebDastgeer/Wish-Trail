"""Shared extension instances. Imported by the app factory and, later, models and routes.

This module must not import anything from the app package.
"""

from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from flask_migrate import Migrate
from flask_sqlalchemy import SQLAlchemy

db = SQLAlchemy()
migrate = Migrate()
# No default limits: limits are applied per route (Task 13.4).
limiter = Limiter(key_func=get_remote_address, storage_uri="memory://")
