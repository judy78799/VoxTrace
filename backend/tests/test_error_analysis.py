"""정답을 전사 구간에 정렬하는 로직 (구간별 S/D/I, 단어 오류, 구간 사이 누락)"""

import numpy as np

from app.evaluation.error_analysis import SAMPLE_RATE, acoustic_features, align_reference, span_text


def words(*ws):
    return [{"word": f" {w}", "start": 0.0, "end": 0.1, "probability": 0.9} for w in ws]


def test_errors_land_in_their_segment():
    ref = "오늘은 날씨가 좋다. 내일은 비가 온다."
    res = align_reference(ref, ["오늘은 날씨가 좋다", "내일은 비가 운다"],
                          [words("오늘은", "날씨가", "좋다"), words("내일은", "비가", "운다")])
    a, b = res.segments
    assert (a.substitutions, a.deletions, a.insertions, a.correct) == (0, 0, 0, 8)
    assert (b.substitutions, b.deletions, b.insertions) == (1, 0, 0)
    assert b.word_errors == [False, False, True]
    assert span_text(res.cleaned_reference, b.ref_positions) == "내일은 비가 온다"
    assert res.gaps == {}


def test_speech_missing_between_segments_is_a_gap():
    ref = "안녕하세요 네 반갑습니다"
    res = align_reference(ref, ["안녕하세요", "반갑습니다"], [None, None])
    assert sum(s.deletions for s in res.segments) == 0
    assert list(res.gaps) == [0]
    assert span_text(res.cleaned_reference, res.gaps[0]) == "네"


def test_hallucinated_segment_has_only_insertions():
    res = align_reference("안녕하세요", ["안녕하세요", "감사합니다"], [None, None])
    hall = res.segments[1]
    assert hall.insertions == 5 and hall.ref_chars == 0 and hall.cer is None


def test_speaker_labels_and_notes_are_ignored():
    res = align_reference("홍길동: 네 (긴 침묵) 알겠습니다", ["네 알겠습니다"], [None])
    assert res.segments[0].errors == 0


def test_snr_estimate_tracks_signal_level():
    rng = np.random.default_rng(0)
    noise = (rng.standard_normal(SAMPLE_RATE * 2) * 0.01).astype(np.float32)
    tone = noise.copy()
    tone[:SAMPLE_RATE] += 0.1 * np.sin(2 * np.pi * 300 * np.arange(SAMPLE_RATE) / SAMPLE_RATE).astype(np.float32)
    f = acoustic_features(tone, 0.0, 1.0, noise_power=float((noise ** 2).mean()))
    assert 14 < f.snr_db < 20  # 신호 전력 0.005 / 잡음 0.0001 → 약 17 dB
    assert f.hf_ratio < 0.2  # 300Hz 톤은 고주파가 거의 없음


def test_guess_follows_the_dominant_error_kind():
    from app.evaluation.error_analysis import SegmentErrors, guess_error_type

    assert guess_error_type(SegmentErrors(correct=5, insertions=1), 6) is None  # 오류 1자는 추정 안 함
    g = guess_error_type(SegmentErrors(insertions=5), 5)
    assert g.category == "hallucination" and not g.mixed
    assert guess_error_type(SegmentErrors(correct=3, deletions=6, substitutions=1), 4).category == "omission"
    assert guess_error_type(SegmentErrors(correct=3, substitutions=4), 7).category == "acoustic"
    g = guess_error_type(SegmentErrors(correct=3, substitutions=2, deletions=2, insertions=1), 6)
    assert g.mixed and g.category == "acoustic"  # 동점은 잘못 들음
    # 길이가 다른 단어로 잘못 들음: 치환 3 · 추가 3은 지어냄이 아니다
    g = guess_error_type(SegmentErrors(correct=10, substitutions=3, insertions=3), 16)
    assert g.category == "acoustic" and not g.mixed
    assert guess_error_type(SegmentErrors(correct=10, substitutions=2, insertions=3), 15).category == "hallucination"


def test_hallucinated_segment_is_guessed_from_alignment():
    from app.evaluation.error_analysis import guess_error_type

    res = align_reference("안녕하세요", ["안녕하세요", "감사합니다"], [None, None])
    assert guess_error_type(res.segments[0], 5) is None
    assert guess_error_type(res.segments[1], 5).category == "hallucination"
