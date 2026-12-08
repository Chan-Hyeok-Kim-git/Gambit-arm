"""주요 체스 오프닝 인식 및 이론수(Book) 판별 모듈."""

# SAN 수순 튜플 -> 오프닝 이름
OPENING_BOOK: dict[tuple[str, ...], str] = {
    # 1수 기본
    ("e4",): "킹스 폰 오프닝 (King's Pawn)",
    ("d4",): "퀸스 폰 오프닝 (Queen's Pawn)",
    ("c4",): "잉글리시 오프닝 (English Opening)",
    ("Nf3",): "레티 오프닝 (Réti Opening)",
    ("f4",): "버드 오프닝 (Bird's Opening)",
    ("b3",): "라르센 오프닝 (Nimzo-Larsen Attack)",
    # e4 계열
    ("e4", "e5"): "오픈 게임 (Open Game)",
    ("e4", "e5", "Nf3"): "킹스 나이트 오프닝 (King's Knight)",
    ("e4", "e5", "Nf3", "Nc6", "Bc4"): "이탈리안 게임 (Italian Game)",
    ("e4", "e5", "Nf3", "Nc6", "Bc4", "Bc5"): "지우코 피아노 (Giuoco Piano)",
    ("e4", "e5", "Nf3", "Nc6", "Bc4", "Bc5", "c3"): "지우코 피아노 메인라인",
    ("e4", "e5", "Nf3", "Nc6", "Bc4", "Bc5", "b4"): "에반스 갬빗 (Evans Gambit)",
    ("e4", "e5", "Nf3", "Nc6", "Bc4", "Nf6"): "투 나이츠 디펜스 (Two Knights Defense)",
    ("e4", "e5", "Nf3", "Nc6", "Bc4", "Nf6", "Ng5"): "프라이드 리버 어택 (Fried Liver Attack)",
    ("e4", "e5", "Nf3", "Nc6", "Bb5"): "루이 로페즈 (Ruy Lopez)",
    ("e4", "e5", "Nf3", "Nc6", "Bb5", "a6"): "루이 로페즈: 모르피 디펜스",
    ("e4", "e5", "Nf3", "Nc6", "Bb5", "Nf6"): "루이 로페즈: 베를린 디펜스",
    ("e4", "e5", "Nf3", "Nc6", "d4"): "스카치 게임 (Scotch Game)",
    ("e4", "e5", "Nf3", "Nc6", "d4", "exd4", "Nxd4"): "스카치 게임 메인라인",
    ("e4", "e5", "Nf3", "Nc6", "Nc3"): "쓰리 나이츠 게임 (Three Knights)",
    ("e4", "e5", "Nf3", "Nc6", "Nc3", "Nf6"): "포 나이츠 게임 (Four Knights Game)",
    ("e4", "e5", "Nf3", "Nf6"): "페트로프 디펜스 (Petrov's Defense)",
    ("e4", "e5", "Nf3", "d6"): "필리도어 디펜스 (Philidor Defense)",
    ("e4", "e5", "Nc3"): "비엔나 게임 (Vienna Game)",
    ("e4", "e5", "Nc3", "Nf6", "f4"): "비엔나 갬빗 (Vienna Gambit)",
    ("e4", "e5", "f4"): "킹스 갬빗 (King's Gambit)",
    ("e4", "e5", "f4", "exf4"): "킹스 갬빗 수락 (King's Gambit Accepted)",
    ("e4", "e5", "Bc4"): "비숍스 오프닝 (Bishop's Opening)",
    ("e4", "e5", "Qh5"): "웨이워드 퀸 어택 (Wayward Queen Attack)",
    # 시실리안 디펜스
    ("e4", "c5"): "시실리안 디펜스 (Sicilian Defense)",
    ("e4", "c5", "Nf3", "d6", "d4", "cxd4", "Nxd4"): "오픈 시실리안 (Open Sicilian)",
    ("e4", "c5", "Nf3", "d6", "d4", "cxd4", "Nxd4", "Nf6", "Nc3", "a6"): "시실리안 나이도프 (Sicilian Najdorf)",
    ("e4", "c5", "Nf3", "d6", "d4", "cxd4", "Nxd4", "Nf6", "Nc3", "g6"): "시실리안 드래곤 (Sicilian Dragon)",
    ("e4", "c5", "Nf3", "Nc6", "d4", "cxd4", "Nxd4"): "오픈 시실리안 (Nc6)",
    ("e4", "c5", "c3"): "시실리안 알라핀 (Sicilian Alapin)",
    ("e4", "c5", "Nc3"): "클로즈드 시실리안 (Closed Sicilian)",
    # 프렌치 / 카로칸 / 스칸디나비안 / 피르츠 / 알레킨
    ("e4", "e6"): "프렌치 디펜스 (French Defense)",
    ("e4", "e6", "d4", "d5"): "프렌치 디펜스 메인라인",
    ("e4", "e6", "d4", "d5", "e5"): "프렌치 어드밴스 (French Advance)",
    ("e4", "e6", "d4", "d5", "exd5"): "프렌치 익스체인지 (French Exchange)",
    ("e4", "e6", "d4", "d5", "Nc3"): "프렌치 클래시컬/위나워",
    ("e4", "c6"): "카로칸 디펜스 (Caro-Kann Defense)",
    ("e4", "c6", "d4", "d5"): "카로칸 메인라인",
    ("e4", "c6", "d4", "d5", "e5"): "카로칸 어드밴스 (Caro-Kann Advance)",
    ("e4", "c6", "d4", "d5", "Nc3", "dxe4", "Nxe4"): "카로칸 클래시컬",
    ("e4", "d5"): "스칸디나비안 디펜스 (Scandinavian Defense)",
    ("e4", "d5", "exd5", "Qxd5"): "스칸디나비안 퀸 리캡처",
    ("e4", "d6"): "피르츠 디펜스 (Pirc Defense)",
    ("e4", "Nf6"): "알레킨 디펜스 (Alekhine's Defense)",
    ("e4", "g6"): "모던 디펜스 (Modern Defense)",
    # d4 계열
    ("d4", "d5"): "클로즈드 게임 (Closed Game)",
    ("d4", "d5", "c4"): "퀸스 갬빗 (Queen's Gambit)",
    ("d4", "d5", "c4", "dxc4"): "퀸스 갬빗 수락 (QGA)",
    ("d4", "d5", "c4", "e6"): "퀸스 갬빗 거절 (QGD)",
    ("d4", "d5", "c4", "c6"): "슬라브 디펜스 (Slav Defense)",
    ("d4", "d5", "Bf4"): "런던 시스템 (London System)",
    ("d4", "d5", "Nf3", "Nf6", "Bf4"): "런던 시스템 (London System)",
    ("d4", "Nf6"): "인디언 디펜스 (Indian Defense)",
    ("d4", "Nf6", "Bf4"): "런던 시스템 (London System)",
    ("d4", "Nf6", "c4", "g6", "Nc3", "Bg7"): "킹스 인디언 디펜스 (King's Indian)",
    ("d4", "Nf6", "c4", "g6", "Nc3", "d5"): "그륀펠트 디펜스 (Grünfeld Defense)",
    ("d4", "Nf6", "c4", "e6", "Nc3", "Bb4"): "님조 인디언 디펜스 (Nimzo-Indian)",
    ("d4", "Nf6", "c4", "e6", "Nf3", "b6"): "퀸스 인디언 디펜스 (Queen's Indian)",
    ("d4", "Nf6", "c4", "e6", "g3"): "카탈란 오프닝 (Catalan Opening)",
    ("d4", "Nf6", "c4", "c5"): "베노니 디펜스 (Benoni Defense)",
    ("d4", "f5"): "더치 디펜스 (Dutch Defense)",
    # 잉글리시 / 기타
    ("c4", "e5"): "잉글리시: 리버스드 시실리안",
    ("c4", "c5"): "잉글리시: 대칭형 (Symmetrical English)",
    ("c4", "Nf6"): "잉글리시: 앵글로 인디언",
}

# 빠른 접두사(Book) 판별을 위해 모든 오프닝의 접두사 집합을 미리 생성
_BOOK_PREFIXES: set[tuple[str, ...]] = set()
for _seq in OPENING_BOOK:
    for _i in range(1, len(_seq) + 1):
        _BOOK_PREFIXES.add(_seq[:_i])


def detect_opening(moves_san: list[str]) -> tuple[str | None, bool]:
    """
    현재까지의 SAN 수순 목록을 받아 (가장 구체적인 오프닝 이름, 현재 수가 이론수인지 여부)를 반환합니다.
    """
    if not moves_san:
        return None, False

    matched_name: str | None = None
    max_check = min(len(moves_san), 12)
    for length in range(1, max_check + 1):
        prefix = tuple(moves_san[:length])
        name = OPENING_BOOK.get(prefix)
        if name is not None:
            matched_name = name

    is_book = tuple(moves_san) in _BOOK_PREFIXES
    return matched_name, is_book
