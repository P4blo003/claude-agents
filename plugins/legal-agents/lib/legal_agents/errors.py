"""Exception hierarchy of legal-agents and the exit codes the command-line tools map it to."""


# ==============================
# CONSTANTS
# ==============================

# Exit codes shared by every command-line tool.
EXIT_OK = 0  # Success.
EXIT_CHECK_FAILED = 1  # The command ran and found problems (changes, citation errors...).
EXIT_USAGE = 2  # Bad arguments (argparse uses 2 as well).
EXIT_WORKSPACE = 3  # Workspace, matter, registry or file problems.
EXIT_SOURCE = 4  # An official source could not be reached or parsed.
EXIT_PRIVACY = 5  # Refused: the request would send personal or confidential data outside.
EXIT_RULES = 6  # A regime or calendar is invalid, so no deadline was computed.




# ==============================
# CLASSES
# ==============================

class LegalAgentsError(Exception):
    """
    Base class of every error raised by legal-agents.

    Attributes:
        exit_code (int): Exit code a command-line tool returns for this error.
    """

    exit_code = EXIT_WORKSPACE


class WorkspaceError(LegalAgentsError):
    """
    The workspace or a matter is missing or malformed.
    """


class RegistryError(LegalAgentsError):
    """
    An authority entry is missing, malformed or inconsistent.
    """


class SourceError(LegalAgentsError):
    """
    An official source could not be reached, returned an error, or could not be parsed.
    """

    exit_code = EXIT_SOURCE


class NotInForceError(SourceError):
    """
    The requested provision had no version in force on the requested date.
    """


class PrivacyError(LegalAgentsError):
    """
    An outgoing request contains personal or confidential data.
    """

    exit_code = EXIT_PRIVACY


class RulesError(LegalAgentsError):
    """
    A deadline regime, calendar or request is invalid or not backed by verified sources.
    """

    exit_code = EXIT_RULES
