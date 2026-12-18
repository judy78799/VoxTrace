"""
화자 분리 벤치마크: 같은 녹음·같은 정답으로 엔진과 설정을 비교한다.

    poetry run python -m app.evaluation.diarization_benchmark --transcript <id 앞부분> \
        --engine sherpa --embedding 3dspeaker --num-speakers 2

- 녹음은 이 컴퓨터에서만 처리한다 (모델 다운로드 외 네트워크 없음)
- 결과는 backend/data/experiments/diarization/results.jsonl에 한 줄씩 쌓인다 (git 제외)
- 공개 저장소에 올릴 요약에는 화자 실명 대신 A, B …를 쓴다 (--anonymize 기본)
- 채점 방법: app/evaluation/diarization_eval.py
- pyannote는 numpy 2를 요구해 이 환경(mlx-whisper, numpy 1.26)과 따로 설치한다.
  별도 환경에서 --engine pyannote --dump-only로 화자 구간만 저장하고, 이 환경에서 --turns-file로 채점한다.
  pyannote 4는 기본으로 사용 통계를 보내므로 PYANNOTE_METRICS_ENABLED=false로 끈다 (아래 run_pyannote)
"""

import argparse
import json
import resource
import sqlite3
import sys
import time
from datetime import datetime
from pathlib import Path

from app.core.config import settings
from app.evaluation.diarization_eval import score_speakers, words_with_reference_speaker
from app.utils.audio import load_audio_16k_mono

BACKEND = Path(__file__).resolve().parents[2]
MODELS = BACKEND / "data" / "models" / "diarization"
OUT = BACKEND / "data" / "experiments" / "diarization"

SHERPA_SEGMENTATION = MODELS / "sherpa-onnx-pyannote-segmentation-3-0" / "model.onnx"
SHERPA_EMBEDDINGS = {
    "3dspeaker": "3dspeaker_speech_eres2net_base_sv_zh-cn_3dspeaker_16k.onnx",
    "wespeaker": "wespeaker_en_voxceleb_resnet34_LM.onnx",
    "titanet": "nemo_en_titanet_small.onnx",
}


def db_path() -> Path:
    url = settings.DATABASE_URL.split("///", 1)[1]
    p = Path(url)
    return p if p.is_absolute() else BACKEND / p


def load_case(prefix: str) -> tuple[str, str, list[dict], float, str]:
    """(transcript id, 원본 경로, 단어 목록, 길이, 정답) — 정답이 없으면 종료"""
    con = sqlite3.connect(db_path())
    rows = con.execute("select t.id, a.original_path, a.duration, r.text from transcripts t "
                       "join audio_files a on a.id = t.audio_file_id "
                       "left join reference_texts r on r.audio_file_id = a.id where t.id like ?", (prefix + "%",)).fetchall()
    if len(rows) != 1:
        sys.exit(f"transcript '{prefix}'에 맞는 전사가 {len(rows)}개입니다")
    tid, path, duration, reference = rows[0]
    if not reference:
        sys.exit("이 녹음에는 정답 텍스트가 없습니다")
    words: list[dict] = []
    for (w,) in con.execute("select words from transcript_segments where transcript_id = ? order by segment_index", (tid,)):
        if not w:
            sys.exit("단어 시각이 저장되지 않은 전사입니다 (2026-12-15 이전)")
        words.extend(json.loads(w))
    return tid, path, words, duration, reference


def run_sherpa(audio, embedding: str, num_speakers: int, threshold: float, threads: int):
    import sherpa_onnx

    config = sherpa_onnx.OfflineSpeakerDiarizationConfig(
        segmentation=sherpa_onnx.OfflineSpeakerSegmentationModelConfig(
            pyannote=sherpa_onnx.OfflineSpeakerSegmentationPyannoteModelConfig(model=str(SHERPA_SEGMENTATION)),
            num_threads=threads,
        ),
        embedding=sherpa_onnx.SpeakerEmbeddingExtractorConfig(model=str(MODELS / SHERPA_EMBEDDINGS[embedding]), num_threads=threads),
        clustering=sherpa_onnx.FastClusteringConfig(num_clusters=num_speakers, threshold=threshold),
        min_duration_on=0.3,
        min_duration_off=0.5,
    )
    if not config.validate():
        sys.exit("sherpa-onnx 설정이 잘못되었습니다 (모델 파일 확인)")
    sd = sherpa_onnx.OfflineSpeakerDiarization(config)
    result = sd.process(audio).sort_by_start_time()
    return [(r.start, r.end, f"SPEAKER_{r.speaker:02d}") for r in result]


def run_pyannote(audio, model: str, num_speakers: int):
    import os

    os.environ["PYANNOTE_METRICS_ENABLED"] = "false"  # 사용 통계 전송 끔 (import 전에)
    import torch
    from pyannote.audio import Pipeline

    pipeline = Pipeline.from_pretrained(model)  # 토큰은 huggingface-cli login 또는 HF_TOKEN
    if torch.backends.mps.is_available():
        pipeline.to(torch.device("mps"))
    kwargs = {"num_speakers": num_speakers} if num_speakers > 0 else {}
    out = pipeline({"waveform": torch.from_numpy(audio)[None], "sample_rate": 16000}, **kwargs)
    annotation = getattr(out, "speaker_diarization", out)  # 4.x는 출력 묶음, 3.x는 Annotation
    return [(t.start, t.end, spk) for t, _, spk in annotation.itertracks(yield_label=True)]


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--transcript", required=True, help="transcript id (앞부분만 써도 됨)")
    ap.add_argument("--engine", choices=["sherpa", "pyannote"], default="sherpa")
    ap.add_argument("--embedding", choices=list(SHERPA_EMBEDDINGS), default="3dspeaker")
    ap.add_argument("--pyannote-model", default="pyannote/speaker-diarization-community-1")
    ap.add_argument("--num-speakers", type=int, default=-1, help="-1 = 자동 추정")
    ap.add_argument("--threshold", type=float, default=0.5, help="sherpa 군집 임계값 (자동 추정일 때만)")
    ap.add_argument("--threads", type=int, default=4)
    ap.add_argument("--tag", default="")
    ap.add_argument("--turns-file", help="다른 환경에서 저장한 화자 구간 JSON을 채점만 한다")
    ap.add_argument("--name", help="--turns-file의 엔진 이름 (예: pyannote/community-1)")
    ap.add_argument("--seconds", type=float, help="--turns-file을 만들 때 걸린 시간")
    ap.add_argument("--dump-only", metavar="PATH", help="채점하지 않고 화자 구간만 저장 (pyannote 전용 환경용)")
    args = ap.parse_args()

    tid, path, words, duration, reference = load_case(args.transcript)
    if args.turns_file:
        turns = [tuple(t) for t in json.load(open(args.turns_file))["turns"]]
        name, elapsed, peak_mb = args.name or Path(args.turns_file).stem, args.seconds or float("nan"), float("nan")
        return report(args, tid, duration, reference, words, turns, name, elapsed, peak_mb)
    audio = load_audio_16k_mono(path)

    t0 = time.time()
    if args.engine == "sherpa":
        turns = run_sherpa(audio, args.embedding, args.num_speakers, args.threshold, args.threads)
        name = f"sherpa/{args.embedding}"
    else:
        turns = run_pyannote(audio, args.pyannote_model, args.num_speakers)
        name = f"pyannote/{args.pyannote_model.split('/')[-1]}"
    elapsed = time.time() - t0
    peak_mb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024 / 1024  # macOS는 바이트
    if args.dump_only:
        with open(args.dump_only, "w") as f:
            json.dump({"turns": turns, "seconds": round(elapsed, 1), "peak_mb": round(peak_mb), "engine": name}, f)
        print(f"{name}: 화자 구간 {len(turns)}개, {elapsed:.1f}초, 최대 {peak_mb:.0f}MB → {args.dump_only}")
        return
    report(args, tid, duration, reference, words, turns, name, elapsed, peak_mb)


def report(args, tid, duration, reference, words, turns, name, elapsed, peak_mb) -> None:
    timed = words_with_reference_speaker(reference, words)
    sc = score_speakers(timed, turns)
    # 공개 요약용: 정답 화자 이름을 글자 수 많은 순으로 A, B …
    order = sorted(sc.per_speaker, key=lambda k: -sc.per_speaker[k]["chars"])
    alias = {k: chr(ord("A") + i) for i, k in enumerate(order)}
    record = {
        "time": datetime.now().isoformat(timespec="seconds"),
        "transcript": tid[:8], "engine": name, "num_speakers": args.num_speakers,
        "threshold": args.threshold if args.engine == "sherpa" and args.num_speakers <= 0 else None,
        "tag": args.tag, "seconds": round(elapsed, 1), "rtf": round(elapsed / duration, 3),
        "peak_mb": None if peak_mb != peak_mb else round(peak_mb),
        "turns": len(turns), "found_speakers": sc.found_speakers, "reference_speakers": sc.reference_speakers,
        "accuracy": sc.accuracy, "scored_chars": sc.scored_chars, "unassigned_chars": sc.unassigned_chars,
        "per_speaker": {alias[k]: v for k, v in sc.per_speaker.items()},
        "mapping": {h: alias.get(r) if r else None for h, r in sc.mapping.items()},
    }
    OUT.mkdir(parents=True, exist_ok=True)
    with open(OUT / "results.jsonl", "a") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")
    with open(OUT / f"turns-{tid[:8]}-{name.replace('/', '_')}-{args.num_speakers}{('-' + args.tag) if args.tag else ''}.json", "w") as f:
        json.dump(turns, f)

    per = ", ".join(f"{k} {v['accuracy'] * 100:.1f}% ({v['chars']}자)" for k, v in record["per_speaker"].items() if v["accuracy"] is not None)
    print(f"{name:32s} n={args.num_speakers:>2} | 정확도 {sc.accuracy * 100:5.1f}% | 화자 {sc.found_speakers}명 "
          f"(정답 {sc.reference_speakers}) | 무소속 {sc.unassigned_chars}자 | {elapsed:5.1f}초 (RTF {record['rtf']}) "
          f"| 최대 {record['peak_mb']}MB | {per}")


if __name__ == "__main__":
    main()
