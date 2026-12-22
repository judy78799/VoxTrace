"""
전사 내보내기 (txt, srt, vtt, json)

원칙
- 무엇이 AI 추정이고 무엇을 사람이 확인·수정·추가했는지 파일에서도 구분한다 (mark_status).
  사람이 듣지 않은 AI 문장은 [미확인]으로 남긴다. 확인한 AI 문장만 표시 없이 나간다
- 환각 의심 구간(반복·압축률 등, 화면의 '의심' 표시와 같은 기준)은 빼지 않고 [미확인·환각 의심]으로 남긴다
- 화자 표기는 화면과 같다: 붙인 이름, 없으면 "화자 1"(SPEAKER_00), 화자가 없는 구간은 "화자 모름"
- 사용자가 '말소리 없음'으로 지운 구간은 글 형식(txt, srt, vtt)에서 뺀다. json에는 원문과 함께 남긴다
- 신뢰도는 단어 확률 평균이고 AI 원문일 때만 붙인다 (사람이 고친 글에는 의미가 없다)
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass
from datetime import datetime
from typing import Literal, Optional

Status = Literal["unreviewed", "reviewed", "edited", "added", "no_speech"]

MARKERS: dict[str, str] = {"unreviewed": "[미확인]", "edited": "[수정됨]", "added": "[직접 추가]"}
SUSPICIOUS_MARKER = "[미확인·환각 의심]"
LEGEND = [
    "[미확인] 사람이 듣고 확인하지 않은 AI 전사",
    "[미확인·환각 의심] 확인하지 않았고 반복·압축률 등으로 지어냈을 가능성이 높은 AI 전사",
    "[수정됨] 사용자가 고친 문장",
    "[직접 추가] AI가 빠뜨려 사용자가 넣은 말",
    "표시 없음: 사람이 듣고 맞다고 확인한 AI 전사",
]


@dataclass
class ExportItem:
    id: str
    kind: Literal["segment", "added"]
    start: float
    end: float
    speaker: Optional[str]  # SPEAKER_00 … (사용자 수정 반영). None = 화자 없음
    ai_speaker: Optional[str]  # 화자 분리 결과 그대로 (사용자가 고쳤으면 speaker와 다름)
    speaker_name: Optional[str]  # 사용자가 붙인 이름
    text: str  # 내보낼 글 (수정본 우선)
    original_text: Optional[str]  # AI 원문. 직접 추가한 말은 None
    status: Status
    confidence: Optional[float]  # 단어 확률 평균, AI 원문일 때만
    suspicious: bool = False  # 환각 의심 (AI 원문 기준)


@dataclass
class ExportMeta:
    transcript_id: str
    filename: str
    created_at: datetime
    model_name: str
    model_version: str
    language: str
    review_done: int
    review_total: int
    unreviewed_gaps: int  # 듣고 확인하지 않은 빈 구간 (빠진 말이 있을 수 있음)
    speaker_names: dict[str, str]


def mean_word_confidence(words: Optional[list]) -> Optional[float]:
    probs = [w["probability"] for w in words or [] if isinstance(w, dict) and w.get("probability") is not None]
    return sum(probs) / len(probs) if probs else None


def segment_status(is_edited: bool, edited_text: Optional[str], reviewed: bool) -> Status:
    if is_edited:
        return "no_speech" if not edited_text else "edited"
    return "reviewed" if reviewed else "unreviewed"


def sort_items(items: list[ExportItem]) -> list[ExportItem]:
    # 같은 시각이면 AI 구간을 먼저 (직접 추가한 말은 그 뒤)
    return sorted(items, key=lambda x: (x.start, x.kind != "segment", x.end))


def _visible(items: list[ExportItem]) -> list[ExportItem]:
    return [x for x in items if x.status != "no_speech"]


def _one_line(text: str) -> str:
    return " ".join(text.split())


def _clock(seconds: float, sep: str, millis: bool = True) -> str:
    ms = max(0, round(seconds * 1000))
    h, rest = divmod(ms, 3_600_000)
    m, rest = divmod(rest, 60_000)
    s, ms = divmod(rest, 1000)
    return f"{h:02d}:{m:02d}:{s:02d}{sep}{ms:03d}" if millis else f"{h:02d}:{m:02d}:{s:02d}"


def speaker_display(label: Optional[str], names: dict[str, str]) -> str:
    """frontend utils/speakers.ts의 speakerName과 같은 규칙"""
    if not label:
        return "화자 모름"
    if names.get(label):
        return names[label]
    m = re.fullmatch(r"SPEAKER_(\d+)", label)
    return f"화자 {int(m.group(1)) + 1}" if m else label


def _speaker_text(item: ExportItem, any_speaker: bool) -> Optional[str]:
    if not any_speaker:
        return None  # 화자 분리를 하지 않은 전사
    return speaker_display(item.speaker, {item.speaker: item.speaker_name} if item.speaker and item.speaker_name else {})


def _body(item: ExportItem, mark_status: bool, include_confidence: bool) -> str:
    text = _one_line(item.text)
    if mark_status and item.status == "unreviewed" and item.suspicious:
        text += f" {SUSPICIOUS_MARKER}"
    elif mark_status and item.status in MARKERS:
        text += f" {MARKERS[item.status]}"
    if include_confidence and item.confidence is not None:
        text += f" (신뢰도 {item.confidence:.2f})"
    return text


def _header_lines(meta: ExportMeta, mark_status: bool, include_confidence: bool) -> list[str]:
    lines = [
        f"파일: {meta.filename}",
        f"전사: {meta.created_at:%Y-%m-%d %H:%M} · 모델 {meta.model_name} ({meta.model_version})",
        f"검토: {meta.review_done}/{meta.review_total}곳 확인",
    ]
    if meta.unreviewed_gaps:
        lines.append(f"확인하지 않은 빈 구간 {meta.unreviewed_gaps}곳: AI가 빠뜨린 말이 있을 수 있음")
    if mark_status:
        lines += ["표시:"] + [f"  {x}" for x in LEGEND]
    if include_confidence:
        lines.append("신뢰도: AI 단어 확률 평균 (사람이 고치거나 넣은 글에는 없음)")
    return lines


def to_txt(meta: ExportMeta, items: list[ExportItem], *, include_timestamps: bool = True,
           include_speakers: bool = True, include_confidence: bool = False, mark_status: bool = True) -> str:
    visible = _visible(sort_items(items))
    any_speaker = any(x.speaker for x in items)
    out = [f"# {line}" for line in _header_lines(meta, mark_status, include_confidence)] + [""]
    for item in visible:
        parts = []
        if include_timestamps:
            parts.append(f"[{_clock(item.start, '', False)} - {_clock(item.end, '', False)}]")
        speaker = _speaker_text(item, any_speaker) if include_speakers else None
        if speaker:
            parts.append(f"{speaker}:")
        parts.append(_body(item, mark_status, include_confidence))
        out.append(" ".join(parts))
    return "\n".join(out) + "\n"


def to_srt(meta: ExportMeta, items: list[ExportItem], *, include_speakers: bool = True,
           include_confidence: bool = False, mark_status: bool = True) -> str:
    any_speaker = any(x.speaker for x in items)
    blocks = []
    for i, item in enumerate(_visible(sort_items(items)), start=1):
        speaker = _speaker_text(item, any_speaker) if include_speakers else None
        body = _body(item, mark_status, include_confidence)
        blocks.append(f"{i}\n{_clock(item.start, ',')} --> {_clock(item.end, ',')}\n"
                      f"{f'{speaker}: ' if speaker else ''}{body}\n")
    return "\n".join(blocks)


def _vtt_escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def to_vtt(meta: ExportMeta, items: list[ExportItem], *, include_speakers: bool = True,
           include_confidence: bool = False, mark_status: bool = True) -> str:
    any_speaker = any(x.speaker for x in items)
    # NOTE 블록 안에는 "-->"가 들어가면 안 된다
    note = "\n".join(_header_lines(meta, mark_status, include_confidence)).replace("-->", "->")
    blocks = ["WEBVTT\n", f"NOTE\n{note}\n"]
    for item in _visible(sort_items(items)):
        speaker = _speaker_text(item, any_speaker) if include_speakers else None
        body = _vtt_escape(_body(item, mark_status, include_confidence))
        voice = f"<v {_vtt_escape(speaker)}>" if speaker else ""
        blocks.append(f"{_clock(item.start, '.')} --> {_clock(item.end, '.')}\n{voice}{body}\n")
    return "\n".join(blocks)


def to_json(meta: ExportMeta, items: list[ExportItem]) -> str:
    """모든 정보를 담는다 (옵션과 무관). 말소리 없음 구간도 AI 원문과 함께 남긴다"""
    data = {
        "format_version": 1,
        "transcript": {
            "id": meta.transcript_id, "filename": meta.filename, "created_at": meta.created_at.isoformat(),
            "model_name": meta.model_name, "model_version": meta.model_version, "language": meta.language,
        },
        "review": {"done": meta.review_done, "total": meta.review_total,
                   "complete": meta.review_total > 0 and meta.review_done == meta.review_total,
                   "unreviewed_gaps": meta.unreviewed_gaps},
        "speaker_names": meta.speaker_names,
        "status_legend": {
            "unreviewed": "사람이 확인하지 않은 AI 전사", "reviewed": "사람이 확인한 AI 전사",
            "edited": "사용자가 고친 문장 (original_text가 AI 원문, 화자는 ai_speaker가 AI 결과)", "added": "사용자가 넣은 말",
            "no_speech": "말소리가 없어 사용자가 지운 AI 구간",
        },
        "items": [asdict(x) for x in sort_items(items)],
    }
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n"
