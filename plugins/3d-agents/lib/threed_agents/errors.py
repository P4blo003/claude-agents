"""Exception hierarchy of 3d-agents and the exit codes the command-line tools map it to."""


# ==============================
# CONSTANTS
# ==============================

EXIT_OK = 0  # Success.
EXIT_CHECK_FAILED = 1  # The command ran and found blocking problems (audit errors...).
EXIT_USAGE = 2  # Bad arguments (argparse uses 2 as well).
EXIT_WORKSPACE = 3  # Workspace, asset, pipeline or file problems.
EXIT_BLENDER = 4  # Blender could not be found or a headless run failed.




# ==============================
# CLASSES
# ==============================

class ThreeDAgentsError(Exception):
    """
    Base class of every error raised by 3d-agents.

    Attributes:
        exit_code (int): Exit code a command-line tool returns for this error.
    """

    exit_code = EXIT_WORKSPACE


class WorkspaceError(ThreeDAgentsError):
    """
    The workspace or an asset is missing or malformed.
    """


class PipelineError(ThreeDAgentsError):
    """
    ``pipeline.json`` is missing, malformed or does not define what is needed.
    """


class StatsError(ThreeDAgentsError):
    """
    A statistics file is missing, malformed or from an unknown collector version.
    """


class BlenderError(ThreeDAgentsError):
    """
    The Blender binary was not found, or a headless Blender run failed.
    """

    exit_code = EXIT_BLENDER
