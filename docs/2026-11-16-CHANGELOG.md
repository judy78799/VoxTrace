# 변경 이력 (Changelog)

이 프로젝트의 주요 변경사항을 기록합니다.

**형식:** [Keep a Changelog](https://keepachangelog.com/ko/1.0.0/) 준수
**버전 관리:** [Semantic Versioning](https://semver.org/lang/ko/)

---

## [Unreleased]

### 추가 (2026-12-19) - 화자 분리
- 전사할 때 화자 나누기 (sherpa-onnx: pyannote segmentation-3.0 + WeSpeaker ResNet34, CPU)
  - 엔진 선택 근거: `docs/2026-12-18-diarization-experiment.md` (pyannote와 정확도 같고 2배 빠름)
  - 모델은 처음 쓸 때 `backend/data/models/diarization/`에 자동으로 받음. 녹음은 로컬에서만 처리
  - 실패해도 전사는 계속하고 이유를 `decode_options.diarization.error`에 남김
- 업로드·다시 전사 화면에 화자 수(모름 = 자동 추정)와 참여자 이름 입력. 이름을 인식 힌트에도 넣을지 선택
- 전사 화면: 구간마다 화자 표시, 눌러서 고치기 (AI 결과는 그대로, `edited_speaker`에 따로 저장), 화자로 거르기, 다른 화자 단어가 25% 이상인 구간에 "화자 섞임?" 표시
- 좌측 화자 패널: 화자마다 가장 긴 구간을 들어 보고 참여자 목록에서 이름 고르기 (AI는 누가 누구인지 모르므로 자동으로 붙이지 않음)
- 내보내기(txt·srt·vtt·json)에 화자 이름. 오류 분석에 화자별·화자 섞임별 CER (Markdown 요약에는 이름 대신 "화자 1")
- 다시 전사·실행 비교에 화자 설정 포함
- 백엔드: `transcripts.participants`, `num_speakers`, `speaker_names`, `transcript_segments.edited_speaker` 컬럼, 단어별 `speaker`
  - `PUT /api/transcripts/{id}/speakers`, `PUT /api/transcripts/segments/{id}/speaker` (모두 `transcript_edits`에 기록)
  - 전사 API에 `num_speakers`, `participants`. 응답에 `diarization`
- 의존성: `sherpa-onnx` 2.0.4

### 추가 (2026-12-18) - 다시 전사와 오류 유형 자동 추정
- 워크스페이스·오류 분석 탭에 [다시 전사]: 같은 녹음을 설정만 바꿔 새 전사로 저장 (기존 전사와 검수 기록은 유지)
  - 지금 전사의 설정으로 채워지고, 바꾼 설정 수를 표시. 두 개 이상 바꾸면 통제 실험이 아니라고 경고
  - 바꿀 수 있는 설정: 구간 나눠 전사(VAD), VAD 기준, 환각 침묵 기준, 잡음 제거, 용어 목록
- 오류 분석 4단계에 **실행 비교** 표: 같은 녹음의 모든 전사를 같은 정답으로 CER·sWER·S/D/I·구간 사이 누락 비교, 기준 대비 CER 변화(%p), Markdown 표 복사
- 오류 분석 3단계에 **자동 추정** 오류 유형: 오류 2자 이상인 구간을 S/D/I 중 많은 쪽으로 지어냄(환각·반복)·빠뜨림·음향적 혼동으로 분류
  - 구간마다 추정 이유 표시, [들어 보니 맞음]으로 태그 저장, 추정 유형으로 목록 거르기
  - 추정은 저장하지 않고 사람이 붙인 태그와 따로 셈. 고유명사·조사 탈락은 추정하지 않음
- 오류 유형 태그에 '빠뜨림'(omission) 추가
- 백엔드: `GET /api/transcripts/{id}/settings`, `GET /api/transcripts/{id}/runs`, `SegmentAnalysis.guess`
  - 전사 API에 `vad_threshold`, `hallucination_silence_threshold` (비우면 기존 기본값, 실제 값은 `decode_options`에 저장)

### 추가 (2026-12-17) - 저장된 전사 목록
- 첫 화면에 저장된 전사 목록 추가: 파일 이름 검색, 검수 진행, CER(정답이 있는 녹음), 녹음·신뢰도 유무
- 다시 전사하지 않고 열어 검수·수정·오류 분석을 이어 감. 주소에 전사 id를 넣어 새로고침·뒤로 가기에도 유지
- 원본 녹음이 없거나 단어 신뢰도를 저장하기 전의 전사는 할 수 없는 기능을 막고 이유를 표시
- 백엔드: `GET /api/transcripts`, `GET /api/transcripts/{id}/result`, `GET /api/audio/file/{id}/spectrogram`
  - `decode_options.vad_speech_s`: 다시 열 때 발화 비율을 보여 주기 위해 저장
  - 원본 오디오가 없는 전사를 분석하면 500 대신 409와 이유를 반환

### 추가 (2026-12-17) - 듣고 확인하기, 빠진 말 추가, 수정본을 정답으로
- 전사 구간은 [맞음], 구간 사이 빈 곳(1초 이상)은 [말 없음]·[다 넣음]으로 확인. 수정하면 자동으로 확인 처리
  - 끝까지 재생한 곳에 "재생됨"을 자동 표시하고, 그때부터 체크할 수 있음 (재생 기록은 화면을 여는 동안만 유지)
  - 단축키: Enter(맞음 → 다음 곳 재생), E(고치기·빠진 말 추가), R(다시 듣기). 다음 곳 재생은 그 구간 끝에서 멈춤
- AI가 빠뜨린 말을 직접 추가·수정·삭제 (AI 출력과 다른 테이블에 저장, 내보내기에 포함)
- 구간 수정에 [말소리 없음] 추가: AI가 지어낸 구간을 내보내기와 정답에서 제외 (AI 원문은 보존)
- 좌측 검수 진행: 들은 곳 수, 다음 들을 곳으로 이동, 수정본을 정답 텍스트로 저장
  - 모두 확인해야 저장 가능. 기존 정답은 확인 후 교체하고 이전 텍스트는 `transcript_edits`에 보존
  - 수정본으로 만든 정답은 오류 분석 탭과 Markdown 요약에 출처 표시
- 백엔드: `transcript_segments.reviewed_at`, `reference_texts.source_transcript_id` 컬럼, 새 테이블 `added_utterances`, `reviewed_gaps`
  - `GET /api/transcripts/{id}/review`, `PUT .../segments/{id}/reviewed`, `PUT .../{id}/gaps/{n}/reviewed`, `POST .../{id}/utterances`, `PUT·DELETE .../utterances/{id}`, `POST .../{id}/reference`

### 추가 (2026-12-16) - 전사 화면 정렬
- 전사 탭에 정렬 드롭다운 추가: 시간 순서(기본), 신뢰도 낮은 순, 70% 미만 단어 많은 순
  - 환각 의심 구간은 맨 앞, 수정한 구간은 맨 뒤. 구간마다 평균 신뢰도와 70% 미만 단어 수 표시
  - 화면 순서만 바뀌고 내보내기는 항상 시간 순서

### 추가 (2026-12-15) - 오류 분석 탭과 실험노트 틀
- 워크스페이스에 [오류 분석] 탭 추가 (전사 탭과 플레이어·좌측 패널 공유)
  - 정답 텍스트 저장 (오디오 파일당 하나, 화자 라벨·괄호 메모·자모 표기 자동 제거)
  - 핵심 숫자: CER, sWER, 구간 사이 누락, 신뢰도 70% 미만 단어의 실제 오류율, 태그 수
  - ① 오디오 프로파일: 파일 SNR·잡음 바닥·전사 구간 비율·클리핑·잔향, 구간별 SNR·고주파(4kHz+) 분포, 대역 에너지, 스펙트로그램
  - ② 조건별 오류(Slice): SNR·음량·고주파·구간 길이·말 속도·앞 무음 길이별 CER(정답 없으면 저신뢰 단어 비율), 신뢰도 보정 차트
  - ③ Worst-K: 오류 큰 구간부터 AI/정답 대조, 틀린 단어 강조, 오류 유형 태그(음향적 혼동·환각·고유명사·조사·기타)와 메모, 유형 분포, 구간 사이 누락 목록
  - ④ 분석 요약을 Markdown으로 복사 (숫자만, 파일명·문장 제외)
- 백엔드
  - `transcript_segments`에 `words`(JSON), `compression_ratio` 컬럼 추가 (기존 DB는 시작 시 자동 추가)
  - 새 테이블 `reference_texts`, `segment_error_tags`
  - `GET /api/analysis/transcripts/{id}`, `GET·PUT·DELETE /api/analysis/reference/{file_id}`, `PUT·DELETE /api/analysis/tags/{segment_id}`
  - `app/evaluation/error_analysis.py`: 정답을 전사 구간에 문자 단위로 정렬 (구간별 S/D/I, 단어 오류, 구간 사이 누락), 구간별 SNR·음량·고주파 비율
  - 정답 정리 함수를 `metrics.clean_reference()`로 옮겨 벤치마크와 공유
- 문서: [`2026-12-15-experiment-note-template.md`](./2026-12-15-experiment-note-template.md)

### 변경 (2026-12-15) - 프론트엔드 워크스페이스 리디자인
- 다크 테마(Slate-950 + 인디고/바이올렛)로 전면 교체, 개발용 Phase 안내 박스와 System Status 표 제거
  - 엔진 상태는 상단 오른쪽 상태 점과 툴팁으로 축소. `/api/health`가 실제 모델 로드 상태를 반환
- 흐름: 업로드 화면 → 3단계 진행 화면(오디오 전처리 → AI 음성 인식 → 텍스트 정제, 파형 애니메이션) → 워크스페이스
- 워크스페이스 3단 레이아웃
  - 좌측: 파일 정보, 검수 진행, 전사 설정
  - 중앙: 단어 신뢰도 히트맵(70% 미만 주황, 40% 미만 빨강 점선), 단어·시각 클릭 시 해당 시점 재생, 재생 중 단어 강조, 더블클릭으로 바로 수정
  - 우측: 품질 요약(평균 단어 신뢰도, 환각 의심, 확인 필요 단어, 발화 구간 비율, 입력 SNR, 잡음 제거 여부), 확인 필요 목록, 선택 구간 분석
  - 하단: 파형 플레이어(확인 필요 구간 표시, 재생 속도), 원본/잡음 제거 오디오 전환
- 내보내기: txt, srt, vtt, json (json은 AI 원문과 사용자 수정본을 구분)
- 백엔드
  - 전사 응답에 세그먼트 id, 단어별 시각·확률, 압축률, 단어 신뢰도, `transcript_id`, `enhanced_audio_available` 추가
  - `GET /api/audio/file/{id}/audio?variant=original|enhanced`: 재생용 오디오(Range 지원). AIFF 등은 `data/processed/playback/`에 WAV 사본을 만들어 제공 (원본 불변)
  - `PATCH /api/transcripts/segments/{id}`: 사용자 수정 저장. `original_text`는 보존하고 `transcript_edits`에 모든 변경 기록, AI 원문과 같으면 되돌림
- 수정: 같은 파일을 다시 전사하면 `audio_quality_analysis` UNIQUE 위반으로 500이 나던 문제 (기존 분석을 교체)
- 화면에 넣지 않은 항목 (데이터가 없어 지어낼 수 없음): 잡음 제거 개선량(dB), 화자 분리 점수·화자 필터, 대체 후보 단어, AI 요약

### 추가 (2026-12-15) - 보조 지표 sWER
근거: [`2026-12-15-asr-evaluation-metrics.md`](./2026-12-15-asr-evaluation-metrics.md)
- `calculate_swer()`: 예측 띄어쓰기를 정답 기준으로 맞춘 뒤 어절 단위 WER (CER은 계속 주 지표)
- 모델 선정 벤치마크 결과 JSON과 요약표, `BenchmarkRunner` 결과에 sWER 추가
- 설정 비교 실험 결과 재채점: 설정 T는 CER 20.7%, sWER 30.1%, WER 41.2%
- `calculate_wer()`: 지원 중단된 `jiwer.compute_measures` 대신 `jiwer.process_words` 사용 (결과 동일)

### 추가 (2026-12-14) - 전사 설정 DB 기록
- `transcripts` 테이블에 `initial_prompt`(사용자 입력 원문), `decode_options`(JSON) 컬럼 추가
  - `decode_options`: 모델 저장소, mlx-whisper 버전, 언어, Whisper 디코딩 옵션, 조각 전사 여부·개수, VAD 설정(파일 전체 전사면 `null`)
- 기존 DB는 서버 시작 시 `init_db`가 빠진 컬럼을 `ALTER TABLE ADD COLUMN`으로 추가 (기존 행은 NULL, 데이터 보존)

### 변경 (2026-12-13) - ASR 설정 비교 실험 결과 적용
근거: [`2026-12-13-asr-settings-experiment.md`](./2026-12-13-asr-settings-experiment.md) (CER 30.8% → 21.0%)
- 기본 ASR 모델 `whisper-medium` → `whisper-large-v3-turbo`
- VAD: 무음을 잘라 낸 파일을 만들던 방식 → 음성 조각 타임스탬프만 감지 (`VADModel.detect_speech_chunks`)
  - 조각별로 독립 전사하고, 타임스탬프는 원본 기준으로 유지
  - 기존 방식은 타임스탬프가 원본과 어긋났고, torchaudio 2.11에서는 저장 단계가 실패하던 문제 해결
- Whisper 옵션: `condition_on_previous_text=False`, `word_timestamps=True`, `hallucination_silence_threshold=2.0`
- 신뢰도: 30초 창 단위 `avg_logprob + 1` → 세그먼트별 단어 확률 평균
- 품질 플래그 추가: `high_compression_ratio` (압축률 > 2.4), `low_word_confidence` (단어 신뢰도 < 0.3)
- 전사 API와 UI에 `initial_prompt` (참석자 이름, 전문 용어) 추가
- 오디오 디코딩을 ffmpeg로 통일 (`load_audio_16k_mono`)

### Phase 2 계획
- 파일 업로드 실제 저장
- Silero VAD 통합
- 데이터베이스 초기화 스크립트
- 프론트엔드 업로드 UI

---

## [0.1.0] - 2026-11-16 (Phase 1)

### Added - 새로운 기능
- ✅ Backend API 구조 (FastAPI)
  - `/api/audio/*` - 음성 업로드 및 전사 엔드포인트
  - `/api/projects/*` - 프로젝트 관리
  - `/api/transcripts/*` - 전사 편집 및 내보내기
- ✅ Database 스키마 (SQLite + SQLAlchemy async)
  - 9개 테이블: `audio_files`, `transcripts`, `transcript_segments` 등
  - 원본 보존 설계: `original_text` vs `edited_text` 분리
- ✅ 모델 추상화 레이어
  - `BaseModel` 인터페이스
  - ASR, Diarization, VAD, Enhancement 인터페이스 정의
  - 지연 로딩 및 메모리 관리 지원
- ✅ Frontend 기본 구조 (React + TypeScript)
  - Health status 표시 페이지
  - API 클라이언트 (`services/api.ts`)
  - TypeScript 타입 정의
- ✅ 개발 문서
  - `CLAUDE.md` - 개발 가이드 (한국어)
  - `README.md` - 프로젝트 설명 (한국어)
  - `docs/2026-11-16-phase1-completion-report.md` - Phase 1 완료 보고서
  - `docs/2026-11-16-DECISIONS.md` - 기술적 결정 기록
  - `docs/2026-11-16-CHANGELOG.md` - 이 파일

### Changed - 변경사항
- Backend 포트: 8000 → **8003** (사용자 요청)
  - `vite.config.ts` proxy 설정 업데이트
  - 문서 업데이트
- Poetry 설정: `package-mode = false` 추가
  - README.md 없음 오류 해결

### Technical Decisions - 기술적 결정
- **ADR-001**: FastAPI + React 선택
- **ADR-002**: SQLite + aiosqlite (비동기)
- **ADR-003**: Phase 1에서 AI 모델 미통합 (인터페이스만)
- **ADR-004**: Poetry package-mode = false
- **ADR-005**: Backend 포트 8003 사용

### Testing - 테스트
- ✅ Backend API 엔드포인트 동작 확인
- ✅ 한국어 더미 전사 데이터 반환 확인
- ✅ Frontend-Backend 통신 확인
- ✅ FastAPI 자동 문서 생성 확인 (`/docs`)

### Dependencies - 의존성
**Backend (Python):**
- fastapi ^0.115.0
- uvicorn ^0.32.0
- pydantic ^2.10.0
- sqlalchemy ^2.0.36
- aiosqlite ^0.20.0

**Frontend (Node.js):**
- react ^18.3.1
- vite ^6.0.5
- typescript ~5.6.2

### Files Created - 생성된 파일
- Backend: 21개 파일
- Frontend: 13개 파일
- 문서: 5개 파일 (CLAUDE.md, README.md, 3 docs/*.md)

---

## 변경 이력 작성 가이드

### 카테고리
- **Added**: 새로운 기능
- **Changed**: 기존 기능 변경
- **Deprecated**: 곧 제거될 기능
- **Removed**: 제거된 기능
- **Fixed**: 버그 수정
- **Security**: 보안 관련 변경

### 커밋 메시지 컨벤션
```
feat: 새로운 기능 추가
fix: 버그 수정
docs: 문서 변경
style: 코드 포맷팅 (기능 변경 없음)
refactor: 리팩토링
test: 테스트 추가
chore: 빌드, 설정 변경
```

### 예시
```markdown
## [0.2.0] - 2026-11-XX (Phase 2)

### Added
- 파일 업로드 실제 저장 (`data/uploads/`)
- Silero VAD 통합으로 음성 구간 자동 탐지
- 데이터베이스 자동 초기화 스크립트

### Changed
- `AudioUploadResponse` 스키마에 VAD 결과 추가

### Fixed
- 파일 업로드 크기 제한 (500MB) 적용

### Technical Decisions
- **ADR-006**: Silero VAD 선택 (vs WebRTC VAD)
```

---

**관련 문서:**
- [개발 가이드](../CLAUDE.md)
- [기술적 결정](./2026-11-16-DECISIONS.md)
- [Phase 1 보고서](./2026-11-16-phase1-completion-report.md)
