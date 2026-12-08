from pathlib import Path

import chess
import chess.engine

BASE_DIR = Path(__file__).resolve().parent
ENGINE_DIR = BASE_DIR / "stockfish"


def find_engine_path() -> Path:
    engines = sorted(ENGINE_DIR.glob("stockfish*.exe"))
    if not engines:
        raise FileNotFoundError(
            f"스톡피시 실행 파일을 찾을 수 없습니다: {ENGINE_DIR}"
        )
    return engines[0]


def main() -> None:
    board = chess.Board()

    # 이탈리안 게임 예시
    for san in ("e4", "e5", "Nf3", "Nc6", "Bc4", "Bc5"):
        board.push_san(san)

    with chess.engine.SimpleEngine.popen_uci(str(find_engine_path())) as engine:
        # 상위 3개 후보수를 1초 제한으로 분석
        results = engine.analyse(
            board,
            chess.engine.Limit(time=1.0),
            multipv=3,
        )

    for info in results:
        pv = info.get("pv")
        if not pv:
            continue
        score = info["score"].white()
        move_san = board.san(pv[0])
        print(f"{move_san}: {score}")


if __name__ == "__main__":
    main()

