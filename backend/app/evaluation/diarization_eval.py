"""
화자 분리 평가 (시각 없는 화자 라벨 정답으로)

정답 텍스트는 "화자: 말" 줄로 되어 있고 시각이 없다. 그래서 DER 대신
  1. 정답 글자마다 화자를 붙이고
  2. CER과 같은 글자 정렬로 전사 단어(시각 있음)에 정답 화자를 옮긴 뒤
  3. 화자 분리 결과가 그 단어 시각에 같은 화자를 붙였는지 센다
화자 분리의 화자 이름(SPEAKER_00 …)과 정답 화자 이름은 일치 수가 가장 큰 1:1 대응으로 맞춘다.

이 수치는 "전사 단어 기준 화자 정확도"다. 전사가 놓친 말(삭제)과 지어낸 말(삽입)은 세지 않으므로
ASR 오류가 많은 구간의 화자 분리 품질은 덜 반영된다.
"""

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from typing import Optional

from app.evaluation.metrics import JAMO_ONLY, SPEAKER_LABEL, TRANSCRIBER_NOTE, normalize_for_cer


def labeled_reference_chars(reference: str) -> tuple[str, list[str]]:
    """정답의 정규화 글자열과 글자마다의 화자. 라벨 없는 줄은 앞 줄 화자를 잇는다"""
    chars: list[str] = []
    speakers: list[str] = []
    current = "?"
    for line in reference.splitlines():
        m = SPEAKER_LABEL.match(line)
        if m:
            current = m.group(0).rstrip().rstrip(":").strip()
            line = line[m.end():]
        text = normalize_for_cer(JAMO_ONLY.sub(" ", TRANSCRIBER_NOTE.sub(" ", line)))
        chars.append(text)
        speakers.extend([current] * len(text))
    return "".join(chars), speakers


@dataclass
class TimedWord:
    start: float
    end: float
    chars: int  # 정규화 글자 수 (가중치)
    ref_speaker: Optional[str]  # 대응하는 정답 글자가 없으면 None (지어낸 말 등)


def words_with_reference_speaker(reference: str, words: list[dict]) -> list[TimedWord]:
    """전사 단어(시각 있음)마다 정답 화자를 붙인다. 정렬된 글자의 다수결"""
    import jiwer

    ref_norm, ref_spk = labeled_reference_chars(reference)
    norms = [normalize_for_cer(w.get("word", "")) for w in words]
    owner = [i for i, n in enumerate(norms) for _ in n]
    hyp_norm = "".join(norms)
    votes: list[Counter] = [Counter() for _ in words]
    if ref_norm and hyp_norm:
        for chunk in jiwer.process_characters(ref_norm, hyp_norm).alignments[0]:
            if chunk.type in ("equal", "substitute"):
                for k in range(chunk.ref_end_idx - chunk.ref_start_idx):
                    votes[owner[chunk.hyp_start_idx + k]][ref_spk[chunk.ref_start_idx + k]] += 1
    return [
        TimedWord(w["start"], w["end"], len(n), v.most_common(1)[0][0] if v else None)
        for w, n, v in zip(words, norms, votes)
        if n
    ]


def speaker_at(turns: list[tuple[float, float, str]], start: float, end: float) -> Optional[str]:
    """단어 구간과 가장 많이 겹치는 화자 (겹치는 화자가 없으면 None)"""
    overlap: dict[str, float] = defaultdict(float)
    for s, e, spk in turns:
        o = min(e, end) - max(s, start)
        if o > 0:
            overlap[spk] += o
    if not overlap and end - start <= 0:
        for s, e, spk in turns:
            if s <= start <= e:
                return spk
    return max(overlap, key=overlap.get) if overlap else None


@dataclass
class SpeakerScore:
    accuracy: Optional[float]  # 정답 화자가 있는 글자 중 맞힌 비율 (화자 없음 포함한 분모)
    scored_chars: int
    correct_chars: int
    unassigned_chars: int  # 화자 분리가 어떤 화자도 붙이지 않은 시각의 글자
    mapping: dict[str, Optional[str]]  # 화자 분리 이름 → 정답 화자 (대응 없으면 None)
    found_speakers: int
    reference_speakers: int
    per_speaker: dict[str, dict] = field(default_factory=dict)  # 정답 화자별 글자 수·정확도


def score_speakers(words: list[TimedWord], turns: list[tuple[float, float, str]]) -> SpeakerScore:
    from scipy.optimize import linear_sum_assignment
    import numpy as np

    scored = [w for w in words if w.ref_speaker is not None]
    hyp_of = [speaker_at(turns, w.start, w.end) for w in scored]
    refs = sorted({w.ref_speaker for w in scored})
    hyps = sorted({h for h in hyp_of if h is not None} | {spk for _, _, spk in turns})
    agree = np.zeros((len(hyps), len(refs)))
    for w, h in zip(scored, hyp_of):
        if h is not None:
            agree[hyps.index(h), refs.index(w.ref_speaker)] += w.chars
    mapping: dict[str, Optional[str]] = {h: None for h in hyps}
    if hyps and refs:
        rows, cols = linear_sum_assignment(-agree)
        for r, c in zip(rows, cols):
            mapping[hyps[r]] = refs[c]

    total = sum(w.chars for w in scored)
    per: dict[str, dict] = {r: {"chars": 0, "correct": 0} for r in refs}
    correct = unassigned = 0
    for w, h in zip(scored, hyp_of):
        per[w.ref_speaker]["chars"] += w.chars
        if h is None:
            unassigned += w.chars
        elif mapping.get(h) == w.ref_speaker:
            correct += w.chars
            per[w.ref_speaker]["correct"] += w.chars
    for v in per.values():
        v["accuracy"] = v["correct"] / v["chars"] if v["chars"] else None
    return SpeakerScore(
        accuracy=correct / total if total else None,
        scored_chars=total, correct_chars=correct, unassigned_chars=unassigned,
        mapping=mapping, found_speakers=len({spk for _, _, spk in turns}),
        reference_speakers=len(refs), per_speaker=per,
    )
