"""
지각 품질(PESQ) 추정과 전사 오류의 관계 분석

PESQ 는 원래 깨끗한 원본과 비교하는 지표(full-reference)라 실제 녹음에는 쓸 수 없다.
대신 TorchAudio-SQUIM(objective)으로 원본 없이 PESQ·STOI·SI-SDR 을 추정한다.
(Kumar et al., "TorchAudio-Squim", ICASSP 2023. torchaudio 에 포함되어 추가 패키지 없음)

질문: 추정 PESQ 가 낮은 구간에서 전사 오류(CER)가 실제로 높은가?
      기존 추정 SNR 보다 CER 을 더 잘 설명하는가?

방법
- 구간 = ASR 벤치마크 결과(JSON)의 전사 구간. 정답을 구간에 정렬해 구간별 CER 계산
  (error_analysis.align_reference, CER 과 같은 정규화)
- 구간 오디오마다 SQUIM 추정 PESQ/STOI/SI-SDR, 같은 구간의 추정 SNR(error_analysis)
- 지표별 Spearman 순위 상관 (녹음별 / 합침 / 녹음 안 순위로 합침)
- 지표별 5분위 합산 CER (선형 관계인지 문턱 관계인지)
- 순위 회귀 R²: 지표 조합이 구간 CER 순위를 얼마나 설명하는가 (녹음 구분 포함)
- 1초 미만 구간, 정답 글자가 5자 미만으로 대응한 구간(지어낸 말 포함)은 제외

원본 오디오는 읽기만 한다. 결과는 data/benchmarks/<시각>-perceptual/ (git 제외).

같은 오디오가 겹치는 녹음(예: 전체 녹음과 그 앞부분)을 함께 넣으면 '합침' 값에
같은 구간이 두 번 들어가므로 겹치지 않는 녹음만 넣는다.

사용법 (backend/ 에서):
    poetry run python -m app.evaluation.perceptual_quality \\
        --case 오디오 정답.txt 벤치마크결과.json \\
        --case ...
"""

from __future__ import annotations

import argparse
import json
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

import numpy as np

from app.evaluation.error_analysis import (
    SAMPLE_RATE,
    FRAME,
    acoustic_features,
    align_reference,
    frame_power,
    noise_floor_power,
)

MIN_SEGMENT_SEC = 1.0
MIN_REF_CHARS = 5
# PESQ(MOS-LQO) 구간대: 1.0~4.5 척도
PESQ_BINS = [(0.0, 1.5), (1.5, 2.0), (2.0, 2.5), (2.5, 3.0), (3.0, 5.0)]


def load_squim():
    import torch
    from torchaudio.pipelines import SQUIM_OBJECTIVE

    model = SQUIM_OBJECTIVE.get_model().eval()
    assert SQUIM_OBJECTIVE.sample_rate == SAMPLE_RATE
    return torch, model


def squim_scores(torch, model, piece: np.ndarray) -> Dict[str, float]:
    with torch.inference_mode():
        stoi, pesq, si_sdr = model(torch.from_numpy(piece).float().unsqueeze(0))
    return {"stoi": float(stoi[0]), "pesq": float(pesq[0]), "si_sdr": float(si_sdr[0])}


def analyze_case(torch, model, audio_path: str, reference_path: str, result_path: str) -> List[Dict[str, Any]]:
    from app.utils.audio import load_audio_16k_mono

    audio = load_audio_16k_mono(audio_path)
    reference = Path(reference_path).read_text(encoding="utf-8")
    rec = json.loads(Path(result_path).read_text(encoding="utf-8"))
    segments = rec["segments"]

    alignment = align_reference(
        reference,
        [s["text"] for s in segments],
        [s.get("words") for s in segments],
    )

    # 잡음 바닥: 전사 구간 밖 프레임 기준 (error_analysis 와 같은 방식)
    power = frame_power(audio)
    speech = np.zeros(len(power), dtype=bool)
    for s in segments:
        speech[int(s["start"] * SAMPLE_RATE) // FRAME: int(s["end"] * SAMPLE_RATE) // FRAME] = True
    noise_power = noise_floor_power(power, speech)

    rows = []
    for seg, err in zip(segments, alignment.segments):
        dur = seg["end"] - seg["start"]
        if dur < MIN_SEGMENT_SEC or err.ref_chars < MIN_REF_CHARS:
            continue
        piece = audio[int(seg["start"] * SAMPLE_RATE): int(seg["end"] * SAMPLE_RATE)]
        q = squim_scores(torch, model, piece)
        ac = acoustic_features(audio, seg["start"], seg["end"], noise_power)
        rows.append({
            "case": Path(audio_path).stem,
            "start": seg["start"],
            "end": seg["end"],
            "text": seg["text"].strip(),
            **q,
            "snr_db": ac.snr_db,
            "level_dbfs": ac.level_dbfs,
            "hf_ratio": ac.hf_ratio,
            "duration": dur,
            "chars_per_sec": err.ref_chars / dur,
            "ref_chars": err.ref_chars,
            "errors": err.errors,
            "cer": err.cer,
        })
    return rows


def spearman(rows: List[Dict[str, Any]], key: str) -> Optional[Dict[str, float]]:
    from scipy.stats import spearmanr

    pairs = [(r[key], r["cer"]) for r in rows if r.get(key) is not None and r.get("cer") is not None]
    if len(pairs) < 10:
        return None
    rho, p = spearmanr([a for a, _ in pairs], [b for _, b in pairs])
    return {"rho": float(rho), "p": float(p), "n": len(pairs)}


METRICS = [
    ("pesq", "추정 PESQ"), ("stoi", "추정 STOI"), ("si_sdr", "추정 SI-SDR"), ("snr_db", "추정 SNR"),
    ("level_dbfs", "음량(dBFS)"), ("hf_ratio", "고주파 비율"), ("duration", "구간 길이"),
    ("chars_per_sec", "말 속도(자/초)"),
]
SQUIM_KEYS = ["pesq", "stoi", "si_sdr"]


def within_case_spearman(rows: List[Dict[str, Any]], key: str) -> Optional[Dict[str, float]]:
    """녹음마다 순위를 0~1로 바꿔 합친 뒤 상관 (녹음 간 차이를 뺀 녹음 안 관계)"""
    from scipy.stats import rankdata, spearmanr

    xs: List[float] = []
    ys: List[float] = []
    for case in dict.fromkeys(r["case"] for r in rows):
        rs = [r for r in rows if r["case"] == case and r.get(key) is not None]
        if len(rs) < 2:
            continue
        xs += list(rankdata([r[key] for r in rs]) / len(rs))
        ys += list(rankdata([r["cer"] for r in rs]) / len(rs))
    if len(xs) < 10:
        return None
    rho, p = spearmanr(xs, ys)
    return {"rho": float(rho), "p": float(p), "n": len(xs)}


def quintile_cer(rows: List[Dict[str, Any]], key: str) -> List[tuple]:
    """(구간 하한, 합산 CER) × 5, 낮은 값 → 높은 값"""
    rs = sorted((r for r in rows if r.get(key) is not None), key=lambda r: r[key])
    out = []
    for i in range(5):
        part = rs[len(rs) * i // 5: len(rs) * (i + 1) // 5]
        if part:
            out.append((part[0][key], pooled_cer(part)))
    return out


def rank_r2(rows: List[Dict[str, Any]], keys: List[str]) -> float:
    """구간 CER 순위를 지표 순위(+녹음 더미)로 선형 회귀한 R²"""
    from scipy.stats import rankdata

    rs = [r for r in rows if all(r.get(k) is not None for k in keys)]
    y = rankdata([r["cer"] for r in rs])
    cases = list(dict.fromkeys(r["case"] for r in rs))
    cols = [np.ones(len(rs))]
    cols += [rankdata([r[k] for r in rs]) for k in keys]
    cols += [np.array([1.0 if r["case"] == c else 0.0 for r in rs]) for c in cases[1:]]
    X = np.column_stack(cols)
    beta, *_ = np.linalg.lstsq(X, y, rcond=None)
    return float(1 - (y - X @ beta).var() / y.var())


def pooled_cer(rows: List[Dict[str, Any]]) -> Optional[float]:
    ref = sum(r["ref_chars"] for r in rows)
    return sum(r["errors"] for r in rows) / ref if ref else None


def write_summary(out_dir: Path, rows: List[Dict[str, Any]], cases: List[List[str]]) -> Path:
    keys = METRICS
    groups = {"전체": rows}
    for c in dict.fromkeys(r["case"] for r in rows):
        groups[c] = [r for r in rows if r["case"] == c]

    lines = [
        f"# 지각 품질(추정 PESQ)과 전사 오류 ({out_dir.name})",
        "",
        "- PESQ/STOI/SI-SDR: TorchAudio-SQUIM objective 추정값 (원본 없는 추정, 실제 PESQ 아님)",
        "- SNR: error_analysis 추정 (전사 구간 밖 잡음 바닥 기준)",
        "- CER: 정답을 전사 구간에 정렬한 구간별 값. 구간 사이에서 통째로 빠진 정답은 포함되지 않음",
        f"- 제외: {MIN_SEGMENT_SEC}초 미만 구간, 대응 정답 {MIN_REF_CHARS}자 미만 구간 (지어낸 말 포함)",
        "- 대상:",
    ]
    lines += [f"  - `{Path(a).name}` / `{Path(r).name}` / `{Path(j).parent.name}/{Path(j).name}`" for a, r, j in cases]
    lines += ["", "## 녹음별 평균", "", "| 녹음 | 구간 | 시간(분) | PESQ | STOI | SI-SDR(dB) | SNR(dB) | 합산 CER |", "|---|---|---|---|---|---|---|---|"]
    for name, rs in groups.items():
        dur = sum(r["end"] - r["start"] for r in rs)
        w = [r["end"] - r["start"] for r in rs]
        avg = lambda k: np.average([r[k] for r in rs], weights=w)  # noqa: E731
        lines.append(
            f"| {name} | {len(rs)} | {dur / 60:.1f} | {avg('pesq'):.2f} | {avg('stoi'):.3f} | "
            f"{avg('si_sdr'):.1f} | {avg('snr_db'):.1f} | {pooled_cer(rs) * 100:.1f}% |"
        )

    lines += ["", "## 구간 CER 과의 순위 상관 (Spearman ρ, 음수 = 품질이 높을수록 오류 적음)", ""]
    lines += [
        "| 지표 | " + " | ".join(groups) + " | 녹음 안 순위로 합침 |",
        "|---|" + "---|" * (len(groups) + 1),
    ]
    fmt = lambda s: f"{s['rho']:+.2f} (p={s['p']:.3f}, n={s['n']})" if s else "-"  # noqa: E731
    for key, label in keys:
        cells = [fmt(spearman(rs, key)) for rs in groups.values()]
        cells.append(fmt(within_case_spearman(rows, key)))
        lines.append(f"| {label} | " + " | ".join(cells) + " |")

    lines += [
        "",
        "## 5분위별 합산 CER (전체, 낮은 값 → 높은 값)",
        "",
        "선형이면 단계마다 고르게 변하고, 문턱이면 한 지점에서 크게 바뀐다. 괄호는 그 분위의 하한.",
        "",
        "| 지표 | 1 | 2 | 3 | 4 | 5 |",
        "|---|---|---|---|---|---|",
    ]
    for key, label in keys:
        q = quintile_cer(rows, key)
        lines.append(f"| {label} | " + " | ".join(f"{c * 100:.1f}% ({lo:.3g}~)" for lo, c in q) + " |")

    lines += [
        "",
        "## 순위 회귀 R² (구간 CER 순위를 얼마나 설명하는가, 녹음 구분 포함)",
        "",
        "| 넣은 지표 | R² |",
        "|---|---|",
    ]
    combos = [
        ("녹음 구분만", []),
        ("추정 SNR", ["snr_db"]),
        ("추정 PESQ", ["pesq"]),
        ("추정 STOI", ["stoi"]),
        ("추정 SI-SDR", ["si_sdr"]),
        ("SQUIM 3종", SQUIM_KEYS),
        ("SQUIM 3종 + SNR", SQUIM_KEYS + ["snr_db"]),
        ("모든 지표", [k for k, _ in METRICS]),
    ]
    for label, ks in combos:
        lines.append(f"| {label} | {rank_r2(rows, ks) * 100:.1f}% |")

    lines += ["", "## 추정 PESQ 구간대별 합산 CER (전체)", "", "| PESQ | 구간 수 | 시간(분) | 합산 CER |", "|---|---|---|---|"]
    for lo, hi in PESQ_BINS:
        rs = [r for r in rows if lo <= r["pesq"] < hi]
        if not rs:
            continue
        lines.append(
            f"| {lo:.1f}–{hi:.1f} | {len(rs)} | {sum(r['end'] - r['start'] for r in rs) / 60:.1f} | "
            f"{pooled_cer(rs) * 100:.1f}% |"
        )

    lines += ["", "## 추정 PESQ 가 가장 낮은 구간 10개", "", "| 녹음 | 시간 | PESQ | SNR | CER | 전사 |", "|---|---|---|---|---|---|"]
    for r in sorted(rows, key=lambda r: r["pesq"])[:10]:
        lines.append(
            f"| {r['case']} | {r['start']:.0f}–{r['end']:.0f}s | {r['pesq']:.2f} | {r['snr_db']:.1f} | "
            f"{r['cer'] * 100:.0f}% | {r['text'][:40]} |"
        )

    path = out_dir / "summary.md"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def main() -> None:
    parser = argparse.ArgumentParser(description="추정 PESQ 와 전사 오류의 관계 분석")
    parser.add_argument("--case", nargs=3, action="append", required=True,
                        metavar=("AUDIO", "REFERENCE", "RESULT_JSON"))
    parser.add_argument("--out-dir", help="결과 폴더 (기본: data/benchmarks/<시각>-perceptual)")
    args = parser.parse_args()

    project_root = Path(__file__).resolve().parents[3]
    out_dir = Path(args.out_dir) if args.out_dir else (
        project_root / "data" / "benchmarks" / (datetime.now().strftime("%Y%m%d-%H%M%S") + "-perceptual")
    )
    out_dir.mkdir(parents=True, exist_ok=True)

    torch, model = load_squim()
    rows: List[Dict[str, Any]] = []
    for audio, ref, result in args.case:
        print(f"▶️  {Path(audio).name}")
        case_rows = analyze_case(torch, model, audio, ref, result)
        print(f"   구간 {len(case_rows)}개")
        rows += case_rows

    (out_dir / "segments.json").write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
    summary = write_summary(out_dir, rows, args.case)
    print(summary.read_text(encoding="utf-8"))
    print(f"📄 요약: {summary}")


if __name__ == "__main__":
    main()
