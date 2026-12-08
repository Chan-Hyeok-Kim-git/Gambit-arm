"""Pure-Python chess move -> Doosan M0609 Pick-and-Place motion planner.

Converts a legal ``chess.Move`` on a ``chess.Board`` into an ordered list of
atomic physical pick-and-place actions with 3D Cartesian coordinates in the
robot base frame (``world`` / ``base_link``), handling:
  - Normal moves
  - Captures (victim moved to graveyard first)
  - En passant (victim removed from its actual rank, not ``to_square``)
  - Castling (King + Rook two-step sequence)
  - Promotions (pawn removed, promoted piece fetched from reserve tray)

Zero ROS 2 or GUI dependencies so it can be shared between Windows/Ubuntu tests,
ROS 2 MoveIt 2 nodes, and Isaac Sim bridges.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
import math

import chess


PIECE_HEIGHTS_M: dict[chess.PieceType, float] = {
    chess.PAWN: 0.045,
    chess.ROOK: 0.055,
    chess.KNIGHT: 0.060,
    chess.BISHOP: 0.070,
    chess.QUEEN: 0.085,
    chess.KING: 0.095,
}

MAX_PIECE_HEIGHT_M: float = max(PIECE_HEIGHTS_M.values())


class ActionKind(str, Enum):
    MOVE_PIECE = "move_piece"
    CAPTURE_TO_GRAVEYARD = "capture_to_graveyard"
    CASTLE_ROOK = "castle_rook"
    PROMOTE_REMOVE_PAWN = "promote_remove_pawn"
    PROMOTE_SPAWN_PIECE = "promote_spawn_piece"


@dataclass(frozen=True, slots=True)
class Point3D:
    x: float
    y: float
    z: float

    def as_tuple(self) -> tuple[float, float, float]:
        return (self.x, self.y, self.z)

    def radial_distance_xy(self) -> float:
        return math.hypot(self.x, self.y)


@dataclass(frozen=True, slots=True)
class Waypoint:
    x: float
    y: float
    z: float
    gripper_closed: bool
    label: str


@dataclass(frozen=True, slots=True)
class PickPlaceAction:
    kind: ActionKind
    piece_symbol: str
    piece_type: chess.PieceType
    piece_color: chess.Color
    source_label: str
    target_label: str
    pick_xyz: Point3D
    place_xyz: Point3D
    hover_z: float

    def to_waypoints(self) -> list[Waypoint]:
        """Generate collision-safe vertical pick-and-place Cartesian waypoints."""
        return [
            Waypoint(self.pick_xyz.x, self.pick_xyz.y, self.hover_z, False, f"approach_{self.source_label}"),
            Waypoint(self.pick_xyz.x, self.pick_xyz.y, self.pick_xyz.z, False, f"descend_{self.source_label}"),
            Waypoint(self.pick_xyz.x, self.pick_xyz.y, self.pick_xyz.z, True, f"grasp_{self.source_label}"),
            Waypoint(self.pick_xyz.x, self.pick_xyz.y, self.hover_z, True, f"lift_{self.source_label}"),
            Waypoint(self.place_xyz.x, self.place_xyz.y, self.hover_z, True, f"transit_{self.target_label}"),
            Waypoint(self.place_xyz.x, self.place_xyz.y, self.place_xyz.z, True, f"descend_{self.target_label}"),
            Waypoint(self.place_xyz.x, self.place_xyz.y, self.place_xyz.z, False, f"release_{self.target_label}"),
            Waypoint(self.place_xyz.x, self.place_xyz.y, self.hover_z, False, f"retreat_{self.target_label}"),
        ]


@dataclass(slots=True)
class MovePlan:
    move_uci: str
    move_san: str
    actions: list[PickPlaceAction] = field(default_factory=list)

    def all_waypoints(self) -> list[Waypoint]:
        waypoints: list[Waypoint] = []
        for action in self.actions:
            waypoints.extend(action.to_waypoints())
        return waypoints


@dataclass(frozen=True, slots=True)
class BoardGeometry:
    """Physical chessboard placement in Doosan M0609 base frame (meters).

    Default placement sits directly in front of M0609 (+X), centered on Y=0:
      - Board size: 0.40 m x 0.40 m (0.05 m per square)
      - X range: [0.35, 0.75] m  (Rank 1 nearest robot, Rank 8 farthest)
      - Y range: [-0.20, +0.20] m (File 'a' at +Y left, File 'h' at -Y right)
      - Graveyard & promotion trays stay within ~0.82 m (< M0609 0.90 m reach).
    """

    origin_x: float = 0.55
    origin_y: float = 0.0
    board_z: float = 0.02
    square_size: float = 0.05
    tcp_z_offset: float = 0.14
    clearance_margin: float = 0.045
    grasp_height_ratio: float = 0.55
    white_on_near_side: bool = True

    @property
    def hover_z(self) -> float:
        """Safe horizontal transit Z height above the tallest piece (King)."""
        return self.board_z + MAX_PIECE_HEIGHT_M + self.clearance_margin + self.tcp_z_offset

    def piece_grasp_z(self, piece_type: chess.PieceType) -> float:
        height = PIECE_HEIGHTS_M[piece_type]
        return self.board_z + height * self.grasp_height_ratio + self.tcp_z_offset

    def square_xy(self, square: chess.Square) -> tuple[float, float]:
        file_idx = chess.square_file(square)  # 0 ('a') .. 7 ('h')
        rank_idx = chess.square_rank(square)  # 0 ('1') .. 7 ('8')

        if self.white_on_near_side:
            x = self.origin_x + (rank_idx - 3.5) * self.square_size
            y = self.origin_y + (3.5 - file_idx) * self.square_size
        else:
            x = self.origin_x + (3.5 - rank_idx) * self.square_size
            y = self.origin_y + (file_idx - 3.5) * self.square_size
        return (round(x, 5), round(y, 5))

    def square_xyz(self, square: chess.Square, piece_type: chess.PieceType) -> Point3D:
        x, y = self.square_xy(square)
        return Point3D(x, y, round(self.piece_grasp_z(piece_type), 5))

    def graveyard_xyz(
        self, captured_color: chess.Color, slot_index: int, piece_type: chess.PieceType
    ) -> Point3D:
        """Return 3D drop coordinates for a captured piece beside the board.

        White captured pieces go to the +Y (left) graveyard; Black captured
        pieces go to the -Y (right) graveyard in 2 neat columns of 8 slots.
        """
        col = slot_index // 8  # 0 or 1
        row = slot_index % 8   # 0 .. 7
        side = 1.0 if captured_color == chess.WHITE else -1.0
        half_board = 4.0 * self.square_size
        y = self.origin_y + side * (half_board + 0.06 + col * 0.055)
        x = self.origin_x + (row - 3.5) * 0.048
        return Point3D(round(x, 5), round(y, 5), round(self.piece_grasp_z(piece_type), 5))

    def promotion_reserve_xyz(
        self, color: chess.Color, piece_type: chess.PieceType
    ) -> Point3D:
        """Return 3D pick coordinates for a spare promotion piece (Q/R/B/N)."""
        order = {chess.QUEEN: 0, chess.ROOK: 1, chess.BISHOP: 2, chess.KNIGHT: 3}
        idx = order.get(piece_type, 0)
        side = 1.0 if color == chess.WHITE else -1.0
        half_board = 4.0 * self.square_size
        y = self.origin_y + side * (half_board + 0.17)
        x = self.origin_x + (idx - 1.5) * 0.055
        return Point3D(round(x, 5), round(y, 5), round(self.piece_grasp_z(piece_type), 5))


class ChessRobotPlanner:
    """Decomposes legal chess moves into ordered M0609 pick-and-place steps."""

    def __init__(self, geometry: BoardGeometry | None = None) -> None:
        self.geometry = geometry or BoardGeometry()
        self._graveyard_count: dict[chess.Color, int] = {
            chess.WHITE: 0,
            chess.BLACK: 0,
        }

    def reset(self) -> None:
        self._graveyard_count[chess.WHITE] = 0
        self._graveyard_count[chess.BLACK] = 0

    def _allocate_graveyard_slot(self, color: chess.Color) -> int:
        slot = self._graveyard_count[color]
        self._graveyard_count[color] = (slot + 1) % 16
        return slot

    def plan_move(self, board_before: chess.Board, move: chess.Move) -> MovePlan:
        if move not in board_before.legal_moves:
            raise ValueError(f"Illegal move {move.uci()} for FEN: {board_before.fen()}")

        moving_piece = board_before.piece_at(move.from_square)
        if moving_piece is None:
            raise ValueError(f"No piece at source square {chess.square_name(move.from_square)}")

        san = board_before.san(move)
        plan = MovePlan(move_uci=move.uci(), move_san=san)
        hover_z = round(self.geometry.hover_z, 5)

        # 1) Handle captures first (including en passant) so destination is clear
        if board_before.is_en_passant(move):
            victim_sq = chess.square(
                chess.square_file(move.to_square),
                chess.square_rank(move.from_square),
            )
            victim = board_before.piece_at(victim_sq)
            if victim is not None:
                slot = self._allocate_graveyard_slot(victim.color)
                plan.actions.append(
                    PickPlaceAction(
                        kind=ActionKind.CAPTURE_TO_GRAVEYARD,
                        piece_symbol=victim.symbol(),
                        piece_type=victim.piece_type,
                        piece_color=victim.color,
                        source_label=chess.square_name(victim_sq),
                        target_label=f"graveyard_{'w' if victim.color else 'b'}_{slot}",
                        pick_xyz=self.geometry.square_xyz(victim_sq, victim.piece_type),
                        place_xyz=self.geometry.graveyard_xyz(victim.color, slot, victim.piece_type),
                        hover_z=hover_z,
                    )
                )
        elif board_before.is_capture(move):
            victim = board_before.piece_at(move.to_square)
            if victim is not None:
                slot = self._allocate_graveyard_slot(victim.color)
                plan.actions.append(
                    PickPlaceAction(
                        kind=ActionKind.CAPTURE_TO_GRAVEYARD,
                        piece_symbol=victim.symbol(),
                        piece_type=victim.piece_type,
                        piece_color=victim.color,
                        source_label=chess.square_name(move.to_square),
                        target_label=f"graveyard_{'w' if victim.color else 'b'}_{slot}",
                        pick_xyz=self.geometry.square_xyz(move.to_square, victim.piece_type),
                        place_xyz=self.geometry.graveyard_xyz(victim.color, slot, victim.piece_type),
                        hover_z=hover_z,
                    )
                )

        # 2) Handle promotion vs normal move
        if move.promotion is not None:
            pawn_slot = self._allocate_graveyard_slot(moving_piece.color)
            plan.actions.append(
                PickPlaceAction(
                    kind=ActionKind.PROMOTE_REMOVE_PAWN,
                    piece_symbol=moving_piece.symbol(),
                    piece_type=moving_piece.piece_type,
                    piece_color=moving_piece.color,
                    source_label=chess.square_name(move.from_square),
                    target_label=f"graveyard_{'w' if moving_piece.color else 'b'}_{pawn_slot}",
                    pick_xyz=self.geometry.square_xyz(move.from_square, moving_piece.piece_type),
                    place_xyz=self.geometry.graveyard_xyz(
                        moving_piece.color, pawn_slot, moving_piece.piece_type
                    ),
                    hover_z=hover_z,
                )
            )
            promoted_piece = chess.Piece(move.promotion, moving_piece.color)
            plan.actions.append(
                PickPlaceAction(
                    kind=ActionKind.PROMOTE_SPAWN_PIECE,
                    piece_symbol=promoted_piece.symbol(),
                    piece_type=promoted_piece.piece_type,
                    piece_color=promoted_piece.color,
                    source_label=f"reserve_{promoted_piece.symbol()}",
                    target_label=chess.square_name(move.to_square),
                    pick_xyz=self.geometry.promotion_reserve_xyz(
                        promoted_piece.color, promoted_piece.piece_type
                    ),
                    place_xyz=self.geometry.square_xyz(move.to_square, promoted_piece.piece_type),
                    hover_z=hover_z,
                )
            )
        else:
            plan.actions.append(
                PickPlaceAction(
                    kind=ActionKind.MOVE_PIECE,
                    piece_symbol=moving_piece.symbol(),
                    piece_type=moving_piece.piece_type,
                    piece_color=moving_piece.color,
                    source_label=chess.square_name(move.from_square),
                    target_label=chess.square_name(move.to_square),
                    pick_xyz=self.geometry.square_xyz(move.from_square, moving_piece.piece_type),
                    place_xyz=self.geometry.square_xyz(move.to_square, moving_piece.piece_type),
                    hover_z=hover_z,
                )
            )

        # 3) Handle castling rook move
        if board_before.is_castling(move):
            is_kingside = chess.square_file(move.to_square) > chess.square_file(move.from_square)
            rank = chess.square_rank(move.from_square)
            rook_from = chess.square(7 if is_kingside else 0, rank)
            rook_to = chess.square(5 if is_kingside else 3, rank)
            rook_piece = chess.Piece(chess.ROOK, moving_piece.color)
            plan.actions.append(
                PickPlaceAction(
                    kind=ActionKind.CASTLE_ROOK,
                    piece_symbol=rook_piece.symbol(),
                    piece_type=chess.ROOK,
                    piece_color=moving_piece.color,
                    source_label=chess.square_name(rook_from),
                    target_label=chess.square_name(rook_to),
                    pick_xyz=self.geometry.square_xyz(rook_from, chess.ROOK),
                    place_xyz=self.geometry.square_xyz(rook_to, chess.ROOK),
                    hover_z=hover_z,
                )
            )

        return plan


def _run_self_test() -> None:
    planner = ChessRobotPlanner()
    cases = [
        ("Normal move", chess.STARTING_FEN, "e2e4"),
        ("Capture", "rnbqkbnr/ppp1pppp/8/3p4/4P3/8/PPPP1PPP/RNBQKBNR w KQkq - 0 2", "e4d5"),
        ("En passant", "rnbqkbnr/ppp1p1pp/8/3pPp2/8/8/PPPP1PPP/RNBQKBNR w KQkq f6 0 3", "e5f6"),
        ("Kingside castling", "rnbqk2r/pppp1ppp/5n2/2b1p3/2B1P3/5N2/PPPP1PPP/RNBQK2R w KQkq - 4 4", "e1g1"),
        ("Capture + promotion", "4r2k/5P2/8/8/8/8/8/4K3 w - - 0 1", "f7e8q"),
    ]

    for title, fen, uci in cases:
        board = chess.Board(fen)
        move = chess.Move.from_uci(uci)
        plan = planner.plan_move(board, move)
        print(f"=== {title}: {plan.move_san} ({plan.move_uci}) ===")
        for idx, act in enumerate(plan.actions, start=1):
            r_pick = act.pick_xyz.radial_distance_xy()
            r_place = act.place_xyz.radial_distance_xy()
            assert r_pick < 0.88 and r_place < 0.88, f"Out of M0609 reach: {r_pick:.3f}, {r_place:.3f}"
            print(
                f"  [{idx}] {act.kind.value:20s} {act.piece_symbol} "
                f"{act.source_label} {act.pick_xyz.as_tuple()} -> "
                f"{act.target_label} {act.place_xyz.as_tuple()} (hover_z={act.hover_z})"
            )


if __name__ == "__main__":
    _run_self_test()
