import itertools

import pytest

from app.services.state_machine import (
    VALID_TRANSITIONS,
    AppState,
    AppStateEngine,
    StateTransitionError,
    transition,
)

S = AppState


@pytest.mark.parametrize(
    "cur,nxt",
    [
        (S.WISH_DISCOVERY, S.PATH_DISCOVERY),
        (S.PATH_DISCOVERY, S.COMMITMENT),
        (S.COMMITMENT, S.JOURNEY),
        (S.JOURNEY, S.COMPLETED),
        (S.JOURNEY, S.ARCHIVED),
        (S.JOURNEY, S.PATH_DISCOVERY),
        (S.JOURNEY, S.WISH_DISCOVERY),
    ],
)
def test_valid_transitions(cur, nxt):
    assert transition(cur, nxt) == nxt
    assert AppStateEngine.transition(cur.value, nxt.value) == nxt


@pytest.mark.parametrize(
    "cur,nxt",
    [
        (S.WISH_DISCOVERY, S.COMMITMENT),
        (S.WISH_DISCOVERY, S.JOURNEY),
        (S.WISH_DISCOVERY, S.COMPLETED),
        (S.PATH_DISCOVERY, S.WISH_DISCOVERY),
        (S.PATH_DISCOVERY, S.JOURNEY),
        (S.COMMITMENT, S.WISH_DISCOVERY),
        (S.COMMITMENT, S.PATH_DISCOVERY),
        (S.COMMITMENT, S.COMPLETED),
        (S.COMPLETED, S.JOURNEY),
        (S.COMPLETED, S.WISH_DISCOVERY),
        (S.ARCHIVED, S.JOURNEY),
        (S.ARCHIVED, S.WISH_DISCOVERY),
        (S.JOURNEY, S.JOURNEY),
        (S.JOURNEY, S.COMMITMENT),
        (S.COMPLETED, S.ARCHIVED),
    ],
)
def test_invalid_transitions(cur, nxt):
    with pytest.raises(StateTransitionError):
        transition(cur, nxt)


def test_unknown_state_rejected():
    with pytest.raises(StateTransitionError):
        transition("BOGUS", S.JOURNEY)


def test_exactly_seven_valid_pairs():
    assert len(VALID_TRANSITIONS) == 7
    allowed = {
        (a, b) for a, b in itertools.product(S, S) if AppStateEngine.can_transition(a, b)
    }
    assert allowed == set(VALID_TRANSITIONS)
