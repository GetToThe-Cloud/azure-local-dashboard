import '@testing-library/jest-dom/vitest'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import {
  ChartPlaceholder,
  ClusterTile,
  DataFreshness,
  DetailDrawer,
  EmptyState,
  ErrorState,
  EventsTable,
  KpiCard,
  LoadingKpis,
  StatusPill,
  StorageMeter,
  Timeline,
  UpdateBadge,
} from './App'

describe('dashboard components', () => {
  it('renders unknown storage as unavailable and colors known thresholds semantically', () => {
    const { rerender } = render(<StorageMeter percent={null} usedBytes={null} totalBytes={null} />)
    expect(screen.getAllByText('—').length).toBeGreaterThan(0)
    expect(screen.getByLabelText('Storage unavailable')).toBeInTheDocument()
    expect(screen.getByTitle(/Unavailable/)).toBeInTheDocument()

    rerender(<StorageMeter percent={80} usedBytes={80} totalBytes={100} />)
    expect(screen.getByText('80%')).toBeInTheDocument()
    expect(document.querySelector('.storage-warning')).toBeInTheDocument()
    rerender(<StorageMeter percent={85} usedBytes={85} totalBytes={100} />)
    expect(document.querySelector('.storage-critical')).toBeInTheDocument()
  })

  it('shows freshness and marks records older than twice the interval', () => {
    const { rerender } = render(
      <DataFreshness source="Test API" timestamp={new Date().toISOString()} intervalMinutes={5} />,
    )
    expect(screen.getByText(/Source: Test API/)).toBeInTheDocument()
    expect(screen.queryByText('Stale')).not.toBeInTheDocument()
    rerender(
      <DataFreshness source="Test API" timestamp={new Date(Date.now() - 11 * 60_000).toISOString()} intervalMinutes={5} />,
    )
    expect(screen.getByText('Stale')).toBeInTheDocument()
  })

  it('shows an honest empty state and keeps its action usable', () => {
    const onAction = vi.fn()
    render(<EmptyState title="No data" reason="Not collected yet" action="Retry" onAction={onAction} />)
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }))
    expect(onAction).toHaveBeenCalledOnce()
  })

  it('surfaces the API error message and correlation identifier', () => {
    const error = Object.assign(new Error('API unavailable'), { correlationId: '0123456789abcdef0123456789abcdef' })
    const onRetry = vi.fn()
    render(<ErrorState error={error} onRetry={onRetry} />)
    expect(screen.getByText(/API unavailable/)).toBeInTheDocument()
    expect(screen.getByText(/0123456789abcdef/)).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }))
    expect(onRetry).toHaveBeenCalledOnce()
  })

  it.each([
    ['healthy', 'Healthy'],
    ['warning', 'Warning'],
    ['critical', 'Critical'],
    ['unknown', 'Unknown'],
  ])('renders the %s status as %s', (status, label) => {
    render(<StatusPill status={status} />)
    expect(screen.getByText(label)).toBeInTheDocument()
  })

  it('routes KPI, chart, update badge, and event actions through their callbacks', () => {
    const navigate = vi.fn()
    render(
      <KpiCard label="Clusters" value="2" detail="Healthy" icon={<span />} accent="blue" onClick={() => navigate('/clusters')} />,
    )
    fireEvent.click(screen.getByRole('button', { name: /Clusters/ }))
    expect(navigate).toHaveBeenCalledWith('/clusters')
    cleanup()

    render(<ChartPlaceholder title="Events per day" description="No events" source="API" timestamp={null} intervalMinutes={5} target="/events" onOpenRoute={navigate} />)
    fireEvent.click(screen.getByRole('button', { name: /Events per day/ }))
    expect(navigate).toHaveBeenCalledWith('/events')
    cleanup()

    render(<UpdateBadge status="unavailable" currentVersion={null} onClick={() => navigate('/updates')} />)
    fireEvent.click(screen.getByRole('button', { name: /Status unknown/ }))
    expect(navigate).toHaveBeenCalledWith('/updates')
    cleanup()

    render(<EventsTable timestamp={null} intervalMinutes={5} onOpenRoute={navigate} />)
    expect(screen.getByText(/API does not provide event history/)).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: /All events/ }))
    expect(navigate).toHaveBeenCalledWith('/events')
  })

  it('renders cluster tiles using actual nullable fields and opens detail/actions', () => {
    const onSelect = vi.fn()
    const onOpenRoute = vi.fn()
    const cluster = {
      id: '/subscriptions/test/resourceGroups/rg/providers/Microsoft.AzureStackHCI/clusters/OPS_TEST_ONLY_CLUSTER_87934',
      name: 'OPS_TEST_ONLY_CLUSTER_87934',
      subscription_id: 'test',
      resource_group: 'rg',
      location: 'westeurope',
      health_status: 'unknown',
      node_count: null,
      vm_count: null,
      total_storage_bytes: null,
      used_storage_bytes: null,
      storage_used_percent: null,
      active_errors: null,
      active_warnings: null,
      current_version: null,
      update_status: 'unavailable',
      last_successful_update_at: null,
      last_collected_at: null,
      latest_metrics: {},
    }
    render(<ClusterTile cluster={cluster} collectionIntervalMinutes={5} staleLimitMs={600_000} onSelect={onSelect} onOpenRoute={onOpenRoute} />)
    fireEvent.click(screen.getByRole('button', { name: /Open cluster OPS_TEST_ONLY_CLUSTER_87934/ }))
    expect(onSelect).toHaveBeenCalledOnce()
    fireEvent.click(screen.getByRole('button', { name: /Status unknown/ }))
    expect(onOpenRoute).toHaveBeenCalledWith(expect.stringContaining('tab=updates'))
    expect(screen.getAllByText('—').length).toBeGreaterThan(0)
    expect(screen.getAllByText('Stale').length).toBeGreaterThan(0)
  })

  it('keeps an empty timeline honest and opens detail drawers accessibly', () => {
    render(
      <Timeline items={[]} emptyReason="Status unknown" onSelect={() => undefined} />,
    )
    expect(screen.getByText('No update history')).toBeInTheDocument()
    expect(screen.getByText('Status unknown')).toBeInTheDocument()
    const onClose = vi.fn()
    render(<DetailDrawer title="Details" body="Real API details" onClose={onClose} />)
    fireEvent.click(screen.getByRole('button', { name: 'Close' }))
    expect(onClose).toHaveBeenCalledOnce()
  })

  it('renders loading skeletons without presenting placeholder metric values', () => {
    const { container } = render(<LoadingKpis />)
    expect(container.querySelectorAll('.kpi-skeletons > div')).toHaveLength(6)
    expect(container.textContent).toBe('')
  })
})
