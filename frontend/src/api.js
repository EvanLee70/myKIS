// 서버 호출 도우미. 로그인 토큰은 브라우저에 저장.
const KEY = 'mykis_token'
export const getToken = () => localStorage.getItem(KEY)
export const setToken = (t) => (t ? localStorage.setItem(KEY, t) : localStorage.removeItem(KEY))

export async function api(path, opts = {}) {
  const res = await fetch(path, {
    ...opts,
    headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${getToken() || ''}`, ...(opts.headers || {}) },
  })
  if (res.status === 401) {
    setToken(null)
    window.dispatchEvent(new Event('logout'))
  }
  const body = await res.json().catch(() => ({}))
  if (!res.ok) throw new Error(body.detail || `요청 실패 (${res.status})`)
  return body
}

export function stream(onEvent) {
  const es = new EventSource(`/api/stream?token=${encodeURIComponent(getToken() || '')}`)
  es.onmessage = (e) => {
    try { onEvent(JSON.parse(e.data)) } catch { /* 무시 */ }
  }
  return () => es.close()
}

export const won = (n) => (n == null ? '-' : `${Math.round(n).toLocaleString('ko-KR')}원`)
export const num = (n, d = 2) => (n == null ? '-' : Number(n).toLocaleString('ko-KR', { maximumFractionDigits: d }))
export const pct = (n) => (n == null ? '-' : `${n >= 0 ? '+' : ''}${Number(n).toFixed(2)}%`)
export const time = (s) => new Date(s).toLocaleString('ko-KR', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' })
