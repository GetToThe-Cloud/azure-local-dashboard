import '@testing-library/jest-dom/vitest'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { buildMetricHistory, preferredMetricName } from './metricHistory'
import {
  ApplicationUpdatePanel,
  ChartPlaceholder,
  ClusterTile,
  CreateUserForm,
  DataFreshness,
  DetailDrawer,
  EmptyState,
  ErrorState,
  EventCharts,
  EventsTable,
  KpiCard,
  LoadingKpis,
  MonitoringSettingsForm,
  MetricHistoryChart,
  NotificationBell,
  StatusPill,
  StorageMeter,
  Timeline,
  TrendChart,
  UpdateBadge,
  UpdatesOverview,
  VirtualMachinesOverview,
} from './App'

describe('dashboard components', () => {
  it('does not substitute memory when CPU history is missing', () => {
    const vm = { id: '/machines/vm-01', name: 'vm-01', resource_group: null, location: null, provisioning_state: null }
    const history = [{
      timestamp: '2026-12-10T12:00:00Z', cluster_id: 'a', metric_name: 'VM Memory Assigned',
      unit: 'Bytes', aggregation: 'Average', value: 8 * 1024 ** 3,
      dimensions_json: '{"Instance":"vm-01"}',
    }]
    expect(preferredMetricName(['Memory Used'], 'cpu')).toBe('')
    expect(preferredMetricName(['Percentage CPU', 'VM Memory Assigned'], 'vm-cpu')).toBe('')
    const props = {
      history, title: 'CPU history', description: 'CPU', loading: false, error: undefined,
      onRetry: vi.fn(), preference: 'vm-cpu' as const, virtualMachine: vm,
    }
    const { rerender } = render(<MetricHistoryChart {...props} />)
    expect(screen.getByText(/No historical CPU data/)).toBeInTheDocument()
    expect(screen.queryByRole('img')).not.toBeInTheDocument()
    rerender(<MetricHistoryChart {...props} history={[...history, {
      ...history[0], metric_name: 'VM Percentage CPU', unit: 'Percent', value: 25,
    }]} />)
    expect(screen.getByRole('img', { name: 'VM Percentage CPU history (Percent)' })).toBeInTheDocument()
  })

  it('excludes summed memory capacity samples without rescaling valid byte values', () => {
    const point = {
      timestamp: '2026-12-10T12:00:00Z', metric_name: 'VM Memory Assigned', unit: 'Bytes',
      aggregation: 'Average', value: 8 * 1024 ** 3, dimensions_json: '{"Instance":"vm-01"}',
    }
    const chart = buildMetricHistory([
      point, { ...point, aggregation: 'Total', value: point.value * 5 },
      { ...point, aggregation: 'Count', value: 5 },
    ], 'VM Memory Assigned')
    expect(chart.series).toHaveLength(1)
    expect(chart.data[0]?.series_0).toBe(8_589_934_592)
    expect(chart.series[0].unit).toBe('Bytes')
  })

  it('shows health and update notifications with cluster links and supports dismissal', () => {
    const cluster = {
      id: '/clusters/a', name: 'Cluster A', subscription_id: null, resource_group: null,
      location: null, health_status: 'critical', node_count: null, vm_count: null,
      total_storage_bytes: null, used_storage_bytes: null, active_errors: 2, active_warnings: 1,
      current_version: null, update_status: 'available', last_successful_update_at: null,
      last_collected_at: null, latest_metrics: {},
    }
    const navigate = vi.fn()
    const retry = vi.fn()
    const props = { clusters: [cluster], loading: false, onRetry: retry, onOpenRoute: navigate }
    const { rerender } = render(<NotificationBell {...props} />)
    fireEvent.click(screen.getByRole('button', { name: 'Notifications: 3 items' }))
    expect(screen.getByText('2 critical health error(s)')).toBeInTheDocument()
    expect(screen.getByText('1 health warning(s)')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: /Cluster update available/ }))
    expect(navigate).toHaveBeenCalledWith('/clusters/%2Fclusters%2Fa?tab=updates')
    expect(screen.queryByRole('region', { name: 'Notifications' })).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Notifications: 3 items' }))
    fireEvent.keyDown(screen.getByRole('button', { name: 'Notifications: 3 items' }), { key: 'Escape' })
    expect(screen.getByRole('button', { name: 'Notifications: 3 items' })).toHaveAttribute('aria-expanded', 'false')
    rerender(<NotificationBell {...props} clusters={[{ ...cluster, active_errors: null, active_warnings: null, update_status: 'unknown' }]} />)
    fireEvent.click(screen.getByRole('button', { name: 'Notifications: 0 items' }))
    expect(screen.getByRole('status')).toHaveTextContent('incomplete')
    expect(screen.queryByText('No current errors, warnings or cluster updates.')).not.toBeInTheDocument()
    rerender(<NotificationBell {...props} error={new Error('Dashboard unavailable')} />)
    expect(screen.getByRole('alert')).toHaveTextContent('Dashboard unavailable')
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }))
    expect(retry).toHaveBeenCalledOnce()
    fireEvent.pointerDown(document.body)
    expect(screen.queryByRole('region', { name: 'Notifications' })).not.toBeInTheDocument()
    rerender(<NotificationBell {...props} clusters={[{ ...cluster, active_errors: 0, active_warnings: 0, update_status: 'up_to_date' }]} />)
    fireEvent.click(screen.getByRole('button', { name: 'Notifications: 0 items' }))
    expect(screen.getByText('No current errors, warnings or cluster updates.')).toBeInTheDocument()
    expect(screen.queryByRole('status')).not.toBeInTheDocument()
  })

  it('distinguishes current health counts from an empty event history and identifies clusters', () => {
    const navigate = vi.fn()
    const cluster = {
      id: '/clusters/a', name: 'Cluster A', subscription_id: null, resource_group: null,
      location: null, health_status: 'critical', node_count: null, vm_count: null,
      total_storage_bytes: null, used_storage_bytes: null, active_errors: 1, active_warnings: 1,
      current_version: null, update_status: 'unknown', last_successful_update_at: null,
      last_collected_at: null, latest_metrics: {},
    }
    const result = {
      status: 'empty', source: 'Log Analytics', queried_at: '2026-12-10T12:00:00Z',
      start: '2026-12-09T12:00:00Z', end: '2026-12-10T12:00:00Z',
      events: [], warnings: [], reason: null,
      daily: { status: 'available' as const, points: [] },
    }
    const props = {
      result, loading: false, error: undefined, onRetry: vi.fn(), clusters: [cluster],
      activeErrors: 1, activeWarnings: 1, coverage: { event_clusters: 1, expected_clusters: 2 },
      onOpenRoute: navigate,
    }
    const { rerender } = render(<EventCharts {...props} />)
    expect(screen.getByText(/Current health counts can still be nonzero/)).toBeInTheDocument()
    expect(screen.getByLabelText('Current health counts: 1 critical, 1 warning')).toBeInTheDocument()
    expect(screen.getByText('1/2 clusters report health counts.')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: /Cluster A/ }))
    expect(navigate).toHaveBeenCalledWith('/clusters/%2Fclusters%2Fa')

    rerender(<EventCharts {...props} result={{
      ...result, daily: { status: 'partial', points: [{ day: '2026-12-10', critical: 2, error: 3, warning: 4 }] },
    }} />)
    expect(screen.getByRole('img', { name: /Daily Log Analytics/ })).toBeInTheDocument()
    expect(screen.getByRole('status')).toHaveTextContent('partial')
  })

  it('plots Azure CPU REST names and filters memory history to the selected node', () => {
    const timestamp = '2026-12-10T12:00:00Z'
    const history = [
      {
        timestamp, cluster_id: 'cluster-a',
        metric_name: 'Hyper-V Hypervisor Logical Processor\\% Total Run Time',
        unit: 'Percent', aggregation: 'Average', value: 42,
        dimensions_json: '{"ClusterNodeName":"AZL-N02"}',
      },
      {
        timestamp, cluster_id: 'cluster-a', metric_name: 'Percentage Memory',
        unit: 'Percent', aggregation: 'Average', value: 68,
        dimensions_json: '{"ClusterNodeName":"AZL-N02"}',
      },
      {
        timestamp, cluster_id: 'cluster-a', metric_name: 'Percentage Memory',
        unit: 'Percent', aggregation: 'Average', value: 54,
        dimensions_json: '{"ClusterNodeName":"AZL-N03"}',
      },
      {
        timestamp, cluster_id: 'cluster-a', metric_name: 'VM Percentage CPU',
        unit: 'Percent', aggregation: 'Average', value: 25,
        dimensions_json: '{"Instance":"vm-01"}',
      },
    ]

    expect(buildMetricHistory(history, 'Percentage CPU').series).toHaveLength(1)
    const nodeMemory = buildMetricHistory(history, 'Percentage Memory', 'AZL-N02')
    expect(nodeMemory.series).toHaveLength(1)
    expect(nodeMemory.data[0]?.series_0).toBe(68)
    const vmCpu = buildMetricHistory(history, 'VM Percentage CPU', undefined, {
      id: '/machines/vm-01',
      name: 'vm-01',
    })
    expect(vmCpu.data[0]?.series_0).toBe(25)
  })

  it('formats negative byte measurements without producing an invalid unit', () => {
    render(
      <StorageMeter
        percent={50}
        usedBytes={-13_743_895_347}
        totalBytes={1_099_511_627_776}
        warningThreshold={75}
        criticalThreshold={85}
      />,
    )
    expect(screen.getByTitle(/-12.8 GiB/)).toBeInTheDocument()
  })

  it('starts a configured release update and prevents duplicate starts while running', () => {
    const onStart = vi.fn()
    const status = {
      current_version: '0.5.0',
      latest_version: '0.6.0',
      release_url: 'https://github.com/GetToThe-Cloud/azure-local-dashboard/releases/tag/0.6.0',
      release_published_at: '2026-12-09T10:00:00Z',
      checked_at: '2026-12-09T11:00:00Z',
      last_successful_check_at: '2026-12-09T11:00:00Z',
      check_status: 'available',
      update_available: true,
      update_job_configured: true,
      execution: {},
    }
    const props = {
      query: { data: status, error: undefined, isError: false, isLoading: false },
      onRetry: vi.fn(),
      onStart,
      starting: false,
      startError: undefined,
    }
    const { rerender } = render(<ApplicationUpdatePanel {...props} />)

    fireEvent.click(screen.getByRole('button', { name: 'Check online for updates' }))
    expect(props.onRetry).toHaveBeenCalledOnce()
    const startButton = screen.getByRole('button', { name: 'Start update to 0.6.0' })
    expect(startButton).toBeEnabled()
    fireEvent.click(startButton)
    expect(onStart).toHaveBeenCalledOnce()

    rerender(
      <ApplicationUpdatePanel
        {...props}
        query={{ ...props.query, data: { ...status, execution: { status: 'running' } } }}
      />,
    )
    expect(screen.getByRole('button', { name: 'Update in progress' })).toBeDisabled()
  })

  it('creates a user with only the selected cluster access', async () => {
    const onCreateUser = vi.fn(async () => {})
    render(
      <CreateUserForm
        clusters={[{ id: '/clusters/cluster-a', name: 'Cluster A' }]}
        onCancel={() => undefined}
        onCreateUser={onCreateUser}
      />,
    )

    fireEvent.change(screen.getByLabelText('Full name'), { target: { value: 'Operations User' } })
    fireEvent.change(screen.getByLabelText('Email address'), { target: { value: 'operator@example.test' } })
    fireEvent.change(screen.getByLabelText('Initial password'), { target: { value: 'Strong Password 123!' } })
    fireEvent.click(screen.getByLabelText('Allow access to Cluster A'))
    fireEvent.click(screen.getByRole('button', { name: 'Create user' }))

    await waitFor(() => {
      expect(onCreateUser).toHaveBeenCalledWith({
        display_name: 'Operations User',
        email: 'operator@example.test',
        password: 'Strong Password 123!',
        role: 'Operator',
        cluster_permissions: ['/clusters/cluster-a'],
      })
    })
    expect(await screen.findByRole('status')).toHaveTextContent('User created.')
  })

  it('renders unknown storage as unavailable and colors known thresholds semantically', () => {
    const thresholds = { warningThreshold: 75, criticalThreshold: 85 }
    const { rerender } = render(<StorageMeter percent={null} usedBytes={null} totalBytes={null} {...thresholds} />)
    expect(screen.getAllByText('—').length).toBeGreaterThan(0)
    expect(screen.getByLabelText('Storage unavailable')).toBeInTheDocument()
    expect(screen.getByTitle(/Unavailable/)).toBeInTheDocument()

    rerender(<StorageMeter percent={80} usedBytes={80} totalBytes={100} {...thresholds} />)
    expect(screen.getByText('80%')).toBeInTheDocument()
    expect(document.querySelector('.storage-warning')).toBeInTheDocument()
    rerender(<StorageMeter percent={85} usedBytes={85} totalBytes={100} {...thresholds} />)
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

    render(
      <EventsTable
        intervalMinutes={5}
        onOpenRoute={navigate}
        onOpenEvent={() => undefined}
        onRetry={() => undefined}
      />,
    )
    expect(screen.getByText('No events in this period')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: /All events/ }))
    expect(navigate).toHaveBeenCalledWith('/events')
  })

  it('renders real event details and opens the event drawer', () => {
    const openEvent = vi.fn()
    const changeSeverity = vi.fn()
    const event = {
      id: 'event-1',
      event_id: 1234,
      severity: 'error' as const,
      timestamp: '2026-12-08T10:00:00Z',
      first_seen: '2026-12-08T09:55:00Z',
      last_seen: '2026-12-08T10:00:00Z',
      occurrence_count: 2,
      cluster_id: '/subscriptions/test/clusters/real-cluster',
      cluster_name: 'real-cluster',
      node: 'node-01',
      message: 'Health service reported an error',
      source: 'HealthService',
      resource_id: '/subscriptions/test/clusters/real-cluster',
      raw_properties: { event_data: '<EventData />', parameter_xml: null, message: null },
    }
    render(
      <EventsTable
        result={{
          status: 'available',
          source: 'Log Analytics Event table',
          queried_at: new Date().toISOString(),
          start: '2026-12-08T09:00:00Z',
          end: '2026-12-08T10:00:00Z',
          events: [event],
          warnings: [],
          reason: null,
        }}
        intervalMinutes={5}
        onOpenRoute={() => undefined}
        onOpenEvent={openEvent}
        onRetry={() => undefined}
        selectedSeverity="all"
        onSeverityChange={changeSeverity}
      />,
    )
    expect(screen.getByText('Health service reported an error')).toBeInTheDocument()
    expect(screen.getByText('Error')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: /Open error event for real-cluster/ }))
    expect(openEvent).toHaveBeenCalledWith(event)
    fireEvent.click(screen.getByRole('button', { name: 'Warnings' }))
    expect(changeSeverity).toHaveBeenCalledWith('warning')
  })

  it('surfaces partial storage history and provides keyboard-accessible timestamp navigation', () => {
    const onPoint = vi.fn()
    const timestamp = '2026-12-08T10:00:00Z'
    render(
      <TrendChart
        result={{
          status: 'partial',
          source: 'Azure Monitor Metrics',
          queried_at: new Date().toISOString(),
          start: '2026-12-08T09:00:00Z',
          end: timestamp,
          expected_clusters: 2,
          clusters: [],
          points: [{
            timestamp,
            used_bytes: 100,
            total_bytes: 200,
            used_percent: 50,
            available_clusters: 1,
            expected_clusters: 2,
          }],
          warnings: ['Measurements are missing or not time-aligned across clusters'],
          reason: null,
        }}
        loading={false}
        error={undefined}
        intervalMinutes={5}
        onRetry={() => undefined}
        onPoint={onPoint}
      />,
    )
    expect(screen.getByRole('status')).toHaveTextContent('Measurements are missing')
    fireEvent.click(screen.getByRole('button', { name: /Open storage view at/ }))
    expect(onPoint).toHaveBeenCalledWith(timestamp)
  })

  it('plots per-cluster storage when fleet measurements do not align', () => {
    const timestamp = '2026-12-08T10:00:00Z'
    render(
      <TrendChart
        result={{
          status: 'partial',
          source: 'Azure Monitor Metrics',
          queried_at: new Date().toISOString(),
          start: '2026-12-08T09:00:00Z',
          end: timestamp,
          expected_clusters: 2,
          clusters: [{
            cluster_id: '/clusters/one',
            cluster_name: 'cluster-one',
            points: [{
              timestamp,
              used_bytes: 100,
              total_bytes: 200,
              used_percent: 50,
            }],
          }],
          points: [{
            timestamp,
            used_bytes: null,
            total_bytes: null,
            used_percent: null,
            available_clusters: 1,
            expected_clusters: 2,
          }],
          warnings: ['Measurements are missing or not time-aligned across clusters'],
          reason: 'No aligned storage measurements were found in this time range',
        }}
        loading={false}
        error={undefined}
        intervalMinutes={5}
        onRetry={() => undefined}
        onPoint={() => undefined}
      />,
    )

    expect(screen.getByRole('img', { name: 'Storage capacity and used bytes over time' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /Open storage view at/ })).toBeInTheDocument()
    expect(screen.queryByText('No aligned storage measurements were found in this time range')).not.toBeInTheDocument()
  })

  it('renders Azure Local VM inventory with cluster context and navigation', () => {
    const onOpenRoute = vi.fn()
    render(
      <VirtualMachinesOverview
        clusters={[{
          id: '/subscriptions/test/clusters/cluster-a',
          name: 'Cluster A',
          vm_inventory_status: 'available',
          vm_inventory_checked_at: '2026-12-08T10:00:00Z',
          virtual_machines: [{
            id: '/subscriptions/test/resourceGroups/vms/providers/Microsoft.HybridCompute/machines/vm-01',
            name: 'vm-01',
            resource_group: 'vm-workloads',
            location: 'westeurope',
            provisioning_state: 'Succeeded',
          }],
        }]}
        totalVms={1}
        runningVms={null}
        stoppedVms={null}
        intervalMinutes={5}
        onOpenRoute={onOpenRoute}
      />,
    )

    expect(screen.getByText('vm-01')).toBeInTheDocument()
    expect(screen.getByText('Cluster A')).toBeInTheDocument()
    expect(screen.getByText('vm-workloads')).toBeInTheDocument()
    expect(screen.getByText('Succeeded')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Open vm-01 details' }))
    expect(onOpenRoute).toHaveBeenCalledWith(
      expect.stringContaining('&vm_id=%2Fsubscriptions%2Ftest%2FresourceGroups%2Fvms'),
    )
    expect(onOpenRoute.mock.calls[0]?.[0]).toContain('&source=inventory')
  })

  it('warns when VM inventory collection fails while retaining previous results', () => {
    render(
      <VirtualMachinesOverview
        clusters={[{
          id: '/subscriptions/test/clusters/cluster-a',
          name: 'Cluster A',
          vm_inventory_status: 'collection_failed',
          virtual_machines: [{
            id: '/subscriptions/test/resourceGroups/vms/providers/Microsoft.HybridCompute/machines/vm-01',
            name: 'vm-01',
            resource_group: 'vm-workloads',
            location: 'westeurope',
            provisioning_state: 'Succeeded',
          }],
        }]}
        totalVms={1}
        runningVms={null}
        stoppedVms={null}
        intervalMinutes={5}
        onOpenRoute={() => undefined}
      />,
    )

    expect(screen.getByText(/VM inventory collection failed for 1 accessible cluster/)).toBeInTheDocument()
    expect(screen.getByText('vm-01')).toBeInTheDocument()
  })

  it('shows a real storage-history error with a working retry action', () => {
    const onRetry = vi.fn()
    const error = Object.assign(new Error('Storage API unavailable'), { correlationId: 'storage-correlation-id' })
    render(
      <TrendChart
        result={undefined}
        loading={false}
        error={error}
        intervalMinutes={5}
        onRetry={onRetry}
        onPoint={() => undefined}
      />,
    )
    expect(screen.getByText(/Storage API unavailable/)).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }))
    expect(onRetry).toHaveBeenCalledOnce()
  })

  it('saves API-backed storage thresholds from the admin form', async () => {
    const settings = {
      storage_warning_percent: 75,
      storage_critical_percent: 85,
      updated_at: null,
      updated_by: null,
    }
    const onSave = vi.fn().mockResolvedValue({
      ...settings,
      storage_warning_percent: 78,
      storage_critical_percent: 91,
    })
    render(
      <MonitoringSettingsForm
        query={{ data: settings, error: undefined, isError: false, isLoading: false }}
        onRetry={() => undefined}
        onSave={onSave}
      />,
    )
    fireEvent.change(screen.getByLabelText('Storage warning threshold percent'), { target: { value: '78' } })
    fireEvent.change(screen.getByLabelText('Storage critical threshold percent'), { target: { value: '91' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save thresholds' }))

    await waitFor(() => {
      expect(onSave).toHaveBeenCalledWith({
        storage_warning_percent: 78,
        storage_critical_percent: 91,
      })
    })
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
      connectivity_status: 'Disconnected',
      live_status_collection_status: 'available',
      live_status_checked_at: '2026-12-08T12:00:00Z',
      node_count: null,
      vm_count: 5,
      running_vm_count: 2,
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
    render(
      <ClusterTile
        cluster={cluster}
        storageThresholds={{ storage_warning_percent: 75, storage_critical_percent: 85 }}
        collectionIntervalMinutes={5}
        updateCollectionIntervalMinutes={360}
        staleLimitMs={600_000}
        onSelect={onSelect}
        onOpenRoute={onOpenRoute}
      />,
    )
    fireEvent.click(screen.getByRole('button', { name: /Open cluster OPS_TEST_ONLY_CLUSTER_87934/ }))
    expect(onSelect).toHaveBeenCalledOnce()
    fireEvent.click(screen.getByRole('button', { name: /Status unknown/ }))
    expect(onOpenRoute).toHaveBeenCalledWith(expect.stringContaining('tab=updates'))
    expect(screen.getByLabelText('Azure connectivity: Disconnected')).toBeInTheDocument()
    expect(screen.getByText('2 running')).toBeInTheDocument()
    expect(screen.getByText('5', { selector: 'strong' })).toBeInTheDocument()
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

  it('shows update API state, missing values, freshness, and working cluster links', () => {
    const onOpenRoute = vi.fn()
    render(
      <UpdatesOverview
        clusters={[{
          id: '/subscriptions/test/resourceGroups/rg/providers/Microsoft.AzureStackHCI/clusters/cluster-a',
          name: 'cluster-a',
          subscription_id: 'test',
          resource_group: 'rg',
          location: 'westeurope',
          health_status: 'unknown',
          node_count: null,
          vm_count: null,
          total_storage_bytes: null,
          used_storage_bytes: null,
          active_errors: null,
          active_warnings: null,
          current_version: null,
          update_status: 'unavailable',
          last_successful_update_at: null,
          last_collected_at: null,
          latest_metrics: {},
          update_last_checked_at: null,
          updates_collected_at: null,
          update_collection_status: 'permission_denied',
          update_collection_error: 'PermissionDenied',
          updates: [],
          update_runs: [],
        }]}
        intervalMinutes={360}
        onOpenRoute={onOpenRoute}
        isPlatformAdmin={false}
        applicationUpdateQuery={{ data: undefined, error: undefined, isError: false, isLoading: false }}
        onApplicationUpdateRetry={vi.fn()}
        onStartApplicationUpdate={vi.fn()}
        startingApplicationUpdate={false}
        applicationUpdateError={undefined}
      />,
    )

    expect(screen.getByText('No rights: the collector cannot read Azure Local update resources.')).toBeInTheDocument()
    expect(screen.getAllByText('—').length).toBeGreaterThan(0)
    expect(screen.getByText(/Source: Azure Local Updates API/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /Status unknown/ })).toHaveAttribute(
      'title',
      'No rights: the collector cannot read Azure Local update resources.',
    )
    fireEvent.click(screen.getByRole('button', { name: /View update packages and run history/ }))
    expect(onOpenRoute).toHaveBeenCalledWith(expect.stringContaining('?tab=updates'))
  })

  it('shows the application update action on the Updates page for Platform Admins', () => {
    const onStartApplicationUpdate = vi.fn()
    render(
      <UpdatesOverview
        clusters={[]}
        intervalMinutes={360}
        onOpenRoute={vi.fn()}
        isPlatformAdmin
        applicationUpdateQuery={{
          data: {
            current_version: '0.6.1',
            latest_version: '0.6.2',
            release_url: 'https://github.com/GetToThe-Cloud/azure-local-dashboard/releases/tag/0.6.2',
            release_published_at: '2026-12-10T08:00:00Z',
            checked_at: '2026-12-10T08:10:00Z',
            last_successful_check_at: '2026-12-10T08:10:00Z',
            check_status: 'available',
            update_available: true,
            update_job_configured: true,
            execution: {},
          },
          error: undefined,
          isError: false,
          isLoading: false,
        }}
        onApplicationUpdateRetry={vi.fn()}
        onStartApplicationUpdate={onStartApplicationUpdate}
        startingApplicationUpdate={false}
        applicationUpdateError={undefined}
      />,
    )

    fireEvent.click(screen.getByRole('button', { name: 'Start update to 0.6.2' }))
    expect(onStartApplicationUpdate).toHaveBeenCalledOnce()
  })

  it('renders loading skeletons without presenting placeholder metric values', () => {
    const { container } = render(<LoadingKpis />)
    expect(container.querySelectorAll('.kpi-skeletons > div')).toHaveLength(6)
    expect(container.textContent).toBe('')
  })
})
