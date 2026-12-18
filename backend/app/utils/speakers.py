"""
화자 분리 결과를 전사 단어·구간에 붙인다.

- 단어마다 시각이 가장 많이 겹치는 화자 (겹치는 화자가 없으면 None)
- 구간 화자는 단어 길이로 가중한 다수결. 한 구간에 두 사람 말이 섞일 수 있어
  단어별 화자도 함께 저장해 화면에서 "섞였을 수 있음"을 보여 준다
- 화자 이름(SPEAKER_00 …)은 처음 말한 순서로 다시 매긴다. 누가 누구인지는 사용자가 정한다
"""

from collections import defaultdict
from typing import Optional, Protocol, Sequence

Turn = tuple[float, float, str]


class HasTiming(Protocol):
    start: float
    end: float
    words: list[dict]


def speaker_at(turns: Sequence[Turn], start: float, end: float) -> Optional[str]:
    """[start, end]와 가장 많이 겹치는 화자. 길이 0인 단어는 그 시각을 포함하는 화자"""
    overlap: dict[str, float] = defaultdict(float)
    for s, e, spk in turns:
        o = min(e, end) - max(s, start)
        if o > 0:
            overlap[spk] += o
    if overlap:
        return max(overlap, key=overlap.get)
    if end <= start:
        for s, e, spk in turns:
            if s <= start <= e:
                return spk
    return None


def relabel_by_first_turn(turns: Sequence[Turn]) -> list[Turn]:
    """화자 번호를 처음 말한 순서로 (SPEAKER_00 = 처음 말한 사람)"""
    order: dict[str, str] = {}
    for _, _, spk in sorted(turns, key=lambda t: t[0]):
        order.setdefault(spk, f"SPEAKER_{len(order):02d}")
    return [(s, e, order[spk]) for s, e, spk in turns]


def assign_speakers(segments: Sequence[HasTiming], turns: Sequence[Turn]) -> list[Optional[str]]:
    """구간마다 화자를 정하고, 단어 dict에 'speaker'를 넣는다 (words는 제자리에서 바뀜)"""
    out: list[Optional[str]] = []
    for seg in segments:
        weight: dict[str, float] = defaultdict(float)
        for w in seg.words or []:
            spk = speaker_at(turns, w["start"], w["end"])
            w["speaker"] = spk
            if spk is not None:
                weight[spk] += max(w["end"] - w["start"], 0.01)
        if weight:
            out.append(max(weight, key=weight.get))
        else:
            out.append(speaker_at(turns, seg.start, seg.end))
    return out
