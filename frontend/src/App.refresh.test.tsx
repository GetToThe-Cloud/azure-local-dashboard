import { act, fireEvent, render, screen } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, describe, expect, it, vi } from 'vitest'
import App from './App'

afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
  window.history.replaceState(null, '', '/')
})

describe('collector refresh', () => {
  it('updates dashboard and detail queries after a new collection, including rolling ranges', async () => {
    vi.useFakeTimers()
    vi.setSystemTime(new Date('2026-12-10T12:00:00Z'))
    window.history.replaceState(null, '', '/?range=1h')
    let version = '2026-12-10T11:59:00Z'
    let clusterCount = 1
    let versionUnavailable = false
    const requests: string[] = []
    const dashboard = () => ({
      generated_at: version,
      last_successful_collection: version,
      collection_interval_minutes: 5,
      update_collection_interval_hours: 6,
      collection_failures: [],
      total_clusters: clusterCount,
      health_counts: { healthy: 0, warning: 0, critical: 0, unknown: clusterCount },
      stale_clusters: 0,
      total_vms: null,
      running_vms: null,
      stopped_vms: null,
      total_storage_bytes: null,
      used_storage_bytes: null,
      storage_used_percent: null,
      metric_coverage: {
        expected_clusters: 0, vm_inventory_clusters: 0, vm_state_clusters: 0,
        storage_clusters: 0, event_clusters: 0,
      },
      storage_thresholds: { storage_warning_percent: 75, storage_critical_percent: 85 },
      active_errors: null,
      active_warnings: null,
      updates_available: null,
      average_uptime_seconds: null,
      clusters: [],
    })
    const cluster = {
      id: 'cluster-a', name: 'Cluster A', subscription_id: null, resource_group: null,
      location: null, health_status: 'unknown', node_count: null, vm_count: null,
      total_storage_bytes: null, used_storage_bytes: null, active_errors: null,
      active_warnings: null, current_version: null, update_status: 'unknown',
      last_successful_update_at: null, last_collected_at: version, latest_metrics: {},
    }
    vi.stubGlobal('fetch', vi.fn(async (input: string) => {
      const url = new URL(input, window.location.origin)
      requests.push(url.pathname + url.search)
      let payload: unknown
      switch (url.pathname) {
        case '/api/auth/csrf': payload = { csrf_token: 'token' }; break
        case '/api/auth/status': payload = { bootstrap_available: false }; break
        case '/api/auth/session':
          payload = { user: { id: 'viewer', display_name: 'Viewer', role: 'Viewer', cluster_permissions: [] } }
          break
        case '/api/collection-version':
          if (versionUnavailable) {
            return new Response(JSON.stringify({ detail: 'Collector status unavailable' }), { status: 503 })
          }
          payload = { generated_at: version }
          break
        case '/api/dashboard': payload = dashboard(); break
        case '/api/cluster': payload = cluster; break
        case '/api/history': payload = { records: [] }; break
        case '/api/alerts': payload = {
          status: 'available', truncated: false, alerts: [{
            id: 'alert-id', name: 'VM memory pressure', cluster_name: 'Cluster A',
            severity: 'Sev3', condition: 'Fired', fired_at: '2026-12-10T11:45:00Z',
          }],
        }; break
        case '/api/events': payload = { status: 'empty', events: [], warnings: [], reason: null }; break
        case '/api/storage/history':
          payload = { status: 'empty', clusters: [], points: [], warnings: [], reason: null }
          break
        case '/api/version': payload = { version: '0.6.3', commit: 'test', build_timestamp: 'test' }; break
        default: throw new Error(`Unexpected request: ${url.pathname}`)
      }
      return new Response(JSON.stringify(payload), { status: 200 })
    }))
    const client = new QueryClient({ defaultOptions: { queries: { retry: false, refetchOnWindowFocus: false } } })
    const view = render(<QueryClientProvider client={client}><App /></QueryClientProvider>)
    const advance = async (ms: number) => {
      await act(async () => { await vi.advanceTimersByTimeAsync(ms) })
      for (let index = 0; index < 3; index += 1) {
        await act(async () => { await vi.advanceTimersByTimeAsync(25) })
      }
    }
    const calls = (path: string) => requests.filter((request) => request.split('?')[0] === path)

    await advance(500)
    expect(screen.getByRole('heading', { name: 'Overview' })).toBeInTheDocument()
    expect(screen.getByLabelText('Fleet KPIs').querySelector('.kpi-card')).toHaveTextContent('Clusters1')
    const dashboardCalls = calls('/api/dashboard').length
    const eventsCalls = calls('/api/events').length
    const storageCalls = calls('/api/storage/history').length
    const initialEventEnd = new URL(calls('/api/events').at(-1)!, window.location.origin).searchParams.get('end')

    await advance(60_000)
    expect(calls('/api/dashboard')).toHaveLength(dashboardCalls)
    expect(calls('/api/events')).toHaveLength(eventsCalls)
    expect(calls('/api/storage/history')).toHaveLength(storageCalls)

    version = '2026-12-10T12:01:00Z'
    clusterCount = 2
    await advance(60_000)
    expect(screen.getByLabelText('Fleet KPIs').querySelector('.kpi-card')).toHaveTextContent('Clusters2')
    expect(calls('/api/dashboard').length).toBeGreaterThan(dashboardCalls)
    expect(calls('/api/events').length).toBeGreaterThan(eventsCalls)
    expect(calls('/api/storage/history').length).toBeGreaterThan(storageCalls)
    const updatedEventEnd = new URL(calls('/api/events').at(-1)!, window.location.origin).searchParams.get('end')
    expect(Date.parse(updatedEventEnd!)).toBeGreaterThan(Date.parse(initialEventEnd!))

    await act(async () => {
      window.history.pushState(null, '', '/clusters/cluster-a?tab=events&range=1h')
      window.dispatchEvent(new PopStateEvent('popstate'))
    })
    await advance(500)
    const clusterCalls = calls('/api/cluster').length
    const historyCalls = calls('/api/history').length
    expect(clusterCalls).toBeGreaterThan(0)
    expect(historyCalls).toBeGreaterThan(0)
    expect(screen.getByText('VM memory pressure')).toBeInTheDocument()
    const alertRow = screen.getByText('VM memory pressure').closest('.inventory-row')
    expect(alertRow).toHaveTextContent('Informational')
    expect(alertRow).toHaveTextContent('Fired')
    const alertRequest = () => new URL(calls('/api/alerts').at(-1)!, window.location.origin).searchParams
    expect(alertRequest().get('cluster_id')).toBe('cluster-a')
    expect(alertRequest().get('condition')).toBe('Fired')
    fireEvent.change(screen.getByLabelText('Alert condition'), { target: { value: 'Resolved' } })
    await advance(100)
    expect(alertRequest().get('condition')).toBe('Resolved')
    version = '2026-12-10T12:02:00Z'
    await advance(60_000)
    expect(calls('/api/cluster').length).toBeGreaterThan(clusterCalls)
    expect(calls('/api/history').length).toBeGreaterThan(historyCalls)

    await act(async () => {
      window.history.pushState(null, '', '/clusters/cluster-a?tab=events&range=custom&start=2026-12-01&end=2026-12-02')
      window.dispatchEvent(new PopStateEvent('popstate'))
    })
    await advance(500)
    const customRange = new URL(calls('/api/history').at(-1)!, window.location.origin).searchParams
    const customHistoryCalls = calls('/api/history').length
    version = '2026-12-10T12:03:00Z'
    await advance(60_000)
    const refreshedRange = new URL(calls('/api/history').at(-1)!, window.location.origin).searchParams
    expect(calls('/api/history').length).toBeGreaterThan(customHistoryCalls)
    expect(refreshedRange.get('start')).toBe(customRange.get('start'))
    expect(refreshedRange.get('end')).toBe(customRange.get('end'))

    versionUnavailable = true
    await advance(60_000)
    expect(screen.getByRole('alert')).toHaveTextContent('Automatic refresh unavailable: Collector status unavailable')
    versionUnavailable = false
    await advance(60_000)
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()

    view.unmount()
    client.clear()
  })
})
