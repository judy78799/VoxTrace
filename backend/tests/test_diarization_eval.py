"""시각 없는 화자 라벨 정답으로 화자 분리를 채점하는 로직"""

import pytest

from app.evaluation.diarization_eval import (
    labeled_reference_chars,
    score_speakers,
    words_with_reference_speaker,
)

REF = "가: 안녕하세요 (웃음)\n나: 네 반갑습니다\n이어지는 말\n가: 좋아요"


def w(word, start, end):
    return {"word": word, "start": start, "end": end, "probability": 0.9}


def test_reference_chars_carry_line_speaker():
    text, spk = labeled_reference_chars(REF)
    assert text == "안녕하세요네반갑습니다이어지는말좋아요"
    assert spk[:5] == ["가"] * 5 and spk[5:16] == ["나"] * 11 and spk[-3:] == ["가"] * 3


def test_words_get_reference_speaker_and_hallucinations_get_none():
    words = [w(" 안녕하세요", 0, 1), w(" 네", 1.5, 1.7), w(" 반갑습니다", 1.7, 2.5),
             w(" 감사합니다", 3, 4), w(" 좋아요", 5, 6)]
    tw = words_with_reference_speaker("가: 안녕하세요\n나: 네 반갑습니다\n가: 좋아요", words)
    assert [t.ref_speaker for t in tw] == ["가", "나", "나", None, "가"]


def test_score_maps_labels_one_to_one():
    words = [w(" 안녕하세요", 0, 1), w(" 네", 1.5, 1.7), w(" 반갑습니다", 1.7, 2.5), w(" 좋아요", 5, 6)]
    tw = words_with_reference_speaker("가: 안녕하세요\n나: 네 반갑습니다\n가: 좋아요", words)
    # 화자 분리는 이름이 달라도 1:1로 맞추고, 마지막 단어는 어떤 화자도 없는 시각
    turns = [(0.0, 1.2, "S1"), (1.4, 2.6, "S0")]
    sc = score_speakers(tw, turns)
    assert sc.mapping == {"S0": "나", "S1": "가"}
    assert sc.scored_chars == 5 + 1 + 5 + 3
    assert sc.correct_chars == 11 and sc.unassigned_chars == 3
    assert sc.accuracy == pytest.approx(11 / 14)
    assert sc.per_speaker["가"]["accuracy"] == pytest.approx(5 / 8)
