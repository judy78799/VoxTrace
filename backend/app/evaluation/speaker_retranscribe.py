"""
한 화자 구간만 다른 설정으로 다시 전사해 비교 (2026-12-25)

계기: 대표 면담 녹음에서 대표 쪽 CER이 45%로 상대(23%)의 두 배였다.
전체 CER로는 어떤 설정이 이 화자에게 효과가 있는지 묻히므로, 그 화자 구간만 잘라
같은 조각으로 설정만 바꿔 전사하고 그 화자의 정답 줄과만 비교한다.

방법
1. 화자 분리(앱과 같은 sherpa-onnx, 화자 수 지정)로 화자 구간을 얻는다.
   어느 화자가 대상인지는 사용자가 이름을 확정한 전사(--transcript-id)에서 그 이름이 붙은 구간과
   시간이 가장 많이 겹치는 화자로 정한다.
2. 앱과 같은 VAD 조각을 만든다. full 설정은 그대로 전사한 뒤 대상 화자 구간에 든 단어만 채점하고
   (앱 결과와 같은 조건), clip 설정은 조각을 대상 화자 구간으로 잘라 그 화자 말만 모델에 넣는다.
   조각 길이를 바꾸는 설정은 VAD 최대 조각 길이만 바꾸고 나머지는 같다.
3. 설정마다 별도 프로세스에서 전사한다 (같은 설정도 프로세스마다 결과가 다를 수 있음).
4. 정답에서 대상 화자 줄만 이어 붙여 CER을 계산한다.
   화자 분리 오류(다른 사람 말이 섞이거나 빠짐)는 모든 설정에 똑같이 들어가므로 설정 간 비교에는 영향이 같다.

원본 음성·DB는 읽기만 한다. 결과는 data/benchmarks/ (git 제외)에 저장한다.

사용법 (backend/ 에서):
    python -m app.evaluation.speaker_retranscribe \\
        --audio "data/uploads/<id>_대표 초벌 면담2.m4a" \\
        --reference data/ground_truth/2026-12-14-ceo-initial-interview-2.txt \\
        --speaker 대표 --num-speakers 2 --transcript-id <이름을 확정한 전사 id> \\
        --hf-home /Volumes/SHELTER/hf_cache --repeat 3
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sqlite3
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

# scope
#   full: 앱과 똑같이 파일 전체 VAD 조각을 전사하고, 대상 화자 구간에 든 단어만 채점 (앱 기준점)
#   clip: VAD 조각을 대상 화자 구간으로 잘라 그 화자 말만 모델에 넣는다
CONFIGS: dict[str, dict[str, Any]] = {
    # 앱 현재 설정 그대로 (기준점)
    "turbo__full": {"model": "large-v3-turbo", "scope": "full", "max_chunk_s": 20.0, "hst": 2.0},
    # 대표 말만 넣기
    "turbo": {"model": "large-v3-turbo", "scope": "clip", "max_chunk_s": 20.0, "hst": 2.0},
    # 조각을 짧게: 한 조각 안에 뭉개진 말과 쉼이 덜 섞이게
    "turbo__chunk8": {"model": "large-v3-turbo", "scope": "clip", "max_chunk_s": 8.0, "hst": 2.0},
    # 쉼 뒤 환각 억제 끄기: 말이 끊기는 화자의 진짜 말까지 건너뛰는지 확인
    "turbo__no-hst": {"model": "large-v3-turbo", "scope": "clip", "max_chunk_s": 20.0, "hst": None},
    # 큰 모델 (2026-12-14 벤치마크에서 전체 CER 최저)
    "large-v3__full": {"model": "large-v3-mlx", "scope": "full", "max_chunk_s": 20.0, "hst": 2.0},
    "large-v3": {"model": "large-v3-mlx", "scope": "clip", "max_chunk_s": 20.0, "hst": 2.0},
}
MIN_PIECE_S = 0.3
LOW_PROB = 0.7


# ---------------------------------------------------------------------------
# 조각 만들기
# ---------------------------------------------------------------------------

def intersect(chunks: list[tuple[float, float]], turns: list[tuple[float, float]]) -> list[tuple[float, float]]:
    out = []
    for cs, ce in chunks:
        for ts, te in turns:
            s, e = max(cs, ts), min(ce, te)
            if e - s >= MIN_PIECE_S:
                out.append((round(s, 3), round(e, 3)))
    return out


def merge(turns: list[tuple[float, float]]) -> list[tuple[float, float]]:
    merged: list[list[float]] = []
    for s, e in sorted(turns):
        if merged and s <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], e)
        else:
            merged.append([s, e])
    return [(s, e) for s, e in merged]


def overlap(a: list[tuple[float, float]], b: list[tuple[float, float]]) -> float:
    return sum(max(0.0, min(ae, be) - max(as_, bs)) for as_, ae in a for bs, be in b)


def transcript_speaker_spans(db: str, transcript_id: str, name: str) -> list[tuple[float, float]]:
    """이름을 확정한 전사에서 그 이름이 붙은 구간 (사용자 수정 화자 우선)"""
    c = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    names = json.loads(c.execute("select speaker_names from transcripts where id=?", (transcript_id,)).fetchone()[0] or "{}")
    labels = {label for label, n in names.items() if n == name}
    if not labels:
        raise SystemExit(f"전사 {transcript_id}에 '{name}' 이름이 붙은 화자가 없습니다: {names}")
    rows = c.execute(
        "select start_time, end_time, coalesce(edited_speaker, speaker) from transcript_segments where transcript_id=?",
        (transcript_id,),
    ).fetchall()
    return [(s, e) for s, e, spk in rows if spk in labels]


async def build_chunks(audio_path: str, num_speakers: int, target_spans: list[tuple[float, float]]) -> dict[str, Any]:
    from app.models.diarization import DiarizationModel
    from app.models.vad import VADModel
    from app.utils.audio import load_audio_16k_mono

    audio = load_audio_16k_mono(audio_path)
    diar = DiarizationModel()
    result = await diar.diarize(audio, num_speakers=num_speakers)
    by_spk: dict[str, list[tuple[float, float]]] = {}
    for seg in result.segments:
        by_spk.setdefault(seg.speaker, []).append((seg.start, seg.end))
    scores = {spk: overlap(merge(t), merge(target_spans)) for spk, t in by_spk.items()}
    target = max(scores, key=scores.get)
    turns = merge(by_spk[target])

    vad = VADModel()
    chunks_by_len = {}
    for max_len in sorted({c["max_chunk_s"] for c in CONFIGS.values()}):
        v = await vad.detect_speech_chunks(audio, max_chunk_s=max_len)
        raw = [(round(s.start, 3), round(s.end, 3)) for s in v.segments]
        chunks_by_len[f"full:{max_len}"] = raw
        chunks_by_len[f"clip:{max_len}"] = intersect(raw, turns)
    return {
        "diarization_params": result.params,
        "target_label": target,
        "overlap_with_named_transcript_s": {k: round(v, 1) for k, v in scores.items()},
        "turns_s": round(sum(e - s for s, e in turns), 1),
        "turns": turns,
        "chunks": chunks_by_len,
    }


# ---------------------------------------------------------------------------
# 전사 (별도 프로세스)
# ---------------------------------------------------------------------------

def worker(config_name: str, audio_path: str, chunks_path: str, out_path: str) -> None:
    import app.models.asr as asr_mod

    cfg = CONFIGS[config_name]
    chunks = [tuple(c) for c in json.loads(Path(chunks_path).read_text())["chunks"][f"{cfg['scope']}:{cfg['max_chunk_s']}"]]
    options = dict(asr_mod.DECODE_OPTIONS)
    options["hallucination_silence_threshold"] = cfg["hst"]
    asr_mod.DECODE_OPTIONS = options  # 이 프로세스 안에서만 바꾼다

    model = asr_mod.ASRModel(cfg["model"])
    t0 = time.time()
    asyncio.run(model.load())
    load_s = time.time() - t0
    result = asyncio.run(model.transcribe(audio_path, language="ko", chunks=chunks))
    segs = [
        {"start": s.start, "end": s.end, "text": s.text, "words": s.words,
         "avg_logprob": s.avg_logprob, "compression_ratio": s.compression_ratio}
        for s in result.segments
    ]
    Path(out_path).write_text(json.dumps({
        "config": config_name, **cfg, "hf_repo": model.hf_repo,
        "chunk_count": len(chunks), "audio_s": round(sum(e - s for s, e in chunks), 1),
        "load_s": round(load_s, 1), "transcribe_s": round(result.processing_time, 1),
        "segments": segs,
    }, ensure_ascii=False, indent=1))


# ---------------------------------------------------------------------------
# 채점
# ---------------------------------------------------------------------------

def speaker_reference(reference: str, speaker: str) -> str:
    from app.evaluation.diarization_eval import labeled_reference_chars

    chars, speakers = labeled_reference_chars(reference)
    return "".join(ch for ch, spk in zip(chars, speakers) if spk == speaker)


def in_turns(w: dict[str, Any], turns: list[tuple[float, float]]) -> bool:
    mid = (w["start"] + w["end"]) / 2
    return any(s <= mid <= e for s, e in turns)


def score(rec: dict[str, Any], ref_norm: str, turns: list[tuple[float, float]]) -> dict[str, Any]:
    """clip은 모델이 대상 화자 말만 들었으므로 전부, full은 대상 화자 구간에 든 단어만 채점"""
    import jiwer

    from app.evaluation.metrics import normalize_for_cer

    words = [w for s in rec["segments"] for w in s["words"]]
    if rec["scope"] == "full":
        words = [w for w in words if in_turns(w, turns)]
        hyp = normalize_for_cer("".join(w["word"] for w in words))
    else:
        hyp = normalize_for_cer(" ".join(s["text"] for s in rec["segments"]))
    out = jiwer.process_characters(ref_norm, hyp)
    low = sum(1 for w in words if w["probability"] < LOW_PROB)
    return {
        "cer": out.cer if hyp else 1.0,
        "sub": out.substitutions, "del": out.deletions, "ins": out.insertions,
        "ref_chars": len(ref_norm), "hyp_chars": len(hyp),
        "low_conf_words": round(low / len(words), 3) if words else None,
    }


def summarize(out_dir: Path, records: list[dict[str, Any]], meta: dict[str, Any]) -> Path:
    from statistics import mean

    lines = [
        f"# {meta['speaker']} 구간만 다시 전사 ({meta['created']})", "",
        f"- 음성: `{Path(meta['audio']).name}`, 대상 화자 라벨 {meta['target_label']} "
        f"(이름을 확정한 전사와 겹친 시간 {meta['overlap_with_named_transcript_s']})",
        f"- 대상 화자 구간 {meta['turns_s']}초, 정답 글자 {records[0]['score']['ref_chars']}자, 반복 {meta['repeat']}회", "",
        "| 설정 | 모델 | 넣은 음성 | 최대 조각 | 쉼 뒤 환각 억제 | 조각 수 | CER 평균 | CER 범위 | 대치/삭제/삽입 (평균) | 신뢰도 70% 미만 단어 | 전사 시간 |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for name in CONFIGS:
        rs = [r for r in records if r["config"] == name]
        if not rs:
            continue
        cers = [r["score"]["cer"] for r in rs]
        sdi = "/".join(f"{mean(r['score'][k] for r in rs):.0f}" for k in ("sub", "del", "ins"))
        lows = [r["score"]["low_conf_words"] for r in rs if r["score"]["low_conf_words"] is not None]
        lines.append(
            f"| {name} | {rs[0]['model']} | {'파일 전체' if rs[0]['scope'] == 'full' else '대상 화자만'} | {rs[0]['max_chunk_s']:.0f}초 | {'2.0초' if rs[0]['hst'] else '끔'} "
            f"| {rs[0]['chunk_count']} | {mean(cers):.1%} | {min(cers):.1%}~{max(cers):.1%} | {sdi} "
            f"| {mean(lows):.0%} | {mean(r['transcribe_s'] for r in rs):.0f}초 |"
        )
    path = out_dir / "summary.md"
    path.write_text("\n".join(lines) + "\n")
    return path


def main() -> None:
    p = argparse.ArgumentParser(description="한 화자 구간만 다시 전사해 설정 비교")
    p.add_argument("--audio")
    p.add_argument("--reference")
    p.add_argument("--speaker", help="정답 텍스트의 화자 라벨 (예: 대표)")
    p.add_argument("--num-speakers", type=int, default=2)
    p.add_argument("--transcript-id", help="그 화자에 이름을 확정한 전사 (대상 화자 라벨을 정하는 데 씀)")
    p.add_argument("--db", default="data/db/voxtrace.db")
    p.add_argument("--configs", nargs="+", choices=list(CONFIGS), default=list(CONFIGS))
    p.add_argument("--repeat", type=int, default=3)
    p.add_argument("--hf-home")
    p.add_argument("--out-dir")
    p.add_argument("--worker", help=argparse.SUPPRESS)
    p.add_argument("--chunks", help=argparse.SUPPRESS)
    p.add_argument("--worker-out", help=argparse.SUPPRESS)
    args = p.parse_args()

    if args.worker:
        worker(args.worker, args.audio, args.chunks, args.worker_out)
        return

    if args.hf_home:
        os.environ["HF_HOME"] = args.hf_home
    out_dir = Path(args.out_dir or f"../data/benchmarks/{datetime.now():%Y%m%d-%H%M%S}-speaker-retranscribe")
    out_dir.mkdir(parents=True, exist_ok=True)

    spans = transcript_speaker_spans(args.db, args.transcript_id, args.speaker)
    meta = asyncio.run(build_chunks(args.audio, args.num_speakers, spans))
    meta |= {"audio": args.audio, "speaker": args.speaker, "repeat": args.repeat,
             "created": f"{datetime.now():%Y-%m-%d %H:%M}", "transcript_id": args.transcript_id}
    chunks_path = out_dir / "chunks.json"
    chunks_path.write_text(json.dumps(meta, ensure_ascii=False, indent=1))
    print(f"대상 화자 {meta['target_label']}, 구간 {meta['turns_s']}초, 겹침 {meta['overlap_with_named_transcript_s']}")

    ref_norm = speaker_reference(Path(args.reference).read_text(encoding="utf-8"), args.speaker)
    records = []
    for rep in range(1, args.repeat + 1):
        for name in args.configs:
            rec_path = out_dir / f"{name}__r{rep}.json"
            print(f"▶ {name} #{rep}", flush=True)
            subprocess.run(
                [sys.executable, "-m", "app.evaluation.speaker_retranscribe", "--worker", name,
                 "--audio", args.audio, "--chunks", str(chunks_path), "--worker-out", str(rec_path)],
                check=True, env=os.environ, stdout=subprocess.DEVNULL,
            )
            rec = json.loads(rec_path.read_text())
            rec["score"] = score(rec, ref_norm, meta["turns"])
            rec["repeat"] = rep
            rec_path.write_text(json.dumps(rec, ensure_ascii=False, indent=1))
            records.append(rec)
            print(f"  CER {rec['score']['cer']:.1%}  ({rec['transcribe_s']}초)", flush=True)
    print(summarize(out_dir, records, meta).read_text())


if __name__ == "__main__":
    main()
