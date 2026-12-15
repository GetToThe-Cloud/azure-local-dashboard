import { useEffect, useRef, useState } from 'react'
import { useMutation, useQuery } from '@tanstack/react-query'
import { api, apiResponse } from './api'

const authority = 'https://login.microsoftonline.com'
const attemptKey = 'localops.entra.attempt'
const roles: Record<string, string> = {
  PlatformAdmin: 'Platform Admin',
  OperationsAdmin: 'Operations Admin',
  Operator: 'Operator',
  Viewer: 'Viewer',
}

type LoginAttempt = {
  tenant_id: string
  client_id: string
  redirect_uri: string
  nonce: string
  state: string
  verifier: string
}

type EntraSettings = {
  available: boolean
  enabled: boolean
  tenant_id: string | null
  group_ids: Record<string, string>
  cluster_permissions: string[]
}

function base64Url(bytes: Uint8Array) {
  return btoa(String.fromCharCode(...bytes)).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '')
}

async function startEntraLogin() {
  const attempt = await api<Omit<LoginAttempt, 'verifier'>>('/api/auth/entra/start', { method: 'POST' })
  if (new URL(attempt.redirect_uri).origin !== window.location.origin) {
    throw new Error('Open the dashboard at its configured HTTPS origin to sign in with Entra.')
  }
  const verifier = base64Url(crypto.getRandomValues(new Uint8Array(32)))
  const challenge = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(verifier))
  sessionStorage.setItem(attemptKey, JSON.stringify({ ...attempt, verifier }))
  const params = new URLSearchParams({
    client_id: attempt.client_id,
    redirect_uri: attempt.redirect_uri,
    scope: 'openid profile',
    state: attempt.state,
    nonce: attempt.nonce,
    response_type: 'code',
    response_mode: 'fragment',
    code_challenge_method: 'S256',
    code_challenge: base64Url(new Uint8Array(challenge)),
    prompt: 'select_account',
  })
  window.location.assign(`${authority}/${attempt.tenant_id}/oauth2/v2.0/authorize?${params}`)
}

export function EntraSignInButton({
  busy, onBusyChange, onError,
}: {
  busy: boolean
  onBusyChange: (busy: boolean) => void
  onError: (message: string) => void
}) {
  async function signIn() {
    onBusyChange(true)
    onError('')
    try {
      await startEntraLogin()
    } catch (reason) {
      onError(reason instanceof Error ? reason.message : 'Microsoft Entra sign-in failed.')
      onBusyChange(false)
    }
  }
  return (
    <button type="button" className="button button-secondary auth-submit" disabled={busy} onClick={() => void signIn()}>
      Sign in with Microsoft Entra ID
    </button>
  )
}

export function EntraCallback() {
  const [error, setError] = useState('')
  const started = useRef(false)
  useEffect(() => {
    if (started.current) return
    started.current = true
    async function signIn() {
      const params = new URLSearchParams(window.location.hash.slice(1))
      window.history.replaceState(null, '', '/entra/callback')
      const stored = sessionStorage.getItem(attemptKey)
      sessionStorage.removeItem(attemptKey)
      const attempt: LoginAttempt | null = stored ? JSON.parse(stored) : null
      const code = params.get('code')
      const state = params.get('state')
      if (!attempt || !code || !state || state !== attempt.state) {
        throw new Error('Entra sign-in was not completed. Return to the sign-in page and try again.')
      }
      const response = await fetch(`${authority}/${attempt.tenant_id}/oauth2/v2.0/token`, {
        method: 'POST',
        body: new URLSearchParams({
          client_id: attempt.client_id,
          redirect_uri: attempt.redirect_uri,
          grant_type: 'authorization_code',
          code,
          code_verifier: attempt.verifier,
        }),
        credentials: 'omit',
        redirect: 'error',
      })
      if (!response.ok) throw new Error('Microsoft Entra rejected the sign-in. Try again.')
      const result: { id_token?: string } = await response.json()
      if (!result.id_token) throw new Error('Microsoft Entra did not return an ID token.')
      await apiResponse('/api/auth/entra/finish', {
        method: 'POST',
        body: JSON.stringify({ state, id_token: result.id_token }),
      })
      window.location.replace('/')
    }
    void signIn().catch((reason: unknown) =>
      setError(reason instanceof Error ? reason.message : 'Microsoft Entra sign-in failed.'),
    )
  }, [])
  return (
    <div className="auth-page">
      <div className="auth-card">
        <h1>Microsoft Entra ID</h1>
        {error ? <><p role="alert">{error}</p><a href="/">Return to sign-in</a></>
          : <p role="status">Completing sign-in…</p>}
      </div>
    </div>
  )
}

export function EntraSettingsPage({ clusters }: { clusters: { id: string; name: string }[] }) {
  const [downloaded, setDownloaded] = useState(false)
  const [selection, setSelection] = useState<string[] | null>(null)
  const settings = useQuery({
    queryKey: ['entra-settings'],
    queryFn: () => api<EntraSettings>('/api/admin/entra'),
    refetchInterval: downloaded ? 5000 : false,
  })
  const mutation = useMutation({
    mutationFn: async (operation: 'download' | 'disable' | 'save') => {
      if (operation === 'download') {
        const response = await apiResponse('/api/admin/entra/installer', { method: 'POST' })
        const url = URL.createObjectURL(await response.blob())
        const link = document.createElement('a')
        link.href = url
        link.download = 'localops-entra-setup.py'
        link.click()
        URL.revokeObjectURL(url)
        setDownloaded(true)
      } else if (operation === 'disable') {
        await api('/api/admin/entra', { method: 'DELETE' })
        setDownloaded(false)
      } else {
        await api('/api/admin/entra/scopes', {
          method: 'PUT',
          body: JSON.stringify({ cluster_permissions: selection }),
        })
      }
      await settings.refetch()
      setSelection(null)
    },
  })
  const provider = settings.data
  const granted = selection ?? provider?.cluster_permissions ?? []
  return (
    <section className="page-section">
      <div className="page-heading"><div><div className="eyebrow">ADMINISTRATION</div><h1>Microsoft Entra ID</h1></div></div>
      {(settings.error || mutation.error) && <p role="alert">{(settings.error ?? mutation.error)?.message}</p>}
      {settings.isPending && <p role="status">Loading identity provider settings…</p>}
      {provider && !provider.available && <p>Entra setup requires the Azure deployment with an HTTPS dashboard origin.</p>}
      {provider?.available && !provider.enabled && (
        <div className="detail-panel">
          <h2>Set up Entra sign-in</h2>
          <p>Download the one-time installer and run it using an authorized account in Azure Cloud Shell (Bash) or a local shell with Python and Azure CLI. It creates the registration, enterprise application and four role groups, and adds the installer to Platform Admin.</p>
          <button className="button button-primary" disabled={mutation.isPending} onClick={() => mutation.mutate('download')}>
            Download installer
          </button>
          {downloaded && <p role="status">Run <code>python3 localops-entra-setup.py</code> within 45 minutes. Treat the file as a secret and delete it after use. This page checks for completion automatically.</p>}
        </div>
      )}
      {provider?.enabled && (
        <>
          <div className="detail-panel">
            <h2>Entra sign-in enabled</h2>
            <p>Tenant: {provider.tenant_id}. Manage group membership in Microsoft Entra. Local sign-in remains available.</p>
            <ul>{Object.entries(provider.group_ids).map(([role, id]) => <li key={role}>{roles[role] ?? role}: <code>{id}</code></li>)}</ul>
            <button className="button button-secondary" disabled={mutation.isPending} onClick={() => mutation.mutate('disable')}>Disable Entra sign-in</button>
          </div>
          <div className="detail-panel">
            <h2>Cluster access</h2>
            <p>Choose the clusters available to Entra Operations Admins, Operators and Viewers. Entra Platform Admins have access to all clusters.</p>
            {clusters.length === 0 && <p>No clusters have been discovered yet.</p>}
            {[...clusters, ...granted.filter((id) => !clusters.some((cluster) => cluster.id === id)).map((id) => ({ id, name: id }))].map((cluster) => (
              <div key={cluster.id}><label>
                <input type="checkbox" checked={granted.includes(cluster.id)} onChange={(event) => {
                  setSelection(event.target.checked ? [...granted, cluster.id] : granted.filter((id) => id !== cluster.id))
                }} />
                {' '}{cluster.name}
              </label></div>
            ))}
            <button className="button button-primary" disabled={selection === null || mutation.isPending} onClick={() => mutation.mutate('save')}>Save cluster access</button>
          </div>
        </>
      )}
    </section>
  )
}
