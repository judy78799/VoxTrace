"""calculate_swer: 예측 띄어쓰기를 정답 기준으로 맞춘 어절 단위 WER"""

import pytest

from app.evaluation.metrics import calculate_swer, calculate_wer, space_normalize_hypothesis


def test_spacing_only_difference_is_not_an_error():
    ref, hyp = "음성 인식 결과를 확인합니다", "음성인식 결과를 확인 합니다"
    assert calculate_wer(ref, hyp)["wer"] > 0  # 일반 WER은 띄어쓰기도 오류로 집계
    result = calculate_swer(ref, hyp)
    assert result["swer"] == 0.0
    assert result["normalized_hypothesis"] == ref


def test_wrong_character_makes_whole_word_wrong():
    # 띄어쓰기 차이는 무시되고, 글자가 틀린 어절 하나만 치환으로 남는다
    result = calculate_swer("음성 인식 결과를 확인합니다", "음성인식 결과를 확인 함니다")
    assert result["swer"] == pytest.approx(1 / 4)
    assert (result["substitutions"], result["deletions"], result["insertions"]) == (1, 0, 0)


def test_punctuation_is_ignored():
    assert calculate_swer("안녕하세요. 반갑습니다!", "안녕하세요 반갑 습니다?")["swer"] == 0.0


def test_separately_spaced_extra_word_is_an_insertion():
    for hyp in ("음 오늘은 날씨가 좋다", "오늘은 정말 날씨가 좋다", "오늘은 날씨가 좋다 정말"):
        result = calculate_swer("오늘은 날씨가 좋다", hyp)
        assert (result["substitutions"], result["deletions"], result["insertions"]) == (0, 0, 1), hyp


def test_missing_word_is_a_deletion():
    result = calculate_swer("오늘은 날씨가 좋다", "오늘은 좋다")
    assert (result["substitutions"], result["deletions"], result["insertions"]) == (0, 1, 0)
    assert result["total_words"] == 3


def test_empty_hypothesis_deletes_everything():
    assert space_normalize_hypothesis("오늘은 날씨가", "") == ""
    assert calculate_swer("오늘은 날씨가", " . ")["swer"] == 1.0


def test_empty_reference_raises():
    with pytest.raises(ValueError):
        calculate_swer("  . ", "가나다")
