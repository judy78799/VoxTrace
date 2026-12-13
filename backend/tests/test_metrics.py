"""calculate_cer 회귀 테스트 (이전 구현은 단어 단위 WER 을 CER 로 반환했음)"""

import pytest

from app.evaluation.metrics import calculate_cer


def test_cer_is_character_level_not_word_level():
    # 한 어절 안에서 한 글자만 틀림: 단어 단위면 1/1 = 100%, 문자 단위면 1/4 = 25%
    result = calculate_cer("가나다라", "가나다마")
    assert result["cer"] == pytest.approx(0.25)
    assert result["substitutions"] == 1
    assert result["total_chars"] == 4


def test_cer_ignores_spacing_and_punctuation():
    result = calculate_cer("안녕하세요. 오늘은 음성 인식", "안녕하세요? 오늘은 음성인식")
    assert result["cer"] == 0.0


def test_cer_counts_deletions_and_insertions():
    assert calculate_cer("가나다", "가다")["deletions"] == 1
    assert calculate_cer("가나다", "가나다라")["insertions"] == 1


def test_cer_empty_reference_raises():
    with pytest.raises(ValueError):
        calculate_cer("  . ", "가나다")
