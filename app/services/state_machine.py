"""Application state machine: directed graph of valid journey state transitions."""
from enum import Enum


class AppState(str, Enum):
    WISH_DISCOVERY = "WISH_DISCOVERY"
    PATH_DISCOVERY = "PATH_DISCOVERY"
    COMMITMENT = "COMMITMENT"
    JOURNEY = "JOURNEY"
    COMPLETED = "COMPLETED"
    ARCHIVED = "ARCHIVED"


class StateTransitionError(Exception):
    """Raised when a transition is not permitted by the state graph."""

    def __init__(self, current, next_state, message=None):
        self.current = current
        self.next_state = next_state
        super().__init__(
            message or f"Invalid state transition: {current} -> {next_state}"
        )


VALID_TRANSITIONS = frozenset(
    {
        (AppState.WISH_DISCOVERY, AppState.PATH_DISCOVERY),
        (AppState.PATH_DISCOVERY, AppState.COMMITMENT),
        (AppState.COMMITMENT, AppState.JOURNEY),
        (AppState.JOURNEY, AppState.COMPLETED),
        (AppState.JOURNEY, AppState.ARCHIVED),
        (AppState.JOURNEY, AppState.PATH_DISCOVERY),
        (AppState.JOURNEY, AppState.WISH_DISCOVERY),
    }
)


def _coerce(value):
    try:
        return AppState(value.value if isinstance(value, Enum) else value)
    except ValueError:
        return None


class AppStateEngine:
    @staticmethod
    def can_transition(current, next_state) -> bool:
        c, n = _coerce(current), _coerce(next_state)
        return c is not None and n is not None and (c, n) in VALID_TRANSITIONS

    @staticmethod
    def transition(current, next_state) -> AppState:
        """Return next_state as AppState if valid, else raise StateTransitionError."""
        if not AppStateEngine.can_transition(current, next_state):
            raise StateTransitionError(current, next_state)
        return AppState(_coerce(next_state))


def transition(current, next_state) -> AppState:
    return AppStateEngine.transition(current, next_state)
