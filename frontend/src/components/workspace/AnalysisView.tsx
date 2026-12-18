/**
 * 오류 분석 탭: 연구 워크플로우 4단계를 한 화면에
 *   1. 오디오 프로파일 → 2. 조건별(Slice) 오류 → 3. Worst-K 듣기 + 오류 유형 태그 → 4. 실험노트로 내보내기
 * 분석 대상은 AI 원문이다 (사용자 수정과 무관).
 */

import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { api } from '../../services/api'
import type { RunSummary } from '../../types'
import type { ErrorCategory, GuessCategory, SegmentAnalysis, TranscriptAnalysis } from '../../types/analysis'
import { formatPercent, formatTime } from '../../utils/format'
import {
  CATEGORY_META, CATEGORY_ORDER, GUESS_ORDER, analysisMarkdown, calibration, computeSlice, guessCounts, metricOf,
  sliceDefs, thresholdStats, type SliceMetric,
} from '../../utils/slices'
import { runsMarkdown, settingsDiff } from '../../utils/runs'

interface AnalysisViewProps {
  transcriptId: string
  fileId: string
  spectrogram?: string | null
  onJump: (segmentIndex: number | null, time: number) => void
  onRetranscribe: () => void
  speakerNames: Record<string, string>
}

export function AnalysisView({ transcriptId, fileId, spectrogram, onJump, onRetranscribe, speakerNames }: AnalysisViewProps) {
  const [data, setData] = useState<TranscriptAnalysis | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [loading, setLoading] = useState(true)

  const load = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      setData(await api.getAnalysis(transcriptId))
    } catch (e) {
      setError(e instanceof Error ? e.message : '분석 실패')
    } finally {
      setLoading(false)
    }
  }, [transcriptId])

  useEffect(() => { void load() }, [load])

  const updateTag = (segmentId: string, tag: SegmentAnalysis['tag']) =>
    setData((d) => d && { ...d, segments: d.segments.map((s) => (s.id === segmentId ? { ...s, tag } : s)) })

  if (!data) {
    return (
      <div className="analysis">
        <div className="analysis-loading">{error ?? (loading ? '구간별 특징을 계산하는 중…' : '')}</div>
      </div>
    )
  }

  return (
    <div className="analysis">
      <ReferenceCard fileId={fileId} data={data} onSaved={load} />
      <Headline data={data} />
      <ProfileSection data={data} spectrogram={spectrogram} />
      <SliceSection data={data} speakerNames={speakerNames} />
      <WorstKSection data={data} onJump={onJump} onTagChange={updateTag} />
      <ExperimentSection data={data} onRetranscribe={onRetranscribe} />
    </div>
  )
}

/* ───────────── 정답 텍스트 ───────────── */

function ReferenceCard({ fileId, data, onSaved }: { fileId: string; data: TranscriptAnalysis; onSaved: () => void }) {
  const [open, setOpen] = useState(!data.has_reference)
  const [text, setText] = useState('')
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const fileRef = useRef<HTMLInputElement>(null)

  useEffect(() => {
    if (open && data.has_reference && !text) {
      api.getReference(fileId).then((r) => r && setText(r.text)).catch(() => {})
    }
  }, [open, data.has_reference, fileId, text])

  const save = async () => {
    setSaving(true)
    setError(null)
    try {
      await api.putReference(fileId, text)
      setOpen(false)
      onSaved()
    } catch (e) {
      setError(e instanceof Error ? e.message : '저장 실패')
    } finally {
      setSaving(false)
    }
  }

  return (
    <section className="an-card an-reference">
      <div className="an-card-head">
        <div>
          <h3>정답 텍스트</h3>
          <p className="muted small">
            {data.has_reference
              ? `저장됨 · ${new Date(data.reference_updated_at!).toLocaleString('ko-KR')} · 화자 이름·괄호 메모·자모 웃음 표기는 자동으로 뺍니다`
              : '사람이 직접 받아 적은 텍스트를 넣으면 구간별 CER, 단어별 실제 오류, 신뢰도 보정을 볼 수 있습니다'}
          </p>
          {data.reference_source_transcript_id && (
            <p className="muted small">
              전사 수정본으로 만든 정답입니다. AI 결과를 보면서 고친 텍스트라, 처음부터 받아 적은 정답보다 CER이 낮게 나올 수 있습니다.
            </p>
          )}
        </div>
        {!open && (
          <button className="btn btn-secondary btn-sm" onClick={() => setOpen(true)}>
            {data.has_reference ? '정답 바꾸기' : '정답 넣기'}
          </button>
        )}
      </div>
      {open && (
        <div className="an-reference-form">
          <textarea
            value={text}
            onChange={(e) => setText(e.target.value)}
            rows={6}
            placeholder={'홍길동: 네, 회의 시작하겠습니다.\n김철수: (작게) 네.'}
          />
          <div className="an-reference-actions">
            <span className="muted small">이 컴퓨터의 DB에만 저장됩니다.</span>
            <button className="link-button small" onClick={() => fileRef.current?.click()}>.txt 파일에서 불러오기</button>
            <input
              ref={fileRef}
              type="file"
              accept=".txt,text/plain"
              hidden
              onChange={async (e) => { const f = e.target.files?.[0]; if (f) setText(await f.text()) }}
            />
            {data.has_reference && <button className="btn btn-ghost btn-sm" onClick={() => setOpen(false)}>취소</button>}
            <button className="btn btn-primary btn-sm" disabled={!text.trim() || saving} onClick={save}>
              {saving ? '저장 중…' : '저장하고 분석'}
            </button>
          </div>
          {error && <div className="field-error">{error}</div>}
        </div>
      )}
    </section>
  )
}

/* ───────────── 핵심 숫자 ───────────── */

function Headline({ data }: { data: TranscriptAnalysis }) {
  const t = thresholdStats(data.segments, 0.7)
  const tagged = data.segments.filter((s) => s.tag).length
  const o = data.overall
  return (
    <section className="an-headline">
      <Hero label="CER (주 지표)" value={o ? formatPercent(o.cer, 1) : '–'} sub={o ? `S ${o.substitutions} · D ${o.deletions} · I ${o.insertions}` : '정답 필요'} />
      <Hero label="sWER (보조)" value={o ? formatPercent(o.swer, 1) : '–'} sub="띄어쓰기 보정 어절 오류" />
      <Hero
        label="구간 사이 누락"
        value={o ? `${o.missed_chars}자` : '–'}
        sub={o ? `정답의 ${formatPercent(o.missed_chars / o.ref_chars, 1)} · VAD 누락 의심` : '정답 필요'}
      />
      <Hero
        label="70% 미만 단어의 실제 오류율"
        value={t.flaggedErrorRate !== null ? formatPercent(t.flaggedErrorRate) : '–'}
        sub={t.unflaggedErrorRate !== null ? `70% 이상은 ${formatPercent(t.unflaggedErrorRate)} · 오류의 ${formatPercent(t.recall)}를 잡음` : o ? '단어 신뢰도가 없는 전사' : '정답 필요'}
      />
      <Hero label="오류 유형 태그" value={`${tagged}개`} sub="Worst-K에서 붙임" />
    </section>
  )
}

function Hero({ label, value, sub }: { label: string; value: string; sub: string }) {
  return (
    <div className="hero">
      <div className="hero-value">{value}</div>
      <div className="hero-label">{label}</div>
      <div className="hero-sub">{sub}</div>
    </div>
  )
}

/* ───────────── 1단계: 오디오 프로파일 ───────────── */

function ProfileSection({ data, spectrogram }: { data: TranscriptAnalysis; spectrogram?: string | null }) {
  const p = data.profile
  const [imageFailed, setImageFailed] = useState(false)
  const snrs = data.segments.map((s) => s.snr_db).filter((v): v is number => v !== null)
  const snrBins = histogram(snrs, [-Infinity, 0, 5, 10, 15, 20, 25, Infinity], ['< 0', '0–5', '5–10', '10–15', '15–20', '20–25', '≥ 25'])
  const hfs = data.segments.map((s) => s.hf_ratio).filter((v): v is number => v !== null)
  const hfBins = histogram(hfs.map((v) => v * 100), [0, 1, 2, 5, 10, 20, Infinity], ['< 1%', '1–2%', '2–5%', '5–10%', '10–20%', '≥ 20%'])
  const bands = [p.low_freq_energy, p.mid_freq_energy, p.high_freq_energy]
  const bandTotal = bands.every((b) => b !== null) ? bands.reduce((a, b) => a! + b!, 0)! : null

  return (
    <section className="an-section">
      <StepHead n={1} title="오디오 프로파일" desc="이 녹음이 어떤 열화를 겪는지 수치로 봅니다. 구간 SNR·고주파 비율은 이 파일 안에서의 상대 추정치입니다." />
      <div className="an-grid an-grid-4">
        <Tile label="파일 SNR" value={p.snr_db !== null ? `${p.snr_db.toFixed(1)} dB` : '–'} hint="20 dB 이상 양호" />
        <Tile label="잡음 바닥" value={p.noise_floor_dbfs !== null ? `${p.noise_floor_dbfs.toFixed(1)} dBFS` : '–'} hint="전사 구간 밖 무음의 중앙 음량" />
        <Tile label="전사 구간 비율" value={formatPercent(p.speech_ratio)} hint="전체 길이 중 구간으로 전사된 비율" />
        <Tile
          label="클리핑 · 잔향"
          value={`${p.clipping_ratio !== null ? formatPercent(p.clipping_ratio, 2) : '–'} · ${levelKo(p.reverberation_level)}`}
          hint="소리 찢어짐 비율 · 잔향 정도"
        />
      </div>
      <div className="an-grid an-grid-3">
        <ChartCard title="구간별 추정 SNR 분포" caption="구간 수">
          <Histogram bins={snrBins} />
        </ChartCard>
        <ChartCard title="구간별 고주파(4kHz+) 비율" caption="낮을수록 'ㅅ·ㅊ·ㅋ' 같은 자음 대역이 약함">
          <Histogram bins={hfBins} />
        </ChartCard>
        <ChartCard title="대역별 에너지 비중 (파일 전체)" caption="저주파 0–300Hz · 중간 300–3000Hz · 고주파 3000Hz+">
          {bandTotal ? (
            <div className="band-bars">
              {['저주파', '중간', '고주파'].map((name, i) => (
                <BarRow key={name} label={name} value={bands[i]! / bandTotal} text={formatPercent(bands[i]! / bandTotal)} />
              ))}
            </div>
          ) : <p className="muted small">신호 분석 데이터 없음</p>}
        </ChartCard>
      </div>
      {!imageFailed && (
        <ChartCard title="스펙트로그램" caption="위쪽(고주파)이 어둡게 비어 있으면 대역 손실, 아래쪽 가로줄이 이어지면 험(hum) 잡음">
          <img
            className="spectrogram"
            src={spectrogram ? `data:image/png;base64,${spectrogram}` : api.spectrogramUrl(data.file_id)}
            alt="스펙트로그램"
            onError={() => setImageFailed(true)}
          />
        </ChartCard>
      )}
    </section>
  )
}

function levelKo(v: string | null) {
  return v === null ? '–' : ({ none: '없음', low: '낮음', medium: '중간', high: '높음' } as Record<string, string>)[v] ?? v
}

function histogram(values: number[], edges: number[], labels: string[]) {
  return labels.map((label, i) => ({
    label,
    count: values.filter((v) => v >= edges[i] && v < edges[i + 1]).length,
  }))
}

/* ───────────── 2단계: Slice ───────────── */

function SliceSection({ data, speakerNames }: { data: TranscriptAnalysis; speakerNames: Record<string, string> }) {
  const [metric, setMetric] = useState<SliceMetric>(data.has_reference ? 'cer' : 'lowconf')
  useEffect(() => { setMetric(data.has_reference ? 'cer' : 'lowconf') }, [data.has_reference])
  const defs = useMemo(() => sliceDefs(data.segments, speakerNames), [data.segments, speakerNames])
  const overall = metricOf(data.segments, metric).value
  const cal = data.has_reference ? calibration(data.segments) : null

  return (
    <section className="an-section">
      <StepHead
        n={2}
        title="조건별 오류 (Slice)"
        desc="평균을 조건별로 쪼갭니다. 한 칸만 전체선보다 크게 튀면 그 조건이 개선 타겟입니다. 구간 3개 미만인 칸은 흐리게 표시합니다."
      >
        <div className="segmented">
          <button className={metric === 'cer' ? 'on' : ''} disabled={!data.has_reference} onClick={() => setMetric('cer')} title={data.has_reference ? '' : '정답 텍스트가 필요합니다'}>CER</button>
          <button className={metric === 'lowconf' ? 'on' : ''} onClick={() => setMetric('lowconf')}>저신뢰 단어 비율</button>
        </div>
      </StepHead>

      {cal && <CalibrationCard rows={cal} segments={data.segments} />}

      <div className="an-grid an-grid-3">
        {defs.map((def) => {
          const rows = computeSlice(def, data.segments, metric)
          const max = Math.max(overall ?? 0, ...rows.map((r) => r.value ?? 0), 0.01)
          return (
            <ChartCard key={def.key} title={def.title} caption={def.question}>
              <div className="slice-rows">
                {rows.map((r) => (
                  <div key={r.label} className={`slice-row ${r.n < 3 ? 'is-thin' : ''}`}>
                    <span className="slice-label">{r.label}</span>
                    <span className="slice-track" data-tip={`${r.n}개 구간 · ${r.seconds.toFixed(0)}초`}>
                      {r.value !== null && <span className="slice-bar" style={{ width: `${(r.value / max) * 100}%` }} />}
                      {overall !== null && <span className="slice-overall" style={{ left: `${(overall / max) * 100}%` }} />}
                    </span>
                    <span className="slice-value mono">{r.insertionOnly ? '삽입만' : r.value !== null ? formatPercent(r.value, 1) : '–'}</span>
                    <span className="slice-n muted">{r.n}</span>
                  </div>
                ))}
              </div>
              <p className="slice-action small">→ {def.action}</p>
            </ChartCard>
          )
        })}
        {!data.diarized && (
          <ChartCard title="화자 · 겹침 발화" caption="특정 화자나 겹침 구간에서 무너지는가?">
            <p className="muted small">화자 분리를 하지 않은 전사입니다. [다시 전사]에서 화자 나누기를 켜면 화자별로 나눠 볼 수 있습니다.</p>
          </ChartCard>
        )}
      </div>
      <div className="slice-legend muted small">
        <span className="legend-item"><span className="legend-bar" />칸별 값</span>
        <span className="legend-item"><span className="legend-overall" />전체 (구간 합{metric === 'cer' ? ', 구간 사이 누락 제외' : ''}) {formatPercent(overall, 1)}</span>
        <span>오른쪽 숫자 = 구간 수</span>
      </div>
    </section>
  )
}

function CalibrationCard({ rows, segments }: { rows: ReturnType<typeof calibration>; segments: SegmentAnalysis[] }) {
  const t70 = thresholdStats(segments, 0.7)
  const t40 = thresholdStats(segments, 0.4)
  return (
    <ChartCard
      title="신뢰도 보정: 단어 신뢰도별 실제 오류율"
      caption="전사 화면의 70%·40% 표시가 이 녹음에서 실제로 맞는지 확인합니다. 왼쪽 막대일수록 높아야 표시를 믿을 수 있습니다."
    >
      <div className="calib">
        <div className="calib-bars">
          {rows.map((r) => (
            <div key={r.label} className={`calib-col ${r.n < 5 ? 'is-thin' : ''}`} data-tip={`${r.errors}/${r.n}개 단어 오류`}>
              <span className="calib-value mono">{r.rate !== null ? formatPercent(r.rate) : '–'}</span>
              <span className="calib-track">
                <span className={`calib-bar ${r.hi <= 0.4 ? 'risk' : r.hi <= 0.7 ? 'warn' : ''}`} style={{ height: `${(r.rate ?? 0) * 100}%` }} />
              </span>
              <span className="calib-label">{r.label}</span>
              <span className="calib-n muted">n={r.n}</span>
            </div>
          ))}
        </div>
        <table className="calib-table">
          <thead><tr><th>기준</th><th>표시된 단어</th><th>그중 실제 오류</th><th>실제 오류 중 잡아낸 비율</th></tr></thead>
          <tbody>
            <tr><td>70% 미만</td><td>{t70.flagged}</td><td>{formatPercent(t70.flaggedErrorRate)}</td><td>{formatPercent(t70.recall)}</td></tr>
            <tr><td>40% 미만</td><td>{t40.flagged}</td><td>{formatPercent(t40.flaggedErrorRate)}</td><td>{formatPercent(t40.recall)}</td></tr>
          </tbody>
        </table>
      </div>
    </ChartCard>
  )
}

/* ───────────── 3단계: Worst-K ───────────── */

type SortKey = 'errors' | 'cer' | 'risk'

function WorstKSection({ data, onJump, onTagChange }: {
  data: TranscriptAnalysis
  onJump: (segmentIndex: number | null, time: number) => void
  onTagChange: (segmentId: string, tag: SegmentAnalysis['tag']) => void
}) {
  const [sort, setSort] = useState<SortKey>(data.has_reference ? 'errors' : 'risk')
  const [k, setK] = useState(30)
  const [untaggedOnly, setUntaggedOnly] = useState(false)
  const [guessFilter, setGuessFilter] = useState<GuessCategory | 'all'>('all')
  useEffect(() => { setSort(data.has_reference ? 'errors' : 'risk') }, [data.has_reference])

  const ranked = useMemo(() => {
    const score = (s: SegmentAnalysis) => {
      if (sort === 'errors') return s.errors ?? 0
      if (sort === 'cer') return s.cer ?? (s.errors ? 99 : 0)
      return s.risk_words * 2 + s.low_words + (s.is_suspicious ? 10 : 0) + (1 - (s.min_word_confidence ?? 1))
    }
    return [...data.segments]
      .filter((s) => (sort === 'risk' ? true : (s.errors ?? 0) > 0))
      .filter((s) => !untaggedOnly || !s.tag)
      .filter((s) => guessFilter === 'all' || s.guess?.category === guessFilter)
      .sort((a, b) => score(b) - score(a))
      .slice(0, k)
  }, [data.segments, sort, k, untaggedOnly, guessFilter])

  const tagged = data.segments.filter((s) => s.tag)
  const counts = CATEGORY_ORDER.map((c) => ({ c, n: tagged.filter((s) => s.tag!.category === c).length }))
  const top = [...counts].sort((a, b) => b.n - a.n)[0]

  return (
    <section className="an-section">
      <StepHead
        n={3}
        title="Worst-K 듣기 + 오류 유형 분류"
        desc="오류가 큰 구간부터 직접 들으며 왜 틀렸는지 유형을 붙입니다. 가장 많은 유형 하나가 첫 번째 개선 타겟입니다."
      >
        <select value={sort} onChange={(e) => setSort(e.target.value as SortKey)}>
          <option value="errors" disabled={!data.has_reference}>오류 글자 수</option>
          <option value="cer" disabled={!data.has_reference}>구간 CER</option>
          <option value="risk">저신뢰 위험도 (정답 없이)</option>
        </select>
        <select value={k} onChange={(e) => setK(Number(e.target.value))}>
          {[10, 30, 50, 100].map((n) => <option key={n} value={n}>상위 {n}</option>)}
        </select>
        {data.has_reference && (
          <select value={guessFilter} onChange={(e) => setGuessFilter(e.target.value as GuessCategory | 'all')} aria-label="자동 추정 유형으로 거르기">
            <option value="all">추정 유형 전체</option>
            {GUESS_ORDER.map((c) => <option key={c} value={c}>추정: {CATEGORY_META[c].label}</option>)}
          </select>
        )}
        <label className="check"><input type="checkbox" checked={untaggedOnly} onChange={(e) => setUntaggedOnly(e.target.checked)} />태그 안 한 것만</label>
      </StepHead>

      {data.has_reference && <GuessSummary segments={data.segments} />}

      <div className="taxonomy">
        <div className="taxonomy-title">직접 들은 결과 <span className="muted small">아래 구간을 듣고 붙인 유형</span></div>
        <div className="taxonomy-bar" role="img" aria-label="오류 유형 분포">
          {tagged.length === 0 ? (
            <span className="taxonomy-empty muted small">아직 태그가 없습니다. 아래 구간을 들어 보고 유형을 고르세요.</span>
          ) : counts.filter((x) => x.n).map(({ c, n }) => (
            <span
              key={c}
              className="taxonomy-seg"
              style={{ flexGrow: n, background: CATEGORY_META[c].color }}
              data-tip={`${CATEGORY_META[c].label} ${n}개 (${formatPercent(n / tagged.length)})`}
            />
          ))}
        </div>
        <div className="taxonomy-legend">
          {counts.map(({ c, n }) => (
            <span key={c} className="legend-item">
              <span className="legend-dot" style={{ background: CATEGORY_META[c].color }} />
              {CATEGORY_META[c].label} <strong>{n}</strong>
            </span>
          ))}
        </div>
        {top && top.n > 0 && (
          <p className="taxonomy-hint">
            가장 많은 유형: <strong>{CATEGORY_META[top.c].label}</strong> ({top.n}/{tagged.length}) → {CATEGORY_META[top.c].action}
          </p>
        )}
      </div>

      {data.missed_gaps.length > 0 && (
        <div className="gap-list">
          <div className="gap-title">구간 사이에서 통째로 빠진 말 <span className="muted small">(전사 구간이 없음 → VAD 누락 또는 모델 건너뜀)</span></div>
          {data.missed_gaps.map((g, i) => (
            <button key={i} className="gap-item" onClick={() => onJump(null, g.start)}>
              <span className="review-time">{formatTime(g.start)}–{formatTime(g.end)}</span>
              <span className="gap-text">{g.reference_text}</span>
              <span className="muted small">{g.chars}자</span>
            </button>
          ))}
        </div>
      )}

      <ol className="worst-list">
        {ranked.map((s, rank) => (
          <WorstItem key={s.id} rank={rank + 1} seg={s} hasRef={data.has_reference} onJump={onJump} onTagChange={onTagChange} />
        ))}
        {ranked.length === 0 && <li className="muted small">조건에 맞는 구간이 없습니다.</li>}
      </ol>
    </section>
  )
}

function WorstItem({ rank, seg, hasRef, onJump, onTagChange }: {
  rank: number
  seg: SegmentAnalysis
  hasRef: boolean
  onJump: (segmentIndex: number | null, time: number) => void
  onTagChange: (segmentId: string, tag: SegmentAnalysis['tag']) => void
}) {
  const [note, setNote] = useState(seg.tag?.note ?? '')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  useEffect(() => { setNote(seg.tag?.note ?? '') }, [seg.tag?.note])

  const choose = async (c: ErrorCategory) => {
    setBusy(true)
    setError(null)
    try {
      if (seg.tag?.category === c) {
        await api.deleteTag(seg.id)
        onTagChange(seg.id, null)
      } else {
        onTagChange(seg.id, await api.putTag(seg.id, c, note))
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : '저장 실패')
    } finally {
      setBusy(false)
    }
  }

  const saveNote = async () => {
    if (!seg.tag || (seg.tag.note ?? '') === note.trim()) return
    try {
      onTagChange(seg.id, await api.putTag(seg.id, seg.tag.category, note))
    } catch (e) {
      setError(e instanceof Error ? e.message : '메모 저장 실패')
    }
  }

  return (
    <li className="worst-item">
      <div className="worst-head">
        <span className="worst-rank mono">#{rank}</span>
        <button className="time-link" onClick={() => onJump(seg.index, seg.start)}>▶ {formatTime(seg.start)}</button>
        <span className="worst-metrics">
          {hasRef && <span>{seg.cer !== null ? `CER ${formatPercent(seg.cer)}` : '삽입만'} · S{seg.substitutions} D{seg.deletions} I{seg.insertions}</span>}
          <span>신뢰도 {formatPercent(seg.word_confidence)}</span>
          <span>SNR {seg.snr_db !== null ? `${seg.snr_db.toFixed(0)}dB` : '–'}</span>
          <span>{seg.duration.toFixed(1)}초</span>
          {seg.gap_before >= 2 && <span>앞 무음 {seg.gap_before.toFixed(0)}초</span>}
          {seg.is_suspicious && <span className="text-risk">환각 의심</span>}
          {seg.is_edited && <span className="muted">사용자 수정됨</span>}
        </span>
      </div>
      <div className="worst-text">
        <div className="worst-line">
          <span className="worst-tag">AI</span>
          <span>
            {seg.words.length ? seg.words.map((w, j) => (
              <span key={j} className={w.is_error ? 'w-err' : w.probability < 0.7 ? 'w-low' : ''}>{w.word}</span>
            )) : seg.text}
          </span>
        </div>
        {hasRef && (
          <div className="worst-line">
            <span className="worst-tag ref">정답</span>
            <span className={seg.reference_text ? '' : 'muted'}>{seg.reference_text || '(대응하는 정답 없음 — 지어낸 말일 가능성)'}</span>
          </div>
        )}
      </div>
      {seg.guess && (
        <div className="guess-line">
          <span className={`guess-chip ${seg.guess.mixed ? 'weak' : ''}`} style={{ '--tag-color': CATEGORY_META[seg.guess.category].color } as React.CSSProperties}>
            추정: {CATEGORY_META[seg.guess.category].label}{seg.guess.mixed ? ' (약함)' : ''}
          </span>
          <span className="muted small">{seg.guess.reason}</span>
          {!seg.tag && (
            <button className="link-button small" disabled={busy} onClick={() => choose(seg.guess!.category)}>들어 보니 맞음</button>
          )}
          {seg.tag && seg.tag.category !== seg.guess.category && <span className="muted small">· 직접 고른 유형과 다름</span>}
        </div>
      )}
      <div className="worst-tags">
        {CATEGORY_ORDER.map((c) => (
          <button
            key={c}
            className={`tag-chip ${seg.tag?.category === c ? 'on' : ''}`}
            style={{ '--tag-color': CATEGORY_META[c].color } as React.CSSProperties}
            disabled={busy}
            onClick={() => choose(c)}
          >
            {CATEGORY_META[c].label}
          </button>
        ))}
        <input
          className="tag-note"
          value={note}
          disabled={!seg.tag}
          placeholder={seg.tag ? '메모 (예: 결재→결제, 끝 어미 흐림)' : '유형을 먼저 고르세요'}
          onChange={(e) => setNote(e.target.value)}
          onBlur={saveNote}
          onKeyDown={(e) => { if (e.key === 'Enter') (e.target as HTMLInputElement).blur() }}
          maxLength={2000}
        />
      </div>
      {error && <div className="field-error">{error}</div>}
    </li>
  )
}

/* ───────────── 자동 추정 요약 ───────────── */

function GuessSummary({ segments }: { segments: SegmentAnalysis[] }) {
  const counts = guessCounts(segments)
  const chars = counts.reduce((a, g) => a + g.chars, 0)
  const n = counts.reduce((a, g) => a + g.n, 0)
  const top = [...counts].sort((a, b) => b.chars - a.chars)[0]
  if (!n) return null
  return (
    <div className="taxonomy">
      <div className="taxonomy-title">
        자동 추정 <span className="muted small">오류 2자 이상인 {n}개 구간을 S·D·I 중 많은 쪽으로 분류 · 들어서 확인하기 전의 출발점</span>
      </div>
      <div className="taxonomy-bar" role="img" aria-label="자동 추정 오류 유형 분포 (오류 글자 기준)">
        {counts.filter((g) => g.chars).map((g) => (
          <span
            key={g.c}
            className="taxonomy-seg"
            style={{ flexGrow: g.chars, background: CATEGORY_META[g.c].color }}
            data-tip={`${CATEGORY_META[g.c].label} ${g.n}개 구간 · ${g.chars}자 (${formatPercent(g.chars / chars)})`}
          />
        ))}
      </div>
      <div className="taxonomy-legend">
        {counts.map((g) => (
          <span key={g.c} className="legend-item">
            <span className="legend-dot" style={{ background: CATEGORY_META[g.c].color }} />
            {CATEGORY_META[g.c].label} <strong>{g.n}</strong>구간 · {g.chars}자
          </span>
        ))}
      </div>
      <p className="taxonomy-hint">
        오류 글자가 가장 많은 추정 유형: <strong>{CATEGORY_META[top.c].label}</strong> ({formatPercent(top.chars / chars)}) → {CATEGORY_META[top.c].action}
      </p>
      <p className="muted small">
        글자 순서만 맞춰 본 추정이라 틀릴 수 있습니다. 예를 들어 정답에 "어", "음" 같은 군말을 적지 않았다면 AI가 받아 적은 군말이 지어냄으로 잡힙니다.
        고유명사·조사 탈락은 글자 수로 구분할 수 없어 직접 들어야 합니다. 위 목록에서 추정 유형으로 걸러 몇 개 들어 보고, 맞으면 [들어 보니 맞음]을 누르세요.
      </p>
    </div>
  )
}

/* ───────────── 4단계: 가설 → 통제 실험 ───────────── */

function ExperimentSection({ data, onRetranscribe }: { data: TranscriptAnalysis; onRetranscribe: () => void }) {
  const [runs, setRuns] = useState<RunSummary[] | null>(null)
  const [runsError, setRunsError] = useState<string | null>(null)
  const [copied, setCopied] = useState<'analysis' | 'runs' | null>(null)
  const metric: SliceMetric = data.has_reference ? 'cer' : 'lowconf'

  useEffect(() => {
    api.listRuns(data.transcript_id).then(setRuns).catch((e) => setRunsError(e instanceof Error ? e.message : '실행 목록을 불러오지 못했습니다'))
  }, [data.transcript_id, data.reference_updated_at])

  const copy = async (what: 'analysis' | 'runs') => {
    await navigator.clipboard.writeText(what === 'analysis' ? analysisMarkdown(data, metric) : runsMarkdown(runs ?? [], data.transcript_id))
    setCopied(what)
    setTimeout(() => setCopied(null), 2000)
  }

  const base = runs?.find((r) => r.transcript_id === data.transcript_id)

  return (
    <section className="an-section an-export">
      <StepHead
        n={4}
        title="가설 → 통제 실험"
        desc="가장 많은 오류 유형에 맞는 설정 하나만 바꿔 다시 전사하고, 같은 정답으로 CER을 비교합니다. 같은 설정도 실행마다 조금씩 달라지니 두 번씩 돌려 보세요."
      >
        <button className="btn btn-primary btn-sm" onClick={onRetranscribe}>다시 전사</button>
      </StepHead>

      <div className="an-card">
        <h4>실행 비교 <span className="muted small">이 녹음의 모든 전사 · 기준 = 지금 열린 전사</span></h4>
        {runsError && <div className="field-error">{runsError}</div>}
        {!runs && !runsError && <p className="muted small">불러오는 중…</p>}
        {runs && (
          <div className="table-scroll">
            <table className="runs-table">
              <thead>
                <tr>
                  <th>전사한 때</th><th>기준 대비 바뀐 설정</th><th>CER</th><th>sWER</th>
                  <th title="치환 / 빠짐 / 추가">S / D / I</th><th>구간 사이 누락</th><th>구간 수</th><th>처리 시간</th><th />
                </tr>
              </thead>
              <tbody>
                {runs.map((r) => {
                  const current = r.transcript_id === data.transcript_id
                  const diff = base && !current ? settingsDiff(base.settings, r.settings) : null
                  const delta = !current && base?.cer != null && r.cer != null ? r.cer - base.cer : null
                  return (
                    <tr key={r.transcript_id} className={current ? 'is-current' : ''}>
                      <td className="mono">{new Date(r.created_at).toLocaleString('ko-KR', { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit' })}</td>
                      <td>{current ? <strong>기준 (지금 전사)</strong> : diff === null ? <span className="muted">설정 기록 없음</span> : diff.length ? diff.join(', ') : <span className="muted">같음</span>}</td>
                      <td className="mono">
                        {formatPercent(r.cer, 1)}
                        {delta !== null && (
                          <span className={`runs-delta ${delta < 0 ? 'better' : delta > 0 ? 'worse' : ''}`}>
                            {delta > 0 ? '+' : delta < 0 ? '−' : '±'}{Math.abs(delta * 100).toFixed(1)}%p
                          </span>
                        )}
                      </td>
                      <td className="mono">{formatPercent(r.swer, 1)}</td>
                      <td className="mono">{r.substitutions === null ? '–' : `${r.substitutions} / ${r.deletions} / ${r.insertions}`}</td>
                      <td className="mono">{r.missed_chars === null ? '–' : `${r.missed_chars}자`}</td>
                      <td className="mono">{r.segment_count}</td>
                      <td className="mono">{r.processing_time !== null ? `${r.processing_time.toFixed(0)}초` : '–'}</td>
                      <td>{!current && <a className="link-button small" href={`#/t/${r.transcript_id}`}>열기</a>}</td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        )}
        {runs && runs.length === 1 && (
          <p className="muted small">아직 이 녹음의 전사가 하나뿐입니다. [다시 전사]로 설정 하나를 바꾼 전사를 만들면 여기에 나란히 나옵니다.</p>
        )}
        {runs && !data.has_reference && <p className="muted small">정답 텍스트를 넣으면 CER로 비교할 수 있습니다.</p>}
      </div>

      <div className="an-export-body">
        <button className="btn btn-secondary btn-sm" onClick={() => copy('analysis')}>{copied === 'analysis' ? '복사됨' : '분석 요약을 Markdown으로 복사'}</button>
        <button className="btn btn-secondary btn-sm" disabled={!runs || runs.length < 2} onClick={() => copy('runs')}>{copied === 'runs' ? '복사됨' : '실행 비교 표 복사'}</button>
        <span className="muted small">
          숫자만 복사합니다 (파일명·전사 문장·용어 목록 내용 제외). 실험노트 틀: <code>docs/2026-12-15-experiment-note-template.md</code>
        </span>
      </div>
    </section>
  )
}

/* ───────────── 공통 조각 ───────────── */

function StepHead({ n, title, desc, children }: { n: number; title: string; desc: string; children?: React.ReactNode }) {
  return (
    <div className="step-head">
      <span className="step-num">{n}</span>
      <div className="step-text">
        <h3>{title}</h3>
        <p className="muted small">{desc}</p>
      </div>
      {children && <div className="step-controls">{children}</div>}
    </div>
  )
}

function Tile({ label, value, hint }: { label: string; value: string; hint: string }) {
  return (
    <div className="metric metric-muted" title={hint}>
      <div className="metric-value">{value}</div>
      <div className="metric-label">{label}</div>
    </div>
  )
}

function ChartCard({ title, caption, children }: { title: string; caption: string; children: React.ReactNode }) {
  return (
    <div className="an-card">
      <h4>{title}</h4>
      <p className="muted small an-caption">{caption}</p>
      {children}
    </div>
  )
}

function Histogram({ bins }: { bins: { label: string; count: number }[] }) {
  const max = Math.max(1, ...bins.map((b) => b.count))
  return (
    <div className="hist">
      {bins.map((b) => (
        <div key={b.label} className="hist-col" data-tip={`${b.label}: ${b.count}개`}>
          <span className="hist-count mono">{b.count || ''}</span>
          <span className="hist-track"><span className="hist-bar" style={{ height: `${(b.count / max) * 100}%` }} /></span>
          <span className="hist-label">{b.label}</span>
        </div>
      ))}
    </div>
  )
}

function BarRow({ label, value, text }: { label: string; value: number; text: string }) {
  return (
    <div className="slice-row">
      <span className="slice-label">{label}</span>
      <span className="slice-track"><span className="slice-bar" style={{ width: `${value * 100}%` }} /></span>
      <span className="slice-value mono">{text}</span>
      <span />
    </div>
  )
}
