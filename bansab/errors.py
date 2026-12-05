"""Safe, user-facing application errors. Never include credential material."""


class BansabError(Exception):
    """Base class for expected failures that interfaces can display."""


class ValidationError(BansabError):
    pass


class AuthenticationError(BansabError):
    pass


class PermissionDenied(BansabError):
    pass


class ConflictError(BansabError):
    pass


class BelowCostConfirmationRequired(ValidationError):
    pass


class PersistenceError(BansabError):
    pass


class DataError(PersistenceError):
    pass


class LockError(PersistenceError):
    pass

