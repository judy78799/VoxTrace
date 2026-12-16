"""
검수 (듣고 확인하기, 빠진 말 추가) 계산

수정본을 정답 텍스트로 쓰려면 녹음 전체를 사람이 들었다는 확인이 있어야 한다.
전사 구간만 확인하면 AI가 통째로 빠뜨린 말이 정답에서도 빠지므로,
구간 사이 빈 곳도 확인 대상에 넣는다.
"""

from __future__ import annotations

import re
from typing import Iterable, Sequence

# 이보다 짧은 틈은 확인 목록에 넣지 않는다 (숨 쉬는 간격)
REVIEW_GAP_SEC = 1.0

# clean_reference()는 줄 앞 "이름: "을 화자 라벨로 보고 지운다.
# "오후 3:30에"의 앞부분까지 지워지지 않도록 숫자 사이 콜론은 공백으로 바꾼다
# (CER·sWER 정규화에서 콜론과 공백은 같으므로 점수에는 영향이 없다).
TIME_COLON = re.compile(r"(?<=\d):(?=\d)")


def silent_gaps(spans: Sequence[tuple[float, float]], duration: float) -> list[tuple[int, float, float]]:
    """
    전사 구간이 없는 곳: [(직전 구간 index, 시작, 끝)]. 맨 앞은 -1.
    spans는 segment_index 순서의 (start, end).
    """
    gaps = []
    covered = 0.0
    for i, (start, end) in enumerate(spans):
        if start - covered >= REVIEW_GAP_SEC:
            gaps.append((i - 1, covered, start))
        covered = max(covered, end)
    if duration - covered >= REVIEW_GAP_SEC:
        gaps.append((len(spans) - 1, covered, duration))
    return gaps


def reference_from_review(items: Iterable[tuple[float, str]]) -> str:
    """(시작 시각, 확인한 텍스트)를 시간 순서로 이어 정답 텍스트를 만든다. 빈 텍스트(말 없음)는 뺀다"""
    lines = (text.strip() for _, text in sorted(items, key=lambda it: it[0]))
    return "\n".join(TIME_COLON.sub(" ", line) for line in lines if line)
