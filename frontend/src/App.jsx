import React, { useCallback, useEffect, useState } from 'react'
import { api, getToken, setToken, stream, won, num, pct, time } from './api.js'

export default function App() {
  const [authed, setAuthed] = useState(!!getToken())
  useEffect(() => {
    const out = () => setAuthed(false)
    window.addEventListener('logout', out)
    return () => window.removeEventListener('logout', out)
  }, [])
  return authed ? <Dashboard onLogout={() => { setToken(null); setAuthed(false) }} /> : <Login onLogin={() => setAuthed(true)} />
}

// ---------- 텔레그램 인증 로그인 ----------
function Login({ onLogin }) {
  const [sent, setSent] = useState(false)
  const [code, setCode] = useState('')
  const [msg, setMsg] = useState('')
  const request = async () => {
    setMsg('')
    try { await api('/api/auth/request', { method: 'POST' }); setSent(true); setMsg('텔레그램으로 코드를 보냈습니다.') }
    catch (e) { setMsg(e.message) }
  }
  const verify = async (e) => {
    e.preventDefault()
    try { const r = await api('/api/auth/verify', { method: 'POST', body: JSON.stringify({ code }) }); setToken(r.token); onLogin() }
    catch (e) { setMsg(e.message) }
  }
  return (
    <div className="login">
      <div className="card login-card">
        <h1>MYKIS</h1>
        <p className="muted">Claude와 Codex가 토론해서 매매하는 KIS 자동매매</p>
        <button className="btn primary wide" onClick={request}>{sent ? '코드 다시 받기' : '텔레그램으로 로그인 코드 받기'}</button>
        {sent && (
          <form onSubmit={verify} className="code-form">
            <input inputMode="numeric" maxLength={6} placeholder="6자리 코드" value={code} onChange={(e) => setCode(e.target.value)} autoFocus />
            <button className="btn primary">로그인</button>
          </form>
        )}
        {msg && <p className="muted">{msg}</p>}
      </div>
    </div>
  )
}

// ---------- 대시보드 ----------
function Dashboard({ onLogout }) {
  const [st, setSt] = useState(null)
  const [equity, setEquity] = useState([])
  const [debates, setDebates] = useState([])
  const [orders, setOrders] = useState([])
  const [live, setLive] = useState([]) // 진행 중 토론 단계
  const [openId, setOpenId] = useState(null)
  const [err, setErr] = useState('')

  const load = useCallback(async () => {
    try {
      const [s, e, d, o] = await Promise.all([api('/api/state'), api('/api/equity'), api('/api/debates'), api('/api/orders')])
      setSt(s); setEquity(e); setDebates(d); setOrders(o); setErr('')
      if (s.current_debate) setLive(s.current_debate.steps)
    } catch (e) { setErr(e.message) }
  }, [])

  useEffect(() => {
    load()
    api('/api/portfolio/refresh', { method: 'POST' }).then(load).catch(() => {})
    const close = stream((ev) => {
      if (ev.kind === 'debate_start') setLive([])
      if (ev.kind === 'debate_step') setLive((l) => [...l, ev.data])
      if (ev.kind === 'debate_end') setLive([])
      load()
    })
    const t = setInterval(load, 30000)
    return () => { close(); clearInterval(t) }
  }, [load])

  const act = async (path, confirmText) => {
    if (confirmText && !window.confirm(confirmText)) return
    try { await api(path, { method: 'POST' }); load() } catch (e) { setErr(e.message) }
  }

  if (!st) return <div className="login"><p className="muted">{err || '불러오는 중...'}</p></div>
  const p = st.portfolio
  const holdings = p ? [...p.kr.holdings, ...p.us.holdings] : []
  const halted = st.halted

  return (
    <div className="wrap">
      <header>
        <div>
          <h1>MYKIS</h1>
          <span className={`badge ${st.live_trading ? 'red' : 'gray'}`}>{st.live_trading ? '실전 주문' : '모의 기록'}</span>
          <span className={`badge ${halted ? 'red' : 'green'}`}>{halted ? `정지: ${halted.reason}` : '운용 중'}</span>
          {Object.entries(st.markets).map(([m, open]) => (
            <span key={m} className={`badge ${open ? 'blue' : 'gray'}`}>{m === 'KR' ? '국내' : '미국'} {open ? '장중' : '장마감'}</span>
          ))}
        </div>
        <div className="actions">
          {halted
            ? <button className="btn" onClick={() => act('/api/resume', '정지를 해제하고 매매를 재개할까요?')}>재개</button>
            : <button className="btn danger" onClick={() => act('/api/stop', '비상정지할까요? 새 주문이 모두 멈춥니다.')}>비상정지</button>}
          <button className="btn" onClick={() => act('/api/run/KR')} disabled={!!halted || !!st.current_debate}>국내 토론 실행</button>
          <button className="btn" onClick={() => act('/api/run/US')} disabled={!!halted || !!st.current_debate}>미국 토론 실행</button>
          <button className="btn ghost" onClick={onLogout}>로그아웃</button>
        </div>
      </header>

      {err && <div className="alert">{err}</div>}
      {st.missing_env.length > 0 && <div className="alert">설정되지 않은 환경변수: {st.missing_env.join(', ')}</div>}

      <section className="grid4">
        <Stat label="총자산 (원화 환산)" value={won(st.equity_krw)} />
        <Stat label="누적 수익률" value={pct(st.return_rate)} tone={st.return_rate == null ? '' : st.return_rate >= 0 ? 'up' : 'down'}
              sub={`기준 ${won(st.baseline)} · 자동정지 ${pct(-st.max_drawdown * 100)}`} />
        <Stat label="국내 현금" value={won(p?.kr.cash)} />
        <Stat label="미국 현금" value={p ? `$${num(p.us.cash)}` : '-'} sub={p ? `환율 ${num(p.fx)}` : ''} />
      </section>

      <section className="card">
        <h2>자산 추이</h2>
        <EquityChart data={equity} baseline={st.baseline} />
      </section>

      {(st.current_debate || live.length > 0) && (
        <section className="card live">
          <h2>지금 토론 중 <span className="dot" /></h2>
          <Transcript items={live} />
        </section>
      )}

      <div className="grid2">
        <section className="card">
          <h2>보유 종목</h2>
          <table>
            <thead><tr><th>종목</th><th>수량</th><th>평균단가</th><th>현재가</th><th>수익률</th></tr></thead>
            <tbody>
              {holdings.map((h) => (
                <tr key={h.market + h.symbol}>
                  <td><b>{h.name || h.symbol}</b><div className="muted small">{h.symbol} · {h.exchange}</div></td>
                  <td>{num(h.qty, 0)}</td><td>{num(h.avg_price)}</td><td>{num(h.price)}</td>
                  <td className={h.pnl_rate >= 0 ? 'up' : 'down'}>{pct(h.pnl_rate)}</td>
                </tr>
              ))}
              {!holdings.length && <tr><td colSpan={5} className="muted">보유 종목 없음</td></tr>}
            </tbody>
          </table>
        </section>

        <section className="card">
          <h2>주문 내역</h2>
          <table>
            <thead><tr><th>시각</th><th>종목</th><th>구분</th><th>수량</th><th>가격</th><th>상태</th></tr></thead>
            <tbody>
              {orders.map((o) => (
                <tr key={o.id} title={o.message}>
                  <td>{time(o.at)}</td><td>{o.symbol}</td>
                  <td className={o.side === 'buy' ? 'up' : 'down'}>{o.side === 'buy' ? '매수' : '매도'}</td>
                  <td>{num(o.qty, 0)}</td><td>{num(o.price)}</td><td><Status s={o.status} /></td>
                </tr>
              ))}
              {!orders.length && <tr><td colSpan={6} className="muted">주문 없음</td></tr>}
            </tbody>
          </table>
        </section>
      </div>

      <section className="card">
        <h2>AI 토론 기록 <span className="muted small">Claude({st.models.claude}) vs Codex({st.models.codex})</span></h2>
        {debates.map((d) => <DebateRow key={d.id} d={d} open={openId === d.id} onToggle={() => setOpenId(openId === d.id ? null : d.id)} />)}
        {!debates.length && <p className="muted">아직 토론 기록이 없습니다. 장이 열리면 {st.cycle_minutes}분마다 토론합니다.</p>}
      </section>
    </div>
  )
}

function Stat({ label, value, sub, tone }) {
  return (
    <div className="card stat">
      <div className="muted small">{label}</div>
      <div className={`big ${tone || ''}`}>{value}</div>
      {sub && <div className="muted small">{sub}</div>}
    </div>
  )
}

function Status({ s }) {
  const map = { submitted: ['접수', 'green'], simulated: ['모의', 'gray'], failed: ['실패', 'red'], skipped: ['건너뜀', 'gray'] }
  const [t, c] = map[s] || [s, 'gray']
  return <span className={`badge ${c}`}>{t}</span>
}

function EquityChart({ data, baseline }) {
  if (data.length < 2) return <p className="muted">데이터가 쌓이면 그래프가 표시됩니다.</p>
  const W = 800, H = 220, P = 8
  const ys = data.map((d) => d.equity).concat(baseline ? [baseline] : [])
  const min = Math.min(...ys), max = Math.max(...ys), span = max - min || 1
  const x = (i) => P + (i / (data.length - 1)) * (W - 2 * P)
  const y = (v) => H - P - ((v - min) / span) * (H - 2 * P)
  const line = data.map((d, i) => `${i ? 'L' : 'M'}${x(i).toFixed(1)},${y(d.equity).toFixed(1)}`).join(' ')
  const last = data[data.length - 1].equity
  const up = !baseline || last >= baseline
  return (
    <svg viewBox={`0 0 ${W} ${H}`} className="chart" preserveAspectRatio="none">
      {baseline && <line x1={P} x2={W - P} y1={y(baseline)} y2={y(baseline)} className="base" />}
      <path d={`${line} L${x(data.length - 1)},${H - P} L${P},${H - P} Z`} className={`area ${up ? 'up' : 'down'}`} />
      <path d={line} className={`stroke ${up ? 'up' : 'down'}`} />
    </svg>
  )
}

function DebateRow({ d, open, onToggle }) {
  const [full, setFull] = useState(null)
  useEffect(() => { if (open && !full) api(`/api/debates/${d.id}`).then(setFull).catch(() => {}) }, [open, full, d.id])
  return (
    <div className="debate">
      <button className="debate-head" onClick={onToggle}>
        <span className="muted">{time(d.at)}</span>
        <span className="badge blue">{d.market === 'KR' ? '국내' : '미국'}</span>
        <span className={`badge ${d.decision.length ? 'green' : 'gray'}`}>{d.rounds}라운드 · {d.consensus ? '합의' : '부분/불합의'}</span>
        <span className="grow">{d.summary}</span>
        <span>{open ? '▲' : '▼'}</span>
      </button>
      {open && (full ? <Transcript items={full.transcript} /> : <p className="muted">불러오는 중...</p>)}
    </div>
  )
}

function Transcript({ items }) {
  return (
    <div className="transcript">
      {items.map((it, i) => (
        <div key={i} className={`bubble ${it.speaker === 'Claude' ? 'claude' : 'codex'}`}>
          <div className="who">{it.speaker} · {it.stage}</div>
          {it.content.rebuttal && <p><b>반론:</b> {it.content.rebuttal}</p>}
          {it.content.analysis && <p>{it.content.analysis}</p>}
          {it.content.symbols && <p>살펴볼 종목: {it.content.symbols.map((s) => `${s.symbol}${s.why ? `(${s.why})` : ''}`).join(', ')}</p>}
          {Array.isArray(it.content.trades) && (
            <ul>
              {it.content.trades.length === 0 && <li>관망</li>}
              {it.content.trades.map((t, j) => (
                <li key={j}><b className={t.side === 'buy' ? 'up' : 'down'}>{t.side === 'buy' ? '매수' : '매도'}</b> {t.symbol} {t.qty}주 — {t.reason}</li>
              ))}
            </ul>
          )}
          {it.content.confidence != null && <div className="muted small">확신도 {Math.round(it.content.confidence * 100)}%</div>}
        </div>
      ))}
    </div>
  )
}
