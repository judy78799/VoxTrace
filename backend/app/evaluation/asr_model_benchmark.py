"""
ASR 모델 선정 벤치마크 (Phase 3)

MLX Whisper 후보 모델을 같은 음성으로 돌려 속도, 최대 메모리, CER을 비교한다.

설계 원칙
- 다운로드와 측정 분리: 모든 모델을 먼저 받은 뒤 측정한다 (시간에 다운로드 미포함).
- 로딩과 추론 분리: 모델 로딩 시간과 전사 시간을 따로 기록한다.
- 실행마다 별도 프로세스: 앞 모델이 메모리에 남아 다음 측정을 오염시키지 않는다.
- 현재 백엔드 기준점 포함: asr.py와 같은 기본 디코딩 설정의 medium을 함께 돌린다.
  → "모델 변경 효과"와 "디코딩 파라미터 변경 효과"를 분리해서 볼 수 있다.
- 원본 음성은 읽기만 한다. 결과는 data/benchmarks/ (git 제외) 에 저장한다.

사용법 (backend/ 에서):
    poetry run python -m app.evaluation.asr_model_benchmark \\
        --audio /path/to/audio_6min.wav \\
        --hf-home /Volumes/SHELTER/hf_cache \\
        --reference /path/to/reference.txt \\
        --clip-seconds 120

    --reference    : 정답 텍스트 (없으면 CER 생략). 줄 앞 "화자: " 라벨은 자동 제거
    --rescore DIR  : 측정 없이 기존 결과 폴더를 --reference 로 다시 채점
    --clip-seconds : 앞 N초만 전사 (정답을 앞부분만 받아 적었을 때 맞춰서 사용)
    --runs         : 측정할 실행 이름만 골라서 (기본: 전부)
    --repeat       : 실행당 반복 횟수 (기본 1, 속도 편차를 보려면 2~3)
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import re
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

# ---------------------------------------------------------------------------
# 실행 구성
# ---------------------------------------------------------------------------

# mlx_whisper.transcribe 기본값 = 현재 backend/app/models/asr.py 설정
DEFAULT_PARAMS: Dict[str, Any] = {}

# 반복/환각 억제용 안정화 설정
STABLE_PARAMS: Dict[str, Any] = {
    "condition_on_previous_text": False,  # 앞 구간 오류가 뒤로 전염되는 것 차단
    "compression_ratio_threshold": 2.0,   # 반복 발생 시 더 빨리 temperature fallback
    "no_speech_threshold": 0.6,
}

RUNS: List[Dict[str, Any]] = [
    # 현재 백엔드 그대로 (기준점)
    {"name": "medium__default", "repo": "mlx-community/whisper-medium", "params": DEFAULT_PARAMS},
    # 같은 모델, 파라미터만 변경 → 파라미터 효과
    {"name": "medium__stable", "repo": "mlx-community/whisper-medium", "params": STABLE_PARAMS},
    # 후보 모델 (안정화 설정)
    {"name": "large-v3-turbo__stable", "repo": "mlx-community/whisper-large-v3-turbo", "params": STABLE_PARAMS},
    {"name": "large-v3-8bit__stable", "repo": "mlx-community/whisper-large-v3-mlx-8bit", "params": STABLE_PARAMS},
    {"name": "large-v3-fp16__stable", "repo": "mlx-community/whisper-large-v3-mlx", "params": STABLE_PARAMS},
]

LANGUAGE = "ko"
SAMPLE_RATE = 16000
LOW_LOGPROB = -1.0       # 이 값보다 낮은 avg_logprob 구간 = 불확실
HIGH_COMPRESSION = 2.4   # 이 값보다 높은 compression_ratio 구간 = 반복 의심


# ---------------------------------------------------------------------------
# 지표
# ---------------------------------------------------------------------------

SPEAKER_LABEL = re.compile(r"^[^:\n]{1,20}:\s*", re.MULTILINE)


def load_reference(path: str) -> str:
    """
    정답 텍스트 로딩. 줄 앞 화자 라벨("박민영: ")은 발화가 아니므로 제거한다.
    (원본 파일은 수정하지 않음)
    """
    text = Path(path).read_text(encoding="utf-8")
    return SPEAKER_LABEL.sub("", text)


def compute_cer(reference: str, hypothesis: str) -> Dict[str, Any]:
    """문자 단위 CER (공백·문장부호 무시) — metrics.calculate_cer 사용"""
    from app.evaluation.metrics import calculate_cer

    return calculate_cer(reference, hypothesis)


# ---------------------------------------------------------------------------
# Worker: 별도 프로세스에서 실행 1회
# ---------------------------------------------------------------------------

def worker(run_name: str, audio_path: str, clip_seconds: Optional[float], out_path: str) -> None:
    run = next(r for r in RUNS if r["name"] == run_name)

    import mlx.core as mx
    import mlx_whisper
    from mlx_whisper.audio import load_audio
    from mlx_whisper.transcribe import ModelHolder

    # 음성 로딩 (원본 파일은 읽기만 함)
    audio = load_audio(audio_path)
    if clip_seconds:
        audio = audio[: int(clip_seconds * SAMPLE_RATE)]
    audio_duration = len(audio) / SAMPLE_RATE

    mx.reset_peak_memory()

    # 1) 모델 로딩 (transcribe 가 쓰는 캐시를 미리 채움 → 이후 시간은 순수 추론)
    t0 = time.perf_counter()
    ModelHolder.get_model(run["repo"], mx.float16)
    load_sec = time.perf_counter() - t0
    load_peak_gb = mx.get_peak_memory() / 1e9

    # 2) 전사
    t1 = time.perf_counter()
    result = mlx_whisper.transcribe(
        audio,
        path_or_hf_repo=run["repo"],
        language=LANGUAGE,
        verbose=None,
        **run["params"],
    )
    infer_sec = time.perf_counter() - t1
    peak_gb = mx.get_peak_memory() / 1e9

    segments = [
        {
            "start": s["start"],
            "end": s["end"],
            "text": s["text"],
            "avg_logprob": s.get("avg_logprob"),
            "no_speech_prob": s.get("no_speech_prob"),
            "compression_ratio": s.get("compression_ratio"),
            "temperature": s.get("temperature"),
        }
        for s in result.get("segments", [])
    ]

    record = {
        "run": run_name,
        "repo": run["repo"],
        "params": run["params"],
        "language": LANGUAGE,
        "audio_path": audio_path,
        "audio_duration_sec": audio_duration,
        "clip_seconds": clip_seconds,
        "load_sec": load_sec,
        "infer_sec": infer_sec,
        "rtf": infer_sec / audio_duration if audio_duration else None,
        "load_peak_memory_gb": load_peak_gb,
        "peak_memory_gb": peak_gb,
        "num_segments": len(segments),
        "low_confidence_segments": sum(
            1 for s in segments if s["avg_logprob"] is not None and s["avg_logprob"] < LOW_LOGPROB
        ),
        "repetition_suspect_segments": sum(
            1 for s in segments if s["compression_ratio"] is not None and s["compression_ratio"] > HIGH_COMPRESSION
        ),
        "fallback_segments": sum(1 for s in segments if (s["temperature"] or 0) > 0),
        "text": result["text"].strip(),
        "segments": segments,
        "versions": {
            "mlx": mx.__version__,
            "mlx_whisper": _pkg_version("mlx-whisper"),
        },
    }
    Path(out_path).write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")


def _pkg_version(name: str) -> Optional[str]:
    try:
        from importlib.metadata import version
        return version(name)
    except Exception:
        return None


# ---------------------------------------------------------------------------
# 오케스트레이터
# ---------------------------------------------------------------------------

def predownload(repos: List[str]) -> None:
    from huggingface_hub import snapshot_download

    for repo in dict.fromkeys(repos):
        print(f"⬇️  다운로드/확인: {repo}")
        path = snapshot_download(repo)
        print(f"   → {path}")


def write_summary(out_dir: Path, records: List[Dict[str, Any]], has_reference: bool) -> Path:
    lines = [
        f"# ASR 모델 벤치마크 결과 ({out_dir.name})",
        "",
        f"- 음성: `{records[0]['audio_path']}` ({records[0]['audio_duration_sec']:.1f}초"
        + (f", 앞 {records[0]['clip_seconds']}초만" if records[0]["clip_seconds"] else "")
        + ")",
        f"- 장비: {platform.machine()} / {platform.platform()}",
        f"- 시간은 다운로드 제외. 로딩과 추론을 분리 측정. 실행마다 별도 프로세스.",
        f"- 불확실 구간: avg_logprob < {LOW_LOGPROB}, 반복 의심: compression_ratio > {HIGH_COMPRESSION}, "
        "fallback: temperature > 0 으로 재디코딩된 구간",
        "",
    ]
    header = "| 실행 | 반복 | 로딩(s) | 추론(s) | RTF | 최대 메모리(GB) |"
    sep = "|---|---|---|---|---|---|"
    if has_reference:
        header += " CER | S/D/I |"
        sep += "---|---|"
    header += " 불확실 | 반복 의심 | fallback | 구간 수 |"
    sep += "---|---|---|---|"
    lines += [header, sep]

    for r in records:
        row = (
            f"| {r['run']} | {r['repeat']} | {r['load_sec']:.1f} | {r['infer_sec']:.1f} | "
            f"{r['rtf']:.3f} | {r['peak_memory_gb']:.2f} |"
        )
        if has_reference:
            c = r.get("cer_detail")
            row += (
                f" {c['cer'] * 100:.2f}% | {c['substitutions']}/{c['deletions']}/{c['insertions']} |"
                if c else " - | - |"
            )
        row += (
            f" {r['low_confidence_segments']} | {r['repetition_suspect_segments']} | "
            f"{r['fallback_segments']} | {r['num_segments']} |"
        )
        lines.append(row)

    lines += ["", "## 앞부분 미리보기", ""]
    for r in records:
        if r["repeat"] == 1:
            lines.append(f"- **{r['run']}**: {r['text'][:150]}…")

    path = out_dir / "summary.md"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def rescore(out_dir: Path, reference: str) -> None:
    """측정을 다시 돌리지 않고 저장된 전사 결과에 CER 만 다시 계산"""
    records = []
    for json_path in sorted(out_dir.glob("*.json")):
        rec = json.loads(json_path.read_text(encoding="utf-8"))
        rec.setdefault("repeat", 1)
        rec["cer_detail"] = compute_cer(reference, rec["text"])
        json_path.write_text(json.dumps(rec, ensure_ascii=False, indent=2), encoding="utf-8")
        records.append(rec)
    if not records:
        sys.exit(f"❌ 결과 JSON 이 없습니다: {out_dir}")
    order = {r["name"]: i for i, r in enumerate(RUNS)}
    records.sort(key=lambda r: (order.get(r["run"], 99), r["repeat"]))
    summary = write_summary(out_dir, records, True)
    print(summary.read_text(encoding="utf-8"))
    print(f"📄 요약: {summary}")


def main() -> None:
    parser = argparse.ArgumentParser(description="MLX Whisper 모델 선정 벤치마크")
    parser.add_argument("--audio", help="측정할 음성 파일")
    parser.add_argument("--reference", help="정답 텍스트 파일 (UTF-8)")
    parser.add_argument("--clip-seconds", type=float, help="앞 N초만 전사")
    parser.add_argument("--hf-home", help="HF 모델 캐시 위치 (예: /Volumes/SHELTER/hf_cache)")
    parser.add_argument("--runs", nargs="+", choices=[r["name"] for r in RUNS], help="측정할 실행")
    parser.add_argument("--repeat", type=int, default=1, help="실행당 반복 횟수")
    parser.add_argument("--out-dir", help="결과 폴더 (기본: data/benchmarks/<시각>)")
    parser.add_argument("--skip-download", action="store_true", help="사전 다운로드 생략")
    parser.add_argument("--rescore", metavar="DIR", help="이미 끝난 결과 폴더를 --reference 로 다시 채점")
    # 내부용
    parser.add_argument("--worker", help=argparse.SUPPRESS)
    parser.add_argument("--worker-out", help=argparse.SUPPRESS)
    args = parser.parse_args()

    if args.hf_home:
        if not Path(args.hf_home).parent.exists():
            sys.exit(f"❌ HF_HOME 상위 경로가 없습니다 (외장 드라이브 연결 확인): {args.hf_home}")
        os.environ["HF_HOME"] = args.hf_home  # 자식 프로세스에도 상속됨

    if args.rescore:
        if not args.reference:
            sys.exit("❌ --rescore 에는 --reference 가 필요합니다")
        rescore(Path(args.rescore), load_reference(args.reference))
        return

    if not args.audio:
        sys.exit("❌ --audio 가 필요합니다")
    audio_path = str(Path(args.audio).resolve())

    if args.worker:
        worker(args.worker, audio_path, args.clip_seconds, args.worker_out)
        return

    if not Path(audio_path).is_file():
        sys.exit(f"❌ 음성 파일이 없습니다: {audio_path}")

    import shutil
    if shutil.which("ffmpeg") is None:  # mlx_whisper.load_audio 가 ffmpeg 로 디코딩함
        sys.exit("❌ ffmpeg 를 PATH 에서 찾을 수 없습니다 (brew install ffmpeg / PATH 확인)")

    reference = None
    if args.reference:
        reference = load_reference(args.reference)

    runs = [r for r in RUNS if not args.runs or r["name"] in args.runs]

    project_root = Path(__file__).resolve().parents[3]
    out_dir = Path(args.out_dir) if args.out_dir else (
        project_root / "data" / "benchmarks" / datetime.now().strftime("%Y%m%d-%H%M%S")
    )
    out_dir.mkdir(parents=True, exist_ok=True)

    print(f"🎧 음성: {audio_path}")
    print(f"📁 결과: {out_dir}")
    print(f"📦 HF_HOME: {os.environ.get('HF_HOME', '(기본 ~/.cache/huggingface)')}")
    print("=" * 60)

    if not args.skip_download:
        predownload([r["repo"] for r in runs])
        print("=" * 60)

    records: List[Dict[str, Any]] = []
    for run in runs:
        for i in range(1, args.repeat + 1):
            tag = f"{run['name']}" + (f"__r{i}" if args.repeat > 1 else "")
            json_path = out_dir / f"{tag}.json"
            print(f"\n▶️  {tag}  ({run['repo']})")

            cmd = [
                sys.executable, "-m", "app.evaluation.asr_model_benchmark",
                "--audio", audio_path,
                "--worker", run["name"],
                "--worker-out", str(json_path),
            ]
            if args.clip_seconds:
                cmd += ["--clip-seconds", str(args.clip_seconds)]
            if args.hf_home:
                cmd += ["--hf-home", args.hf_home]

            proc = subprocess.run(cmd, cwd=Path(__file__).resolve().parents[2])
            if proc.returncode != 0 or not json_path.exists():
                print(f"   ❌ 실패 (exit {proc.returncode}) — 건너뜀")
                continue

            rec = json.loads(json_path.read_text(encoding="utf-8"))
            rec["repeat"] = i
            if reference is not None:
                rec["cer_detail"] = compute_cer(reference, rec["text"])
            json_path.write_text(json.dumps(rec, ensure_ascii=False, indent=2), encoding="utf-8")
            (out_dir / f"{tag}.txt").write_text(rec["text"], encoding="utf-8")
            records.append(rec)

            msg = (
                f"   로딩 {rec['load_sec']:.1f}s | 추론 {rec['infer_sec']:.1f}s | "
                f"RTF {rec['rtf']:.3f} | 최대 메모리 {rec['peak_memory_gb']:.2f}GB"
            )
            if "cer_detail" in rec:
                msg += f" | CER {rec['cer_detail']['cer'] * 100:.2f}%"
            print(msg)

    if not records:
        sys.exit("❌ 성공한 실행이 없습니다.")

    summary = write_summary(out_dir, records, reference is not None)
    print("\n" + "=" * 60)
    print(summary.read_text(encoding="utf-8"))
    print(f"📄 요약: {summary}")


if __name__ == "__main__":
    main()
