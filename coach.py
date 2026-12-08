from dataclasses import dataclass, field
import math

import chess
import chess.engine


_PIECE_VALUES = {
    chess.PAWN: 1,
    chess.KNIGHT: 3,
    chess.BISHOP: 3,
    chess.ROOK: 5,
    chess.QUEEN: 9,
    chess.KING: 0,
}

_PIECE_NAMES = {
    chess.PAWN: "폰",
    chess.KNIGHT: "나이트",
    chess.BISHOP: "비숍",
    chess.ROOK: "룩",
    chess.QUEEN: "퀸",
    chess.KING: "킹",
}

_CENTER_SQUARES = {chess.D4, chess.E4, chess.D5, chess.E5}


@dataclass(slots=True)
class MoveReview:
    category: str
    symbol: str
    color: str
    played_move: str
    best_move: str
    loss_cp: int
    win_loss: float
    message: str
    best_move_uci: str
    before_fen: str
    after_fen: str
    best_line_uci: list[str]
    refutation_line_uci: list[str] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)
    visual_arrows: list[tuple[int, int, str]] = field(default_factory=list)
    visual_marks: dict[int, str] = field(default_factory=dict)


def score_to_win_prob(cp: int) -> float:
    """센티폰 점수를 승률(0.0 ~ 100.0%)로 변환합니다 (Lichess/Chess.com 로지스틱 곡선)."""
    clamped = max(-10000, min(10000, cp))
    return 100.0 / (1.0 + math.exp(-0.00368208 * clamped))


def compute_accuracy(reviews: list[MoveReview]) -> float:
    """평가된 수들의 승률 손실을 바탕으로 대국 정확도(0.0 ~ 100.0%)를 계산합니다."""
    if not reviews:
        return 100.0
    total = 0.0
    for rev in reviews:
        acc = 103.1668 * math.exp(-0.04354 * max(0.0, rev.win_loss)) - 3.1669
        total += max(0.0, min(100.0, acc))
    return total / len(reviews)


def _material_balance(board: chess.Board, color: chess.Color) -> int:
    total = 0
    for piece_type, value in _PIECE_VALUES.items():
        if value == 0:
            continue
        total += len(board.pieces(piece_type, color)) * value
        total -= len(board.pieces(piece_type, not color)) * value
    return total


def _is_hanging(board: chess.Board, square: int, owner: chess.Color) -> bool:
    """해당 칸의 기물이 공짜이거나 더 낮은 가치의 기물에 공격받고 있는지 확인합니다."""
    piece = board.piece_at(square)
    if piece is None or piece.color != owner:
        return False
    val = _PIECE_VALUES[piece.piece_type]
    if val == 0:
        return False

    opponent = not owner
    attackers = board.attackers(opponent, square)
    if not attackers:
        return False

    defended = board.is_attacked_by(owner, square)
    if not defended:
        return True

    min_attacker_val = min(
        _PIECE_VALUES[board.piece_at(sq).piece_type]
        for sq in attackers
        if board.piece_at(sq) is not None
    )
    return min_attacker_val < val


def _detect_fork_targets(
    board_after: chess.Board, move: chess.Move, player_color: chess.Color
) -> list[int]:
    """이동한 기물이 상대의 주요 기물 2개 이상을 동시에 공격(포크)하는지 탐지합니다."""
    moved = board_after.piece_at(move.to_square)
    if moved is None or moved.color != player_color:
        return []

    moved_val = _PIECE_VALUES[moved.piece_type]
    opponent = not player_color
    targets: list[int] = []

    for sq in board_after.attacks(move.to_square):
        victim = board_after.piece_at(sq)
        if victim is None or victim.color != opponent:
            continue
        v_val = _PIECE_VALUES[victim.piece_type]
        is_king = victim.piece_type == chess.KING
        if is_king or v_val > moved_val or (
            v_val >= 3 and not board_after.is_attacked_by(opponent, sq)
        ):
            targets.append(sq)

    return targets if len(targets) >= 2 else []


def _detect_pins(
    board_after: chess.Board, move: chess.Move, player_color: chess.Color
) -> list[tuple[int, int]]:
    """이동한 슬라이딩 기물(비숍/룩/퀸)이 상대 기물을 킹 앞에 핀했는지 탐지합니다."""
    moved = board_after.piece_at(move.to_square)
    if moved is None or moved.piece_type not in (
        chess.BISHOP,
        chess.ROOK,
        chess.QUEEN,
    ):
        return []

    opponent = not player_color
    opp_king = board_after.king(opponent)
    if opp_king is None:
        return []

    pins: list[tuple[int, int]] = []
    for sq in board_after.attacks(move.to_square):
        victim = board_after.piece_at(sq)
        if victim is None or victim.color != opponent:
            continue
        if victim.piece_type == chess.KING:
            continue
        if board_after.is_pinned(opponent, sq):
            # 이동한 기물이 실제로 이 핀 라인 위에 있는지 확인
            between = chess.SquareSet.between(move.to_square, opp_king)
            if sq in between:
                pins.append((sq, opp_king))
    return pins


def _find_saved_piece(
    board_before: chess.Board,
    board_after: chess.Board,
    move: chess.Move,
    player_color: chess.Color,
) -> tuple[str, int] | None:
    """직전까지 위험했던 내 기물(나이트 이상)을 피하거나 방어해 구출했는지 확인합니다."""
    # 1) 위험하던 기물을 직접 안전한 칸으로 이동
    moved_piece = board_before.piece_at(move.from_square)
    if (
        moved_piece is not None
        and _PIECE_VALUES[moved_piece.piece_type] >= 3
        and _is_hanging(board_before, move.from_square, player_color)
        and not _is_hanging(board_after, move.to_square, player_color)
    ):
        return (
            f"위험에 처한 {_PIECE_NAMES[moved_piece.piece_type]}을(를) 안전한 칸으로 피신시켰습니다.",
            move.to_square,
        )

    # 2) 다른 위험 기물을 방어하거나 공격자를 차단/제거
    for sq in chess.SQUARES:
        if sq == move.from_square or sq == move.to_square:
            continue
        p_before = board_before.piece_at(sq)
        p_after = board_after.piece_at(sq)
        if (
            p_before is not None
            and p_after is not None
            and p_before.color == player_color
            and _PIECE_VALUES[p_before.piece_type] >= 3
            and _is_hanging(board_before, sq, player_color)
            and not _is_hanging(board_after, sq, player_color)
        ):
            return (
                f"{chess.square_name(sq)}의 {_PIECE_NAMES[p_before.piece_type]}을(를) 안전하게 방어했습니다.",
                sq,
            )

    return None


def _explain_good_move(
    board_before: chess.Board,
    board_after: chess.Board,
    move: chess.Move,
    player_color: chess.Color,
    after_mate: int | None,
    is_sacrifice: bool,
) -> tuple[list[str], list[tuple[int, int, str]], dict[int, str]]:
    """좋은 수의 전술적·전략적 이유와 보드 시각화 화살표/강조를 생성합니다."""
    reasons: list[str] = []
    arrows: list[tuple[int, int, str]] = []
    marks: dict[int, str] = {}

    moved_piece = board_before.piece_at(move.from_square)
    captured_piece = board_before.piece_at(move.to_square)
    opponent = not player_color

    # 1. 강제 메이트
    if after_mate is not None and after_mate > 0:
        reasons.append(f"상대 킹에 대한 강제 메이트(M{after_mate}) 수순입니다.")
        opp_king = board_after.king(opponent)
        if opp_king is not None:
            arrows.append((move.to_square, opp_king, "#1baca6"))
            marks[opp_king] = "#1baca6"

    # 2. 기물 희생
    if is_sacrifice:
        reasons.append("기물을 과감히 희생하고도 강력한 전술적 보상을 얻었습니다.")

    # 3. 포크 (양걸이)
    fork_targets = _detect_fork_targets(board_after, move, player_color)
    if fork_targets:
        names = ", ".join(
            f"{chess.square_name(sq)} {_PIECE_NAMES[board_after.piece_at(sq).piece_type]}"
            for sq in fork_targets[:3]
            if board_after.piece_at(sq) is not None
        )
        reasons.append(f"포크(양걸이)로 {names}을(를) 동시에 위협합니다.")
        for sq in fork_targets:
            arrows.append((move.to_square, sq, "#1baca6"))
            marks[sq] = "#1baca6"

    # 4. 핀 (고정)
    pins = _detect_pins(board_after, move, player_color)
    if pins:
        pinned_sq, king_sq = pins[0]
        pinned_piece = board_after.piece_at(pinned_sq)
        if pinned_piece is not None:
            reasons.append(
                f"{chess.square_name(pinned_sq)}의 {_PIECE_NAMES[pinned_piece.piece_type]}을(를) 상대 킹 앞에 핀(고정)했습니다."
            )
            arrows.append((move.to_square, king_sq, "#3288dd"))
            marks[pinned_sq] = "#3288dd"

    # 5. 기물 포획 이득
    if captured_piece is not None and moved_piece is not None:
        cap_val = _PIECE_VALUES[captured_piece.piece_type]
        mov_val = _PIECE_VALUES[moved_piece.piece_type]
        if not board_before.is_attacked_by(opponent, move.to_square):
            reasons.append(
                f"방어 없는 상대 {_PIECE_NAMES[captured_piece.piece_type]}을(를) 공짜로 잡았습니다."
            )
        elif cap_val > mov_val:
            reasons.append(
                f"더 가치 높은 상대 {_PIECE_NAMES[captured_piece.piece_type]}을(를) 잡아 기물 이득을 챙겼습니다."
            )

    # 6. 위험 기물 구출 / 방어
    saved = _find_saved_piece(board_before, board_after, move, player_color)
    if saved is not None:
        save_msg, save_sq = saved
        reasons.append(save_msg)
        if save_sq != move.to_square:
            arrows.append((move.to_square, save_sq, "#3288dd"))
        marks[save_sq] = "#3288dd"

    # 7. 체크
    if board_after.is_check() and not (
        after_mate is not None and after_mate > 0
    ):
        reasons.append("상대 킹에 체크를 걸어 주도권을 가져왔습니다.")

    # 8. 캐슬링
    if board_before.is_castling(move):
        reasons.append("캐슬링으로 킹의 안전을 확보하고 룩을 중앙으로 연결했습니다.")

    # 9. 전략적 이유 (전술 이유가 적을 때 보강)
    if len(reasons) < 2 and moved_piece is not None:
        home_rank = 0 if player_color == chess.WHITE else 7
        if (
            board_before.fullmove_number <= 12
            and moved_piece.piece_type in (chess.KNIGHT, chess.BISHOP)
            and chess.square_rank(move.from_square) == home_rank
        ):
            reasons.append(
                f"{_PIECE_NAMES[moved_piece.piece_type]}을(를) 활발한 칸으로 전개해 기물 활동성을 높였습니다."
            )
        elif move.to_square in _CENTER_SQUARES:
            reasons.append("체스판 중앙(d4/e4/d5/e5)을 직접 장악했습니다.")
        elif moved_piece.piece_type == chess.ROOK:
            target_file = chess.square_file(move.to_square)
            has_friendly_pawn = any(
                chess.square_file(sq) == target_file
                for sq in board_after.pieces(chess.PAWN, player_color)
            )
            if not has_friendly_pawn:
                reasons.append("룩을 폰이 없는 열린 파일에 배치해 공격력을 높였습니다.")

    return reasons[:3], arrows, marks


def _explain_bad_move(
    board_before: chess.Board,
    board_after: chess.Board,
    move: chess.Move,
    best_move: chess.Move,
    player_color: chess.Color,
    before_mate: int | None,
    after_mate: int | None,
    refutation_pv: list[chess.Move],
) -> tuple[list[str], list[tuple[int, int, str]], dict[int, str]]:
    """나쁜 수의 원인과 놓친 최선수/위협 시각화를 생성합니다."""
    reasons: list[str] = []
    arrows: list[tuple[int, int, str]] = []
    marks: dict[int, str] = {}

    # 놓친 최선수는 항상 초록 화살표로 표시
    arrows.append((best_move.from_square, best_move.to_square, "#33aa55"))

    # 1. 메이트 놓침 / 메이트 허용
    if before_mate is not None and before_mate > 0 and not (
        after_mate is not None and after_mate > 0
    ):
        reasons.append(
            f"최선수 {board_before.san(best_move)}로 강제 메이트(M{before_mate})를 낼 기회를 놓쳤습니다."
        )
    if after_mate is not None and after_mate < 0:
        reasons.append(
            f"이 수로 인해 상대에게 강제 메이트(M{abs(after_mate)})를 허용했습니다."
        )

    # 2. 상대의 즉각적인 반격(refutation_pv[0]) 분석
    if refutation_pv:
        reply = refutation_pv[0]
        if reply in board_after.legal_moves:
            arrows.append((reply.from_square, reply.to_square, "#e04444"))
            victim = board_after.piece_at(reply.to_square)
            after_reply = board_after.copy(stack=False)
            after_reply.push(reply)

            if victim is not None and victim.color == player_color:
                marks[reply.to_square] = "#ca3431"
                reasons.append(
                    f"상대가 {board_after.san(reply)}로 {chess.square_name(reply.to_square)}의 {_PIECE_NAMES[victim.piece_type]}을(를) 잡을 수 있게 됩니다."
                )
            elif after_reply.is_check():
                opp_fork = _detect_fork_targets(
                    after_reply, reply, not player_color
                )
                if opp_fork:
                    reasons.append(
                        f"상대에게 {board_after.san(reply)} 체크 포크를 허용합니다."
                    )
                    for sq in opp_fork:
                        marks[sq] = "#ca3431"
                else:
                    reasons.append(
                        f"상대의 {board_after.san(reply)} 체크 반격을 허용해 주도권을 잃습니다."
                    )
            else:
                opp_fork = _detect_fork_targets(
                    after_reply, reply, not player_color
                )
                if opp_fork:
                    reasons.append(
                        f"상대에게 {board_after.san(reply)} 포크(양걸이)를 허용합니다."
                    )
                    for sq in opp_fork:
                        marks[sq] = "#ca3431"

    # 3. 둔 기물 자체가 공짜 칸으로 들어간 경우
    moved_after = board_after.piece_at(move.to_square)
    if (
        moved_after is not None
        and _PIECE_VALUES[moved_after.piece_type] >= 3
        and _is_hanging(board_after, move.to_square, player_color)
        and move.to_square not in marks
    ):
        marks[move.to_square] = "#ca3431"
        reasons.append(
            f"{chess.square_name(move.to_square)}로 이동한 {_PIECE_NAMES[moved_after.piece_type]}이(가) 방어 없이 노출됩니다."
        )

    # 4. 최선수가 어떤 좋은 수였는지 비교 안내
    if len(reasons) < 2:
        best_cap = board_before.piece_at(best_move.to_square)
        best_after = board_before.copy(stack=False)
        best_after.push(best_move)
        if best_cap is not None and not board_before.is_attacked_by(
            not player_color, best_move.to_square
        ):
            reasons.append(
                f"대신 {board_before.san(best_move)}로 공짜 {_PIECE_NAMES[best_cap.piece_type]}을(를) 잡을 수 있었습니다."
            )
        elif _detect_fork_targets(best_after, best_move, player_color):
            reasons.append(
                f"대신 {board_before.san(best_move)}로 포크(양걸이)를 걸 수 있었습니다."
            )
        elif best_after.is_check():
            reasons.append(
                f"대신 {board_before.san(best_move)} 체크로 공격 주도권을 잡는 것이 좋았습니다."
            )

    return reasons[:3], arrows, marks


def _is_material_sacrifice(
    board_before: chess.Board,
    move: chess.Move,
    player_color: chess.Color,
    follow_up_pv: list[chess.Move],
) -> bool:
    """기물 희생 여부를 판별합니다."""
    moved_piece = board_before.piece_at(move.from_square)
    if moved_piece is None:
        return False

    moved_val = _PIECE_VALUES[moved_piece.piece_type]
    captured_piece = board_before.piece_at(move.to_square)
    captured_val = (
        _PIECE_VALUES[captured_piece.piece_type]
        if captured_piece is not None
        else (1 if board_before.is_en_passant(move) else 0)
    )

    after_board = board_before.copy(stack=False)
    after_board.push(move)

    opponent = not player_color

    if moved_val >= 3 and captured_val < moved_val:
        attackers = after_board.attackers(opponent, move.to_square)
        if attackers:
            defended = after_board.is_attacked_by(player_color, move.to_square)
            min_attacker_val = min(
                _PIECE_VALUES[after_board.piece_at(sq).piece_type]
                for sq in attackers
                if after_board.piece_at(sq) is not None
            )
            if not defended or min_attacker_val < moved_val:
                if follow_up_pv:
                    sim = after_board.copy(stack=False)
                    before_mat = _material_balance(board_before, player_color)
                    min_mat = before_mat
                    for ply in follow_up_pv[:4]:
                        if ply not in sim.legal_moves:
                            break
                        sim.push(ply)
                        min_mat = min(
                            min_mat, _material_balance(sim, player_color)
                        )
                    if min_mat <= before_mat - 2:
                        return True
                elif not defended:
                    return True

    if follow_up_pv:
        before_mat = _material_balance(board_before, player_color)
        sim = after_board.copy(stack=False)
        for idx, ply in enumerate(follow_up_pv[:4]):
            if ply not in sim.legal_moves:
                break
            sim.push(ply)
            if idx % 2 == 0:
                if _material_balance(sim, player_color) <= before_mat - 2:
                    return True

    return False


def _classify_move(
    *,
    is_best: bool,
    before_win: float,
    after_win: float,
    win_loss: float,
    gap_to_second: float | None,
    is_sacrifice: bool,
    before_mate: int | None,
) -> tuple[str, str, str, str]:
    if (
        (is_best or win_loss <= 2.0)
        and is_sacrifice
        and before_win < 85.0
        and after_win >= 45.0
        and (gap_to_second is not None and gap_to_second >= 8.0)
    ):
        return (
            "탁월한 수",
            "!!",
            "#1baca6",
            "기물을 희생하면서도 형세를 이끄는 놀라운 한 수랍니다!",
        )

    if (
        (is_best or win_loss <= 1.5)
        and gap_to_second is not None
        and gap_to_second >= 15.0
        and (before_win - gap_to_second) < 82.0
    ):
        return (
            "결정적 한 수",
            "!",
            "#5c8bb0",
            "다른 수를 뒀다면 크게 불리해졌을 유일한 명수랍니다!",
        )

    if is_best or win_loss <= 1.0:
        return (
            "최선의 수",
            "★",
            "#81b64c",
            "엔진이 선택한 최선의 수랍니다!",
        )

    if win_loss <= 2.5:
        return (
            "훌륭한 수",
            "✓",
            "#81b64c",
            "거의 최선의 수와 같은 결과랍니다.",
        )

    if win_loss <= 5.5:
        return (
            "좋은 수",
            "✓",
            "#96bc4b",
            "형세를 잘 유지한 수랍니다.",
        )

    had_winning_chance = before_win >= 75.0 or (
        before_mate is not None and before_mate > 0
    )
    if had_winning_chance and win_loss >= 15.0 and after_win >= 45.0:
        return (
            "놓친 기회",
            "×",
            "#ff7769",
            "승기를 굳힐 수 있는 결정적인 기회를 놓쳤답니다!",
        )

    if win_loss <= 10.0:
        return (
            "부정확한 수",
            "?!",
            "#f0c15c",
            "조금 더 좋은 선택이 있었답니다.",
        )

    if win_loss <= 20.0:
        return (
            "실수",
            "?",
            "#e6912c",
            "형세가 상당히 나빠졌답니다.",
        )

    return (
        "블런더",
        "??",
        "#ca3431",
        "승률이 크게 떨어지는 치명적인 실수랍니다!",
    )


class ChessCoach:
    def __init__(self, engine, analysis_time: float = 0.25):
        self.engine = engine
        self.analysis_limit = chess.engine.Limit(time=analysis_time)

    def _analyse_multipv(
        self, board: chess.Board, multipv: int = 2
    ) -> list[dict]:
        legal_count = board.legal_moves.count()
        k = max(1, min(multipv, legal_count))
        result = self.engine.analyse(board, self.analysis_limit, multipv=k)
        return result if isinstance(result, list) else [result]

    def get_score(self, board: chess.Board, color: chess.Color):
        """현재 위치를 특정 진영의 관점에서 평가"""
        info = self.engine.analyse(board, self.analysis_limit)
        pov = info["score"].pov(color)
        score = pov.score(mate_score=100000)
        return score, pov.mate(), info

    def review_move(
        self,
        board: chess.Board,
        move: chess.Move,
        is_book: bool = False,
        opening_name: str | None = None,
    ) -> MoveReview:
        """
        수를 두기 전의 board를 전달받아 승률(Win%) 기반 평가 + 전술/전략 해설을 반환합니다.
        원본 board는 변경하지 않습니다.
        """
        if move not in board.legal_moves:
            raise ValueError("합법적이지 않은 수입니다.")

        player_color = board.turn
        played_san = board.san(move)
        before_fen = board.fen()

        next_board = board.copy(stack=False)
        next_board.push(move)
        after_fen = next_board.fen()

        if is_book:
            opening_desc = (
                f"{opening_name} 정석 오프닝 수순입니다."
                if opening_name
                else "잘 알려진 정석 오프닝 수순입니다."
            )
            return MoveReview(
                category="이론수",
                symbol="📖",
                color="#a88865",
                played_move=played_san,
                best_move=played_san,
                loss_cp=0,
                win_loss=0.0,
                message=opening_desc,
                best_move_uci=move.uci(),
                before_fen=before_fen,
                after_fen=after_fen,
                best_line_uci=[move.uci()],
                refutation_line_uci=[],
                reasons=[opening_desc],
            )

        # 1. 수를 두기 전 MultiPV=2 분석
        before_infos = self._analyse_multipv(board, multipv=2)
        best_info = before_infos[0]
        before_pv = best_info.get("pv", [])
        if not before_pv:
            raise RuntimeError("엔진이 최선의 수를 반환하지 않았습니다.")

        best_pov = best_info["score"].pov(player_color)
        before_score = best_pov.score(mate_score=100000)
        before_mate = best_pov.mate()
        before_win = score_to_win_prob(before_score)

        gap_to_second: float | None = None
        if len(before_infos) >= 2:
            second_score = (
                before_infos[1]["score"]
                .pov(player_color)
                .score(mate_score=100000)
            )
            second_win = score_to_win_prob(second_score)
            gap_to_second = max(0.0, before_win - second_win)

        best_move = before_pv[0]
        best_san = board.san(best_move)
        best_move_uci = best_move.uci()
        best_line_uci = [pv_move.uci() for pv_move in before_pv[:6]]

        # 최선의 수를 그대로 둔 경우 2차 엔진 분석 생략
        if move == best_move:
            is_sacrifice = _is_material_sacrifice(
                board, move, player_color, before_pv[1:]
            )
            category, symbol, color, message = _classify_move(
                is_best=True,
                before_win=before_win,
                after_win=before_win,
                win_loss=0.0,
                gap_to_second=gap_to_second,
                is_sacrifice=is_sacrifice,
                before_mate=before_mate,
            )
            reasons, v_arrows, v_marks = _explain_good_move(
                board, next_board, move, player_color, before_mate, is_sacrifice
            )
            if reasons:
                message += "\n" + "\n".join(f"• {r}" for r in reasons)

            return MoveReview(
                category=category,
                symbol=symbol,
                color=color,
                played_move=played_san,
                best_move=best_san,
                loss_cp=0,
                win_loss=0.0,
                message=message,
                best_move_uci=best_move_uci,
                before_fen=before_fen,
                after_fen=after_fen,
                best_line_uci=best_line_uci,
                refutation_line_uci=[m.uci() for m in before_pv[1:7]],
                reasons=reasons,
                visual_arrows=v_arrows,
                visual_marks=v_marks,
            )

        # 2. 실제 수를 둔 뒤 분석
        after_score, after_mate, after_info = self.get_score(
            next_board, player_color
        )
        after_win = score_to_win_prob(after_score)
        after_pv = after_info.get("pv", [])
        refutation_line_uci = [m.uci() for m in after_pv[:6]]

        # 3. 평가 손실 계산 (센티폰 + 승률 손실)
        loss_cp = max(0, before_score - after_score)
        win_loss = max(0.0, before_win - after_win)

        is_sacrifice = (
            _is_material_sacrifice(board, move, player_color, after_pv)
            if win_loss <= 2.0
            else False
        )

        # 4. 수 분류
        category, symbol, color, message = _classify_move(
            is_best=False,
            before_win=before_win,
            after_win=after_win,
            win_loss=win_loss,
            gap_to_second=gap_to_second,
            is_sacrifice=is_sacrifice,
            before_mate=before_mate,
        )

        # 5. 좋은 수 / 나쁜 수에 따른 이유 및 보드 시각화 생성
        if win_loss <= 5.5 and symbol not in ("×", "?!", "?", "??"):
            reasons, v_arrows, v_marks = _explain_good_move(
                board, next_board, move, player_color, after_mate, is_sacrifice
            )
        else:
            reasons, v_arrows, v_marks = _explain_bad_move(
                board,
                next_board,
                move,
                best_move,
                player_color,
                before_mate,
                after_mate,
                after_pv,
            )

        if reasons:
            message += "\n" + "\n".join(f"• {r}" for r in reasons)

        return MoveReview(
            category=category,
            symbol=symbol,
            color=color,
            played_move=played_san,
            best_move=best_san,
            loss_cp=loss_cp,
            win_loss=win_loss,
            message=message,
            best_move_uci=best_move_uci,
            before_fen=before_fen,
            after_fen=after_fen,
            best_line_uci=best_line_uci,
            refutation_line_uci=refutation_line_uci,
            reasons=reasons,
            visual_arrows=v_arrows,
            visual_marks=v_marks,
        )
