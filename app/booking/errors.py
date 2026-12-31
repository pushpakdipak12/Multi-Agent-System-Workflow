class BookingError(Exception):
    """A booking rule was broken. `code` is stable, so the agent can branch on it."""
    code = "booking_error"

    def __init__(self, message: str, **detail):
        super().__init__(message)
        self.message = message
        self.detail = detail


class NotFound(BookingError):
    code = "not_found"


class SlotUnavailable(BookingError):
    code = "slot_unavailable"


class HoldExpired(BookingError):
    code = "hold_expired"
    keep_changes = True  # the expired hold is released even though confirm fails


class InvalidState(BookingError):
    code = "invalid_state"


class InvalidRequest(BookingError):
    code = "invalid_request"
