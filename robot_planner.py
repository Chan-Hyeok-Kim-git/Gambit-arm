"""Compatibility entry point re-exporting ``chess_robot.planner``."""

from pathlib import Path
import sys

_PKG_ROOT = str(Path(__file__).resolve().parent / "chess_robot")
if _PKG_ROOT not in sys.path:
    sys.path.insert(0, _PKG_ROOT)

from chess_robot.planner import (  # noqa: E402, F401
    ActionKind,
    BoardGeometry,
    ChessRobotPlanner,
    MAX_PIECE_HEIGHT_M,
    MovePlan,
    PIECE_HEIGHTS_M,
    PickPlaceAction,
    Point3D,
    Waypoint,
    _run_self_test,
)

if __name__ == "__main__":
    _run_self_test()
