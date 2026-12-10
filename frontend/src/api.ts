export type Row = Record<string, any>
export async function api<T = any>(path: string, options: RequestInit = {}): Promise<T> {
  const token = sessionStorage.getItem('yuji-token') || ''
  const response = await fetch('/api' + path, {
    ...options,
    headers: { 'Content-Type': 'application/json', ...(token ? { Authorization: `Bearer ${token}` } : {}), ...options.headers },
    signal: options.signal || AbortSignal.timeout(90000),
  })
  if (!response.ok) {
    const error = await response.json().catch(() => ({}))
    const detail = Array.isArray(error.detail) ? error.detail.map((item: Row) => item.msg).filter(Boolean).join('；') : error.detail
    throw new Error(detail || `请求失败 HTTP ${response.status}`)
  }
  return response.json()
}
export const post = (path: string, data: unknown = {}) => api(path, { method: 'POST', body: JSON.stringify(data) })
export const patch = (path: string, data: unknown) => api(path, { method: 'PATCH', body: JSON.stringify(data) })
export function date(value?: string | null, full = false, dateOnly = false) {
  if (!value) return '未提供'
  const d = new Date(value)
  if (Number.isNaN(d.getTime())) return value
  return new Intl.DateTimeFormat('zh-CN', { timeZone: 'Asia/Shanghai', month: '2-digit', day: '2-digit', ...(dateOnly ? {} : { hour: '2-digit', minute: '2-digit' }), ...(full ? { year: 'numeric' } : {}) }).format(d)
}
export const number = (value: number | undefined) => (value || 0).toLocaleString('zh-CN')
