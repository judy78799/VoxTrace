"""
전처리 A/B/C/D 비교: 어려운 발화 구간에서 음량 보정·음성 향상이 전사를 돕는가

조건 (모두 원본에서 새 파일로 만든다. 원본은 읽기만 한다)
    A 원본
    B 음량 보정      ffmpeg dynaudnorm (DYNAUDNORM)
    C 음성 향상      DeepFilterNet3 (app.models.enhancement, 앱과 같은 30초 단위 처리)
    D 향상 → 보정    C 결과에 B와 같은 dynaudnorm
    E 잡음 제거      noisereduce (앱의 enhance_audio를 그대로 호출: 원본 샘플레이트, 16비트 저장) (2026-12-23 추가)
  --conditions 로 돌릴 조건을 고른다 (A는 항상 포함).
  전처리는 파일 전체에 한 번 적용한 뒤 같은 시간 구간을 잘라 쓴다 (보정·향상은 앞뒤 맥락에 따라 달라지므로).

두 문제를 따로 본다
    저음량(L)        작은 발화: 발화 음량이 그 녹음의 보통 발화보다 가장 낮은 구간
    조음 불명확(U)   음량은 보통인데 (L에 안 들고 상대 음량 ≥ -6 dB) SQUIM 추정 STOI(명료도)가 가장 낮은 구간
  STOI 추정치는 잡음·잔향에도 떨어지므로 '조음'만 재는 지표는 아니다 (이 실험의 한계).
  구간은 소리 특징으로만 고른다. 기존 전사의 CER로 고르면 다시 돌리기만 해도 나아 보이는 평균 회귀가 생긴다.

후보 구간 (바탕 전사 기준, 정답은 error_analysis.align_reference로 정렬)
    - 전사 구간: 1~20초, 대응 정답 5자 이상
    - 구간 사이 누락: 앞뒤 전사 구간 사이 틈에 정답이 5자 이상 통째로 빠진 곳 (0.5~20초).
      VAD가 놓쳤거나 모델이 건너뛴 곳이라 저음량 후보가 되기 쉽다

평가 (두 방식, 디코딩 설정은 네 조건 모두 같다: 앱의 asr.DECODE_OPTIONS, 용어 목록 없음)
    구간 방식      구간(앞뒤 0.2초, 이웃 구간은 넘지 않게)만 잘라 Whisper에 넣는다 → 오디오 차이만 본다. --repeats 번 반복
    파이프라인     앱과 같이 VAD(기본 설정) + 조각별 Whisper를 파일 전체에 돌린 뒤 단어 시각으로 구간에 나눈다
                  → 전처리가 VAD 감지에 주는 영향까지 포함. A는 두 번 돌려 실행 간 흔들림을 잰다
  지표: CER(주), sWER, WER, S/D/I. 조건끼리 같은 구간을 짝지어 비교하고, 구간을 다시 뽑는 부트스트랩으로 95% 구간을 낸다.

결과: data/benchmarks/<시각>-preproc-ab/ (git 제외. 오디오·전사 텍스트가 들어 있음)
    summary.md 에는 숫자와 구간 위치(파일 ID 앞 8자 @ 시각)만 쓴다 (docs/에 옮겨도 되도록).

사용법 (backend/ 에서):
    poetry run python -m app.evaluation.preprocessing_ab \\
        --case <file_id> <바탕 transcript_id> --case ... [--per-group 15] [--repeats 3] [--conditions A E]
"""

from __future__ import annotations

import argparse
import asyncio
import gc
import json
import sqlite3
import subprocess
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime
from importlib.metadata import version as pkg_version
from pathlib import Path
from typing import Any, Optional

import numpy as np

from app.evaluation.error_analysis import FRAME, SAMPLE_RATE, align_reference, frame_power, span_text
from app.evaluation.metrics import calculate_cer, calculate_swer, calculate_wer, normalize_for_cer

ALL_CONDITIONS = ["A", "B", "C", "D", "E"]
CONDITION_NAMES = {"A2": "원본 다시 (실행 간 흔들림)", "A": "원본", "B": "음량 보정 (dynaudnorm)", "C": "음성 향상 (DeepFilterNet)",
                   "D": "향상 → 보정", "E": "잡음 제거 (noisereduce)"}
NEEDS_DF = {"C", "D"}
# ffmpeg 기본값을 그대로 명시 (프레임 500ms, 가우스 창 31프레임, 목표 피크 0.95, 최대 증폭 10배)
DYNAUDNORM = "dynaudnorm=f=500:g=31:p=0.95:m=10"
WORK_SR = 48000  # DeepFilterNet 입력. 네 조건 모두 같은 48kHz 모노에서 출발
PAD_S = 0.2
MIN_REF_CHARS = 5
QUIET_GUARD_DB = -6.0
BOOTSTRAP = 2000


@dataclass
class Window:
    key: str           # <file_id 앞 8자>@<시작 mm:ss.s>
    file_id: str
    kind: str          # segment | gap
    start: float       # 정답이 대응하는 시간 (구간 또는 틈)
    end: float
    lo: float          # 잘라 쓰는 범위 (여유 포함)
    hi: float
    reference: str     # data/ 밖으로 내보내지 않는다
    ref_chars: int
    level_db: float = 0.0      # 발화 음량: 구간 프레임 중 큰 30%의 평균 전력 (dBFS)
    rel_level_db: float = 0.0  # 그 녹음의 전사 구간 발화 음량 중앙값 대비
    stoi: float = 0.0
    pesq: float = 0.0
    group: str = ""            # L | U


@dataclass
class Score:
    s: int = 0
    d: int = 0
    i: int = 0
    n: int = 0
    w_err: int = 0
    w_n: int = 0
    sw_err: int = 0
    sw_n: int = 0
    hyp: str = ""

    @property
    def errors(self) -> int:
        return self.s + self.d + self.i


@dataclass
class Case:
    file_id: str
    transcript_id: str
    original_path: str
    reference: str
    duration: float = 0.0
    windows: list[Window] = field(default_factory=list)
    audio: dict[str, Path] = field(default_factory=dict)  # 조건 → 48kHz wav


def mmss(t: float) -> str:
    return f"{int(t // 60):02d}:{t % 60:04.1f}"


def speech_level_db(piece: np.ndarray) -> float:
    p = frame_power(piece)
    if len(p) == 0:
        return -100.0
    top = np.sort(p)[-max(1, int(len(p) * 0.3)):]
    return float(10 * np.log10(max(top.mean(), 1e-12)))


def score(reference: str, hypothesis: str) -> Score:
    c = calculate_cer(reference, hypothesis)
    w = calculate_wer(reference, hypothesis)
    sw = calculate_swer(reference, hypothesis)
    return Score(
        s=c["substitutions"], d=c["deletions"], i=c["insertions"], n=c["total_chars"],
        w_err=w["substitutions"] + w["deletions"] + w["insertions"], w_n=w.get("total_words", 0) or len(reference.split()),
        sw_err=sw["substitutions"] + sw["deletions"] + sw["insertions"], sw_n=sw["total_words"],
        hyp=hypothesis,
    )


# ---------------------------------------------------------------------------
# 데이터
# ---------------------------------------------------------------------------

def load_case(db: sqlite3.Connection, file_id: str, transcript_id: str) -> tuple[Case, list[dict]]:
    row = db.execute("select id, original_path from audio_files where id like ?", (file_id + "%",)).fetchone()
    if not row:
        raise SystemExit(f"녹음 없음: {file_id}")
    fid, path = row
    ref = db.execute("select text from reference_texts where audio_file_id = ?", (fid,)).fetchone()
    if not ref:
        raise SystemExit(f"정답 없음: {file_id}")
    t = db.execute("select id from transcripts where id like ? and audio_file_id = ?", (transcript_id + "%", fid)).fetchone()
    if not t:
        raise SystemExit(f"이 녹음의 전사가 아님: {transcript_id}")
    segs = [
        {"start": s, "end": e, "text": text}
        for s, e, text in db.execute(
            "select start_time, end_time, original_text from transcript_segments where transcript_id = ? order by segment_index",
            (t[0],),
        )
    ]
    return Case(file_id=fid, transcript_id=t[0], original_path=path, reference=ref[0]), segs


def candidate_windows(case: Case, segs: list[dict], audio16: np.ndarray) -> list[Window]:
    alignment = align_reference(case.reference, [s["text"] for s in segs], [None] * len(segs))
    cleaned = alignment.cleaned_reference
    duration = len(audio16) / SAMPLE_RATE
    out: list[Window] = []

    def ref_of(positions: list[int]) -> tuple[str, int]:
        text = span_text(cleaned, positions)
        return text, len(normalize_for_cer(text))

    for i, (seg, err) in enumerate(zip(segs, alignment.segments)):
        dur = seg["end"] - seg["start"]
        if not (1.0 <= dur <= 20.0) or err.ref_chars < MIN_REF_CHARS:
            continue
        text, n = ref_of(err.ref_positions)
        prev_end = segs[i - 1]["end"] if i > 0 else 0.0
        next_start = segs[i + 1]["start"] if i + 1 < len(segs) else duration
        lo = max(seg["start"] - PAD_S, min(prev_end, seg["start"]))
        hi = min(seg["end"] + PAD_S, max(next_start, seg["end"]))
        out.append(Window(f"{case.file_id[:8]}@{mmss(seg['start'])}", case.file_id, "segment",
                          seg["start"], seg["end"], lo, hi, text, n))

    for before, positions in alignment.gaps.items():
        if len(positions) < MIN_REF_CHARS:
            continue
        start = segs[before]["end"] if before >= 0 else 0.0
        end = segs[before + 1]["start"] if before + 1 < len(segs) else duration
        if not (0.5 <= end - start <= 20.0):
            continue
        text, n = ref_of(positions)
        out.append(Window(f"{case.file_id[:8]}@{mmss(start)}", case.file_id, "gap", start, end, start, end, text, n))

    for w in out:
        w.level_db = speech_level_db(audio16[int(w.start * SAMPLE_RATE): int(w.end * SAMPLE_RATE)])
    seg_levels = [w.level_db for w in out if w.kind == "segment"]
    median = float(np.median(seg_levels)) if seg_levels else 0.0
    for w in out:
        w.rel_level_db = w.level_db - median
    return out


def select_windows(cands: list[Window], per_group: int) -> list[Window]:
    """L: 상대 음량 낮은 순. U: 나머지 중 음량이 보통(≥ -6 dB)인 구간에서 추정 STOI 낮은 순"""
    low = sorted(cands, key=lambda w: w.rel_level_db)[:per_group]
    for w in low:
        w.group = "L"
    taken = {id(w) for w in low}
    rest = [w for w in cands if id(w) not in taken and w.rel_level_db >= QUIET_GUARD_DB]
    unclear = sorted(rest, key=lambda w: w.stoi)[:per_group]
    for w in unclear:
        w.group = "U"
    return sorted(low + unclear, key=lambda w: (w.file_id, w.start))


# ---------------------------------------------------------------------------
# 전처리 (원본은 읽기만)
# ---------------------------------------------------------------------------

def ffmpeg(args: list[str]) -> None:
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", *args], check=True)


async def prepare_conditions(case: Case, out_dir: Path, enhancer, conditions: list[str]) -> dict[str, dict[str, Any]]:
    import soundfile as sf

    from app.utils.audio import load_audio_mono

    base = out_dir / "audio" / case.file_id[:8]
    base.parent.mkdir(parents=True, exist_ok=True)
    paths = {c: Path(f"{base}_{c}.wav") for c in conditions}
    assert all(p.resolve() != Path(case.original_path).resolve() for p in paths.values())
    info: dict[str, dict[str, Any]] = {}

    t0 = time.time()
    audio48 = load_audio_mono(case.original_path, WORK_SR)
    sf.write(paths["A"], audio48, WORK_SR, subtype="FLOAT")
    info["A"] = {"seconds": round(time.time() - t0, 2)}

    if "B" in paths:
        t0 = time.time()
        ffmpeg(["-i", str(paths["A"]), "-af", DYNAUDNORM, "-c:a", "pcm_f32le", str(paths["B"])])
        info["B"] = {"seconds": round(time.time() - t0, 2)}

    if "C" in paths or "D" in paths:
        t0 = time.time()
        df_path = paths.get("C") or Path(f"{base}_C.wav")
        sf.write(df_path, enhancer._run_deepfilternet(audio48), WORK_SR, subtype="FLOAT")
        info["C"] = {"seconds": round(time.time() - t0, 2)}
        if "D" in paths:
            t0 = time.time()
            ffmpeg(["-i", str(df_path), "-af", DYNAUDNORM, "-c:a", "pcm_f32le", str(paths["D"])])
            info["D"] = {"seconds": round(info["C"]["seconds"] + time.time() - t0, 2)}

    if "E" in paths:
        # 앱과 같은 경로: 원본 샘플레이트로 noisereduce → 16비트 wav. 그 파일을 다른 조건처럼 48kHz로 맞춘다
        native = Path(f"{base}_E_native.wav")
        result = await enhancer.enhance_audio(case.original_path, str(native), "noisereduce")
        sf.write(paths["E"], load_audio_mono(str(native), WORK_SR), WORK_SR, subtype="FLOAT")
        info["E"] = {"seconds": round(result.processing_time, 2), "sample_rate": result.sample_rate,
                     "params": result.params, "version": result.model_version}

    case.audio = paths
    return info


# ---------------------------------------------------------------------------
# 전사
# ---------------------------------------------------------------------------

def whisper_clip(piece: np.ndarray, hf_repo: str) -> str:
    import mlx_whisper

    from app.models.asr import DECODE_OPTIONS

    result = mlx_whisper.transcribe(piece, path_or_hf_repo=hf_repo, language="ko", task="transcribe", **DECODE_OPTIONS)
    return " ".join(s["text"].strip() for s in result["segments"] if s["text"].strip())


async def pipeline_words(path: Path, asr, vad) -> tuple[list[dict], int]:
    from app.utils.audio import load_audio_16k_mono

    vad_result = await vad.detect_speech_chunks(load_audio_16k_mono(str(path)))
    chunks = [(s.start, s.end) for s in vad_result.segments]
    result = await asr.transcribe(str(path), language="ko", chunks=chunks)
    words = []
    for seg in result.segments:
        if seg.words:
            words += seg.words
        else:  # 단어 시각이 없으면 구간 전체를 한 덩어리로
            words.append({"word": seg.text, "start": seg.start, "end": seg.end})
    return words, len(chunks)


def words_in(words: list[dict], lo: float, hi: float) -> str:
    return "".join(w["word"] for w in words if lo <= (w["start"] + w["end"]) / 2 < hi).strip()


# ---------------------------------------------------------------------------
# 요약
# ---------------------------------------------------------------------------

def pooled(scores: list[Score], attr: str = "cer") -> Optional[float]:
    if attr == "cer":
        n = sum(s.n for s in scores)
        return sum(s.errors for s in scores) / n if n else None
    if attr == "swer":
        n = sum(s.sw_n for s in scores)
        return sum(s.sw_err for s in scores) / n if n else None
    n = sum(s.w_n for s in scores)
    return sum(s.w_err for s in scores) / n if n else None


def paired(errors_a: np.ndarray, errors_x: np.ndarray, n: np.ndarray, seed: int = 0) -> dict[str, Any]:
    """조건 x − A의 합산 CER 차이와 구간 부트스트랩 95% 구간, 구간별 좋아짐/나빠짐 수"""
    rng = np.random.default_rng(seed)
    diff = (errors_x.sum() - errors_a.sum()) / n.sum()
    idx = rng.integers(0, len(n), size=(BOOTSTRAP, len(n)))
    boots = (errors_x[idx].sum(1) - errors_a[idx].sum(1)) / n[idx].sum(1)
    return {
        "diff": float(diff),
        "ci": (float(np.percentile(boots, 2.5)), float(np.percentile(boots, 97.5))),
        "better": int((errors_x < errors_a).sum()),
        "worse": int((errors_x > errors_a).sum()),
        "same": int((errors_x == errors_a).sum()),
    }


def pct(v: Optional[float], d: int = 1) -> str:
    return "–" if v is None else f"{v * 100:.{d}f}%"


def pp(v: float) -> str:
    return f"{v * 100:+.1f}%p"


def mode_table(title: str, windows: list[Window], runs: dict[str, list[list[Score]]], note: str) -> list[str]:
    """runs[조건] = 반복마다 구간 점수 목록 (windows 순서)"""
    lines = [f"### {title}", "", note, ""]
    for group, label in [("L", "저음량 (L)"), ("U", "조음 불명확 (U)"), (None, "전체")]:
        idx = [k for k, w in enumerate(windows) if group is None or w.group == group]
        if not idx:
            continue
        n = np.array([windows[k].ref_chars for k in idx], dtype=float)
        # 짝 비교는 반복 평균 오류 수로
        mean_err = {c: np.array([np.mean([rep[k].errors for rep in runs[c]]) for k in idx]) for c in runs}
        n_chars = np.array([runs["A"][0][k].n for k in idx], dtype=float)
        lines += [f"**{label}: 구간 {len(idx)}개, 정답 {int(n_chars.sum())}자**", "",
                  "| 조건 | CER | 반복 범위 | S / D / I | sWER | WER | A 대비 CER (95% 구간) | 좋아짐 / 나빠짐 / 같음 |",
                  "|---|---|---|---|---|---|---|---|"]
        for c in runs:
            reps = [[rep[k] for k in idx] for rep in runs[c]]
            cers = [pooled(r) for r in reps]
            s = np.mean([sum(x.s for x in r) for r in reps])
            d = np.mean([sum(x.d for x in r) for r in reps])
            i = np.mean([sum(x.i for x in r) for r in reps])
            rng_txt = f"{pct(min(cers))}–{pct(max(cers))}" if len(reps) > 1 else "1회"
            if c == "A":
                cmp_txt, wl = "기준", "–"
            else:
                p = paired(mean_err["A"], mean_err[c], n_chars)
                cmp_txt = f"{pp(p['diff'])} ({pp(p['ci'][0])} ~ {pp(p['ci'][1])})"
                wl = f"{p['better']} / {p['worse']} / {p['same']}"
            lines.append(
                f"| {c} {CONDITION_NAMES.get(c, c)} | {pct(float(np.mean(cers)))} | {rng_txt} | "
                f"{s:.0f} / {d:.0f} / {i:.0f} | {pct(float(np.mean([pooled(r, 'swer') for r in reps])))} | "
                f"{pct(float(np.mean([pooled(r, 'wer') for r in reps])))} | {cmp_txt} | {wl} |"
            )
        lines.append("")
    return lines


def write_summary(out_dir: Path, meta: dict, windows: list[Window], clip_runs, pipe_runs, file_cer, acoustics,
                  conditions: list[str]) -> Path:
    L = [w for w in windows if w.group == "L"]
    U = [w for w in windows if w.group == "U"]
    lines = [
        f"# 전처리 {'/'.join(conditions)} 비교 (자동 생성)", "",
        "숫자와 구간 위치만 담는다. 전사·정답 텍스트는 같은 폴더의 clips.json (git 제외).", "",
        "## 설정", "",
        f"- 녹음: {', '.join(f'`{c[0][:8]}` (바탕 전사 `{c[1][:8]}`)' for c in meta['cases'])}",
        f"- Whisper: `{meta['hf_repo']}` (mlx-whisper {meta['mlx_whisper']}), 디코딩 `{meta['decode_options']}`, 용어 목록 없음",
        f"- 조건: {', '.join(f'{c} {CONDITION_NAMES[c]}' for c in conditions)}",
        *([f"- B·D 음량 보정: ffmpeg `{DYNAUDNORM}` (ffmpeg {meta['ffmpeg']})"] if {"B", "D"} & set(conditions) else []),
        *([f"- C·D 음성 향상: {meta['df']}"] if NEEDS_DF & set(conditions) else []),
        *([f"- E 잡음 제거: {meta['nr']}"] if "E" in conditions else []),
        f"- 전처리는 {WORK_SR // 1000}kHz 모노로 파일 전체에 적용 → 같은 구간을 잘라 16kHz로 Whisper에 넣음",
        f"- 구간 방식 반복 {meta['repeats']}회 (Whisper 온도 대체 샘플링 때문에 실행마다 다를 수 있음)",
        f"- 실행 시각 {meta['started']}, 소요 {meta['elapsed_min']:.0f}분", "",
        "## 고른 구간", "",
        f"- L 저음량 {len(L)}개: 상대 발화 음량 {min(w.rel_level_db for w in L):.1f} ~ {max(w.rel_level_db for w in L):.1f} dB "
        f"(전사 구간 {sum(w.kind == 'segment' for w in L)} · 구간 사이 누락 {sum(w.kind == 'gap' for w in L)})" if L else "- L 없음",
        f"- U 조음 불명확 {len(U)}개: 추정 STOI {min(w.stoi for w in U):.2f} ~ {max(w.stoi for w in U):.2f}, "
        f"상대 음량 ≥ {QUIET_GUARD_DB:.0f} dB (전사 구간 {sum(w.kind == 'segment' for w in U)} · 구간 사이 누락 {sum(w.kind == 'gap' for w in U)})" if U else "- U 없음",
        "", "| 구간 | 묶음 | 종류 | 길이 | 정답 글자 | 상대 음량 | 추정 STOI | 추정 PESQ |", "|---|---|---|---|---|---|---|---|",
    ]
    for w in windows:
        lines.append(f"| `{w.key}` | {w.group} | {'틈' if w.kind == 'gap' else '구간'} | {w.end - w.start:.1f}초 | {w.ref_chars} | "
                     f"{w.rel_level_db:+.1f} dB | {w.stoi:.2f} | {w.pesq:.2f} |")
    lines += ["", "## 결과", ""]
    lines += mode_table("구간 방식 (Whisper만)", windows, clip_runs,
                        "같은 구간을 잘라 Whisper에 직접 넣는다. VAD를 거치지 않으므로 오디오 차이가 Whisper에 주는 영향만 본다.")
    if pipe_runs:
        lines += mode_table("파이프라인 방식 (앱과 같은 VAD + Whisper)", windows, pipe_runs,
                            "파일 전체를 앱처럼 전사한 뒤 단어 시각으로 구간에 나눈다. A2 = A를 한 번 더 돌린 것 (실행 간 흔들림).")
        lines += ["#### 파일 전체 CER (파이프라인)", "", "| 녹음 | " + " | ".join(file_cer[next(iter(file_cer))].keys()) + " |",
                  "|---|" + "---|" * len(file_cer[next(iter(file_cer))]) + ""]
        for fid, row in file_cer.items():
            lines.append(f"| `{fid[:8]}` | " + " | ".join(f"{pct(v['cer'])} (VAD 조각 {v['chunks']})" for v in row.values()) + " |")
        lines.append("")
    lines += ["## 전처리 뒤 구간 음향", "", "구간 방식에 넣은 조각 기준 평균. 음량은 dBFS, STOI·PESQ는 SQUIM 추정치.", "",
              "| 조건 | L 발화 음량 | L 추정 STOI | U 발화 음량 | U 추정 STOI | U 추정 PESQ |", "|---|---|---|---|---|---|"]
    for c in conditions:
        a = acoustics[c]
        lines.append(f"| {c} | {a['L_level']:.1f} | {a['L_stoi']:.2f} | {a['U_level']:.1f} | {a['U_stoi']:.2f} | {a['U_pesq']:.2f} |")
    path = out_dir / "summary.md"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


# ---------------------------------------------------------------------------

async def main_async(args) -> None:
    from app.evaluation.perceptual_quality import load_squim, squim_scores
    from app.models.asr import DECODE_OPTIONS, ASRModel
    from app.models.enhancement import DF_PARAMS, NR_PARAMS, EnhancementModel
    from app.models.vad import VADModel
    from app.utils.audio import load_audio_16k_mono

    started = time.time()
    project_root = Path(__file__).resolve().parents[3]
    out_dir = Path(args.out_dir) if args.out_dir else (
        project_root / "data" / "benchmarks" / (datetime.now().strftime("%Y%m%d-%H%M%S") + "-preproc-ab"))
    out_dir.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(f"file:{Path(args.db).resolve()}?mode=ro", uri=True)

    conditions = ["A"] + [c for c in ALL_CONDITIONS if c != "A" and c in args.conditions]

    # 1. 전처리
    enhancer = EnhancementModel()
    if NEEDS_DF & set(conditions):
        await enhancer.load()
    cases: list[Case] = []
    prep = {}
    for file_id, transcript_id in args.case:
        case, segs = load_case(db, file_id, transcript_id)
        print(f"▶️  {case.file_id[:8]}: 전처리 {'/'.join(conditions)}")
        prep[case.file_id[:8]] = await prepare_conditions(case, out_dir, enhancer, conditions)
        case.duration = len(load_audio_16k_mono(str(case.audio["A"]))) / SAMPLE_RATE
        cases.append(case)
        case._segs = segs  # type: ignore[attr-defined]
    df_version = enhancer.get_info().version if hasattr(enhancer, "get_info") else pkg_version("deepfilternet")
    await enhancer.unload() if hasattr(enhancer, "unload") else None
    del enhancer
    gc.collect()

    # 2. 후보 구간과 선택 (원본 = 조건 A 기준)
    torch, squim = load_squim()
    audio16 = {c.file_id: {k: load_audio_16k_mono(str(p)) for k, p in c.audio.items()} for c in cases}
    cands: list[Window] = []
    for case in cases:
        ws = candidate_windows(case, case._segs, audio16[case.file_id]["A"])  # type: ignore[attr-defined]
        for w in ws:
            q = squim_scores(torch, squim, audio16[case.file_id]["A"][int(w.start * SAMPLE_RATE): int(w.end * SAMPLE_RATE)])
            w.stoi, w.pesq = q["stoi"], q["pesq"]
        print(f"   {case.file_id[:8]}: 후보 {len(ws)}개 (틈 {sum(w.kind == 'gap' for w in ws)})")
        cands += ws
    windows = select_windows(cands, args.per_group)
    print(f"✅ 구간 {len(windows)}개 선택 (L {sum(w.group == 'L' for w in windows)} · U {sum(w.group == 'U' for w in windows)})")

    def clip(c: str, w: Window) -> np.ndarray:
        return audio16[w.file_id][c][int(w.lo * SAMPLE_RATE): int(w.hi * SAMPLE_RATE)]

    acoustics = {}
    for c in conditions:
        stats = {}
        for g in ("L", "U"):
            pieces = [audio16[w.file_id][c][int(w.start * SAMPLE_RATE): int(w.end * SAMPLE_RATE)] for w in windows if w.group == g]
            qs = [squim_scores(torch, squim, p) for p in pieces] if pieces else [{"stoi": float("nan"), "pesq": float("nan")}]
            stats[f"{g}_level"] = float(np.mean([speech_level_db(p) for p in pieces])) if pieces else float("nan")
            stats[f"{g}_stoi"] = float(np.mean([q["stoi"] for q in qs]))
            stats[f"{g}_pesq"] = float(np.mean([q["pesq"] for q in qs]))
        acoustics[c] = stats
    del squim
    gc.collect()

    # 3. 구간 방식
    asr = ASRModel()
    await asr.load()
    clip_runs: dict[str, list[list[Score]]] = {c: [] for c in conditions}
    for rep in range(args.repeats):
        for c in conditions:
            t0 = time.time()
            clip_runs[c].append([score(w.reference, whisper_clip(clip(c, w), asr.hf_repo)) for w in windows])
            print(f"   구간 방식 {rep + 1}/{args.repeats} {c}: CER {pct(pooled(clip_runs[c][-1]))} ({time.time() - t0:.0f}초)")

    # 4. 파이프라인 방식
    pipe_runs: dict[str, list[list[Score]]] = {}
    file_cer: dict[str, dict[str, dict]] = {c.file_id: {} for c in cases}
    if not args.skip_pipeline:
        vad = VADModel()
        for c in ["A", "A2", *conditions[1:]]:
            cond = c[0]
            scores_by_window: dict[str, Score] = {}
            for case in cases:
                t0 = time.time()
                words, n_chunks = await pipeline_words(case.audio[cond], asr, vad)
                for w in windows:
                    if w.file_id == case.file_id:
                        scores_by_window[w.key] = score(w.reference, words_in(words, w.lo, w.hi))
                full = calculate_cer(case.reference, "".join(x["word"] for x in words))
                file_cer[case.file_id][c] = {"cer": full["cer"], "chunks": n_chunks}
                print(f"   파이프라인 {c} {case.file_id[:8]}: 파일 CER {pct(full['cer'])} ({time.time() - t0:.0f}초)")
            pipe_runs[c] = [[scores_by_window[w.key] for w in windows]]

    meta = {
        "cases": [(c.file_id, c.transcript_id) for c in cases],
        "hf_repo": asr.hf_repo,
        "mlx_whisper": pkg_version("mlx-whisper"),
        "decode_options": {k: v for k, v in DECODE_OPTIONS.items() if k != "verbose"},
        "ffmpeg": subprocess.run(["ffmpeg", "-version"], capture_output=True, text=True).stdout.split()[2],
        "df": f"{DF_PARAMS['model']} (deepfilternet {df_version}), {json.dumps({k: v for k, v in DF_PARAMS.items() if k != 'model'})}",
        "nr": f"noisereduce {pkg_version('noisereduce')}, {json.dumps(NR_PARAMS)}, 원본 샘플레이트에서 처리 후 16비트 저장 (앱과 같음)",
        "conditions": conditions,
        "repeats": args.repeats,
        "started": datetime.fromtimestamp(started).strftime("%Y-%m-%d %H:%M"),
        "elapsed_min": (time.time() - started) / 60,
        "prep_seconds": prep,
    }
    (out_dir / "clips.json").write_text(json.dumps({
        "meta": meta,
        "windows": [asdict(w) for w in windows],
        "clip_runs": {c: [[asdict(s) for s in rep] for rep in reps] for c, reps in clip_runs.items()},
        "pipeline_runs": {c: [[asdict(s) for s in rep] for rep in reps] for c, reps in pipe_runs.items()},
        "file_cer": file_cer,
        "acoustics": acoustics,
    }, ensure_ascii=False, indent=1), encoding="utf-8")
    summary = write_summary(out_dir, meta, windows, clip_runs, pipe_runs, file_cer, acoustics, conditions)
    print(summary.read_text(encoding="utf-8"))
    print(f"📄 {summary}")


def main() -> None:
    parser = argparse.ArgumentParser(description="전처리 조건 비교 (어려운 발화 구간)")
    parser.add_argument("--case", nargs=2, action="append", required=True, metavar=("FILE_ID", "TRANSCRIPT_ID"),
                        help="녹음 ID와 구간을 정할 바탕 전사 ID (앞 8자 가능). 정답 텍스트가 있어야 함")
    parser.add_argument("--per-group", type=int, default=15, help="묶음(L·U)마다 구간 수")
    parser.add_argument("--repeats", type=int, default=3, help="구간 방식 반복 횟수")
    parser.add_argument("--skip-pipeline", action="store_true", help="파이프라인 방식 생략")
    parser.add_argument("--conditions", nargs="+", default=["A", "B", "C", "D"], choices=ALL_CONDITIONS,
                        help="돌릴 조건 (A는 항상 포함). E = noisereduce")
    parser.add_argument("--db", default="data/db/voxtrace.db")
    parser.add_argument("--out-dir")
    asyncio.run(main_async(parser.parse_args()))


if __name__ == "__main__":
    main()
