# Changelog

VoxTrace 프로젝트의 모든 중요한 변경사항은 이 문서에 기록됩니다.

형식은 [Keep a Changelog](https://keepachangelog.com/ko/1.0.0/)를 따르며,
버전 관리는 [Semantic Versioning](https://semver.org/lang/ko/)을 준수합니다.

---

## [Unreleased]

### 2026-12-25

#### Added
- **화자 이름 맞추기 창**: 참여자 이름을 넣고 전사하면, 전사를 처음 열 때 화자마다 대표 구간을 듣고 이름을 고르는 창을 띄움
  - 이름은 [확정]을 눌러야 저장 (AI가 자동으로 붙이지 않음). 여러 화자 이름을 한 번에 저장해 `transcript_edits`에 한 줄로 기록
  - 한 명만 남으면 남은 이름으로 자동 채움 ('남은 이름' 표시)
  - 업로드·다시 전사에 "말을 먼저 시작한 순서대로 적었어요" 선택. 켜면 처음 말한 순서로 미리 골라 두되 '확인 전'으로 표시
    (대표 면담 녹음 3회 전사 중 2회는 입력 순서가 실제 말한 순서와 반대였음)
  - '나중에'를 누르면 그 전사에서는 다시 묻지 않음. 왼쪽 화자 패널의 [화자 이름 맞추기]로 다시 열 수 있음
  - 참여자 이름을 받았는데 이름을 안 붙인 화자는 "화자 1 · 이름 전"으로 표시
  - 백엔드: `transcripts.participants_ordered` 컬럼, 전사 API·화자 정보·다시 전사 설정에 `participants_ordered`
- **한 화자 구간만 다시 전사** (`backend/app/evaluation/speaker_retranscribe.py`, [기록](docs/2026-12-25-speaker-retranscribe-experiment.md))
  - 대표 면담의 대표 쪽(150초, 정답 822자)에 설정 6가지 × 3회. 앱 설정(turbo, 파일 전체) CER 49.9%
  - 가장 나은 large-v3 · 대표 말만도 47.6%(−2.3%p, 범위 겹침). 조각 8초·쉼 뒤 환각 억제 끔은 3회 중 1회씩 반복 환각으로 CER 100% 초과
  - 앱 설정은 바꾸지 않음. 이 화자에게는 설정보다 검수 지원(후보 제안)이 현실적

### 2026-12-23

#### Added
- **noisereduce 효과 측정** (`docs/2026-12-23-noisereduce-experiment.md`): 전처리 비교 실험에 E 조건 추가
  (`preprocessing_ab.py --conditions A E`, 앱의 enhance_audio를 그대로 호출). 지난 실험과 같은 구간 30개.
  결과: 파일 전체 CER 29.9 → 77.7%, 37.1 → 57.1%. 발화 음량이 15~24 dB 줄어 말소리까지 깎임.
  엔진 선택 안내·README·CLAUDE.md를 "두 엔진 모두 원본보다 나빴음, 끄는 것을 권함"으로 고침
- **편집 기록 창**: 전사 화면 머리말의 "편집 기록" 버튼. 고친 글·화자·시각, 직접 넣은 말(지운 것 포함),
  화자 이름, 정답 교체를 최근 것부터 고치기 전 → 고친 뒤로 보여 줌. 누르면 그 구간으로 이동
- **내보내기 메뉴를 서버 내보내기로 교체**: 화면에서 따로 만들던 `utils/export.ts`를 지우고 서버 API를 씀
  (같은 일을 두 곳에서 하면 결과가 갈라짐). 메뉴에 "확인 상태 표시"(기본 켬)와 "신뢰도 붙이기" 선택 추가.
  표시를 끄면 AI 추정과 확인한 글이 구분되지 않는다고 경고
  - 바뀐 점: 예전 화면 내보내기는 상태 표시가 없었고, 새로 전사하면서 '환각 의심 숨기기'를 켰을 때 숨긴 구간을 뺐음.
    이제는 빼지 않고 확인하지 않았으면 `[미확인·환각 의심]`으로 남김
  - 화자 표기를 화면과 맞춤: "화자 1"(SPEAKER_00), 이름을 붙였으면 이름, 화자 없는 구간은 "화자 모름"
- **같은 파일 다시 올리기 확인**: 업로드할 때 원본 내용의 SHA-256을 계산해 `audio_files.sha256`에 기록.
  같은 내용의 녹음이 있고 원본이 남아 있으면 새로 저장하지 않고 그 녹음을 돌려줌 (`duplicate: true`)
  - 다른 프로젝트에 있어도 옮기지 않고 현재 프로젝트를 알려 줌. 전사 화면에 "기존 녹음으로 전사합니다" 안내
  - 원본이 지워진 기록은 쓰지 않음 (새로 저장)
  - 예전 녹음은 서버 시작 때 디스크 파일로 해시를 채우고 `sha256_source='backfill'`로 구분
    (업로드 당시 값이라는 증명은 아님). 이미 쌓인 사본은 지우거나 합치지 않음
- **내보내기** (`POST /api/transcripts/{id}/export`, Phase 1 더미 대체): txt, srt, vtt, json
  - 수정본을 우선 쓰고, 사람이 확인하지 않은 AI 문장은 `[미확인]`, 고친 문장은 `[수정됨]`, 직접 넣은 말은 `[직접 추가]` (`mark_status`로 끔)
  - 머리말에 모델, 검토 진행(확인/전체), 확인하지 않은 빈 구간 수. 신뢰도(단어 확률 평균)는 AI 원문에만 붙임
  - '말소리 없음'으로 지운 구간은 글 형식에서 빼고, json에는 AI 원문·AI 화자와 함께 남김
- **편집 기록 조회** (`GET /api/transcripts/{id}/history`, 더미 대체): 글·화자·화자 이름·시각·추가·삭제·정답 교체를 오래된 것부터
- **여러 구간 한꺼번에 고치기** (`PATCH /api/transcripts/{id}`, 더미 대체): 구간 하나 고치기와 같은 규칙.
  전부 검사한 뒤 적용 (하나라도 틀리면 아무것도 안 바뀜). 사람이 들었다는 뜻이 아니므로 '확인함'으로 표시하지 않음

#### Changed
- `transcript_edits`에 `transcript_id` 칸 추가. 예전 기록은 서버 시작 때 대상 id로 되짚어 채움
  (추가했다가 지운 말은 원래 행이 없어 이 칸으로만 찾을 수 있음). 정답 교체의 예전 기록은 녹음 단위라 비워 둠
- 세 API의 경로 id를 녹음 id(`file_id`)에서 다른 API와 같은 전사 id로 바꿈. 화면에서는 쓰지 않던 API라 영향 없음

### 2026-12-19

#### Added
- **프로젝트 기능** (설계 문서 0단계: `docs/2026-12-19-transcript-suggestions-design.md`)
  - `api/projects.py`의 더미 응답을 DB 기반으로 교체: 목록(녹음 수 포함)·만들기·이름 바꾸기·빈 프로젝트 지우기
  - 녹음 옮기기 `PUT /api/projects/{project_id}/files/{file_id}`: `audio_files`는 그대로 두고
    `project_moves`에 기록만 추가 (현재 프로젝트 = 가장 최근에 옮긴 곳, 없으면 업로드한 곳)
  - 기본 프로젝트는 이름 바꾸기·삭제 불가, 프로젝트 이름 중복 불가
  - 전사 목록에 `project_id`, `project_name`
  - 첫 화면: 프로젝트 고르기·만들기·이름 바꾸기·지우기, 고른 프로젝트로 업로드, 목록을 프로젝트로 거르기,
    녹음마다 프로젝트 옮기기 (마지막 선택은 브라우저에 기억)
  - 테스트: `backend/tests/test_projects.py`
- **지각 품질(추정 PESQ)과 전사 오류 관계 분석** (`backend/app/evaluation/perceptual_quality.py`)
  - TorchAudio-SQUIM으로 원본 없이 PESQ·STOI·SI-SDR 추정 (torchaudio 내장, 추가 패키지 없음)
  - 정답을 전사 구간에 정렬해 구간별 CER과 비교: Spearman 상관, 5분위별 CER, 순위 회귀 R²
  - 녹음 2개(319구간) 결과: 모든 지표 |ρ| ≤ 0.28, SQUIM 3종 + SNR R² 8.1%로 SNR 단독(6.5%) 대비 이득 작음
  - 선형보다 문턱 관계: 하위 60% 구간 CER 약 25%, 상위 40% 약 14%
- **잡음 제거 엔진 기록**
  - 전사마다 `decode_options.enhancement`에 엔진·버전·파라미터·처리 시간·결과 파일, 실패하면 오류를 남김
  - `processed_audio` 테이블에 잡음 제거 파일 한 줄씩 기록 (지금까지 한 번도 쓰이지 않던 테이블)
  - 결과 파일은 원본 옆이 아니라 `data/processed/<file_id>_enhanced_<df|nr>.wav`
  - 응답에 `enhancement` (EnhancementInfo), 실행 설정에 `enhancement_method`, 재생 API에 `transcript_id`
    (그 전사가 실제로 쓴 파일을 재생)
  - 업로드·다시 전사 창에서 엔진 선택 (기본 DeepFilterNet), 실행 비교에 엔진 차이 표시
  - 전사 설정 칸: 엔진·버전 / "실패 → 원본으로 전사" / "엔진 기록 없음 (예전 전사)"
  - 테스트: `backend/tests/test_enhancement.py`

- **전처리 A/B/C/D 비교 실험** (`backend/app/evaluation/preprocessing_ab.py`, `docs/2026-12-19-preprocessing-ab-experiment.md`)
  - 원본 / dynaudnorm 음량 보정 / DeepFilterNet / 향상 → 보정을 같은 Whisper·디코딩 설정으로 비교
  - 구간 30개를 소리 특징으로 고름: 저음량 15 (상대 발화 음량) + 조음 불명확 15 (보통 음량 중 추정 STOI)
  - 구간만 잘라 Whisper로 / 앱과 같은 VAD + Whisper 두 방식, 같은 구간끼리 짝 비교와 부트스트랩 95% 구간
  - 결과: 음량 보정은 저음량 구간에서도 차이 없음 (95% 구간이 0 포함), DeepFilterNet은 CER +29~60%p로 해로움.
    추정 STOI는 올랐지만 작은 발화를 지워 음량이 10 dB 떨어지고 그 자리에 지어낸 말이 생김


#### Changed
- **잡음 제거 기본 엔진을 noisereduce로**: DeepFilterNet은 전처리 비교 실험에서 CER을 29~60%p 올림.
  선택 칸 안내에 실험 결과를 적고, noisereduce도 아직 측정 전이라 끄는 쪽이 가장 안전하다고 표시.
  엔진 기록이 없는 예전 전사는 다시 전사 창에서 noisereduce로 채움 (당시 실제로 돈 엔진)

#### Fixed
- **DeepFilterNet이 한 번도 돌지 않던 문제**: deepfilternet 0.5.6이 torchaudio 2.9+에 없는 `torchaudio.backend`를
  가져오다 실패해, 잡음 제거를 켜면 아무 표시 없이 noisereduce로 대신 돌았음
  - `app/models/_deepfilternet_compat.py`: 타입 표기에만 쓰이는 모듈을 빈 모듈로 채워 import 통과
  - 실패해도 다른 엔진으로 몰래 바꾸지 않고 원본으로 전사한 뒤 실패를 기록
  - 48kHz 모노로 바로 디코딩해 넣음 (예전 코드는 numpy 배열을 tensor용 resample에 넘기고 모노를 스테레오로 복제)
  - 30초씩 (앞뒤 2초 여유) 나눠 처리: 7분 녹음 최대 메모리 4.6GB → 1.9GB, 17초 → 13초.
    통째로 처리한 결과와의 차이는 SNR 25dB 수준
  - 7분 녹음 1회 실행: CER 32.5% (원본) → 35.8% (DeepFilterNet). 한 번 돌린 결과라 결론은 아님

### 2026-12-14

#### Added
- **ASR 벤치마크 환각 필터 및 반복 측정 집계** (`backend/app/evaluation/asr_model_benchmark.py`)
  - 제외: compression_ratio > 2.4, 문자/단어 반복(post_processing), 같은 문장 연속 3회 이상
  - 참고 표시만: no_speech_prob > 0.8 (실제 발화 구간도 0.84가 나와 단독 제외 시 발화 손실)
  - 원문 CER과 필터 후 CER을 함께 기록, 표시 구간은 원문에서 삭제하지 않음
  - `--repeat` 결과를 실행별 평균(최소–최대)으로 집계

### 2026-12-13

#### Added
- **ASR 모델 선정 벤치마크** (`backend/app/evaluation/asr_model_benchmark.py`)
  - 비교 대상: medium(현재 백엔드 기본값/안정화 설정), large-v3-turbo, large-v3-8bit, large-v3 fp16
  - 사전 다운로드로 측정 시간에서 다운로드 제외, 로딩·추론 시간 분리 측정
  - 실행마다 별도 프로세스로 최대 메모리(MLX peak) 측정
  - 불확실(avg_logprob) / 반복 의심(compression_ratio) / fallback 구간 수 집계
  - 정답 텍스트 CER (화자 라벨 자동 제거), `--rescore` 로 재채점
  - `--hf-home` 으로 외장 드라이브 모델 캐시 사용, 결과는 `data/benchmarks/` 에 저장

#### Fixed
- **CER 계산이 실제로는 단어 단위 WER이던 문제** (`backend/app/evaluation/metrics.py`)
  - `jiwer.compute_measures` → `jiwer.process_characters` 로 문자 단위 계산
  - 공백·문장부호 제거 정규화 추가 (`normalize_for_cer`)
  - 빈 정답 텍스트는 `ValueError`
  - 회귀 테스트 추가 (`backend/tests/test_metrics.py`)

### 2026-11-22

#### Added
- **DeepFilterNet 음성 향상 모델 통합** (`backend/app/models/enhancement.py`)
  - 딥러닝 기반 고품질 노이즈 제거 (v0.5.6)
  - 두 가지 방법 지원: `deepfilternet` (기본), `noisereduce` (빠른 처리)
  - 자동 fallback: DeepFilterNet 실패 시 noisereduce 사용
  - 48kHz 처리 최적화, CPU 실시간 처리 가능
  - 복잡한 소음 환경에서 ASR 정확도 대폭 향상

- **스펙트로그램 UI 개선** (`frontend/src/components/AudioUpload.tsx`)
  - 전체 너비로 표시하여 가독성 향상
  - 작은 카드에서 분리하여 별도 섹션 배치
  - 시각적 분석 편의성 대폭 개선

- **오디오 품질 분석 및 세그먼트 필터링**
  - 신호 분석 결과를 전사 API 응답에 통합
  - 품질 플래그 및 의심 세그먼트 자동 필터링
  - 반복 패턴, 짧은 텍스트, 낮은 신뢰도 자동 감지
  - 세그먼트별 품질 플래그 시각화 (경고/오류 색상)
  - 필터링된 세그먼트 숨김/표시 토글 기능

- **실시간 전사 진행 상황 표시 - 아코디언 스타일** (SSE)
  - Server-Sent Events 기반 실시간 진행 업데이트
  - 8단계 파이프라인 단계별 시각화 (로딩 → 분석 → Enhancement → VAD → ASR → 저장 → 후처리 → 완료)
  - 각 메인 단계별 세부 작업 목록 표시 (예: FFT 변환, SNR 계산, Whisper 모델 로딩 등)
  - 아코디언 스타일: 진행 중인 단계는 펼쳐지고, 완료된 단계는 접혀서 작게 표시
  - 세부 작업 상태 추적: 완료(✓), 진행중(⏳), 대기(회색)
  - 완료된 세부 작업은 취소선 처리되어 사라지는 효과
  - 각 단계별 진행률(0-100%) 및 이모지 아이콘 표시
  - Backend: 각 단계당 4-7개의 substep 이벤트 emit
  - Frontend: 동적 substep 추적 및 아코디언 애니메이션

- **커밋 컨벤션 가이드** (`COMMIT_CONVENTION.md`)
  - Conventional Commits 기반
  - VoxTrace 프로젝트 특화 scope 정의
  - 실용적인 예시 포함

#### Changed
- **.gitignore 개선**
  - 기존: `models/` 전체 무시 → AI 모델 파일과 Python 코드 모두 무시
  - 개선: AI 모델 파일(`*.pt`, `*.pth` 등)만 무시, Python 코드는 추적
  - 이전에 무시되던 모델 코드 파일들 git에 추가

- **EnhancementResult 스키마 확장**
  - `method` 필드 추가: 사용된 enhancement 방법 추적
  - `"deepfilternet"` 또는 `"noisereduce"` 값 반환

#### Fixed
- **데이터베이스 초기화 로그 메시지 명확화**
  - "초기화 완료" → "준비 완료 (기존 데이터 보존됨)"
  - SQLAlchemy의 `create_all()`이 기존 데이터를 삭제하지 않음을 명시
  - 사용자 오해 방지

---

## 이전 변경사항

### 2026-11-21

#### Added
- **오디오 신호 분석 모듈** (`backend/app/models/audio_analysis.py`)
  - SNR (Signal-to-Noise Ratio) 계산
  - Mel Spectrogram 생성 (Base64 PNG)
  - 주파수 분석 (저/중/고 대역별 에너지)
  - 클리핑 감지
  - 품질 점수 자동 평가 (0-100)

- **Mozilla Common Voice 테스트**
  - 한국어 ASR 테스트 스크립트
  - 테스트 결과 보고서 자동 생성
  - CER/WER 계산

#### Fixed
- Settings에 `MOZILLA_API_KEY` 필드 추가

---

## 버전 관리 가이드

### 버전 번호 체계: MAJOR.MINOR.PATCH

- **MAJOR**: 호환되지 않는 API 변경
- **MINOR**: 하위 호환되는 기능 추가
- **PATCH**: 하위 호환되는 버그 수정

### 변경사항 분류

- **Added**: 새로운 기능
- **Changed**: 기존 기능 변경
- **Deprecated**: 곧 제거될 기능
- **Removed**: 제거된 기능
- **Fixed**: 버그 수정
- **Security**: 보안 취약점 수정
