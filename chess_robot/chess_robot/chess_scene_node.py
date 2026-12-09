"""RViz2 3D chessboard & pieces MarkerArray publisher for Doosan M0609.

Publishes:
  - 64-square chessboard + wooden base + left/right graveyard mats
  - 32 chess pieces scaled by real Staunton heights (Pawn 4.5cm -> King 9.5cm)
  - Optional floating piece labels (P, N, B, R, Q, K)

Subscribes:
  - /chess/board_fen  (std_msgs/String): replace board state from FEN
  - /chess/apply_move (std_msgs/String): apply UCI move (e.g. "e2e4") or "reset"
"""

from __future__ import annotations

import chess
import rclpy
from rclpy.node import Node
from std_msgs.msg import ColorRGBA, String
from visualization_msgs.msg import Marker, MarkerArray

from chess_robot.planner import BoardGeometry, PIECE_HEIGHTS_M


PIECE_RADII_M: dict[chess.PieceType, float] = {
    chess.PAWN: 0.013,
    chess.ROOK: 0.016,
    chess.KNIGHT: 0.015,
    chess.BISHOP: 0.015,
    chess.QUEEN: 0.017,
    chess.KING: 0.018,
}


def _rgba(r: float, g: float, b: float, a: float = 1.0) -> ColorRGBA:
    msg = ColorRGBA()
    msg.r = float(r)
    msg.g = float(g)
    msg.b = float(b)
    msg.a = float(a)
    return msg


class ChessSceneNode(Node):
    def __init__(self) -> None:
        super().__init__("chess_scene_node")

        self.declare_parameter("frame_id", "world")
        self.declare_parameter("marker_topic", "/visualization_marker_array")
        self.declare_parameter("show_labels", True)

        self.frame_id: str = self.get_parameter("frame_id").get_parameter_value().string_value
        marker_topic: str = self.get_parameter("marker_topic").get_parameter_value().string_value
        self.show_labels: bool = self.get_parameter("show_labels").get_parameter_value().bool_value

        self.geometry = BoardGeometry()
        self.board = chess.Board()

        self.marker_pub = self.create_publisher(MarkerArray, marker_topic, 10)
        self.create_subscription(String, "/chess/board_fen", self._on_fen, 10)
        self.create_subscription(String, "/chess/apply_move", self._on_apply_move, 10)

        self.timer = self.create_timer(0.5, self.publish_scene)
        self.get_logger().info(
            f"ChessSceneNode started: publishing markers on '{marker_topic}' "
            f"(frame='{self.frame_id}', board center=({self.geometry.origin_x}, {self.geometry.origin_y}))"
        )

    def _on_fen(self, msg: String) -> None:
        fen = msg.data.strip()
        try:
            self.board = chess.Board(fen)
            self.get_logger().info(f"Updated board FEN: {fen}")
            self.publish_scene()
        except ValueError as exc:
            self.get_logger().warn(f"Invalid FEN ignored: {exc}")

    def _on_apply_move(self, msg: String) -> None:
        cmd = msg.data.strip()
        if cmd.lower() == "reset":
            self.board = chess.Board()
            self.get_logger().info("Board reset to starting position.")
            self.publish_scene()
            return

        try:
            move = chess.Move.from_uci(cmd)
            if move not in self.board.legal_moves:
                self.get_logger().warn(f"Illegal move ignored: {cmd}")
                return
            san = self.board.san(move)
            self.board.push(move)
            self.get_logger().info(f"Applied move: {san} ({cmd})")
            self.publish_scene()
        except ValueError as exc:
            self.get_logger().warn(f"Invalid move '{cmd}': {exc}")

    def _make_base_marker(self, ns: str, marker_id: int, marker_type: int) -> Marker:
        m = Marker()
        m.header.frame_id = self.frame_id
        m.header.stamp = self.get_clock().now().to_msg()
        m.ns = ns
        m.id = marker_id
        m.type = marker_type
        m.action = Marker.ADD
        m.pose.orientation.w = 1.0
        return m

    def _build_board_markers(self) -> list[Marker]:
        markers: list[Marker] = []
        g = self.geometry

        # Wooden base slab under the 64 squares
        base = self._make_base_marker("chess_board", 0, Marker.CUBE)
        board_span = 8.0 * g.square_size
        base.pose.position.x = g.origin_x
        base.pose.position.y = g.origin_y
        base.pose.position.z = g.board_z * 0.5
        base.scale.x = board_span + 0.04
        base.scale.y = board_span + 0.04
        base.scale.z = g.board_z
        base.color = _rgba(0.26, 0.18, 0.12, 1.0)
        markers.append(base)

        # 64 squares matching chess_gui.py colors (#eeeed2 / #769656)
        light_color = _rgba(0xEE / 255.0, 0xEE / 255.0, 0xD2 / 255.0, 1.0)
        dark_color = _rgba(0x76 / 255.0, 0x96 / 255.0, 0x56 / 255.0, 1.0)

        for sq in chess.SQUARES:
            x, y = g.square_xy(sq)
            file_idx = chess.square_file(sq)
            rank_idx = chess.square_rank(sq)
            is_light = (file_idx + rank_idx) % 2 == 1

            tile = self._make_base_marker("chess_board", 10 + sq, Marker.CUBE)
            tile.pose.position.x = x
            tile.pose.position.y = y
            tile.pose.position.z = g.board_z + 0.001
            tile.scale.x = g.square_size * 0.99
            tile.scale.y = g.square_size * 0.99
            tile.scale.z = 0.002
            tile.color = light_color if is_light else dark_color
            markers.append(tile)

        # Left (+Y, White captured) and Right (-Y, Black captured) graveyard mats
        for idx, side in enumerate((1.0, -1.0), start=1):
            mat = self._make_base_marker("chess_board", 90 + idx, Marker.CUBE)
            mat.pose.position.x = g.origin_x
            mat.pose.position.y = g.origin_y + side * (board_span * 0.5 + 0.09)
            mat.pose.position.z = g.board_z * 0.5
            mat.scale.x = board_span
            mat.scale.y = 0.12
            mat.scale.z = g.board_z * 0.9
            mat.color = _rgba(0.22, 0.24, 0.28, 0.75)
            markers.append(mat)

        return markers

    def _build_piece_markers(self) -> list[Marker]:
        markers: list[Marker] = []
        g = self.geometry

        white_color = _rgba(0.95, 0.94, 0.88, 1.0)
        black_color = _rgba(0.16, 0.17, 0.20, 1.0)
        label_white = _rgba(0.10, 0.10, 0.10, 0.95)
        label_black = _rgba(0.95, 0.95, 0.95, 0.95)

        for sq in chess.SQUARES:
            piece = self.board.piece_at(sq)
            piece_id = 100 + sq
            label_id = 200 + sq

            if piece is None:
                del_p = self._make_base_marker("chess_pieces", piece_id, Marker.CYLINDER)
                del_p.action = Marker.DELETE
                markers.append(del_p)

                del_l = self._make_base_marker("chess_labels", label_id, Marker.TEXT_VIEW_FACING)
                del_l.action = Marker.DELETE
                markers.append(del_l)
                continue

            x, y = g.square_xy(sq)
            height = PIECE_HEIGHTS_M[piece.piece_type]
            radius = PIECE_RADII_M[piece.piece_type]

            body = self._make_base_marker("chess_pieces", piece_id, Marker.CYLINDER)
            body.pose.position.x = x
            body.pose.position.y = y
            body.pose.position.z = g.board_z + 0.002 + height * 0.5
            body.scale.x = radius * 2.0
            body.scale.y = radius * 2.0
            body.scale.z = height
            body.color = white_color if piece.color == chess.WHITE else black_color
            markers.append(body)

            if self.show_labels:
                lbl = self._make_base_marker("chess_labels", label_id, Marker.TEXT_VIEW_FACING)
                lbl.pose.position.x = x
                lbl.pose.position.y = y
                lbl.pose.position.z = g.board_z + 0.002 + height + 0.018
                lbl.scale.z = 0.022
                lbl.text = piece.symbol().upper()
                lbl.color = label_white if piece.color == chess.WHITE else label_black
                markers.append(lbl)

        return markers

    def publish_scene(self) -> None:
        msg = MarkerArray()
        msg.markers.extend(self._build_board_markers())
        msg.markers.extend(self._build_piece_markers())
        self.marker_pub.publish(msg)


def main(args: list[str] | None = None) -> None:
    rclpy.init(args=args)
    node = ChessSceneNode()
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        node.destroy_node()
        rclpy.shutdown()


if __name__ == "__main__":
    main()
