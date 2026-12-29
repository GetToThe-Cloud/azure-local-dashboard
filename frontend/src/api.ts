export type ApiError = Error & { status?: number; correlationId?: string }

export async function apiResponse(path: string, init?: RequestInit): Promise<Response> {
  const headers = new Headers(init?.headers)
  if (init?.body && !headers.has('Content-Type')) {
    headers.set('Content-Type', 'application/json')
  }
  const csrf = document.cookie
    .split('; ')
    .find((cookie) => cookie.startsWith('ops_csrf=') || cookie.startsWith('__Host-ops_csrf='))
    ?.split('=')
    .slice(1)
    .join('=')
  if (csrf && init?.method && init.method !== 'GET') {
    headers.set('X-CSRF-Token', decodeURIComponent(csrf))
  }
  const response = await fetch(path, { ...init, headers, credentials: 'same-origin' })
  if (!response.ok) {
    const payload: { detail?: string } = await response.json().catch(() => ({}))
    const error = new Error(payload.detail || `Request failed (${response.status})`) as ApiError
    error.status = response.status
    error.correlationId = response.headers.get('x-correlation-id') || undefined
    throw error
  }
  return response
}

export async function api<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await apiResponse(path, init)
  return response.json()
}
