# VoxTrace

**저음질 음성 견고 인식 시스템**

잡음, 잔향, 도전적인 음성 환경에 특화된 로컬 우선 음성 인식 시스템. 증거 녹취, 인터뷰 등 음질을 예측할 수 없는 실제 상황을 위해 설계되었습니다.

## 주요 기능

- 🎙️ **한국어 ASR** - MLX Whisper `large-v3-turbo`, Silero VAD 조각별 독립 추론 + 용어 프롬프트
- 👥 **화자 분리** - sherpa-onnx (pyannote 분할 + WeSpeaker 임베딩), 화자 이름 지정
- 🔊 **음성 개선 (선택)** - 잡음 제거: noisereduce(기본) 또는 DeepFilterNet3. 원본은 그대로 두고 별도 파일로 저장
- ✏️ **검토·편집** - 단어 신뢰도 표시, 검토 표시, 빠진 발화 추가, AI 원문과 사용자 수정 분리 보관, 편집 기록 보기
- 📤 **내보내기** - txt, srt, vtt, json. 확인하지 않은 AI 문장은 `[미확인]`, 환각 의심은 `[미확인·환각 의심]`으로 표시
- 📊 **평가** - 정답 텍스트를 넣으면 CER과 세그먼트별 오류 분석, 같은 파일의 여러 전사 결과 비교
- 🗂️ **프로젝트** - 프로젝트 만들기, 녹음 옮기기 (이동 기록 보존)
- 🔒 **프라이버시 우선** - 모든 처리를 로컬에서 수행

## 프로젝트 상태

Phase 1~5는 구현됐고, Phase 6(음성 개선)은 잡음 제거만 들어가 있습니다. 모델은 모두 처음 쓸 때 불러옵니다.

- **ASR 성능:** 회의 녹음 1개에서 CER 21.0%. 목표(15% 미만)에는 아직 못 미칩니다 ([실험](docs/2026-12-13-asr-settings-experiment.md))
- **잡음 제거:** 정답이 있는 녹음 2개에서 두 엔진 모두 원본보다 나빴습니다. 파일 전체 CER이 noisereduce는 +20~48%p, DeepFilterNet은 +4~23%p. 기본으로 꺼져 있고 끄는 것을 권합니다 ([DeepFilterNet 실험](docs/2026-12-19-preprocessing-ab-experiment.md), [noisereduce 실험](docs/2026-12-23-noisereduce-experiment.md))
- **아직 안 된 것:** 잔향 제거(WPE), faster-whisper와의 비교

## 빠른 시작

### 필수 요구사항

- Python 3.11+
- Node.js 18+
- pnpm (또는 npm)
- Poetry (Python 패키지 관리자)

### 설치

```bash
# 저장소 이동
cd VoxTrace

# 백엔드 설정
cd backend
poetry install
poetry shell

# 프론트엔드 설정 (다른 터미널)
cd frontend
pnpm install
```

### 로컬 실행

```bash
# 터미널 1: 백엔드
cd backend
poetry run uvicorn app.main:app --reload --port 8003

# 터미널 2: 프론트엔드
cd frontend
pnpm dev
```

http://localhost:5173 열기

### API 테스트

```bash
# Health check
curl http://localhost:8003/api/health

# API 문서
open http://localhost:8003/docs
```

## 아키텍처

```
┌─────────────┐
│  Frontend   │  React + TypeScript
│   (Vite)    │  전사 편집기, 음성 업로드
└──────┬──────┘
       │ HTTP/REST
┌──────▼──────┐
│   Backend   │  FastAPI + Python
│             │  음성 처리, ASR, 화자 분리
└──────┬──────┘
       │
┌──────▼──────┐
│   SQLite    │  프로젝트, 전사, 편집 이력
└─────────────┘
```

## 기술 스택

| 구성 요소 | 기술 | 목적 |
|----------|------|------|
| Backend | FastAPI | 비동기 API 서버 |
| Frontend | React + TypeScript | 사용자 인터페이스 |
| Database | SQLite | 로컬 데이터 저장소 |
| ASR | MLX Whisper (`large-v3-turbo`) | 음성-텍스트 변환 |
| VAD | Silero VAD | 말소리 구간 탐지, 전사 조각 나누기 |
| Diarization | sherpa-onnx (pyannote seg + WeSpeaker) | 화자 분리 ([pyannote.audio와 비교](docs/2026-12-18-diarization-experiment.md)) |
| Enhancement | noisereduce, DeepFilterNet3 | 잡음 제거 (WPE 잔향 제거는 예정) |

## 개발 로드맵

| Phase | 초점 | 상태 |
|-------|------|------|
| 1 | 프로젝트 기반 | ✅ 완료 |
| 2 | 음성 파이프라인 & VAD | ✅ 완료 |
| 3 | 한국어 ASR 통합 | ✅ 완료 (CER 목표 15% 미달) |
| 4 | 화자 분리 | ✅ 완료 |
| 5 | 전사 편집 UI | ✅ 완료 |
| 6 | 음성 개선 | 🚧 잡음 제거만 (WPE 예정) |
| 7 | 평가 및 지표 | 🚧 CER·오류 분석 있음, 음질별 리포트 예정 |

## 설계 원칙

### 1. 증거 보존
- 원본 음성 절대 수정 안 함
- 완전한 편집 이력 추적
- 개선 버전 별도 저장

### 2. 투명한 불확실성
- 신뢰도 점수 표시
- AI 예측과 검증된 텍스트 구분
- 낮은 신뢰도 구간 숨기지 않기

### 3. 연구 지향
- 음성 개선 전략 A/B 테스트
- CER/WER 객관적 측정
- 실제 견고성 최적화

## API 엔드포인트

### Audio (`/api/audio`)
- `POST /upload` - 음성 파일 업로드
- `POST /transcribe` - 전사 요청
- `GET /transcribe/stream` - 전사 진행 상황 스트리밍 (화면에서 쓰는 쪽)
- `GET /file/{file_id}` · `/audio` · `/spectrogram` · `/quality-analysis` - 파일 정보, 재생, 스펙트로그램, 음질 분석

### Projects (`/api/projects`)
- `GET /`, `POST /`, `GET|PATCH|DELETE /{id}` - 프로젝트 목록·생성·조회·수정·삭제
- `PUT /{project_id}/files/{file_id}` - 녹음을 다른 프로젝트로 옮기기

### Transcripts (`/api/transcripts`)
- `GET /`, `GET /{id}/result` · `/settings` · `/runs` - 전사 목록, 결과, 사용한 설정, 같은 파일의 다른 실행
- `PATCH /segments/{segment_id}` - 세그먼트 수정 (편집 이력 기록)
- `GET /{id}/review`, `PUT /segments/{id}/reviewed`, `PUT /{id}/gaps/{after_index}/reviewed` - 검토 상태
- `POST /{id}/utterances`, `PUT|DELETE /utterances/{id}` - 빠진 발화 추가·수정·삭제
- `PUT /{id}/speakers`, `PUT /segments/{id}/speaker` - 화자 이름, 세그먼트 화자 수정
- `GET /{id}/history` - 편집 기록 (고친 글·화자·시각, 추가했다가 지운 말 포함)
- `PATCH /{id}` - 여러 구간 글·화자 한꺼번에 고치기 (전부 검사 후 적용, '확인함'으로 표시하지 않음)
- `POST /{id}/export` - 내보내기 (txt, srt, vtt, json). 확인하지 않은 AI 문장은 `[미확인]`, 고친 문장은 `[수정됨]`, 직접 넣은 말은 `[직접 추가]`

### Analysis (`/api/analysis`)
- `GET|PUT|DELETE /reference/{file_id}` - 정답 텍스트
- `PUT|DELETE /tags/{segment_id}` - 세그먼트 오류 태그
- `GET /transcripts/{id}` - 세그먼트별 특징과 CER (AI 원문 기준)

전체 API 문서: http://localhost:8003/docs

## 데이터베이스 스키마

### 핵심 테이블
- `audio_files` - 원본 업로드 (불변)
- `processed_audio` - 개선된 음성 변형
- `transcripts` - ASR 결과
- `transcript_segments` - 개별 발화
- `transcript_edits` - 전체 편집 감사 추적
- `added_utterances`, `reviewed_gaps` - 사용자가 추가한 발화, 검토한 빈 구간
- `reference_texts`, `segment_error_tags` - 정답 텍스트, 오류 태그
- `project_moves` - 녹음 이동 기록
- `evaluations` - 성능 지표

## 개발

상세한 개발 가이드라인은 [CLAUDE.md](./CLAUDE.md)를 참조하세요.

### 주요 명령어

```bash
# 백엔드
cd backend
poetry install                    # 의존성 설치
poetry run uvicorn app.main:app --reload  # 개발 서버 실행
poetry run pytest                 # 테스트 실행

# 프론트엔드
cd frontend
pnpm install                      # 의존성 설치
pnpm dev                          # 개발 서버 실행
pnpm build                        # 프로덕션 빌드
pnpm type-check                   # TypeScript 체크
```

## 기여

이 프로젝트는 단계적 개발 접근 방식을 따릅니다. 실험 기록은 [docs/](./docs)에 있습니다.

## 라이선스

TBD

## 감사의 글

음질을 예측할 수 없는 실제 환경에서 견고한 ASR의 필요성에서 영감을 받았습니다.
