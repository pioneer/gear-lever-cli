class GearError(Exception):
    """An actionable failure safe to display to the user."""

    exit_code = 1


class InputError(GearError):
    exit_code = 2


class BackendError(GearError):
    exit_code = 3


class GitHubError(GearError):
    exit_code = 4


class PartialInstallError(GearError):
    exit_code = 5
