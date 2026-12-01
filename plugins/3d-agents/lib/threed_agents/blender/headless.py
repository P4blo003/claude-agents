"""Entry point for headless Blender runs (``blender -b <file> --python headless.py -- <command> <json>``).

Commands:

* ``collect {"pipeline": ..., "out": ..., "asset_id": ...}`` — write statistics.
* ``export {"project_dir": ..., "asset_id": ...}`` — audit and export to FBX.

The last line printed is a JSON object: the command's summary, or ``{"error": ...}``.
Exit code 0 on success and 1 on failure.
"""


# ==============================
# IMPORTS
# ==============================

# Standard:
import json
import sys
import traceback
from pathlib import Path

# The package is not installed in Blender: make it importable first.
LIB = str(Path(__file__).resolve().parents[2])
if LIB not in sys.path:
    sys.path.insert(0, LIB)




# ==============================
# FUNCTIONS
# ==============================

def main() -> int:
    """
    Run the command given after ``--``.

    Returns:
        int: 0 on success, 1 on failure.
    """
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    if len(argv) != 2:
        print(json.dumps({"error": "usage: headless.py -- <collect|export> <json-args>"}))
        return 1
    command, args = argv[0], json.loads(argv[1])
    try:
        if command == "collect":
            from threed_agents.blender import collect

            collect.run(args["pipeline"], args["out"], args["asset_id"])
        elif command == "export":
            from threed_agents.blender import export

            export.run(args["project_dir"], args["asset_id"])
        else:
            print(json.dumps({"error": f"unknown command {command!r}"}))
            return 1
    except Exception as exc:  # noqa: BLE001 - reported to the caller as JSON
        traceback.print_exc(file=sys.stderr)
        print(json.dumps({"error": f"{type(exc).__name__}: {exc}"}))
        return 1
    return 0




# ==============================
# MAIN
# ==============================

if __name__ == "__main__":
    sys.exit(main())
