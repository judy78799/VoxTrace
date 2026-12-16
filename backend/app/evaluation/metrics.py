"""
Evaluation Metrics

CER, WER, sWER, DER 계산 유틸리티

한국어 ASR 평가 지표 (docs/2026-12-15-asr-evaluation-metrics.md):
- CER: 주 지표. 공백·문장부호를 지우고 문자 단위로 비교
- sWER: 보조 지표. 예측의 띄어쓰기를 정답 기준으로 맞춘 뒤 어절 단위 WER
- WER: 참고용. 띄어쓰기 차이까지 오류로 집계
"""

from typing import Dict, List, Tuple, Optional
import re


def normalize_korean_text(text: str) -> str:
    """
    한국어 텍스트 정규화

    - 공백 제거 (CER 계산용)
    - 소문자 변환
    - 특수문자 정리
    """
    # 앞뒤 공백 제거
    text = text.strip()

    # 연속된 공백을 하나로
    text = re.sub(r'\s+', ' ', text)

    return text


SPEAKER_LABEL = re.compile(r"^[^:\n]{1,20}:\s*", re.MULTILINE)
TRANSCRIBER_NOTE = re.compile(r"\([^)\n]*\)")
JAMO_ONLY = re.compile(r"[ㄱ-ㆎ\u0300-\u036f]+")


def clean_reference(text: str) -> str:
    """
    정답 텍스트에서 발화가 아닌 전사자 표기를 지운다.
    - 줄 앞 화자 라벨 ("홍길동: ")
    - 괄호 메모 ("(긴 침묵)", "(월요일)" 같은 보충 설명)
    - 자모만으로 된 웃음/감탄 표기와 결합 부호 ("ㅎㅎ")
    """
    text = SPEAKER_LABEL.sub("", text)
    text = TRANSCRIBER_NOTE.sub(" ", text)
    return JAMO_ONLY.sub(" ", text)


def normalize_for_cer(text: str) -> str:
    """
    CER 계산용 정규화: 공백과 문장부호를 모두 제거한다.

    한국어는 띄어쓰기 규칙이 모델·전사자마다 달라 공백을 남기면
    인식 품질과 무관한 차이가 오류로 집계된다.
    """
    return re.sub(r"[\s\W_]+", "", text)


def calculate_cer(reference: str, hypothesis: str) -> Dict[str, float]:
    """
    Character Error Rate (CER) 계산

    한국어 음성 인식 평가의 주 지표

    Args:
        reference: 정답 텍스트 (Ground Truth)
        hypothesis: 모델 예측 텍스트

    Returns:
        {
            "cer": 0.125,           # Character Error Rate
            "substitutions": 5,      # 치환 오류 수
            "deletions": 2,          # 삭제 오류 수
            "insertions": 1,         # 삽입 오류 수
            "total_chars": 64        # 정답 문자 수 (공백·문장부호 제외)
        }
    """
    try:
        import jiwer
    except ImportError:
        raise ImportError(
            "jiwer 패키지가 필요합니다. 'poetry add jiwer' 또는 'pip install jiwer' 실행"
        )

    # 공백·문장부호 제거 후 문자 단위 비교
    # (띄어쓰기/구두점 습관 차이가 인식 오류로 잡히지 않도록)
    ref_normalized = normalize_for_cer(reference)
    hyp_normalized = normalize_for_cer(hypothesis)

    if not ref_normalized:
        raise ValueError("정답 텍스트가 비어 있어 CER을 계산할 수 없습니다.")

    # CER = (S + D + I) / N
    # S: Substitutions, D: Deletions, I: Insertions, N: Reference length
    out = jiwer.process_characters(ref_normalized, hyp_normalized)

    return {
        "cer": out.cer,
        "substitutions": out.substitutions,
        "deletions": out.deletions,
        "insertions": out.insertions,
        "total_chars": len(ref_normalized),
    }


def calculate_wer(reference: str, hypothesis: str) -> Dict[str, float]:
    """
    Word Error Rate (WER) 계산

    보조 지표 (한국어는 띄어쓰기 불일치로 부정확할 수 있음)

    Args:
        reference: 정답 텍스트
        hypothesis: 모델 예측 텍스트

    Returns:
        {
            "wer": 0.25,
            "substitutions": 3,
            "deletions": 1,
            "insertions": 0,
            "total_words": 16
        }
    """
    try:
        import jiwer
    except ImportError:
        raise ImportError("jiwer 패키지가 필요합니다.")

    ref_normalized = normalize_korean_text(reference)
    hyp_normalized = normalize_korean_text(hypothesis)

    # 어절 단위로 분리
    ref_words = ref_normalized.split()
    hyp_words = hyp_normalized.split()

    out = jiwer.process_words(" ".join(ref_words), " ".join(hyp_words))

    return {
        "wer": out.wer,
        "substitutions": out.substitutions,
        "deletions": out.deletions,
        "insertions": out.insertions,
        "total_words": len(ref_words),
    }


def normalize_for_swer(text: str) -> str:
    """sWER용 정규화: 문장부호를 공백으로 바꾸고 연속 공백을 하나로 (CER과 같은 문자 집합)"""
    return " ".join(re.sub(r"[\W_]+", " ", text).split())


def space_normalize_hypothesis(reference: str, hypothesis: str) -> str:
    """
    예측의 띄어쓰기를 정답 기준으로 다시 넣는다 (sWER 전처리).

    양쪽에서 공백을 지우고 문자 단위로 정렬한 뒤, 예측 문자를 차례로 놓으면서
    정답에서 어절이 끝나는 위치에 공백을 넣는다. 예측 쪽 원래 공백은 버린다.
    - 일치·치환: 예측 문자를 놓고, 정답 문자가 어절 끝이면 공백
    - 삭제(예측에 없음): 정답 문자가 어절 끝이면 공백만
    - 삽입(정답에 없음): 예측 문자를 놓되, 예측에서 띄어 쓴 경계는 유지
    따라서 띄어쓰기만 다른 경우 오류가 0이 되고, 글자가 틀린 어절만 오류로 남는다.
    """
    import jiwer

    ref_words = normalize_for_swer(reference).split()
    ref_chars = "".join(ref_words)
    hyp_words = normalize_for_swer(hypothesis).split()
    hyp_chars = "".join(hyp_words)
    if not ref_chars or not hyp_chars:
        return " ".join(hyp_chars)  # 정렬할 것이 없음 (빈 예측은 그대로 빈 문자열)

    # 정답 문자 인덱스 중 어절 마지막 글자 (문장 끝 제외)
    word_end: set[int] = set()
    pos = 0
    for w in ref_words[:-1]:
        pos += len(w)
        word_end.add(pos - 1)

    # 예측 문자 인덱스 중 어절 마지막 글자 (삽입 구간의 경계에만 사용)
    hyp_word_end: set[int] = set()
    pos = 0
    for w in hyp_words:
        pos += len(w)
        hyp_word_end.add(pos - 1)

    out: list[str] = []

    def add_space() -> None:
        if out and out[-1] != " ":
            out.append(" ")

    alignment = jiwer.process_characters(ref_chars, hyp_chars).alignments[0]
    for chunk in alignment:
        if chunk.type in ("equal", "substitute"):
            for k in range(chunk.ref_end_idx - chunk.ref_start_idx):
                out.append(hyp_chars[chunk.hyp_start_idx + k])
                if chunk.ref_start_idx + k in word_end:
                    add_space()
        elif chunk.type == "delete":
            for r in range(chunk.ref_start_idx, chunk.ref_end_idx):
                if r in word_end:
                    add_space()
        elif chunk.type == "insert":
            # 예측에서 따로 띄어 쓴 삽입은 별도 어절로 둔다 (치환이 아닌 삽입으로 집계)
            if chunk.hyp_start_idx - 1 in hyp_word_end:
                add_space()
            out.extend(hyp_chars[chunk.hyp_start_idx:chunk.hyp_end_idx])
            if chunk.hyp_end_idx - 1 in hyp_word_end:
                add_space()

    return "".join(out).strip()


def calculate_swer(reference: str, hypothesis: str) -> Dict[str, float]:
    """
    Space-normalized WER (sWER) 계산

    한국어 보조 지표. 예측의 띄어쓰기를 정답 기준으로 맞춘 뒤 어절 단위 WER을 잰다.
    띄어쓰기 습관 차이는 오류에서 빠지고, 글자가 하나라도 틀린 어절은 통째로 오류가 된다.
    CER이 같아도 오류가 여러 어절에 흩어져 있으면 sWER이 더 높다.

    Returns:
        {
            "swer": 0.2,
            "substitutions": 3,
            "deletions": 1,
            "insertions": 0,
            "total_words": 20,                # 정답 어절 수 (문장부호 제외)
            "normalized_hypothesis": "...",   # 띄어쓰기를 맞춘 예측 (오류 확인용)
        }
    """
    import jiwer

    ref = normalize_for_swer(reference)
    if not ref:
        raise ValueError("정답 텍스트가 비어 있어 sWER을 계산할 수 없습니다.")
    hyp = space_normalize_hypothesis(reference, hypothesis)

    out = jiwer.process_words(ref, hyp)
    return {
        "swer": out.wer,
        "substitutions": out.substitutions,
        "deletions": out.deletions,
        "insertions": out.insertions,
        "total_words": len(ref.split()),
        "normalized_hypothesis": hyp,
    }


def calculate_der(
    reference_segments: List[Dict],
    hypothesis_segments: List[Dict],
    collar: float = 0.25,
) -> Dict[str, float]:
    """
    Diarization Error Rate (DER) 계산

    화자 분리 평가 지표

    Args:
        reference_segments: 정답 화자 분리
            [{"start": 0.0, "end": 3.5, "speaker": "A"}, ...]
        hypothesis_segments: 모델 예측 화자 분리
            [{"start": 0.0, "end": 3.2, "speaker": "SPEAKER_00"}, ...]
        collar: 허용 오차 (초 단위, 기본 0.25초)

    Returns:
        {
            "der": 0.18,              # Diarization Error Rate
            "miss_rate": 0.05,        # Missed Speech
            "false_alarm_rate": 0.03, # False Alarm
            "confusion_rate": 0.10,   # Speaker Confusion
        }

    Note:
        실제 DER 계산은 pyannote.metrics 등 전문 라이브러리 사용 권장
        Phase 4에서 구현 예정
    """
    # Phase 4에서 pyannote.metrics로 구현
    # 현재는 인터페이스만 정의
    raise NotImplementedError(
        "DER 계산은 Phase 4(화자 분리)에서 구현 예정. "
        "pyannote.metrics 라이브러리 사용 계획"
    )


def calculate_rtf(processing_time: float, audio_duration: float) -> float:
    """
    Real-Time Factor (RTF) 계산

    RTF = Processing Time / Audio Duration

    Args:
        processing_time: 모델 처리 시간 (초)
        audio_duration: 음성 파일 길이 (초)

    Returns:
        RTF 값
        - < 1.0: 실시간보다 빠름
        - = 1.0: 실시간과 동일
        - > 1.0: 실시간보다 느림

    Example:
        >>> calculate_rtf(15.0, 60.0)  # 60초 음성을 15초만에 처리
        0.25
    """
    if audio_duration == 0:
        return float('inf')

    return processing_time / audio_duration


def compare_evaluations(
    baseline: Dict[str, float],
    experiment: Dict[str, float],
) -> Dict[str, Dict[str, float]]:
    """
    두 평가 결과 비교

    Args:
        baseline: 기준 평가 (예: 원본 음성)
        experiment: 비교 평가 (예: 전처리 음성)

    Returns:
        {
            "cer": {"baseline": 15.2, "experiment": 12.5, "improvement": 2.7},
            "wer": {"baseline": 22.1, "experiment": 18.3, "improvement": 3.8},
            ...
        }
    """
    result = {}

    for metric in baseline.keys():
        if metric in experiment:
            base_val = baseline[metric]
            exp_val = experiment[metric]

            # 낮을수록 좋은 지표 (cer, wer, der)는 improvement가 양수
            improvement = base_val - exp_val

            result[metric] = {
                "baseline": base_val,
                "experiment": exp_val,
                "improvement": improvement,
                "improvement_percent": (improvement / base_val * 100) if base_val > 0 else 0.0,
            }

    return result
