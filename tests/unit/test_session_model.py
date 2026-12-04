import hashlib
from datetime import datetime, timedelta

import pytest
from sqlalchemy.exc import IntegrityError

from app import create_app
from app.config import DevelopmentConfig
from app.extensions import db
from app.models import UserSession


def _make(token_hash, alias="wanderer"):
    return UserSession(
        alias=alias,
        token_hash=token_hash,
        expires_at=datetime.utcnow() + timedelta(days=90),
    )


def test_no_raw_token_column():
    cols = set(UserSession.__table__.columns.keys())
    assert cols == {"id", "alias", "token_hash", "created_at", "last_seen_at", "expires_at"}
    assert "token" not in cols and "raw_token" not in cols


def test_token_hash_unique_and_not_null():
    col = UserSession.__table__.c.token_hash
    assert col.unique and not col.nullable
    assert not UserSession.__table__.c.alias.nullable
    assert not UserSession.__table__.c.expires_at.nullable


def test_duplicate_token_hash_rejected(tmp_path):
    cfg = DevelopmentConfig()
    cfg.SQLALCHEMY_DATABASE_URI = f"sqlite:///{tmp_path / 't.db'}"
    app = create_app(cfg)
    h = hashlib.sha256(b"x").hexdigest()
    with app.app_context():
        db.create_all()
        db.session.add(_make(h))
        db.session.commit()
        db.session.add(_make(h, "other"))
        with pytest.raises(IntegrityError):
            db.session.commit()
        db.session.rollback()
        db.session.close()
        db.engine.dispose()


def test_verify_token():
    s = _make(hashlib.sha256(b"secret").hexdigest())
    assert s.verify_token("secret")
    assert not s.verify_token("wrong")
