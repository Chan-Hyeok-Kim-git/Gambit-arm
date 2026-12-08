import io
import math
import struct
import sys
import threading
import wave
from pathlib import Path

try:
    import winsound
except ImportError:
    winsound = None

import chess
import chess.engine
import chess.pgn

from PySide6.QtCore import (
    QByteArray,
    QPoint,
    QPointF,
    QRectF,
    QSize,
    Qt,
    QThread,
    QTimer,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QFont,
    QIcon,
    QPainter,
    QPen,
    QPixmap,
    QPolygonF,
)
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QStackedLayout,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from coach import ChessCoach, MoveReview, compute_accuracy, score_to_win_prob
from openings import detect_opening

BASE_DIR = Path(__file__).resolve().parent
ENGINE_DIR = BASE_DIR / "stockfish"
PIECE_DIR = BASE_DIR / "pieces"

BOARD_SIZE = 544
CELL_SIZE = 68

DARK_SQUARE_COLOR = "#769656"
LIGHT_SQUARE_COLOR = "#eeeed2"
SELECTED_SQUARE_COLOR = "#f6f669"
CHECK_SQUARE_COLOR = "#e66b6b"
LAST_MOVE_HIGHLIGHT = QColor(246, 246, 105, 95)

PIECE_VALUES = {
    chess.PAWN: 1,
    chess.KNIGHT: 3,
    chess.BISHOP: 3,
    chess.ROOK: 5,
    chess.QUEEN: 9,
    chess.KING: 100,
}

PIECE_NAMES = {
    chess.PAWN: "폰",
    chess.KNIGHT: "나이트",
    chess.BISHOP: "비숍",
    chess.ROOK: "룩",
    chess.QUEEN: "퀸",
    chess.KING: "킹",
}

_BUTTON_STYLE_CACHE: dict[str, str] = {}
_BADGE_STYLE_CACHE: dict[str, str] = {}
_PIECE_ICONS_CACHE: dict[str, QIcon] | None = None
_PIECE_PIXMAPS_CACHE: dict[str, QPixmap] | None = None
_EMPTY_ICON: QIcon | None = None


def find_engine_path() -> str:
    engines = sorted(ENGINE_DIR.glob("stockfish*.exe"))
    if not engines:
        raise FileNotFoundError(
            f"스톡피시 실행 파일을 찾을 수 없습니다: {ENGINE_DIR}"
        )
    return str(engines[0])


def _load_svg_pixmap(path: Path, size: int = 128) -> QPixmap:
    renderer = QSvgRenderer(QByteArray(path.read_bytes()))
    if renderer.isValid():
        pixmap = QPixmap(size, size)
        pixmap.fill(Qt.transparent)
        painter = QPainter(pixmap)
        renderer.render(painter, QRectF(0, 0, size, size))
        painter.end()
        return pixmap
    return QIcon(str(path)).pixmap(size, size)


def load_piece_assets() -> tuple[dict[str, QIcon], dict[str, QPixmap]]:
    """QApplication 생성 이후 기물 아이콘/픽스맵을 1회만 로드하고 캐시합니다."""
    global _PIECE_ICONS_CACHE, _PIECE_PIXMAPS_CACHE, _EMPTY_ICON
    if _PIECE_ICONS_CACHE is not None and _PIECE_PIXMAPS_CACHE is not None:
        return _PIECE_ICONS_CACHE, _PIECE_PIXMAPS_CACHE

    icons: dict[str, QIcon] = {}
    pixmaps: dict[str, QPixmap] = {}
    for side in ("w", "b"):
        for kind in ("K", "Q", "R", "B", "N", "P"):
            name = side + kind
            path = PIECE_DIR / f"{name}.svg"
            if not path.exists():
                raise FileNotFoundError(f"체스 기물 파일이 없습니다: {path}")
            pm = _load_svg_pixmap(path, size=128)
            pixmaps[name] = pm
            icons[name] = QIcon(pm)

    _PIECE_ICONS_CACHE = icons
    _PIECE_PIXMAPS_CACHE = pixmaps
    _EMPTY_ICON = QIcon()
    return icons, pixmaps


def get_button_style(color: str) -> str:
    style = _BUTTON_STYLE_CACHE.get(color)
    if style is None:
        style = (
            f"background-color: {color};"
            "color: black;"
            "border: none;"
        )
        _BUTTON_STYLE_CACHE[color] = style
    return style


def get_badge_style(color: str) -> str:
    style = _BADGE_STYLE_CACHE.get(color)
    if style is None:
        style = (
            f"background-color: {color};"
            "color: white;"
            "border-radius: 12px;"
            "font-weight: bold;"
        )
        _BADGE_STYLE_CACHE[color] = style
    return style


class SoundPlayer:
    """외부 오디오 파일 없이 체스 효과음(WAV)을 메모리에서 합성해 재생합니다."""

    SAMPLE_RATE = 22050

    def __init__(self) -> None:
        self.enabled = True
        self._sounds: dict[str, bytes] = {}
        if winsound is not None:
            self._sounds = {
                "move": self._build_wood_tap(freq=210.0, dur=0.055, vol=0.45),
                "capture": self._build_wood_tap(
                    freq=160.0, dur=0.075, vol=0.65, punch=True
                ),
                "castle": self._build_double_tap(),
                "check": self._build_chime([(660.0, 0.06), (880.0, 0.09)]),
                "game_over": self._build_chime(
                    [(523.25, 0.09), (659.25, 0.09), (783.99, 0.16)]
                ),
            }

    def _to_wav(self, samples: list[float]) -> bytes:
        buf = io.BytesIO()
        with wave.open(buf, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(self.SAMPLE_RATE)
            raw = bytearray()
            for s in samples:
                clamped = max(-1.0, min(1.0, s))
                raw += struct.pack("<h", int(clamped * 32767))
            wf.writeframes(bytes(raw))
        return buf.getvalue()

    def _build_wood_tap(
        self, freq: float, dur: float, vol: float, punch: bool = False
    ) -> bytes:
        n = int(self.SAMPLE_RATE * dur)
        samples: list[float] = []
        for i in range(n):
            t = i / self.SAMPLE_RATE
            env = math.exp(-t * (48.0 if not punch else 36.0))
            tone = (
                math.sin(2 * math.pi * freq * t) * 0.7
                + math.sin(2 * math.pi * (freq * 2.3) * t) * 0.3
            )
            if punch and t < 0.012:
                tone += math.sin(2 * math.pi * 920.0 * t) * 0.45
            samples.append(tone * env * vol)
        return self._to_wav(samples)

    def _build_double_tap(self) -> bytes:
        n1 = int(self.SAMPLE_RATE * 0.05)
        gap = int(self.SAMPLE_RATE * 0.03)
        n2 = int(self.SAMPLE_RATE * 0.055)
        samples: list[float] = []
        for idx, count in enumerate((n1, n2)):
            freq = 200.0 if idx == 0 else 255.0
            for i in range(count):
                t = i / self.SAMPLE_RATE
                env = math.exp(-t * 50.0)
                samples.append(math.sin(2 * math.pi * freq * t) * env * 0.45)
            if idx == 0:
                samples.extend([0.0] * gap)
        return self._to_wav(samples)

    def _build_chime(self, notes: list[tuple[float, float]]) -> bytes:
        samples: list[float] = []
        for freq, dur in notes:
            n = int(self.SAMPLE_RATE * dur)
            for i in range(n):
                t = i / self.SAMPLE_RATE
                env = math.exp(-t * 16.0)
                val = (
                    math.sin(2 * math.pi * freq * t) * 0.75
                    + math.sin(2 * math.pi * (freq * 2) * t) * 0.25
                )
                samples.append(val * env * 0.32)
        return self._to_wav(samples)

    def play(self, name: str) -> None:
        if not self.enabled or winsound is None:
            return
        data = self._sounds.get(name)
        if not data:
            return
        try:
            winsound.PlaySound(
                data, winsound.SND_MEMORY | winsound.SND_ASYNC
            )
        except RuntimeError:
            pass


class PromotionDialog(QDialog):
    """폰 승격 시 퀸/룩/비숍/나이트 중 선택하는 다이얼로그."""

    def __init__(
        self,
        color: chess.Color,
        piece_icons: dict[str, QIcon],
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.setWindowTitle("프로모션 선택")
        self.setModal(True)
        self.chosen_piece: int | None = None

        layout = QHBoxLayout(self)
        layout.setSpacing(8)
        layout.setContentsMargins(12, 12, 12, 12)

        prefix = "w" if color == chess.WHITE else "b"
        choices = [
            (chess.QUEEN, "Q", "퀸"),
            (chess.ROOK, "R", "룩"),
            (chess.BISHOP, "B", "비숍"),
            (chess.KNIGHT, "N", "나이트"),
        ]

        for piece_type, code, tooltip in choices:
            btn = QPushButton()
            btn.setIcon(piece_icons[prefix + code])
            btn.setIconSize(QSize(56, 56))
            btn.setFixedSize(68, 68)
            btn.setToolTip(tooltip)
            btn.clicked.connect(
                lambda checked=False, p=piece_type: self._select(p)
            )
            layout.addWidget(btn)

    def _select(self, piece_type: int) -> None:
        self.chosen_piece = piece_type
        self.accept()


class CapturedMaterialBar(QWidget):
    """보드 위/아래에 잡은 기물 미니 아이콘과 기물 점수 차이(+N)를 표시합니다."""

    _INITIAL_COUNTS = {
        chess.QUEEN: 1,
        chess.ROOK: 2,
        chess.BISHOP: 2,
        chess.KNIGHT: 2,
        chess.PAWN: 8,
    }
    _ORDER = (
        (chess.QUEEN, "Q"),
        (chess.ROOK, "R"),
        (chess.BISHOP, "B"),
        (chess.KNIGHT, "N"),
        (chess.PAWN, "P"),
    )

    def __init__(self, piece_pixmaps: dict[str, QPixmap], parent=None):
        super().__init__(parent)
        self.piece_pixmaps = piece_pixmaps
        self.setFixedHeight(28)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(4, 2, 4, 2)
        layout.setSpacing(2)

        self.name_label = QLabel("")
        self.name_label.setStyleSheet("font-weight: bold; color: #d8d8de;")
        layout.addWidget(self.name_label)

        self.icons_layout = QHBoxLayout()
        self.icons_layout.setContentsMargins(6, 0, 4, 0)
        self.icons_layout.setSpacing(1)
        layout.addLayout(self.icons_layout)

        self.adv_label = QLabel("")
        self.adv_label.setStyleSheet(
            "color: #b7e49c; font-weight: bold; padding-left: 4px;"
        )
        layout.addWidget(self.adv_label)
        layout.addStretch()

        self._last_signature: tuple | None = None

    def update_state(
        self,
        board: chess.Board,
        side: chess.Color,
        role_text: str,
    ) -> None:
        enemy = not side
        captured: list[str] = []
        enemy_prefix = "w" if enemy == chess.WHITE else "b"
        for ptype, code in self._ORDER:
            remaining = len(board.pieces(ptype, enemy))
            missing = max(0, self._INITIAL_COUNTS[ptype] - remaining)
            for _ in range(missing):
                captured.append(enemy_prefix + code)

        # 기물 가치 차이 계산
        my_mat = sum(
            len(board.pieces(pt, side)) * PIECE_VALUES[pt]
            for pt in self._INITIAL_COUNTS
        )
        opp_mat = sum(
            len(board.pieces(pt, enemy)) * PIECE_VALUES[pt]
            for pt in self._INITIAL_COUNTS
        )
        diff = my_mat - opp_mat

        sig = (role_text, tuple(captured), diff)
        if sig == self._last_signature:
            return
        self._last_signature = sig

        self.name_label.setText(role_text)

        while self.icons_layout.count():
            item = self.icons_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()

        for key in captured:
            lbl = QLabel()
            lbl.setPixmap(
                self.piece_pixmaps[key].scaled(
                    20, 20, Qt.KeepAspectRatio, Qt.SmoothTransformation
                )
            )
            lbl.setFixedSize(20, 20)
            self.icons_layout.addWidget(lbl)

        self.adv_label.setText(f"+{diff}" if diff > 0 else "")


class PgnLoadDialog(QDialog):
    """PGN 텍스트를 붙여넣거나 파일에서 불러오는 다이얼로그."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle("PGN 기보 불러오기")
        self.resize(500, 340)
        self.pgn_text: str = ""

        layout = QVBoxLayout(self)
        layout.addWidget(
            QLabel("체스닷컴·리체스 등에서 복사한 PGN을 붙여넣거나 파일을 선택하세요:")
        )

        self.editor = QPlainTextEdit()
        self.editor.setPlaceholderText("예: 1. e4 e5 2. Nf3 Nc6 3. Bc4 Bc5 ...")
        layout.addWidget(self.editor, 1)

        btn_row = QHBoxLayout()
        file_btn = QPushButton("파일에서 열기(.pgn)")
        file_btn.clicked.connect(self._open_file)
        btn_row.addWidget(file_btn)
        btn_row.addStretch()

        cancel_btn = QPushButton("취소")
        cancel_btn.clicked.connect(self.reject)
        btn_row.addWidget(cancel_btn)

        ok_btn = QPushButton("불러오기")
        ok_btn.clicked.connect(self._accept)
        btn_row.addWidget(ok_btn)
        layout.addLayout(btn_row)

    def _open_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "PGN 파일 선택", str(BASE_DIR), "PGN Files (*.pgn);;All Files (*)"
        )
        if not path:
            return
        try:
            self.editor.setPlainText(Path(path).read_text(encoding="utf-8-sig"))
        except Exception as e:
            QMessageBox.warning(self, "파일 읽기 오류", str(e))

    def _accept(self) -> None:
        text = self.editor.toPlainText().strip()
        if not text:
            QMessageBox.information(self, "안내", "PGN 내용을 입력해 주세요.")
            return
        self.pgn_text = text
        self.accept()


class SummaryDialog(QDialog):
    """대국 정확도와 등급별 통계 요약 다이얼로그."""

    def __init__(
        self,
        reviews: list[MoveReview],
        opening_name: str | None,
        result_text: str,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.setWindowTitle("대국 요약 리포트")
        self.resize(360, 400)

        layout = QVBoxLayout(self)
        layout.setSpacing(10)

        acc = compute_accuracy(reviews)
        title = QLabel(f"정확도: {acc:.1f}%" if reviews else "정확도: 평가된 수 없음")
        title.setAlignment(Qt.AlignCenter)
        title.setStyleSheet(
            "font-size: 22px; font-weight: bold; color: #81b64c; padding: 6px;"
        )
        layout.addWidget(title)

        sub_parts = []
        if result_text:
            sub_parts.append(f"상태: {result_text}")
        if opening_name:
            sub_parts.append(f"오프닝: {opening_name}")
        sub_parts.append(f"분석된 내 수: {len(reviews)}수")
        sub = QLabel("\n".join(sub_parts))
        sub.setAlignment(Qt.AlignCenter)
        sub.setStyleSheet("color: #c8c8d0;")
        layout.addWidget(sub)

        grades = [
            ("탁월한 수", "!!", "#1baca6"),
            ("결정적 한 수", "!", "#5c8bb0"),
            ("최선의 수", "★", "#81b64c"),
            ("훌륭한 수", "✓", "#81b64c"),
            ("좋은 수", "✓", "#96bc4b"),
            ("이론수", "📖", "#a88865"),
            ("부정확한 수", "?!", "#f0c15c"),
            ("놓친 기회", "×", "#ff7769"),
            ("실수", "?", "#e6912c"),
            ("블런더", "??", "#ca3431"),
        ]

        counts: dict[str, int] = {}
        for r in reviews:
            counts[r.category] = counts.get(r.category, 0) + 1

        grid = QGridLayout()
        grid.setSpacing(6)
        for row_idx, (cat, sym, color) in enumerate(grades):
            lbl_sym = QLabel(f"{sym}  {cat}")
            lbl_sym.setStyleSheet(f"color: {color}; font-weight: bold;")
            lbl_cnt = QLabel(f"{counts.get(cat, 0)}회")
            lbl_cnt.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            grid.addWidget(lbl_sym, row_idx, 0)
            grid.addWidget(lbl_cnt, row_idx, 1)
        layout.addLayout(grid)

        close_btn = QPushButton("닫기")
        close_btn.clicked.connect(self.accept)
        layout.addWidget(close_btn)


ENGINE_PATH = find_engine_path()


class EvalWorker(QThread):
    updated = Signal(str, int, str)

    def __init__(self, engine_path: str):
        super().__init__()
        self.engine_path = engine_path
        self.condition = threading.Condition()
        self.current_fen: str | None = None
        self.stopping = False

    def set_position(self, fen: str) -> None:
        with self.condition:
            if fen == self.current_fen:
                return
            self.current_fen = fen
            self.condition.notify_all()

    def stop(self) -> None:
        with self.condition:
            self.stopping = True
            self.condition.notify_all()

    def run(self) -> None:
        engine = None
        last_analyzed_fen: str | None = None
        eval_limit = chess.engine.Limit(time=0.35)

        try:
            engine = chess.engine.SimpleEngine.popen_uci(self.engine_path)
            engine.configure({"Threads": 1, "Hash": 32})

            while True:
                with self.condition:
                    while (
                        self.current_fen is None
                        or self.current_fen == last_analyzed_fen
                    ) and not self.stopping:
                        self.condition.wait()

                    if self.stopping:
                        break

                    fen = self.current_fen

                board = chess.Board(fen)
                info = engine.analyse(board, eval_limit)
                last_analyzed_fen = fen

                score = info["score"].white()
                mate = score.mate()

                if mate is not None:
                    percent = 100 if mate > 0 else 0
                    label = f"M{mate:+d}"
                else:
                    cp = score.score()
                    percent = round(score_to_win_prob(cp))
                    label = f"{cp / 100:+.2f}"

                with self.condition:
                    if self.stopping:
                        break
                    if fen != self.current_fen:
                        continue

                self.updated.emit(fen, percent, label)

        except Exception as e:
            print("실시간 분석 오류:", e)

        finally:
            if engine is not None:
                engine.quit()


class PersistentEngineWorker(QThread):
    """코치 또는 봇 엔진을 상주시켜 매 수마다 프로세스를 재생성하는 오버헤드를 제거합니다."""

    completed = Signal(str, int, object)
    failed = Signal(str, int, str)

    def __init__(self, engine_path: str, mode: str):
        super().__init__()
        self.engine_path = engine_path
        self.mode = mode
        self.condition = threading.Condition()
        self.pending_task: tuple[
            str,
            int,
            str | None,
            tuple[str, int] | None,
            int | None,
            bool,
            str | None,
        ] | None = None
        self.stopping = False

    def submit(
        self,
        fen: str,
        generation: int,
        move_uci: str | None = None,
        elo: tuple[str, int] | None = None,
        ply_index: int | None = None,
        is_book: bool = False,
        opening_name: str | None = None,
    ) -> None:
        with self.condition:
            self.pending_task = (
                fen,
                generation,
                move_uci,
                elo,
                ply_index,
                is_book,
                opening_name,
            )
            self.condition.notify_all()

    def stop(self) -> None:
        with self.condition:
            self.stopping = True
            self.condition.notify_all()

    def run(self) -> None:
        engine = None
        coach = None
        last_elo = None
        bot_limit = chess.engine.Limit(time=0.3)

        try:
            engine = chess.engine.SimpleEngine.popen_uci(self.engine_path)
            engine.configure({"Threads": 1, "Hash": 32})

            if self.mode == "coach":
                engine.configure({"UCI_LimitStrength": False})
                coach = ChessCoach(engine, analysis_time=0.55)

            while True:
                with self.condition:
                    while self.pending_task is None and not self.stopping:
                        self.condition.wait()

                    if self.stopping:
                        break

                    (
                        fen,
                        generation,
                        move_uci,
                        elo,
                        ply_index,
                        is_book,
                        opening_name,
                    ) = self.pending_task
                    self.pending_task = None

                try:
                    board = chess.Board(fen)

                    if self.mode == "coach":
                        move = chess.Move.from_uci(move_uci)
                        review = coach.review_move(
                            board,
                            move,
                            is_book=is_book,
                            opening_name=opening_name,
                        )
                        result = (ply_index, move.to_square, review)

                    elif self.mode == "bot":
                        if elo != last_elo:
                            kind, value = elo
                            if kind == "skill":
                                engine.configure(
                                    {
                                        "UCI_LimitStrength": False,
                                        "Skill Level": value,
                                    }
                                )
                            else:
                                engine.configure(
                                    {
                                        "UCI_LimitStrength": True,
                                        "UCI_Elo": value,
                                    }
                                )
                            last_elo = elo

                        result = engine.play(board, bot_limit).move

                    else:
                        raise ValueError(f"알 수 없는 작업: {self.mode}")

                    with self.condition:
                        if self.stopping or self.pending_task is not None:
                            continue

                    self.completed.emit(self.mode, generation, result)

                except Exception as e:
                    self.failed.emit(self.mode, generation, str(e))

        except Exception as e:
            self.failed.emit(self.mode, -1, str(e))

        finally:
            if engine is not None:
                engine.quit()


class ChessSquareButton(QPushButton):
    def __init__(self, row: int, col: int, owner: "ChessWindow"):
        super().__init__()
        self.row = row
        self.col = col
        self.owner = owner

        self.base_color = (
            LIGHT_SQUARE_COLOR if (row + col) % 2 == 0 else DARK_SQUARE_COLOR
        )

        # 변경된 칸만 다시 그리기 위한 캐시 상태
        self.last_piece_key: str | None = "__init__"
        self.last_bg_color: str | None = None
        self.last_badge_state: tuple[str, str] | None = None
        self.badge: QLabel | None = None

        self._left_press_pos: QPoint | None = None
        self._is_dragging = False

    @property
    def square(self) -> int:
        return self.owner.square_at(self.row, self.col)

    def mousePressEvent(self, event):
        if event.button() == Qt.RightButton:
            self.owner.begin_annotation(self.square, event.modifiers())
            event.accept()
            return

        if event.button() == Qt.LeftButton:
            self._left_press_pos = event.globalPosition().toPoint()
            self._is_dragging = False
            self.owner.on_square_press(self.square)
            event.accept()
            return

        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if event.buttons() & Qt.RightButton:
            self.owner.preview_annotation(event.globalPosition().toPoint())
            event.accept()
            return

        if (
            event.buttons() & Qt.LeftButton
            and self._left_press_pos is not None
        ):
            pos = event.globalPosition().toPoint()
            if not self._is_dragging:
                if (pos - self._left_press_pos).manhattanLength() >= 6:
                    if self.owner.start_piece_drag(self.square, pos):
                        self._is_dragging = True
            else:
                self.owner.update_piece_drag(pos)
            event.accept()
            return

        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.RightButton:
            self.owner.finish_annotation(event.globalPosition().toPoint())
            event.accept()
            return

        if event.button() == Qt.LeftButton:
            pos = event.globalPosition().toPoint()
            was_dragging = self._is_dragging
            self._left_press_pos = None
            self._is_dragging = False
            if was_dragging:
                self.owner.finish_piece_drag(pos)
            else:
                self.owner.on_square_click(self.square)
            event.accept()
            return

        super().mouseReleaseEvent(event)


class AnnotationOverlay(QWidget):
    CELL = CELL_SIZE

    def __init__(self, parent=None):
        super().__init__(parent)

        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WA_TranslucentBackground)

        self.flipped = False

        self.marks: dict[int, str] = {}
        self.arrows: dict[tuple[int, int], str] = {}

        self.preview_start: int | None = None
        self.preview_end: int | None = None
        self.preview_color = "#33aa55"

        self.last_move: tuple[int, int] | None = None
        self.coach_marks: dict[int, str] = {}
        self.coach_arrows: list[tuple[int, int, str]] = []

        # 합법수 표시: {target_square: is_capture}
        self.legal_targets: dict[int, bool] = {}

        # 드래그 중인 기물 표시
        self.drag_pixmap: QPixmap | None = None
        self.drag_pos: QPoint | None = None

    def _square_to_grid(self, square: int) -> tuple[int, int]:
        file = chess.square_file(square)
        rank = chess.square_rank(square)
        if self.flipped:
            return rank, 7 - file
        return 7 - rank, file

    def center(self, square: int) -> QPointF:
        row, col = self._square_to_grid(square)
        return QPointF(
            col * self.CELL + self.CELL / 2,
            row * self.CELL + self.CELL / 2,
        )

    def clear_all(self) -> None:
        self.marks.clear()
        self.arrows.clear()
        self.last_move = None
        self.coach_marks.clear()
        self.coach_arrows.clear()
        self.legal_targets.clear()
        self.preview_start = None
        self.preview_end = None
        self.drag_pixmap = None
        self.drag_pos = None
        self.update()

    def set_last_move(self, move: chess.Move | None) -> None:
        self.last_move = (
            (move.from_square, move.to_square) if move is not None else None
        )
        self.update()

    def _fill_square(
        self, painter: QPainter, square: int, color: QColor
    ) -> None:
        row, col = self._square_to_grid(square)
        painter.fillRect(
            col * self.CELL,
            row * self.CELL,
            self.CELL,
            self.CELL,
            color,
        )

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)

        # 칸 색칠
        for square, color in self.marks.items():
            fill = QColor(color)
            fill.setAlpha(115)
            self._fill_square(painter, square, fill)

        # 마지막으로 이동한 기물의 출발지와 도착지
        if self.last_move is not None:
            for square in self.last_move:
                self._fill_square(painter, square, LAST_MOVE_HIGHLIGHT)

        # 코치가 찾아낸 위험한 칸
        for square, color in self.coach_marks.items():
            fill = QColor(color)
            fill.setAlpha(125)
            self._fill_square(painter, square, fill)

        # 합법수(이동 가능 칸) 점 / 포획 링
        for square, is_capture in self.legal_targets.items():
            c = self.center(square)
            if is_capture:
                painter.setBrush(Qt.NoBrush)
                painter.setPen(QPen(QColor(0, 0, 0, 70), 6))
                r = self.CELL / 2 - 5
                painter.drawEllipse(c, r, r)
            else:
                painter.setPen(Qt.NoPen)
                painter.setBrush(QColor(0, 0, 0, 60))
                painter.drawEllipse(c, 10, 10)

        # 코치 전용 화살표
        for start, end, color in self.coach_arrows:
            self.draw_arrow(painter, start, end, color)

        # 저장된 화살표
        for (start, end), color in self.arrows.items():
            self.draw_arrow(painter, start, end, color)

        # 드래그 중인 임시 화살표
        if (
            self.preview_start is not None
            and self.preview_end is not None
            and self.preview_start != self.preview_end
        ):
            self.draw_arrow(
                painter,
                self.preview_start,
                self.preview_end,
                self.preview_color,
            )

        # 드래그 중인 기물
        if self.drag_pixmap is not None and self.drag_pos is not None:
            draw_size = 64
            x = int(self.drag_pos.x() - draw_size / 2)
            y = int(self.drag_pos.y() - draw_size / 2)
            painter.drawPixmap(x, y, draw_size, draw_size, self.drag_pixmap)

        # 체스판 좌표 (왼쪽 열 1~8, 아래 행 a~h)
        coord_font = QFont("Arial", 9, QFont.Bold)
        painter.setFont(coord_font)
        for row in range(8):
            rank_num = row + 1 if self.flipped else 8 - row
            is_light = (row + 0) % 2 == 0
            painter.setPen(
                QColor(DARK_SQUARE_COLOR if is_light else LIGHT_SQUARE_COLOR)
            )
            painter.drawText(
                4,
                row * self.CELL + 14,
                str(rank_num),
            )
        for col in range(8):
            file_idx = 7 - col if self.flipped else col
            file_char = chr(ord("a") + file_idx)
            is_light = (7 + col) % 2 == 0
            painter.setPen(
                QColor(DARK_SQUARE_COLOR if is_light else LIGHT_SQUARE_COLOR)
            )
            painter.drawText(
                col * self.CELL + self.CELL - 12,
                7 * self.CELL + self.CELL - 5,
                file_char,
            )

        painter.end()

    def draw_arrow(
        self, painter: QPainter, start: int, end: int, color: str
    ) -> None:
        a = self.center(start)
        b = self.center(end)

        dx = b.x() - a.x()
        dy = b.y() - a.y()

        length = math.hypot(dx, dy)
        if length < 1:
            return

        ux = dx / length
        uy = dy / length

        head_length = 22
        head_width = 14

        tip = QPointF(b.x() - ux * 8, b.y() - uy * 8)
        base = QPointF(
            tip.x() - ux * head_length,
            tip.y() - uy * head_length,
        )
        left = QPointF(
            base.x() - uy * head_width,
            base.y() + ux * head_width,
        )
        right = QPointF(
            base.x() + uy * head_width,
            base.y() - ux * head_width,
        )

        arrow_color = QColor(color)
        arrow_color.setAlpha(150)

        painter.setPen(
            QPen(
                arrow_color,
                12,
                Qt.SolidLine,
                Qt.RoundCap,
            )
        )
        painter.drawLine(a, base)

        painter.setPen(Qt.NoPen)
        painter.setBrush(arrow_color)
        painter.drawPolygon(QPolygonF([tip, left, right]))


class ChessWindow(QWidget):
    def __init__(self):
        super().__init__()

        self.piece_icons, self.piece_pixmaps = load_piece_assets()
        self.sound = SoundPlayer()

        self.setWindowTitle("나만의 체스 코치")
        self.resize(1020, 680)
        self.setStyleSheet(
            """
            QWidget {
                background-color: #1e1e22;
                color: #e6e6eb;
            }
            QPushButton {
                background-color: #2d2d34;
                color: #ececf1;
                border: 1px solid #3f3f48;
                border-radius: 5px;
                padding: 5px 8px;
            }
            QPushButton:hover {
                background-color: #3a3a44;
            }
            QPushButton:disabled {
                background-color: #24242a;
                color: #6b6b76;
            }
            QComboBox {
                background-color: #2d2d34;
                color: #ececf1;
                border: 1px solid #3f3f48;
                border-radius: 5px;
                padding: 4px 8px;
            }
            QTableWidget {
                background-color: #242429;
                border: 1px solid #3a3a42;
                border-radius: 6px;
                gridline-color: #32323a;
            }
            QHeaderView::section {
                background-color: #2d2d34;
                color: #c8c8d2;
                border: none;
                padding: 4px;
            }
            """
        )

        self.board = chess.Board()
        self.player_color: chess.Color = chess.WHITE
        self.flipped: bool = False

        # 기보 및 복기 상태
        self.move_san_list: list[str] = []
        self.move_reviews: dict[int, tuple[int, MoveReview]] = {}
        self.view_ply: int = 0  # 현재 화면에 표시 중인 수(0 = 초기 배치)

        self.selected: int | None = None
        self.drag_source_square: int | None = None
        self._pressed_already_selected = False

        self.last_review: MoveReview | None = None
        self.last_review_square: int | None = None
        self.coach_base_text = ""

        # 최선수 / 응수 보드 시연 모드 상태
        self.preview_active: bool = False
        self.preview_mode: str = ""
        self.preview_start_fen: str = ""
        self.preview_moves: list[chess.Move] = []
        self.preview_sans: list[str] = []
        self.preview_step: int = 0
        self.preview_timer = QTimer(self)
        self.preview_timer.setInterval(850)
        self.preview_timer.timeout.connect(self._on_preview_tick)

        self.grid_buttons: list[list[ChessSquareButton]] = []
        self.generation = 0
        self.last_eval_fen: str | None = None
        self.annotation_start: int | None = None
        self.annotation_drag_color = "#33aa55"

        self.setup_ui()
        self.update_board()

        # 상주 워커 스레드 시작 (평가 / 코치 / 봇)
        self.eval_worker = EvalWorker(ENGINE_PATH)
        self.eval_worker.updated.connect(self.update_eval_bar)
        self.eval_worker.start()

        self.coach_worker = PersistentEngineWorker(ENGINE_PATH, "coach")
        self.coach_worker.completed.connect(self.handle_task_result)
        self.coach_worker.failed.connect(self.handle_task_error)
        self.coach_worker.start()

        self.bot_worker = PersistentEngineWorker(ENGINE_PATH, "bot")
        self.bot_worker.completed.connect(self.handle_task_result)
        self.bot_worker.failed.connect(self.handle_task_error)
        self.bot_worker.start()

        initial_fen = self.board.fen()
        self.last_eval_fen = initial_fen
        self.eval_worker.set_position(initial_fen)

    @property
    def is_reviewing(self) -> bool:
        return self.view_ply < len(self.board.move_stack)

    def square_at(self, row: int, col: int) -> int:
        if self.flipped:
            return chess.square(7 - col, row)
        return chess.square(col, 7 - row)

    def get_display_board(self) -> chess.Board:
        if self.preview_active:
            temp = chess.Board(self.preview_start_fen)
            for move in self.preview_moves[: self.preview_step]:
                temp.push(move)
            return temp
        if not self.is_reviewing:
            return self.board
        temp = chess.Board()
        for move in self.board.move_stack[: self.view_ply]:
            temp.push(move)
        return temp

    def setup_ui(self) -> None:
        main = QHBoxLayout(self)

        self.board_widget = QWidget()
        self.board_widget.setFixedSize(BOARD_SIZE, BOARD_SIZE)

        board_layout = QGridLayout(self.board_widget)
        board_layout.setSpacing(0)
        board_layout.setContentsMargins(0, 0, 0, 0)

        badge_font = QFont("Arial", 12, QFont.Bold)
        icon_size = QSize(60, 60)

        self.grid_buttons = []
        for row in range(8):
            row_list: list[ChessSquareButton] = []
            for col in range(8):
                btn = ChessSquareButton(row, col, self)
                btn.setFixedSize(CELL_SIZE, CELL_SIZE)
                btn.setIconSize(icon_size)

                badge = QLabel(btn)
                badge.setAttribute(Qt.WA_TransparentForMouseEvents)
                badge.setFixedSize(26, 26)
                badge.move(40, 2)
                badge.setAlignment(Qt.AlignCenter)
                badge.setFont(badge_font)
                badge.hide()

                btn.badge = badge
                board_layout.addWidget(btn, row, col)
                row_list.append(btn)
            self.grid_buttons.append(row_list)

        # 평가 막대
        self.eval_bar = QProgressBar()
        self.eval_bar.setOrientation(Qt.Vertical)
        self.eval_bar.setRange(0, 100)
        self.eval_bar.setValue(50)
        self.eval_bar.setTextVisible(False)
        self.eval_bar.setFixedSize(30, BOARD_SIZE)
        self.eval_bar.setStyleSheet(
            """
            QProgressBar {
                background-color: #252525;
                border: 1px solid #555555;
            }

            QProgressBar::chunk {
                background-color: #f5f5f5;
            }
            """
        )

        self.eval_label = QLabel("+0.00")
        self.eval_label.setAlignment(Qt.AlignCenter)

        eval_layout = QVBoxLayout()
        eval_layout.setSpacing(4)
        eval_layout.addWidget(self.eval_label)
        eval_layout.addWidget(self.eval_bar)

        # 체스판과 오버레이를 겹쳐 배치
        self.board_area = QWidget()
        self.board_area.setFixedSize(BOARD_SIZE, BOARD_SIZE)

        stack = QStackedLayout(self.board_area)
        stack.setContentsMargins(0, 0, 0, 0)
        stack.setStackingMode(QStackedLayout.StackAll)

        self.annotation_overlay = AnnotationOverlay()
        self.annotation_overlay.setFixedSize(BOARD_SIZE, BOARD_SIZE)

        stack.addWidget(self.board_widget)
        stack.addWidget(self.annotation_overlay)
        self.annotation_overlay.raise_()

        # 보드 위/아래 잡은 기물 & 기물 점수 차이 바
        self.top_material_bar = CapturedMaterialBar(self.piece_pixmaps)
        self.bottom_material_bar = CapturedMaterialBar(self.piece_pixmaps)

        board_column = QVBoxLayout()
        board_column.setSpacing(4)
        board_column.addWidget(self.top_material_bar)
        board_column.addWidget(self.board_area)
        board_column.addWidget(self.bottom_material_bar)

        main.addLayout(eval_layout)
        main.addLayout(board_column)

        panel = QVBoxLayout()
        panel.setSpacing(8)
        main.addLayout(panel, 1)

        # 진영 선택 + 난이도
        top_controls = QHBoxLayout()
        self.side_combo = QComboBox()
        self.side_combo.addItem("백으로 플레이", chess.WHITE)
        self.side_combo.addItem("흑으로 플레이", chess.BLACK)
        self.side_combo.currentIndexChanged.connect(self.on_side_changed)
        top_controls.addWidget(self.side_combo)

        flip_btn = QPushButton("보드 뒤집기")
        flip_btn.clicked.connect(self.toggle_flip)
        top_controls.addWidget(flip_btn)
        panel.addLayout(top_controls)

        level_row = QHBoxLayout()
        level_row.addWidget(QLabel("컴퓨터 난이도"))
        self.sound_checkbox = QCheckBox("효과음")
        self.sound_checkbox.setChecked(True)
        self.sound_checkbox.toggled.connect(self.on_sound_toggled)
        level_row.addStretch()
        level_row.addWidget(self.sound_checkbox)
        panel.addLayout(level_row)

        self.level = QComboBox()
        self.level.addItem("입문", ("skill", 0))
        self.level.addItem("초급", ("skill", 3))
        self.level.addItem("초중급", ("skill", 7))

        for elo in (1320, 1400, 1600, 1800, 2000):
            self.level.addItem(f"{elo} Elo", ("elo", elo))

        self.level.setCurrentIndex(0)
        panel.addWidget(self.level)

        # 상태 + 정확도 + 오프닝 배너
        status_row = QHBoxLayout()
        self.status = QLabel("백 차례")
        self.status.setStyleSheet("font-weight: bold; font-size: 13px;")
        status_row.addWidget(self.status)
        status_row.addStretch()
        self.accuracy_label = QLabel("정확도: --%")
        self.accuracy_label.setStyleSheet("color: #96bc4b; font-weight: bold;")
        status_row.addWidget(self.accuracy_label)
        panel.addLayout(status_row)

        self.opening_label = QLabel("📖 오프닝: 대기 중")
        self.opening_label.setStyleSheet(
            "color: #c9b18a; font-size: 12px; padding: 2px 4px;"
        )
        panel.addWidget(self.opening_label)

        # 스크롤 가능한 다크 카드 코치 패널
        self.coach = QLabel("수를 두면 코치가 평가해 드린답니다.")
        self.coach.setWordWrap(True)
        self.coach.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        self.coach.setStyleSheet(
            "background-color: transparent; padding: 6px; font-size: 13px;"
        )

        coach_scroll = QScrollArea()
        coach_scroll.setWidgetResizable(True)
        coach_scroll.setFrameShape(QFrame.StyledPanel)
        coach_scroll.setMinimumHeight(135)
        coach_scroll.setMaximumHeight(185)
        coach_scroll.setStyleSheet(
            "QScrollArea { background-color: #25252b; border: 1px solid #3c3c46; border-radius: 8px; }"
        )
        coach_scroll.setWidget(self.coach)
        panel.addWidget(coach_scroll)

        # 최선수 / 응수 보드 시연 버튼
        demo_row = QHBoxLayout()
        self.btn_show_best = QPushButton("최선수 보기")
        self.btn_show_best.setEnabled(False)
        self.btn_show_best.setStyleSheet(
            "QPushButton:enabled { background-color: #2e6b3e; color: white; font-weight: bold; }"
        )
        self.btn_show_best.clicked.connect(lambda: self.start_preview("best"))
        demo_row.addWidget(self.btn_show_best)

        self.btn_show_refutation = QPushButton("응수 보기")
        self.btn_show_refutation.setEnabled(False)
        self.btn_show_refutation.setStyleSheet(
            "QPushButton:enabled { background-color: #8f3232; color: white; font-weight: bold; }"
        )
        self.btn_show_refutation.clicked.connect(
            lambda: self.start_preview("refutation")
        )
        demo_row.addWidget(self.btn_show_refutation)
        panel.addLayout(demo_row)

        # 시연 중 전용 컨트롤 바
        self.preview_bar = QWidget()
        preview_layout = QHBoxLayout(self.preview_bar)
        preview_layout.setContentsMargins(0, 0, 0, 0)
        preview_layout.setSpacing(4)

        btn_p_prev = QPushButton("◀")
        btn_p_prev.clicked.connect(lambda: self.step_preview(-1))
        self.btn_p_play = QPushButton("일시정지")
        self.btn_p_play.clicked.connect(self.toggle_preview_play)
        btn_p_next = QPushButton("▶")
        btn_p_next.clicked.connect(lambda: self.step_preview(1))
        btn_p_stop = QPushButton("시연 종료")
        btn_p_stop.clicked.connect(self.stop_preview)

        for w in (btn_p_prev, self.btn_p_play, btn_p_next, btn_p_stop):
            preview_layout.addWidget(w)
        self.preview_bar.hide()
        panel.addWidget(self.preview_bar)

        # 기보 테이블 (백 / 흑 2열)
        panel.addWidget(QLabel("기보 (클릭하여 복기)"))
        self.move_table = QTableWidget(0, 2)
        self.move_table.setHorizontalHeaderLabels(["백", "흑"])
        self.move_table.horizontalHeader().setSectionResizeMode(
            QHeaderView.Stretch
        )
        self.move_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.move_table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.move_table.setMinimumHeight(150)
        self.move_table.cellClicked.connect(self.on_move_table_clicked)
        panel.addWidget(self.move_table, 1)

        # 복기 네비게이션 버튼
        nav_row = QHBoxLayout()
        btn_first = QPushButton("|<")
        btn_prev = QPushButton("<")
        btn_next = QPushButton(">")
        btn_last = QPushButton(">|")
        btn_first.clicked.connect(lambda: self.go_to_ply(0))
        btn_prev.clicked.connect(lambda: self.go_to_ply(self.view_ply - 1))
        btn_next.clicked.connect(lambda: self.go_to_ply(self.view_ply + 1))
        btn_last.clicked.connect(
            lambda: self.go_to_ply(len(self.board.move_stack))
        )
        for b in (btn_first, btn_prev, btn_next, btn_last):
            nav_row.addWidget(b)
        panel.addLayout(nav_row)

        action_row = QHBoxLayout()
        undo = QPushButton("무르기")
        undo.clicked.connect(self.undo_move)
        action_row.addWidget(undo)

        restart = QPushButton("새 대국")
        restart.clicked.connect(self.restart)
        action_row.addWidget(restart)

        summary_btn = QPushButton("대국 요약")
        summary_btn.clicked.connect(self.show_summary)
        action_row.addWidget(summary_btn)
        panel.addLayout(action_row)

        pgn_row = QHBoxLayout()
        btn_pgn_load = QPushButton("PGN 불러오기")
        btn_pgn_load.clicked.connect(self.load_pgn)
        btn_pgn_save = QPushButton("PGN 저장")
        btn_pgn_save.clicked.connect(self.save_pgn)
        btn_pgn_copy = QPushButton("PGN 복사")
        btn_pgn_copy.clicked.connect(self.copy_pgn)
        btn_fen_copy = QPushButton("FEN 복사")
        btn_fen_copy.clicked.connect(self.copy_fen)
        for b in (btn_pgn_load, btn_pgn_save, btn_pgn_copy, btn_fen_copy):
            pgn_row.addWidget(b)
        panel.addLayout(pgn_row)

    def on_sound_toggled(self, checked: bool) -> None:
        self.sound.enabled = checked

    def on_side_changed(self, _index: int) -> None:
        new_color = self.side_combo.currentData()
        if new_color == self.player_color:
            return
        self.player_color = new_color
        self.flipped = new_color == chess.BLACK
        self.annotation_overlay.flipped = self.flipped
        self.eval_bar.setInvertedAppearance(self.flipped)
        self.restart()

    def toggle_flip(self) -> None:
        self.flipped = not self.flipped
        self.annotation_overlay.flipped = self.flipped
        self.eval_bar.setInvertedAppearance(self.flipped)
        self.annotation_overlay.update()
        self.update_board(force_refresh=True)

    def keyPressEvent(self, event):
        if self.preview_active:
            if event.key() == Qt.Key_Escape:
                self.stop_preview()
                event.accept()
                return
            if event.key() == Qt.Key_Left:
                self.step_preview(-1)
                event.accept()
                return
            if event.key() == Qt.Key_Right:
                self.step_preview(1)
                event.accept()
                return
            if event.key() == Qt.Key_Space:
                self.toggle_preview_play()
                event.accept()
                return

        if event.key() == Qt.Key_Left:
            self.go_to_ply(self.view_ply - 1)
            event.accept()
            return
        if event.key() == Qt.Key_Right:
            self.go_to_ply(self.view_ply + 1)
            event.accept()
            return
        super().keyPressEvent(event)

    def _update_preview_buttons(self) -> None:
        rev = self.last_review
        self.btn_show_best.setEnabled(
            rev is not None and len(rev.best_line_uci) > 0
        )
        self.btn_show_refutation.setEnabled(
            rev is not None and len(rev.refutation_line_uci) > 0
        )

    def start_preview(self, mode: str) -> None:
        rev = self.last_review
        if rev is None:
            return

        if mode == "best":
            start_fen = rev.before_fen
            uci_line = rev.best_line_uci
        else:
            start_fen = rev.after_fen
            uci_line = rev.refutation_line_uci

        if not uci_line:
            return

        temp = chess.Board(start_fen)
        moves: list[chess.Move] = []
        sans: list[str] = []
        for uci in uci_line[:6]:
            try:
                m = chess.Move.from_uci(uci)
            except ValueError:
                break
            if m not in temp.legal_moves:
                break
            sans.append(temp.san(m))
            moves.append(m)
            temp.push(m)

        if not moves:
            return

        self.preview_timer.stop()
        self.preview_active = True
        self.preview_mode = mode
        self.preview_start_fen = start_fen
        self.preview_moves = moves
        self.preview_sans = sans
        self.preview_step = 0
        self.selected = None
        self._update_legal_targets()

        self.preview_bar.show()
        self.btn_p_play.setText("일시정지")

        # 첫 수를 즉시 시연하고 자동 재생 시작
        self.step_preview(1, keep_timer=True)
        if len(self.preview_moves) > 1:
            self.preview_timer.start()
        else:
            self.btn_p_play.setText("다시 재생")

    def stop_preview(self) -> None:
        if not self.preview_active:
            return
        self.preview_timer.stop()
        self.preview_active = False
        self.preview_mode = ""
        self.preview_moves.clear()
        self.preview_sans.clear()
        self.preview_step = 0
        self.preview_bar.hide()

        # 원래 국면의 마지막 수 하이라이트 및 코치 시각화 복원
        if self.view_ply > 0 and self.view_ply <= len(self.board.move_stack):
            self.annotation_overlay.set_last_move(
                self.board.move_stack[self.view_ply - 1]
            )
        else:
            self.annotation_overlay.set_last_move(None)
        self.update_coach_visuals()
        self.update_board(force_refresh=True)

    def _render_preview_step(self, play_sound: bool = False) -> None:
        overlay = self.annotation_overlay
        overlay.coach_marks.clear()
        overlay.coach_arrows.clear()

        main_color = "#33aa55" if self.preview_mode == "best" else "#e04444"
        next_color = "#5c8bb0" if self.preview_mode == "best" else "#e6912c"

        if self.preview_step > 0:
            cur_move = self.preview_moves[self.preview_step - 1]
            overlay.set_last_move(cur_move)
            overlay.coach_arrows.append(
                (cur_move.from_square, cur_move.to_square, main_color)
            )
            if play_sound:
                before_b = chess.Board(self.preview_start_fen)
                for m in self.preview_moves[: self.preview_step - 1]:
                    before_b.push(m)
                after_b = before_b.copy(stack=False)
                after_b.push(cur_move)
                self._play_move_sound(before_b, cur_move, after_b)
        else:
            overlay.set_last_move(None)

        # 다음 예정 수도 보조 화살표로 미리 보여줌
        if self.preview_step < len(self.preview_moves):
            nxt = self.preview_moves[self.preview_step]
            overlay.coach_arrows.append(
                (nxt.from_square, nxt.to_square, next_color)
            )

        overlay.update()
        self.update_board(force_refresh=True)

    def step_preview(self, delta: int, keep_timer: bool = False) -> None:
        if not self.preview_active:
            return
        if not keep_timer:
            self.preview_timer.stop()
            self.btn_p_play.setText("재생")

        new_step = max(
            0, min(len(self.preview_moves), self.preview_step + delta)
        )
        if new_step == self.preview_step:
            return
        self.preview_step = new_step
        self._render_preview_step(play_sound=(delta > 0))

    def toggle_preview_play(self) -> None:
        if not self.preview_active:
            return
        if self.preview_timer.isActive():
            self.preview_timer.stop()
            self.btn_p_play.setText("재생")
        else:
            if self.preview_step >= len(self.preview_moves):
                self.preview_step = 0
                self._render_preview_step(play_sound=False)
            self.btn_p_play.setText("일시정지")
            self.preview_timer.start()

    def _on_preview_tick(self) -> None:
        if not self.preview_active:
            self.preview_timer.stop()
            return
        if self.preview_step < len(self.preview_moves):
            self.step_preview(1, keep_timer=True)
        if self.preview_step >= len(self.preview_moves):
            self.preview_timer.stop()
            self.btn_p_play.setText("다시 재생")

    def _play_move_sound(self, board_before: chess.Board, move: chess.Move, board_after: chess.Board) -> None:
        if board_after.is_game_over(claim_draw=True):
            self.sound.play("game_over")
        elif board_after.is_check():
            self.sound.play("check")
        elif board_before.is_castling(move):
            self.sound.play("castle")
        elif board_before.is_capture(move):
            self.sound.play("capture")
        else:
            self.sound.play("move")

    def _refresh_move_table(self) -> None:
        total = len(self.move_san_list)
        rows = (total + 1) // 2
        self.move_table.setRowCount(rows)

        for idx, san in enumerate(self.move_san_list):
            row = idx // 2
            col = idx % 2
            ply = idx + 1
            label = san
            review_entry = self.move_reviews.get(ply)
            if review_entry is not None:
                label = f"{san} {review_entry[1].symbol}"

            item = self.move_table.item(row, col)
            if item is None:
                item = QTableWidgetItem(label)
                item.setTextAlignment(Qt.AlignCenter)
                self.move_table.setItem(row, col, item)
            elif item.text() != label:
                item.setText(label)

            if review_entry is not None:
                item.setForeground(QColor(review_entry[1].color))

        # 마지막 행의 빈 흑 칸 정리
        if total % 2 == 1 and rows > 0:
            self.move_table.setItem(rows - 1, 1, QTableWidgetItem(""))

        if self.view_ply > 0:
            sel_row = (self.view_ply - 1) // 2
            sel_col = (self.view_ply - 1) % 2
            self.move_table.setCurrentCell(sel_row, sel_col)
            self.move_table.scrollToItem(
                self.move_table.item(sel_row, sel_col)
            )
        else:
            self.move_table.clearSelection()

    def on_move_table_clicked(self, row: int, col: int) -> None:
        ply = row * 2 + col + 1
        if 1 <= ply <= len(self.move_san_list):
            self.go_to_ply(ply)

    def go_to_ply(self, ply: int) -> None:
        self.stop_preview()
        clamped = max(0, min(len(self.board.move_stack), ply))
        if clamped == self.view_ply:
            return

        self.view_ply = clamped
        self.selected = None
        self._update_legal_targets()

        # 마지막 수 하이라이트 업데이트
        if self.view_ply > 0:
            self.annotation_overlay.set_last_move(
                self.board.move_stack[self.view_ply - 1]
            )
        else:
            self.annotation_overlay.set_last_move(None)

        # 해당 수의 코치 리뷰 복원
        review_entry = self.move_reviews.get(self.view_ply)
        if review_entry is not None:
            sq, rev = review_entry
            self.last_review = rev
            self.last_review_square = sq
            self._display_review(rev)
            self.update_coach_visuals()
        else:
            self.last_review = None
            self.last_review_square = None
            self.annotation_overlay.coach_marks.clear()
            self.annotation_overlay.coach_arrows.clear()
            self._update_preview_buttons()
            if self.is_reviewing:
                self.coach.setText("복기 중입니다. (>| 버튼으로 현재 국면 복귀)")
                self.coach.setStyleSheet("")

        self._refresh_move_table()
        self.update_board(force_refresh=True)

    def _format_review_text(self, review: MoveReview) -> str:
        return (
            f"{review.symbol} {review.category}\n"
            f"둔 수: {review.played_move}\n"
            f"최선의 수: {review.best_move}\n"
            f"승률 손실: {review.win_loss:.1f}% ({review.loss_cp / 100:.2f}폰)\n\n"
            f"{review.message}"
        )

    def _display_review(self, review: MoveReview) -> None:
        text = self._format_review_text(review)
        self.coach.setText(text)
        self.coach.setStyleSheet(
            f"color: {review.color};"
            "font-size: 14px;"
            "font-weight: bold;"
        )
        self.coach_base_text = text
        self._update_preview_buttons()

    def _update_legal_targets(self) -> None:
        targets: dict[int, bool] = {}
        if (
            self.selected is not None
            and not self.is_reviewing
            and self.board.turn == self.player_color
        ):
            for move in self.board.legal_moves:
                if move.from_square == self.selected:
                    is_cap = self.board.is_capture(move)
                    targets[move.to_square] = is_cap
        self.annotation_overlay.legal_targets = targets
        self.annotation_overlay.update()

    def start_task(
        self,
        mode: str,
        fen: str,
        generation: int,
        move_uci: str | None = None,
        ply_index: int | None = None,
        is_book: bool = False,
        opening_name: str | None = None,
    ) -> None:
        if mode == "coach":
            self.coach_worker.submit(
                fen,
                generation,
                move_uci=move_uci,
                ply_index=ply_index,
                is_book=is_book,
                opening_name=opening_name,
            )
        elif mode == "bot":
            self.bot_worker.submit(
                fen, generation, elo=self.level.currentData()
            )

    def handle_task_result(self, mode: str, generation: int, result) -> None:
        if generation != self.generation:
            return

        if mode == "coach":
            ply_index, square, review = result
            if ply_index is not None:
                self.move_reviews[ply_index] = (square, review)
                self._refresh_move_table()

            if not self.is_reviewing:
                self.last_review = review
                self.last_review_square = square
                self._display_review(review)
                self.update_coach_visuals()
                self.update_board()

        elif mode == "bot":
            bot_color = not self.player_color
            if (
                self.board.turn != bot_color
                or self.board.is_game_over(claim_draw=True)
            ):
                return

            if result not in self.board.legal_moves:
                return

            board_before = self.board.copy(stack=False)
            san = self.board.san(result)
            self.board.push(result)
            self.move_san_list.append(san)
            self.view_ply = len(self.board.move_stack)

            self._play_move_sound(board_before, result, self.board)
            self.annotation_overlay.set_last_move(result)
            self.update_coach_visuals()
            self._refresh_move_table()
            self.update_board()

    def handle_task_error(
        self, mode: str, generation: int, error: str
    ) -> None:
        if generation != -1 and generation != self.generation:
            return

        if mode == "coach":
            self.coach.setText(f"코치 분석 오류: {error}")
        elif mode == "bot":
            QMessageBox.warning(self, "컴퓨터 엔진 오류", error)

    def update_board(self, force_refresh: bool = False) -> None:
        display_board = self.get_display_board()
        checked_king = (
            display_board.king(display_board.turn)
            if display_board.is_check()
            else None
        )
        review = self.last_review
        review_square = self.last_review_square
        empty_icon = _EMPTY_ICON

        for row in range(8):
            for col in range(8):
                btn = self.grid_buttons[row][col]
                square = self.square_at(row, col)
                piece = display_board.piece_at(square)

                if square == self.drag_source_square:
                    piece_key = None
                elif piece:
                    piece_key = (
                        "w" if piece.color == chess.WHITE else "b"
                    ) + piece.symbol().upper()
                else:
                    piece_key = None

                if force_refresh or piece_key != btn.last_piece_key:
                    btn.setIcon(
                        self.piece_icons[piece_key]
                        if piece_key is not None
                        else empty_icon
                    )
                    btn.last_piece_key = piece_key

                color = btn.base_color
                if not self.is_reviewing and square == self.selected:
                    color = SELECTED_SQUARE_COLOR
                if square == checked_king:
                    color = CHECK_SQUARE_COLOR

                if force_refresh or color != btn.last_bg_color:
                    btn.setStyleSheet(get_button_style(color))
                    btn.last_bg_color = color

                badge_state = (
                    (review.symbol, review.color)
                    if (
                        not self.preview_active
                        and review is not None
                        and square == review_square
                    )
                    else None
                )
                if force_refresh or badge_state != btn.last_badge_state:
                    if badge_state is None:
                        btn.badge.hide()
                    else:
                        symbol, badge_color = badge_state
                        btn.badge.setText(symbol)
                        btn.badge.setStyleSheet(get_badge_style(badge_color))
                        btn.badge.show()
                        btn.badge.raise_()
                    btn.last_badge_state = badge_state

        if self.preview_active:
            title = "최선수 시연" if self.preview_mode == "best" else "응수 시연"
            san_info = (
                f": {self.preview_sans[self.preview_step - 1]}"
                if self.preview_step > 0
                else " (시작 위치)"
            )
            self.status.setText(
                f"{title} ({self.preview_step}/{len(self.preview_moves)}){san_info}"
            )
        elif self.is_reviewing:
            self.status.setText(
                f"복기 중 ({self.view_ply} / {len(self.board.move_stack)}수)"
            )
        elif self.board.is_game_over(claim_draw=True):
            self.status.setText(
                f"대국 종료: {self.board.result(claim_draw=True)}"
            )
        else:
            self.status.setText(
                "백 차례" if self.board.turn == chess.WHITE else "흑 차례"
            )

        # 잡은 기물 & 기물 점수 차이 바 갱신
        top_side = chess.WHITE if self.flipped else chess.BLACK
        bottom_side = not top_side
        top_role = (
            ("백" if top_side == chess.WHITE else "흑")
            + (" (나)" if top_side == self.player_color else " (컴퓨터)")
        )
        bottom_role = (
            ("백" if bottom_side == chess.WHITE else "흑")
            + (" (나)" if bottom_side == self.player_color else " (컴퓨터)")
        )
        self.top_material_bar.update_state(display_board, top_side, top_role)
        self.bottom_material_bar.update_state(
            display_board, bottom_side, bottom_role
        )

        # 오프닝 이름 및 실시간 정확도 갱신
        shown_sans = self.move_san_list[: self.view_ply]
        opening_name, _ = detect_opening(shown_sans)
        self.opening_label.setText(
            f"📖 오프닝: {opening_name}"
            if opening_name
            else "📖 오프닝: 대기 중"
        )
        reviews_list = [rev for _, rev in self.move_reviews.values()]
        if reviews_list:
            acc = compute_accuracy(reviews_list)
            self.accuracy_label.setText(f"정확도: {acc:.1f}%")
        else:
            self.accuracy_label.setText("정확도: --%")

        if hasattr(self, "eval_worker"):
            current_fen = display_board.fen()
            if current_fen != self.last_eval_fen:
                self.last_eval_fen = current_fen
                self.eval_worker.set_position(current_fen)

    def update_eval_bar(self, fen: str, percent: int, label: str) -> None:
        if fen != self.get_display_board().fen():
            return
        self.eval_bar.setValue(percent)
        self.eval_label.setText(label)

    @staticmethod
    def annotation_color(modifiers) -> str:
        if modifiers & Qt.ShiftModifier:
            return "#e04444"  # 빨강
        if modifiers & Qt.ControlModifier:
            return "#3288dd"  # 파랑
        if modifiers & Qt.AltModifier:
            return "#e5b52b"  # 노랑
        return "#33aa55"      # 초록

    def square_from_global(self, global_pos: QPoint) -> int | None:
        local = self.board_widget.mapFromGlobal(global_pos)
        x = local.x()
        y = local.y()

        if not (0 <= x < BOARD_SIZE and 0 <= y < BOARD_SIZE):
            return None

        col = x // CELL_SIZE
        row = y // CELL_SIZE
        return self.square_at(row, col)

    def begin_annotation(self, square: int, modifiers) -> None:
        self.annotation_start = square
        self.annotation_drag_color = self.annotation_color(modifiers)

        overlay = self.annotation_overlay
        overlay.preview_start = square
        overlay.preview_end = square
        overlay.preview_color = self.annotation_drag_color
        overlay.update()

    def preview_annotation(self, global_pos: QPoint) -> None:
        if self.annotation_start is None:
            return

        square = self.square_from_global(global_pos)
        overlay = self.annotation_overlay
        if square is None or square == overlay.preview_end:
            return

        overlay.preview_end = square
        overlay.update()

    def finish_annotation(self, global_pos: QPoint) -> None:
        start = self.annotation_start
        if start is None:
            return

        end = self.square_from_global(global_pos)
        overlay = self.annotation_overlay
        overlay.preview_start = None
        overlay.preview_end = None
        self.annotation_start = None

        if end is None:
            overlay.update()
            return

        color = self.annotation_drag_color

        if start == end:
            if overlay.marks.get(start) == color:
                del overlay.marks[start]
            else:
                overlay.marks[start] = color
        else:
            arrow = (start, end)
            if overlay.arrows.get(arrow) == color:
                del overlay.arrows[arrow]
            else:
                overlay.arrows[arrow] = color

        overlay.update()

    def _can_player_act(self) -> bool:
        return (
            not self.preview_active
            and not self.is_reviewing
            and self.board.turn == self.player_color
            and not self.board.is_game_over(claim_draw=True)
        )

    def on_square_press(self, square: int) -> None:
        if not self._can_player_act():
            return

        piece = self.board.piece_at(square)
        self._pressed_already_selected = self.selected == square
        if piece and piece.color == self.player_color:
            self.selected = square
            self._update_legal_targets()
            self.update_board()

    def start_piece_drag(self, square: int, global_pos: QPoint) -> bool:
        if not self._can_player_act():
            return False

        piece = self.board.piece_at(square)
        if not piece or piece.color != self.player_color:
            return False

        piece_key = (
            "w" if piece.color == chess.WHITE else "b"
        ) + piece.symbol().upper()

        self.selected = square
        self.drag_source_square = square
        self._update_legal_targets()
        self.annotation_overlay.drag_pixmap = self.piece_pixmaps[piece_key]
        self.annotation_overlay.drag_pos = (
            self.board_widget.mapFromGlobal(global_pos)
        )
        self.annotation_overlay.update()
        self.update_board()
        return True

    def update_piece_drag(self, global_pos: QPoint) -> None:
        if self.drag_source_square is None:
            return
        self.annotation_overlay.drag_pos = (
            self.board_widget.mapFromGlobal(global_pos)
        )
        self.annotation_overlay.update()

    def finish_piece_drag(self, global_pos: QPoint) -> None:
        source = self.drag_source_square
        self.drag_source_square = None
        self.annotation_overlay.drag_pixmap = None
        self.annotation_overlay.drag_pos = None
        self.annotation_overlay.update()

        if source is None:
            return

        target = self.square_from_global(global_pos)
        if target is not None and target != source:
            if self._try_player_move(source, target):
                return

        self.update_board()

    def on_square_click(self, square: int) -> None:
        if not self._can_player_act():
            return

        piece = self.board.piece_at(square)

        if piece and piece.color == self.player_color:
            if self._pressed_already_selected:
                self.selected = None
                self._update_legal_targets()
                self.update_board()
            return

        if self.selected is None:
            return

        if not self._try_player_move(self.selected, square):
            self.selected = None
            self._update_legal_targets()
            self.update_board()

    def _try_player_move(self, from_sq: int, to_sq: int) -> bool:
        promo_rank = 7 if self.player_color == chess.WHITE else 0
        is_promo = (
            self.board.piece_type_at(from_sq) == chess.PAWN
            and chess.square_rank(to_sq) == promo_rank
        )

        if is_promo:
            probe = chess.Move(from_sq, to_sq, promotion=chess.QUEEN)
            if probe not in self.board.legal_moves:
                return False
            dlg = PromotionDialog(self.player_color, self.piece_icons, self)
            if dlg.exec() != QDialog.Accepted or dlg.chosen_piece is None:
                return False
            move = chess.Move(from_sq, to_sq, promotion=dlg.chosen_piece)
        else:
            move = chess.Move(from_sq, to_sq)
            if move not in self.board.legal_moves:
                return False

        self.selected = None
        self.generation += 1
        current_generation = self.generation
        before_fen = self.board.fen()
        board_before = self.board.copy(stack=False)

        self.annotation_overlay.clear_all()
        self.last_review = None
        self.last_review_square = None
        self._update_preview_buttons()

        self.coach.setText("수를 분석하고 있답니다...")
        self.coach.setStyleSheet("")

        san = self.board.san(move)
        self.board.push(move)
        self.move_san_list.append(san)
        self.view_ply = len(self.board.move_stack)
        ply_index = self.view_ply

        self._play_move_sound(board_before, move, self.board)
        self.annotation_overlay.set_last_move(move)
        self._refresh_move_table()
        self.update_board()

        opening_name, is_book = detect_opening(self.move_san_list)

        # 코치 분석 및 컴퓨터 응수 백그라운드 실행
        self.start_task(
            "coach",
            before_fen,
            current_generation,
            move_uci=move.uci(),
            ply_index=ply_index,
            is_book=is_book,
            opening_name=opening_name,
        )

        if not self.board.is_game_over(claim_draw=True):
            self.start_task("bot", self.board.fen(), current_generation)

        return True

    def update_coach_visuals(self) -> None:
        if self.preview_active:
            return

        overlay = self.annotation_overlay
        overlay.coach_marks.clear()
        overlay.coach_arrows.clear()

        review = self.last_review
        if review is None:
            overlay.update()
            return

        # 코치가 분석한 전술/전략 화살표와 강조 칸을 좋은 수·나쁜 수 모두에 표시
        for arrow in review.visual_arrows:
            overlay.coach_arrows.append(arrow)
        for sq, color in review.visual_marks.items():
            overlay.coach_marks[sq] = color

        # 나쁜 수 이후 실제 봇 응수가 공격한 내 기물도 추가 강조
        if (
            review.win_loss >= 10.0
            and not self.is_reviewing
            and self.board.turn == self.player_color
            and len(self.board.move_stack) >= 2
        ):
            bot_color = not self.player_color
            last_move = self.board.peek()
            end = last_move.to_square
            attacker = self.board.piece_at(end)

            if attacker is not None and attacker.color == bot_color:
                best_target = None
                best_priority = None

                for square in self.board.attacks(end):
                    victim = self.board.piece_at(square)
                    if victim is None or victim.color != self.player_color:
                        continue
                    defended = self.board.is_attacked_by(
                        self.player_color, square
                    )
                    value = PIECE_VALUES[victim.piece_type]
                    priority = (0 if not defended else 1, -value)
                    if best_priority is None or priority < best_priority:
                        best_priority = priority
                        best_target = (square, victim, defended)

                if best_target is not None:
                    target_square, _victim, _defended = best_target
                    threat_arrow = (end, target_square, "#ca3431")
                    if threat_arrow not in overlay.coach_arrows:
                        overlay.coach_arrows.append(threat_arrow)
                    overlay.coach_marks[target_square] = "#ca3431"

        overlay.update()

    def undo_move(self) -> None:
        self.stop_preview()
        self.generation += 1

        if self.board.move_stack:
            if (
                self.player_color == chess.BLACK
                and len(self.board.move_stack) == 1
                and self.board.turn == chess.BLACK
            ):
                pass
            else:
                if self.board.turn == self.player_color:
                    self.board.pop()
                    self.move_san_list.pop()
                    self.move_reviews.pop(len(self.move_san_list) + 1, None)
                if (
                    self.board.move_stack
                    and self.board.turn != self.player_color
                ):
                    self.board.pop()
                    self.move_san_list.pop()
                    self.move_reviews.pop(len(self.move_san_list) + 1, None)

        self.view_ply = len(self.board.move_stack)
        self.selected = None
        self.drag_source_square = None
        self.last_review = None
        self.last_review_square = None
        self._update_preview_buttons()

        self.coach.setText("이전 위치로 돌아왔답니다.")
        self.coach.setStyleSheet("")

        self.annotation_overlay.clear_all()
        if self.board.move_stack:
            self.annotation_overlay.set_last_move(self.board.peek())
        self._refresh_move_table()
        self.update_board(force_refresh=True)

    def restart(self) -> None:
        self.stop_preview()
        self.generation += 1
        current_generation = self.generation

        self.board.reset()
        self.move_san_list.clear()
        self.move_reviews.clear()
        self.view_ply = 0

        self.selected = None
        self.drag_source_square = None
        self.last_review = None
        self.last_review_square = None
        self._update_preview_buttons()

        self.coach.setText("새 대국을 시작하겠사와요.")
        self.coach.setStyleSheet("")

        self.annotation_overlay.clear_all()
        self._refresh_move_table()
        self.update_board(force_refresh=True)

        # 흑으로 플레이 시 컴퓨터(백)가 첫 수를 둠
        if self.player_color == chess.BLACK and hasattr(self, "bot_worker"):
            self.start_task("bot", self.board.fen(), current_generation)

    def show_summary(self) -> None:
        reviews = [rev for _, rev in self.move_reviews.values()]
        opening_name, _ = detect_opening(self.move_san_list)
        result_text = (
            f"대국 종료 ({self.board.result(claim_draw=True)})"
            if self.board.is_game_over(claim_draw=True)
            else f"진행 중 ({len(self.board.move_stack)}플라이)"
        )
        dlg = SummaryDialog(reviews, opening_name, result_text, self)
        dlg.exec()

    def _build_pgn_string(self) -> str:
        game = chess.pgn.Game()
        game.headers["Event"] = "나만의 체스 코치"
        game.headers["White"] = (
            "Player" if self.player_color == chess.WHITE else "Stockfish"
        )
        game.headers["Black"] = (
            "Stockfish" if self.player_color == chess.WHITE else "Player"
        )
        opening_name, _ = detect_opening(self.move_san_list)
        if opening_name:
            game.headers["Opening"] = opening_name
        game.headers["Result"] = (
            self.board.result(claim_draw=True)
            if self.board.is_game_over(claim_draw=True)
            else "*"
        )

        node = game
        for move in self.board.move_stack:
            node = node.add_variation(move)

        exporter = chess.pgn.StringExporter(
            headers=True, variations=False, comments=False
        )
        return game.accept(exporter)

    def copy_pgn(self) -> None:
        QApplication.clipboard().setText(self._build_pgn_string())
        self.status.setText("PGN이 클립보드에 복사되었습니다.")

    def copy_fen(self) -> None:
        QApplication.clipboard().setText(self.get_display_board().fen())
        self.status.setText("현재 FEN이 클립보드에 복사되었습니다.")

    def save_pgn(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self,
            "PGN 기보 저장",
            str(BASE_DIR / "game.pgn"),
            "PGN Files (*.pgn);;All Files (*)",
        )
        if not path:
            return
        try:
            Path(path).write_text(self._build_pgn_string(), encoding="utf-8")
            self.status.setText(f"PGN 저장 완료: {Path(path).name}")
        except Exception as e:
            QMessageBox.warning(self, "PGN 저장 오류", str(e))

    def load_pgn(self) -> None:
        dlg = PgnLoadDialog(self)
        if dlg.exec() != QDialog.Accepted:
            return

        try:
            game = chess.pgn.read_game(io.StringIO(dlg.pgn_text))
            if game is None:
                raise ValueError("유효한 PGN 기보를 읽을 수 없습니다.")

            loaded_board = game.board()
            san_list: list[str] = []
            for move in game.mainline_moves():
                san_list.append(loaded_board.san(move))
                loaded_board.push(move)

            self.stop_preview()
            self.generation += 1
            self.board = loaded_board
            self.move_san_list = san_list
            self.move_reviews.clear()
            self.view_ply = len(self.board.move_stack)
            self.selected = None
            self.drag_source_square = None
            self.last_review = None
            self.last_review_square = None
            self._update_preview_buttons()

            self.annotation_overlay.clear_all()
            if self.board.move_stack:
                self.annotation_overlay.set_last_move(self.board.peek())

            self.coach.setText(
                f"PGN 불러오기 완료 ({len(san_list)}플라이).\n"
                "기보 표를 클릭하거나 ← / → 키로 수순을 복기해 보세요!"
            )
            self.coach.setStyleSheet("")
            self._refresh_move_table()
            self.update_board(force_refresh=True)
        except Exception as e:
            QMessageBox.warning(self, "PGN 불러오기 오류", str(e))

    def closeEvent(self, event):
        self.preview_timer.stop()
        self.generation += 1

        for worker in (self.eval_worker, self.coach_worker, self.bot_worker):
            worker.stop()
        for worker in (self.eval_worker, self.coach_worker, self.bot_worker):
            worker.wait()

        event.accept()


if __name__ == "__main__":
    app = QApplication(sys.argv)
    window = ChessWindow()
    window.show()
    sys.exit(app.exec())
