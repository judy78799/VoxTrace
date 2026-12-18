"""
세그먼트 단위 오류 분석 (Slice-based Error Analysis 입력 데이터)

평균 CER 하나로는 무엇을 고칠지 알 수 없으므로, 구간마다 아래를 계산해
조건별로 잘라 볼 수 있게 한다.

- 음향 특징: 추정 SNR, 음량, 4kHz 이상 고주파 비율, 앞 무음 길이, 말 속도
- 정답 대조 (정답이 있을 때): 정답을 전사 구간에 정렬해 구간별 S/D/I/CER,
  단어별 오류 여부, 구간 사이에서 통째로 빠진 정답 텍스트

원본 오디오는 읽기만 한다.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Optional

import numpy as np

from app.evaluation.metrics import clean_reference, normalize_for_cer

SAMPLE_RATE = 16000
FRAME = 320  # 20ms
HF_CUTOFF_HZ = 4000  # 'ㅅ, ㅊ, ㅋ' 같은 자음 변별에 필요한 대역
KEEP_CHAR = re.compile(r"[^\W_]")  # normalize_for_cer가 남기는 문자


# ---------------------------------------------------------------------------
# 음향 특징
# ---------------------------------------------------------------------------

@dataclass
class AcousticFeatures:
    snr_db: Optional[float]
    level_dbfs: Optional[float]
    hf_ratio: Optional[float]


def frame_power(audio: np.ndarray) -> np.ndarray:
    n = len(audio) // FRAME
    if n == 0:
        return np.zeros(0, dtype=np.float64)
    frames = audio[: n * FRAME].astype(np.float64).reshape(n, FRAME)
    return (frames ** 2).mean(axis=1)


def noise_floor_power(power: np.ndarray, speech_mask: np.ndarray) -> float:
    """
    잡음 바닥: 전사 구간 밖 프레임 전력의 중앙값 (2초 이상 있을 때).
    무음이 거의 없는 파일은 전체 프레임의 하위 10%로 대신한다.
    """
    outside = power[~speech_mask]
    if len(outside) >= 100:
        floor = float(np.median(outside))
    else:
        floor = float(np.percentile(power, 10)) if len(power) else 0.0
    return max(floor, 1e-12)


def acoustic_features(audio: np.ndarray, start: float, end: float, noise_power: float) -> AcousticFeatures:
    piece = audio[int(start * SAMPLE_RATE): int(end * SAMPLE_RATE)]
    if len(piece) < FRAME:
        return AcousticFeatures(None, None, None)

    power = float((piece.astype(np.float64) ** 2).mean())
    level = 10 * np.log10(max(power, 1e-12))
    # 구간 전력에는 잡음도 섞여 있으므로 잡음 바닥을 빼고 비율을 낸다
    snr = 10 * np.log10(max(power - noise_power, 1e-12) / noise_power)

    n_fft = 512
    n = len(piece) // n_fft
    hf_ratio = None
    if n > 0:
        frames = piece[: n * n_fft].reshape(n, n_fft) * np.hanning(n_fft)
        spec = np.abs(np.fft.rfft(frames, axis=1)) ** 2
        freqs = np.fft.rfftfreq(n_fft, 1 / SAMPLE_RATE)
        total = spec.sum()
        if total > 0:
            hf_ratio = float(spec[:, freqs >= HF_CUTOFF_HZ].sum() / total)

    return AcousticFeatures(snr_db=float(max(snr, -20.0)), level_dbfs=float(level), hf_ratio=hf_ratio)


# ---------------------------------------------------------------------------
# 정답 정렬
# ---------------------------------------------------------------------------

@dataclass
class SegmentErrors:
    substitutions: int = 0
    deletions: int = 0
    insertions: int = 0
    correct: int = 0
    ref_positions: list[int] = field(default_factory=list)  # 정리된 정답 문자열 안의 위치
    word_errors: Optional[list[bool]] = None

    @property
    def ref_chars(self) -> int:
        return self.correct + self.substitutions + self.deletions

    @property
    def errors(self) -> int:
        return self.substitutions + self.deletions + self.insertions

    @property
    def cer(self) -> Optional[float]:
        # 정답 글자가 하나도 대응하지 않으면 (전부 삽입 = 지어낸 말) 비율을 정의할 수 없다
        return self.errors / self.ref_chars if self.ref_chars else None


@dataclass
class AlignmentResult:
    segments: list[SegmentErrors]
    gaps: dict[int, list[int]]  # 직전 세그먼트 index(-1 = 맨 앞) → 통째로 빠진 정답 문자 위치
    cleaned_reference: str


def _word_char_owner(words: Optional[list[dict]], seg_norm: str) -> Optional[list[int]]:
    """세그먼트의 정규화 문자마다 몇 번째 단어인지. 단어를 이어 붙인 결과가 세그먼트와 다르면 None"""
    if not words:
        return None
    owner: list[int] = []
    for i, w in enumerate(words):
        owner.extend([i] * len(normalize_for_cer(w.get("word", ""))))
    joined = "".join(normalize_for_cer(w.get("word", "")) for w in words)
    return owner if joined == seg_norm else None


def align_reference(reference: str, segment_texts: list[str], segment_words: list[Optional[list[dict]]]) -> AlignmentResult:
    """
    정답 전체를 전사 구간들에 문자 단위로 정렬한다 (CER과 같은 정규화).

    - 일치·치환·삽입은 해당 전사 문자가 속한 구간에 넣는다
    - 삭제는 같은 구간 안이면 그 구간에, 구간 경계에서 일어나면 '구간 사이 누락'(gaps)으로 따로 모은다.
      구간 사이 누락은 VAD가 말소리를 놓쳤거나 모델이 통째로 건너뛴 곳이다
    """
    import jiwer

    cleaned = clean_reference(reference)
    ref_pos = [i for i, c in enumerate(cleaned) if KEEP_CHAR.match(c)]
    ref_norm = "".join(cleaned[i] for i in ref_pos)

    seg_norms = [normalize_for_cer(t) for t in segment_texts]
    hyp_norm = "".join(seg_norms)
    owner_seg: list[int] = []
    owner_offset: list[int] = []
    for s, norm in enumerate(seg_norms):
        owner_seg.extend([s] * len(norm))
        owner_offset.extend(range(len(norm)))

    results = [SegmentErrors() for _ in segment_texts]
    word_owner = [_word_char_owner(w, n) for w, n in zip(segment_words, seg_norms)]
    for res, wo, words in zip(results, word_owner, segment_words):
        if wo is not None:
            res.word_errors = [False] * len(words or [])
    gaps: dict[int, list[int]] = {}

    def mark_word(h: int) -> None:
        s = owner_seg[h]
        wo = word_owner[s]
        if wo is not None:
            results[s].word_errors[wo[owner_offset[h]]] = True

    if not ref_norm:
        raise ValueError("정답 텍스트가 비어 있습니다")
    if not hyp_norm:
        gaps[-1] = list(range(len(ref_norm)))
        return AlignmentResult(results, {k: [ref_pos[i] for i in v] for k, v in gaps.items()}, cleaned)

    for chunk in jiwer.process_characters(ref_norm, hyp_norm).alignments[0]:
        r0, r1, h0, h1 = chunk.ref_start_idx, chunk.ref_end_idx, chunk.hyp_start_idx, chunk.hyp_end_idx
        if chunk.type in ("equal", "substitute"):
            for k in range(r1 - r0):
                seg = results[owner_seg[h0 + k]]
                seg.ref_positions.append(ref_pos[r0 + k])
                if chunk.type == "equal":
                    seg.correct += 1
                else:
                    seg.substitutions += 1
                    mark_word(h0 + k)
        elif chunk.type == "insert":
            for h in range(h0, h1):
                results[owner_seg[h]].insertions += 1
                mark_word(h)
        elif chunk.type == "delete":
            before = owner_seg[h0 - 1] if h0 > 0 else -1
            after = owner_seg[h0] if h0 < len(hyp_norm) else None
            if before != -1 and before == after:
                seg = results[before]
                seg.deletions += r1 - r0
                seg.ref_positions.extend(ref_pos[r0:r1])
                mark_word(h0 - 1)
            else:
                gaps.setdefault(before, []).extend(ref_pos[r0:r1])

    return AlignmentResult(results, gaps, cleaned)


def span_text(cleaned: str, positions: list[int]) -> str:
    """정답 위치들을 감싸는 원문 구간 (띄어쓰기·문장부호 포함, 읽기용)"""
    if not positions:
        return ""
    return " ".join(cleaned[min(positions): max(positions) + 1].split())


# ---------------------------------------------------------------------------
# 오류 유형 추정 (사람이 들어서 확인하기 전의 출발점)
# ---------------------------------------------------------------------------

@dataclass
class ErrorGuess:
    category: str  # hallucination | omission | acoustic (ErrorCategory의 일부)
    reason: str
    mixed: bool  # 가장 많은 종류가 오류의 절반이 안 됨 → 약한 추정


GUESS_MIN_ERRORS = 2


def guess_error_type(err: SegmentErrors, hyp_chars: int) -> Optional[ErrorGuess]:
    """
    구간의 S/D/I 중 가장 많은 종류로 오류 유형을 추정한다.

    - 삽입(I)이 많으면 정답에 없는 말을 쓴 것 → 지어냄(환각·반복)
    - 삭제(D)가 많으면 한 말을 안 쓴 것 → 빠뜨림
    - 치환(S)이 많으면 다른 글자로 쓴 것 → 잘못 들음(음향적 혼동)

    정렬은 글자 순서만 보므로 지어낸 문장 옆의 누락이 치환으로 잡히는 등 틀릴 수 있다.
    고유명사·조사 탈락은 글자 수만으로 구분할 수 없어 추정하지 않는다.
    """
    s, d, i = err.substitutions, err.deletions, err.insertions
    total = s + d + i
    if total < GUESS_MIN_ERRORS:
        return None
    if err.ref_chars == 0:
        return ErrorGuess("hallucination", f"전사 {hyp_chars}자에 대응하는 정답이 없음", False)
    counts = f"치환 {s} · 빠짐 {d} · 추가 {i}"
    # 길이가 다른 단어로 잘못 들으면 치환과 함께 추가·빠짐이 생긴다 (예: 결재 → 결제해 = 치환 1 · 추가 1).
    # 그래서 추가·빠짐은 오류의 절반을 넘을 때만 그 유형으로 보고, 나머지는 많은 쪽을 고르되 동점이면 잘못 들음
    if i * 2 > total:
        top, n = "hallucination", i
    elif d * 2 > total:
        top, n = "omission", d
    else:
        top, n = max([("acoustic", s), ("omission", d), ("hallucination", i)], key=lambda x: x[1])
    mixed = n * 2 < total
    if top == "hallucination":
        reason = f"전사 {hyp_chars}자 중 {i}자가 정답에 없음"
    elif top == "omission":
        reason = f"정답 {err.ref_chars}자 중 {d}자를 안 씀"
    else:
        reason = f"정답 {err.ref_chars}자 중 {s}자를 다른 글자로 씀"
    return ErrorGuess(top, f"{reason} ({counts}{', 섞여 있음' if mixed else ''})", mixed)
