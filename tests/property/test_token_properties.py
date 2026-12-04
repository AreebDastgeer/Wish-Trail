import re

import pytest
from hypothesis import HealthCheck, given, settings, strategies as st

from app import create_app
from app.config import DevelopmentConfig
from app.extensions import db
from app.services.session_service import SessionService

HEX64 = re.compile(r"[0-9a-f]{64}")


@pytest.fixture(scope="module")
def app_ctx(tmp_path_factory):
    cfg = DevelopmentConfig()
    cfg.SQLALCHEMY_DATABASE_URI = f"sqlite:///{tmp_path_factory.mktemp('tok') / 't.db'}"
    app = create_app(cfg)
    with app.app_context():
        db.create_all()
        yield app
        db.session.remove()
        db.engine.dispose()


# The module-scoped app is shared across examples (token generation needs no
# per-example state). too_slow is suppressed because each example commits 100
# sessions to SQLite, which is inherent to the property.
@settings(max_examples=10, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(alias=st.text(alphabet="abcdefghij", min_size=1, max_size=10))
def test_token_batches_are_unique_64_hex(app_ctx, alias):
    """For any batch of 100 generated tokens, all are unique and 64 hex chars.

    **Validates: Requirements 8, 16**
    """
    tokens = [SessionService.create_session(alias)[1] for _ in range(100)]
    assert len(set(tokens)) == 100
    assert all(HEX64.fullmatch(t) for t in tokens)
