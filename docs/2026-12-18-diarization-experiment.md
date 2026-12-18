# 화자 분리 실험 (Phase 4 시작)

| 항목 | 내용 |
|------|------|
| 작성일 | 2026-12-18 |
| 상태 | 완료 (2026-12-19 pyannote 추가) |
| 한 줄 결론 | sherpa-onnx와 pyannote의 정확도는 사실상 같다 (96.6% vs 95.3%, 98.0% vs 98.5%). 틀린 곳은 둘 다 화자 전환 앞뒤 1~3단어. sherpa-onnx가 2배 빠르고 메모리가 적고 설치가 단순해 앱에 넣는다. 화자 수 자동 추정은 pyannote가 조정 없이 더 낫다 |

## 0. 데이터

| 파일 ID | 길이 | 정답 화자 | 채점한 글자 | 기준 전사 |
|---|---|---|---|---|
| `fda68ef1` | 7:02 | 2명 (A 747자, B 742자) | 1,489자 | `2efa1dd1` |
| `819bf507` | 약 6분 | 3명 (A 610자, B 244자, C 5자) | 859자 | `abb06776` |

정답 텍스트는 "화자: 말" 줄이고 **시각이 없다.** 그래서 표준 지표인 DER을 계산할 수 없다.

## 1. 채점 방법: 전사 단어 기준 화자 정확도

`backend/app/evaluation/diarization_eval.py`

1. 정답 글자마다 그 줄의 화자를 붙인다 (라벨 없는 줄은 앞 줄 화자를 잇는다).
2. CER과 같은 글자 정렬로 정답 화자를 전사 단어(Whisper 단어 시각 있음)에 옮긴다. 단어 안 글자의 다수결.
3. 화자 분리 결과에서 그 단어 시각과 가장 많이 겹치는 화자를 찾는다.
4. 화자 분리 이름(SPEAKER_00 …)과 정답 화자는 일치 글자 수가 최대인 1:1 대응으로 맞춘다 (헝가리안 알고리즘).
5. 정확도 = 맞힌 글자 / 정답 화자가 붙은 글자. 어떤 화자도 없는 시각의 단어는 틀린 것으로 센다.

한계:
- AI가 놓친 말과 지어낸 말은 세지 않는다. ASR 오류가 많은 곳의 화자 분리 품질은 덜 반영된다.
- Whisper 단어 시각 오차가 화자 오류로 보일 수 있다.
- 모두 한 화자로 찍으면 `fda68ef1`은 약 50%, `819bf507`은 71%가 나온다. 이 값이 바닥선이다.

## 2. sherpa-onnx 결과

- 구간 분할: pyannote segmentation-3.0 (ONNX 변환본, MIT)
- 화자 임베딩 3종: 3D-Speaker ERes2Net (중국어 학습), WeSpeaker ResNet34 (VoxCeleb 영어), NeMo TitaNet small (영어)
- sherpa-onnx 2.0.4, CPU 4스레드, M4 Mac 16GB

### 화자 수를 알려 줄 때

| 녹음 | 임베딩 | 정확도 | 시간 (RTF) | 최대 메모리 |
|---|---|---|---|---|
| `fda68ef1` (2명) | TitaNet | 96.6% | 14초 (0.033) | 589MB |
| | 3D-Speaker | 96.6% | 25초 (0.058) | 486MB |
| | WeSpeaker | 96.6% | 24초 (0.057) | 368MB |
| `819bf507` (3명) | TitaNet | 98.0% | 11초 (0.031) | 546MB |
| | 3D-Speaker | 98.0% | 24초 (0.065) | 540MB |
| | WeSpeaker | 98.0% | 21초 (0.059) | 346MB |

세 임베딩의 결과가 같은 이유: 화자를 나눈 방식은 같고 번호만 다르다. 남은 오류는 임베딩이 아니라 구간 분할 경계에서 생긴다.

`fda68ef1` 오류 분석: 틀린 단어 19개(45자)가 모두 정답 화자가 바뀌는 곳의 앞뒤 2단어 안이고, 화자 분리 경계에서 1초 안이다. 연속 오류는 길어야 3단어(1.3초). 엉뚱한 사람에게 한 문단을 붙인 곳은 없다.
`819bf507`의 C는 정답에서 5자만 말해 잡지 못했다.

### 화자 수를 자동으로 추정할 때 (군집 임계값)

| 임계값 | TitaNet 2명 녹음 | TitaNet 3명 녹음 | 3D-Speaker 2명 | 3D-Speaker 3명 | WeSpeaker 2명 | WeSpeaker 3명 |
|---|---|---|---|---|---|---|
| 0.5 (기본) | 18명 · 45.3% | | 16명 · 40.3% | | 24명 · 31.5% | |
| 0.8 | 3명 · 90.5% | 4명 · 98.0% | 3명 · 87.4% | 5명 · 98.0% | 4명 · 76.3% | 4명 · 98.0% |
| 0.9 | **2명 · 96.6%** | **3명 · 98.0%** | 2명 · 96.6% | 4명 · 98.0% | 2명 · 96.6% | 4명 · 98.0% |
| 1.0 | 2명 · 96.6% | 1명 · 71.0% | **2명 · 96.6%** | **3명 · 98.0%** | **2명 · 96.6%** | **3명 · 98.0%** |
| 1.1 | 2명 · 96.6% | 1명 · 71.0% | 1명 · 49.8% | 2명 · 71.0% | 2명 · 96.6% | 3명 · 98.0% |

- 기본 임계값 0.5는 화자를 16~24명으로 쪼갠다. 그대로 쓰면 안 된다.
- 두 녹음 모두 화자 수를 맞힌 설정: TitaNet 0.9, 3D-Speaker 1.0, WeSpeaker 1.0~1.1.
- WeSpeaker가 임계값을 바꿔도 가장 덜 흔들린다 (1.0~1.1에서 둘 다 정답).
- **녹음 두 개로 고른 값이라 과적합일 수 있다.** 다른 녹음이 생기면 다시 확인한다.

## 3. pyannote 결과 (2026-12-19)

- 모델: `pyannote/speaker-diarization-community-1`, pyannote.audio 4.2.0, torch 2.16, Apple GPU(MPS)
- Hugging Face 토큰은 모델을 받을 때만 썼다. 녹음은 로컬에서만 처리했다. 사용 통계 전송은 `PYANNOTE_METRICS_ENABLED=false`로 껐다
- pyannote는 numpy 2를 요구해 백엔드 환경(numpy 1.26, mlx-whisper)과 충돌할 수 있다. `backend/data/envs/pyannote`(git 제외)에 따로 설치하고 화자 구간만 저장해 같은 채점기로 채점했다
- 클라우드 모델(pyannoteAI)은 녹음을 외부로 보내므로 쓰지 않았다

| 녹음 | 화자 수 | 찾은 화자 | 정확도 | 화자 없음 | 시간 (RTF) | 최대 메모리 |
|---|---|---|---|---|---|---|
| `fda68ef1` (2명) | 알려 줌 | 2명 | 95.3% | 12자 | 36초 (0.084) | 913MB |
| | 자동 | 2명 | 95.3% | 12자 | 34초 (0.079) | 913MB |
| `819bf507` (3명) | 알려 줌 | 3명 | 98.5% | 7자 | 31초 (0.087) | 849MB |
| | 자동 | 4명 | 98.5% | 7자 | 33초 (0.093) | 849MB |

`fda68ef1` 오류 위치 (화자 수 알려 줌):

| 엔진 | 겹침 발화 | 틀린 단어 | 그중 화자 전환 앞뒤 2단어 | 화자 없음 단어 |
|---|---|---|---|---|
| sherpa-onnx (TitaNet) | 12.6초 | 19개 (45자) | 19개 | 1개 |
| pyannote community-1 | 12.1초 | 22개 (58자) | 21개 | 2개 |

## 4. 비교와 결정

| 기준 | sherpa-onnx | pyannote community-1 |
|---|---|---|
| 정확도 (2명 / 3명 녹음) | 96.6% / 98.0% | 95.3% / 98.5% |
| 화자 수 자동 추정 | 임계값 조정 필요 (기본 0.5는 16~24명). 1.0 근처에서 두 녹음 정답 | 조정 없이 2명 정답, 3명 녹음은 4명 (늘어난 1명은 정확도에 영향 거의 없음) |
| 7분 처리 시간 | 14~25초 | 34~36초 |
| 최대 메모리 | 350~590MB | 850~910MB |
| 설치 | wheel 하나, 토큰 불필요, 현재 환경과 충돌 없음 | numpy 2 필요 (별도 환경), Hugging Face 토큰, 사용 통계 끄기 필요 |

- 정확도 차이(1%p 안팎)는 화자 전환 경계 몇 단어 차이라 녹음 두 개로는 우열을 가릴 수 없다.
- **앱에는 sherpa-onnx를 넣는다.** 같은 정확도에서 더 빠르고 가볍고, 지금 환경에 그대로 들어간다. CLAUDE.md의 계획은 pyannote였지만 측정으로 바꾼다.
- 임베딩은 WeSpeaker를 기본으로 한다. 임계값을 바꿔도 가장 덜 흔들렸고 메모리가 가장 적다. 화자 수를 알면 직접 넣게 하고, 모르면 임계값 1.0으로 자동 추정한다.
- 녹음이 늘면 이 벤치마크를 다시 돌려 임계값과 엔진 선택을 확인한다. pyannote 환경은 지워도 되지만 비교용으로 남겨 둔다.

## 5. 재현

```bash
cd backend
poetry run python -m app.evaluation.diarization_benchmark --transcript 2efa1dd1 --embedding titanet --num-speakers 2
poetry run python -m app.evaluation.diarization_benchmark --transcript 2efa1dd1 --embedding wespeaker --threshold 1.0

# pyannote (별도 환경: uv venv -p 3.11 data/envs/pyannote && uv pip install pyannote.audio==4.2.0 pydantic-settings jiwer psutil)
PYANNOTE_METRICS_ENABLED=false data/envs/pyannote/bin/python -m app.evaluation.diarization_benchmark \
    --transcript 2efa1dd1 --engine pyannote --num-speakers 2 --dump-only data/experiments/diarization/p.json
poetry run python -m app.evaluation.diarization_benchmark --transcript 2efa1dd1 --turns-file data/experiments/diarization/p.json --name pyannote/community-1
```

- 모델: `backend/data/models/diarization/` (git 제외). sherpa-onnx GitHub 릴리스 `speaker-segmentation-models`, `speaker-recongition-models`에서 받음
- 결과: `backend/data/experiments/diarization/results.jsonl` (git 제외)
- sherpa-onnx는 아직 실험용으로 가상환경에만 설치했다. 앱에 넣기로 하면 `pyproject.toml`에 추가한다.
