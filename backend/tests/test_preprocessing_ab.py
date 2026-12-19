"""전처리 비교 실험: 구간은 소리 특징으로만 고르고, 짝 비교는 같은 구간끼리"""

import numpy as np

from app.evaluation.preprocessing_ab import Window, paired, select_windows


def w(key, rel, stoi):
    return Window(key=key, file_id="f", kind="segment", start=0, end=1, lo=0, hi=1, reference="가나다라마",
                  ref_chars=5, rel_level_db=rel, stoi=stoi)


def test_select_quiet_then_unclear_among_normal_level():
    cands = [w("q1", -20, 0.9), w("q2", -15, 0.2), w("n1", 0, 0.3), w("n2", 1, 0.8), w("mid", -8, 0.1)]
    chosen = {x.key: x.group for x in select_windows(cands, per_group=2)}
    # 조용한 두 구간이 L. 'mid'는 STOI가 가장 낮아도 보통 음량이 아니라(-6 dB 미만) U에서 빠진다
    assert chosen == {"q1": "L", "q2": "L", "n1": "U", "n2": "U"}


def test_paired_counts_and_interval():
    a = np.array([2.0, 2.0, 2.0, 2.0])
    x = np.array([1.0, 2.0, 3.0, 0.0])
    n = np.array([10.0, 10.0, 10.0, 10.0])
    p = paired(a, x, n)
    assert (p["better"], p["worse"], p["same"]) == (2, 1, 1)
    assert abs(p["diff"] - (-2 / 40)) < 1e-9
    assert p["ci"][0] <= p["diff"] <= p["ci"][1]
