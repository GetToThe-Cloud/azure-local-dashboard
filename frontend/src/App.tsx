import { useCallback, useEffect, useMemo, useState } from 'react'
import type { FormEvent, ReactNode } from 'react'
import {
  Activity,
  AlertTriangle,
  ArrowLeft,
  CheckCircle2,
  ChevronRight,
  CircleHelp,
  Cpu,
  HardDrive,
  LogOut,
  Moon,
  Network,
  RefreshCw,
  Server,
  Sun,
  TriangleAlert,
} from 'lucide-react'
import {
  CartesianGrid,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts'
import { Tabs, TabsContent, TabsList, TabsTrigger } from './components/ui/tabs'
import './App.css'

type Role = 'Platform Admin' | 'Operations Admin' | 'Operator' | 'Viewer'

type User = {
  id: string
  display_name: string
  role: Role
  cluster_permissions: string[]
}

type MetricValue = {
  value: number
  unit: string
  timestamp: string
  aggregation?: string
}

type MetricSeries = MetricValue & {
  metric_name: string
  dimensions_json: string
}

type NodeSnapshot = {
  name: string
  health_status: string
  status_codes: number[]
  cpu_usage_percent: number | null
  total_memory_bytes: number | null
  used_memory_bytes: number | null
  uptime_seconds: number | null
  logical_processors: number | null
  os_version: string | null
}

type VolumeSnapshot = {
  id: string
  name: string
  path: string | null
  health_status: string
  total_bytes: number | null
  used_bytes: number | null
  iops: number | null
  throughput_bytes_per_second: number | null
  average_latency_seconds: number | null
}

type VmStates = Record<string, number>

type InsightsMetrics = {
  cpu_usage_percent: number | null
  used_memory_bytes: number | null
}

type Cluster = {
  id: string
  name: string
  subscription_id: string | null
  resource_group: string | null
  location: string | null
  health_status: 'healthy' | 'warning' | 'critical' | 'unknown' | string
  node_count: number | null
  vm_count: number | null
  running_vm_count?: number | null
  stopped_vm_count?: number | null
  total_storage_bytes: number | null
  used_storage_bytes: number | null
  active_errors: number | null
  active_warnings: number | null
  current_version: string | null
  update_status: string
  last_successful_update_at: string | null
  last_collected_at: string | null
  latest_metrics: Record<string, MetricValue>
  latest_metric_series?: MetricSeries[]
  insights_status?: 'available' | 'no_data' | 'unconfigured' | 'collection_failed' | string
  insights_reported_at?: string | null
  insights_event_timestamps?: Record<string, string>
  nodes?: NodeSnapshot[]
  volumes?: VolumeSnapshot[]
  vm_states?: VmStates | null
  insights_metrics?: InsightsMetrics | null
}

type DashboardData = {
  generated_at: string | null
  last_successful_collection: string | null
  collection_failures: { cluster_id: string; error: string }[]
  total_clusters: number
  health_counts: Record<string, number>
  stale_clusters: number
  total_vms: number | null
  running_vms: number | null
  stopped_vms: number | null
  total_storage_bytes: number | null
  used_storage_bytes: number | null
  clusters: Cluster[]
}

type HistoryRecord = {
  timestamp: string
  cluster_id: string
  metric_name: string
  unit: string
  aggregation: string
  value: number
  dimensions_json: string
}

type ApiError = Error & { status?: number }

const EMPTY_DASHBOARD: DashboardData = {
  generated_at: null,
  last_successful_collection: null,
  collection_failures: [],
  total_clusters: 0,
  health_counts: { healthy: 0, warning: 0, critical: 0, unknown: 0 },
  stale_clusters: 0,
  total_vms: null,
  running_vms: null,
  stopped_vms: null,
  total_storage_bytes: null,
  used_storage_bytes: null,
  clusters: [],
}

async function api<T>(path: string, init?: RequestInit): Promise<T> {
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
  const response = await fetch(path, {
    ...init,
    headers,
    credentials: 'same-origin',
  })
  const payload = (await response.json().catch(() => ({}))) as {
    detail?: string
  } & T
  if (!response.ok) {
    const error = new Error(payload.detail || `Request failed (${response.status})`) as ApiError
    error.status = response.status
    throw error
  }
  return payload
}

function App() {
  const [user, setUser] = useState<User | null>(null)
  const [bootstrapAvailable, setBootstrapAvailable] = useState(false)
  const [dashboard, setDashboard] = useState<DashboardData>(EMPTY_DASHBOARD)
  const [selectedCluster, setSelectedCluster] = useState<Cluster | null>(null)
  const [history, setHistory] = useState<HistoryRecord[]>([])
  const [historyUnavailable, setHistoryUnavailable] = useState(false)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [darkMode, setDarkMode] = useState(() => {
    const stored = localStorage.getItem('ops-theme')
    return stored ? stored === 'dark' : window.matchMedia('(prefers-color-scheme: dark)').matches
  })
  const [filters, setFilters] = useState({ subscription: '', resourceGroup: '', health: '' })

  useEffect(() => {
    document.documentElement.dataset.theme = darkMode ? 'dark' : 'light'
    localStorage.setItem('ops-theme', darkMode ? 'dark' : 'light')
  }, [darkMode])

  const refreshSession = useCallback(async () => {
    try {
      await api('/api/auth/csrf')
      const state = await api<{ bootstrap_available: boolean }>('/api/auth/status')
      setBootstrapAvailable(state.bootstrap_available)
      try {
        const session = await api<{ user: User }>('/api/auth/session')
        setUser(session.user)
      } catch (sessionError) {
        if ((sessionError as ApiError).status !== 401) throw sessionError
        setUser(null)
      }
    } catch (sessionError) {
      setError((sessionError as Error).message)
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    void refreshSession()
  }, [refreshSession])

  useEffect(() => {
    if (!user) return
    let active = true
    const query = new URLSearchParams()
    if (filters.subscription) query.set('subscription', filters.subscription)
    if (filters.resourceGroup) query.set('resource_group', filters.resourceGroup)
    if (filters.health) query.set('health', filters.health)
    api<DashboardData>(`/api/dashboard?${query.toString()}`)
      .then((data) => {
        if (active) {
          setDashboard(data)
          setError('')
          setSelectedCluster((current) =>
            current && !data.clusters.some((item) => item.id === current.id) ? null : current,
          )
        }
      })
      .catch((requestError) => {
        if (active) {
          setError((requestError as Error).message)
          if ((requestError as ApiError).status === 401) setUser(null)
        }
      })
      .finally(() => {
        if (active) setLoading(false)
      })
    return () => {
      active = false
    }
  }, [filters, user])

  const selectCluster = useCallback((cluster: Cluster | null) => {
    setSelectedCluster(cluster)
    setHistory([])
    setHistoryUnavailable(false)
  }, [])

  useEffect(() => {
    if (!selectedCluster) return
    let active = true
    const end = new Date()
    const start = new Date(end.getTime() - 24 * 60 * 60 * 1000)
    const query = new URLSearchParams({
      cluster_id: selectedCluster.id,
      start: start.toISOString(),
      end: end.toISOString(),
    })
    api<{ records: HistoryRecord[] }>(`/api/history?${query.toString()}`)
      .then((data) => {
        if (active) setHistory(data.records)
      })
      .catch(() => {
        if (active) setHistoryUnavailable(true)
      })
    return () => {
      active = false
    }
  }, [selectedCluster])

  const subscriptions = useMemo(
    () => unique(dashboard.clusters.map((cluster) => cluster.subscription_id)),
    [dashboard.clusters],
  )
  const resourceGroups = useMemo(
    () => unique(dashboard.clusters.map((cluster) => cluster.resource_group)),
    [dashboard.clusters],
  )

  async function handleLogin(email: string, password: string) {
    setLoading(true)
    try {
      const result = await api<{ user: User }>('/api/auth/login', {
        method: 'POST',
        body: JSON.stringify({ email, password }),
      })
      setUser(result.user)
      setError('')
    } catch (loginError) {
      setLoading(false)
      throw loginError
    }
  }

  async function handleBootstrap(
    email: string,
    displayName: string,
    password: string,
    token: string,
  ) {
    setLoading(true)
    try {
      const result = await api<{ user: User }>('/api/auth/bootstrap', {
        method: 'POST',
        body: JSON.stringify({
          email,
          display_name: displayName,
          password,
          bootstrap_token: token,
        }),
      })
      setUser(result.user)
      setBootstrapAvailable(false)
    } catch (bootstrapError) {
      setLoading(false)
      throw bootstrapError
    }
  }

  async function handleLogout() {
    try {
      await api('/api/auth/logout', { method: 'POST' })
    } finally {
      setUser(null)
      setSelectedCluster(null)
      setDashboard(EMPTY_DASHBOARD)
    }
  }

  if (loading && !user) return <LoadingScreen />
  if (!user) {
    return (
      <AuthScreen
        bootstrapAvailable={bootstrapAvailable}
        onLogin={handleLogin}
        onBootstrap={handleBootstrap}
        error={error}
      />
    )
  }

  return (
    <div className="app-shell">
      <header className="topbar">
        <button className="brand" onClick={() => selectCluster(null)} aria-label="Dashboard home">
          <span className="brand-mark"><Activity size={19} strokeWidth={2.5} /></span>
          <span className="brand-name">Local<span>Ops</span></span>
          <span className="brand-divider" />
          <span className="brand-section">Operations monitor</span>
        </button>
        <div className="topbar-actions">
          <span className="role-label">{user.role}</span>
          <button
            className="icon-button"
            title={darkMode ? 'Switch to light mode' : 'Switch to dark mode'}
            aria-label={darkMode ? 'Switch to light mode' : 'Switch to dark mode'}
            onClick={() => setDarkMode((value) => !value)}
          >
            {darkMode ? <Sun size={17} /> : <Moon size={17} />}
          </button>
          <div className="user-avatar" title={user.display_name}>
            {user.display_name.trim().charAt(0).toUpperCase()}
          </div>
          <button className="icon-button" title="Sign out" aria-label="Sign out" onClick={handleLogout}>
            <LogOut size={17} />
          </button>
        </div>
      </header>

      <main className="page-content">
        {error && <div className="error-banner" role="alert">{error}</div>}
        {selectedCluster ? (
          <ClusterDetail
            cluster={selectedCluster}
            history={history}
            historyUnavailable={historyUnavailable}
            onBack={() => selectCluster(null)}
          />
        ) : (
          <Dashboard
            data={dashboard}
            loading={loading}
            filters={filters}
            subscriptions={subscriptions}
            resourceGroups={resourceGroups}
            onFilterChange={(field, value) =>
              {
                setLoading(true)
                setFilters((current) => ({ ...current, [field]: value }))
              }
            }
            onSelectCluster={selectCluster}
            onRefresh={() => {
              setLoading(true)
              setFilters((current) => ({ ...current }))
            }}
          />
        )}
      </main>
      <footer className="footer">
        <span>Azure Local Operations Monitor</span>
        <span className="footer-separator">·</span>
        <span>v{__APP_VERSION__}</span>
        <span className="footer-separator">·</span>
        <a href="/api/version" target="_blank" rel="noreferrer">Build information</a>
        <span className="footer-note">Monitoring runs independently of this dashboard.</span>
      </footer>
    </div>
  )
}

function Dashboard({
  data,
  loading,
  filters,
  subscriptions,
  resourceGroups,
  onFilterChange,
  onSelectCluster,
  onRefresh,
}: {
  data: DashboardData
  loading: boolean
  filters: { subscription: string; resourceGroup: string; health: string }
  subscriptions: string[]
  resourceGroups: string[]
  onFilterChange: (field: 'subscription' | 'resourceGroup' | 'health', value: string) => void
  onSelectCluster: (cluster: Cluster) => void
  onRefresh: () => void
}) {
  const storagePercent =
    data.total_storage_bytes && data.used_storage_bytes !== null
      ? Math.round((data.used_storage_bytes / data.total_storage_bytes) * 100)
      : null
  const vmCountsKnown = data.total_vms !== null

  return (
    <>
      <div className="page-heading">
        <div>
          <div className="eyebrow"><span className="eyebrow-dot" /> LIVE FLEET VIEW</div>
          <h1>Cluster overview</h1>
          <p className="page-subtitle">A clear view of health and capacity across your Azure Local fleet.</p>
        </div>
        <button className="button button-secondary refresh-button" onClick={onRefresh} disabled={loading}>
          <RefreshCw size={15} className={loading ? 'spin' : ''} />
          Refresh
        </button>
      </div>

      <section className="stat-grid" aria-label="Fleet summary">
        <StatCard label="Total clusters" value={data.total_clusters} icon={<Server size={17} />} accent="blue" />
        <StatCard
          label="Healthy"
          value={data.health_counts.healthy}
          detail={`${data.health_counts.warning} warning · ${data.health_counts.critical} critical`}
          icon={<CheckCircle2 size={17} />}
          accent="green"
        />
        <StatCard
          label="Virtual machines"
          value={formatOptional(data.total_vms)}
          detail={
            vmCountsKnown
              ? `${formatOptional(data.running_vms)} running · ${formatOptional(data.stopped_vms)} stopped`
              : 'Inventory not reported'
          }
          icon={<Cpu size={17} />}
          accent="violet"
        />
        <StatCard
          label="Storage used"
          value={storagePercent === null ? '—' : `${storagePercent}%`}
          detail={
            data.used_storage_bytes !== null && data.total_storage_bytes !== null
              ? `${formatBytes(data.used_storage_bytes)} of ${formatBytes(data.total_storage_bytes)}`
              : 'Capacity metrics unavailable'
          }
          icon={<HardDrive size={17} />}
          accent="amber"
        />
        <StatCard
          label="Stale monitoring"
          value={data.stale_clusters}
          detail={data.last_successful_collection ? `Last collection ${formatDate(data.last_successful_collection)}` : 'No successful collection'}
          icon={<TriangleAlert size={17} />}
          accent={data.stale_clusters > 0 ? 'red' : 'slate'}
        />
      </section>

      {data.collection_failures.length > 0 && (
        <div className="warning-banner">
          <AlertTriangle size={17} />
          <span>
            Collection reported {data.collection_failures.length} failure
            {data.collection_failures.length === 1 ? '' : 's'}. See the collector status for details.
          </span>
        </div>
      )}

      <section className="cluster-section">
        <div className="section-heading">
          <div>
            <h2>Clusters <span className="count-chip">{data.clusters.length}</span></h2>
            <p>Health and update availability are reported separately.</p>
          </div>
          <div className="filters" aria-label="Cluster filters">
            <select
              aria-label="Filter by subscription"
              value={filters.subscription}
              onChange={(event) => onFilterChange('subscription', event.target.value)}
            >
              <option value="">All subscriptions</option>
              {subscriptions.map((subscription) => <option key={subscription} value={subscription}>{subscription}</option>)}
            </select>
            <select
              aria-label="Filter by resource group"
              value={filters.resourceGroup}
              onChange={(event) => onFilterChange('resourceGroup', event.target.value)}
            >
              <option value="">All resource groups</option>
              {resourceGroups.map((resourceGroup) => <option key={resourceGroup} value={resourceGroup}>{resourceGroup}</option>)}
            </select>
            <select
              aria-label="Filter by health"
              value={filters.health}
              onChange={(event) => onFilterChange('health', event.target.value)}
            >
              <option value="">All health states</option>
              <option value="healthy">Healthy</option>
              <option value="warning">Warning</option>
              <option value="critical">Critical</option>
              <option value="unknown">Unknown</option>
              <option value="stale">Stale monitoring</option>
            </select>
          </div>
        </div>

        {loading && data.clusters.length === 0 ? (
          <LoadingCards />
        ) : data.clusters.length === 0 ? (
          <div className="empty-state">
            <div className="empty-icon"><Network size={22} /></div>
            <h3>No cluster data available</h3>
            <p>
              {data.total_clusters === 0
                ? 'No authorized Azure Local clusters have been collected yet. Confirm the collector subscription scope and Reader access.'
                : 'No clusters match these filters.'}
            </p>
          </div>
        ) : (
          <div className="cluster-grid">
            {data.clusters.map((cluster) => (
              <ClusterCard key={cluster.id} cluster={cluster} onClick={() => onSelectCluster(cluster)} />
            ))}
          </div>
        )}
      </section>
    </>
  )
}

function StatCard({
  label,
  value,
  detail,
  icon,
  accent,
}: {
  label: string
  value: string | number
  detail?: string
  icon: ReactNode
  accent: string
}) {
  return (
    <article className={`stat-card accent-${accent}`}>
      <div className="stat-top">
        <span>{label}</span>
        <span className="stat-icon">{icon}</span>
      </div>
      <strong>{value}</strong>
      <small>{detail || '\u00a0'}</small>
    </article>
  )
}

function ClusterCard({ cluster, onClick }: { cluster: Cluster; onClick: () => void }) {
  const cpu = cluster.insights_metrics?.cpu_usage_percent
    ?? cluster.latest_metrics['Percentage CPU']?.value
  const memory = cluster.insights_metrics?.used_memory_bytes
    ?? cluster.latest_metrics['Used Memory Bytes']?.value
  const monitorState = monitoringState(cluster.last_collected_at)

  return (
    <button className="cluster-card" onClick={onClick}>
      <div className="card-title-row">
        <div className="cluster-icon"><Server size={18} /></div>
        <div className="cluster-title">
          <strong>{cluster.name}</strong>
          <span>{cluster.resource_group || 'Resource group unavailable'}</span>
        </div>
        <ChevronRight className="card-chevron" size={18} />
      </div>
      <div className="badge-row">
        <StatusBadge status={cluster.health_status} />
        <span className={`monitor-badge monitor-${monitorState}`}>
          <span className="small-dot" /> {monitorState === 'stale' ? 'Stale monitoring' : 'Monitoring current'}
        </span>
        <span className="cluster-alert-count alert-critical">
          Critical alerts {formatOptional(cluster.active_errors)}
        </span>
        <span className="cluster-alert-count alert-warning">
          Warnings {formatOptional(cluster.active_warnings)}
        </span>
      </div>
      <div className="cluster-metrics">
        <MetricCell label="Nodes" value={formatOptional(cluster.node_count)} />
        <MetricCell label="VMs" value={formatOptional(cluster.vm_count)} />
        <MetricCell label="CPU" value={cpu === null || cpu === undefined ? '—' : `${cpu.toFixed(1)}%`} />
        <MetricCell label="Memory" value={memory === null || memory === undefined ? '—' : formatBytes(memory)} />
      </div>
      <div className="card-footer">
        <span className="update-status"><CircleHelp size={13} /> Update status unavailable</span>
        <span>{cluster.location || '—'}</span>
      </div>
    </button>
  )
}

function ClusterDetail({
  cluster,
  history,
  historyUnavailable,
  onBack,
}: {
  cluster: Cluster
  history: HistoryRecord[]
  historyUnavailable: boolean
  onBack: () => void
}) {
  const cpuHistory = buildCpuHistory(history)
  const latestMetricSeries = cluster.latest_metric_series ?? []
  const nodes = cluster.nodes ?? []
  const volumes = cluster.volumes ?? []
  const hasInsightsSnapshot = ['available', 'stale'].includes(cluster.insights_status ?? '')
    || (cluster.insights_status === 'collection_failed' && Boolean(cluster.insights_reported_at))
  const metricSeries: MetricSeries[] = latestMetricSeries.length
    ? latestMetricSeries
    : Object.entries(cluster.latest_metrics).map(([metric_name, metric]) => ({
        ...metric,
        metric_name,
        dimensions_json: '{}',
      }))

  return (
    <>
      <div className="breadcrumb">
        <button onClick={onBack}><ArrowLeft size={15} /> All clusters</button>
        <ChevronRight size={14} />
        <span>{cluster.name}</span>
      </div>
      <div className="detail-heading">
        <div>
          <div className="eyebrow">AZURE LOCAL CLUSTER</div>
          <h1>{cluster.name}</h1>
          <p className="page-subtitle">
            {cluster.resource_group || 'Resource group unavailable'} · {cluster.location || 'Location unavailable'}
          </p>
        </div>
        <div className="detail-statuses">
          <StatusBadge status={cluster.health_status} />
          <span className="update-pill"><CircleHelp size={14} /> Update data unavailable</span>
        </div>
      </div>

      <Tabs defaultValue="overview" className="detail-tabs">
        <TabsList aria-label="Cluster sections">
          <TabsTrigger value="overview">Overview</TabsTrigger>
          <TabsTrigger value="history">Metric history</TabsTrigger>
          <TabsTrigger value="inventory">Inventory</TabsTrigger>
          <TabsTrigger value="updates">Updates</TabsTrigger>
        </TabsList>
        <TabsContent value="overview">
          <div className="detail-grid">
            <DetailCard icon={<Activity size={17} />} label="Health" value={capitalize(cluster.health_status)} note={hasInsightsSnapshot ? 'Reported by Azure Local Insights events.' : 'No health state is inferred from resource presence.'} />
            <DetailCard icon={<Server size={17} />} label="Nodes" value={formatOptional(cluster.node_count)} note={hasInsightsSnapshot ? 'Reported by Azure Local Insights event 3000.' : 'Configure Azure Local Insights for node data.'} />
            <DetailCard icon={<Cpu size={17} />} label="Virtual machines" value={formatOptional(cluster.vm_count)} note={cluster.vm_states ? 'State totals from event 3003; per-VM inventory is not provided.' : 'Configure Azure Local Insights for VM state totals.'} />
            <DetailCard icon={<HardDrive size={17} />} label="Storage used" value={formatOptionalBytes(cluster.used_storage_bytes)} note={hasInsightsSnapshot ? 'Reported by Azure Local Insights cluster and volume events.' : 'Configure Azure Local Insights for capacity data.'} />
          </div>
          <div className="detail-panel">
            <div className="panel-title-row">
              <div><h2>Latest platform metric series</h2><p>Azure Monitor dimensions are kept separate; cluster values are not inferred from node or VM series.</p></div>
              <span className="timestamp-label">Collected {formatDate(cluster.last_collected_at)}</span>
            </div>
            {metricSeries.length === 0 ? (
              <div className="inline-empty"><CircleHelp size={17} /> No supported metric values were returned for this cluster.</div>
            ) : (
              <div className="metric-list">
                {metricSeries.map((metric) => (
                  <div className="metric-row" key={`${metric.metric_name}:${metric.dimensions_json}`}>
                    <span>{metric.metric_name}<small className="metric-dimensions">{dimensionsLabel(metric.dimensions_json)}</small></span>
                    <strong>{formatMetric(metric)}</strong>
                    <small>{metric.aggregation || 'Observed'} · {formatDate(metric.timestamp)}</small>
                  </div>
                ))}
              </div>
            )}
          </div>
        </TabsContent>
        <TabsContent value="history">
          <div className="detail-panel chart-panel">
            <div className="panel-title-row">
              <div><h2>CPU series by dimension</h2><p>Each line preserves its Azure Monitor dimension and aggregation for the previous 24 hours.</p></div>
              <span className="range-chip">24 hours</span>
            </div>
            {historyUnavailable ? (
              <div className="inline-empty"><CircleHelp size={17} /> Historical storage is not configured or could not be queried.</div>
            ) : cpuHistory.data.length === 0 ? (
              <div className="chart-empty"><Activity size={21} /><span>No CPU history is available for this period.</span></div>
            ) : (
              <div className="chart-wrap">
                <ResponsiveContainer width="100%" height="100%">
                  <LineChart data={cpuHistory.data}>
                    <CartesianGrid strokeDasharray="3 5" vertical={false} stroke="var(--chart-grid)" />
                    <XAxis dataKey="time" tickLine={false} axisLine={false} tick={{ fill: 'var(--muted)', fontSize: 11 }} />
                    <YAxis domain={[0, 100]} tickLine={false} axisLine={false} tick={{ fill: 'var(--muted)', fontSize: 11 }} tickFormatter={(value: number) => `${value}%`} />
                    <Tooltip
                      contentStyle={{ background: 'var(--surface)', border: '1px solid var(--border)', borderRadius: 9, color: 'var(--text)' }}
                      labelStyle={{ color: 'var(--muted)' }}
                      formatter={(value, name) => [`${Number(value).toFixed(2)}%`, String(name)]}
                    />
                    {cpuHistory.series.map((series, index) => (
                      <Line
                        key={series.key}
                        type="monotone"
                        dataKey={series.key}
                        name={series.label}
                        stroke={CHART_COLORS[index % CHART_COLORS.length]}
                        strokeWidth={2}
                        dot={false}
                        activeDot={{ r: 4 }}
                      />
                    ))}
                  </LineChart>
                </ResponsiveContainer>
                <div className="chart-legend">
                  {cpuHistory.series.map((series, index) => (
                    <span key={series.key}>
                      <i style={{ backgroundColor: CHART_COLORS[index % CHART_COLORS.length] }} />
                      {series.label}
                    </span>
                  ))}
                </div>
              </div>
            )}
          </div>
        </TabsContent>
        <TabsContent value="inventory">
          {!hasInsightsSnapshot ? (
            <div className="detail-panel unavailable-panel">
              <div className="unavailable-icon"><Network size={19} /></div>
              <h2>Azure Local Insights data is unavailable</h2>
              <p>
                {cluster.insights_status === 'collection_failed'
                  ? 'The configured Log Analytics query failed. No previous Insights snapshot is available.'
                  : cluster.insights_status === 'no_data'
                    ? 'No supported Insights events were returned in the last two hours. Check the cluster Insights and data collection rule configuration.'
                    : 'Configure an Insights-enabled Log Analytics workspace to collect node, VM-state, and volume snapshots.'}
              </p>
            </div>
          ) : (
            <div className="inventory-panels">
              {cluster.insights_status === 'stale' && (
                <div className="inline-empty">
                  Insights data is stale; health is shown as unknown. Last event: {formatDate(cluster.insights_reported_at ?? null)}.
                </div>
              )}
              {cluster.insights_status === 'collection_failed' && (
                <div className="inline-empty">
                  The latest Log Analytics query failed. Showing the last received snapshot; aggregate health and totals are unknown. Last event: {formatDate(cluster.insights_reported_at ?? null)}.
                </div>
              )}
              <div className="detail-panel">
                <div className="panel-title-row">
                  <div><h2>Nodes</h2><p>Latest server snapshot from event 3000.</p></div>
                  <span className="timestamp-label">Reported {snapshotTimestampLabel(cluster.insights_event_timestamps?.['3000'])}</span>
                </div>
                {nodes.length === 0 ? (
                  <div className="inline-empty">No node records were present in the latest snapshot.</div>
                ) : (
                  <div className="inventory-table">
                    <div className="inventory-row inventory-heading"><span>Node</span><span>Health</span><span>CPU</span><span>Memory</span><span>Uptime</span></div>
                    {nodes.map((node) => (
                      <div className="inventory-row" key={node.name}>
                        <span><strong>{node.name}</strong><small>{node.os_version || 'OS version unavailable'}</small></span>
                        <StatusBadge status={freshHealthStatus(cluster.insights_event_timestamps?.['3000'], node.health_status)} />
                        <span>{node.cpu_usage_percent === null ? '—' : `${node.cpu_usage_percent}%`}</span>
                        <span>{formatOptionalBytes(node.used_memory_bytes)} / {formatOptionalBytes(node.total_memory_bytes)}</span>
                        <span>{formatUptime(node.uptime_seconds)}</span>
                      </div>
                    ))}
                  </div>
                )}
              </div>
              <div className="detail-panel">
                <div className="panel-title-row"><div><h2>Virtual machine states</h2><p>Aggregate state counts from event 3003; individual VMs are not identified by this event.</p><p>Reported {snapshotTimestampLabel(cluster.insights_event_timestamps?.['3003'])}</p></div></div>
                {cluster.vm_states ? (
                  <div className="state-counts">
                    {Object.entries(cluster.vm_states).map(([state, count]) => (
                      <MetricCell key={state} label={capitalize(state)} value={formatOptional(count)} />
                    ))}
                  </div>
                ) : <div className="inline-empty">No VM state totals were present in the latest snapshot.</div>}
              </div>
              <div className="detail-panel">
                <div className="panel-title-row">
                  <div><h2>Volumes</h2><p>Latest storage snapshot from event 3002. Reported {snapshotTimestampLabel(cluster.insights_event_timestamps?.['3002'])}</p></div>
                </div>
                {volumes.length === 0 ? (
                  <div className="inline-empty">No volume records were present in the latest snapshot.</div>
                ) : (
                  <div className="inventory-table volume-table">
                    <div className="inventory-row inventory-heading"><span>Volume</span><span>Health</span><span>Used / total</span><span>IOPS</span><span>Throughput</span><span>Average latency</span></div>
                    {volumes.map((volume) => (
                      <div className="inventory-row" key={volume.id}>
                        <span><strong>{volume.name}</strong><small>{volume.path || 'Path unavailable'}</small></span>
                        <StatusBadge status={freshHealthStatus(cluster.insights_event_timestamps?.['3002'], volume.health_status)} />
                        <span>{formatOptionalBytes(volume.used_bytes)} / {formatOptionalBytes(volume.total_bytes)}</span>
                        <span>{volume.iops === null ? '—' : formatOptional(volume.iops)}</span>
                        <span>{volume.throughput_bytes_per_second === null ? '—' : `${formatOptional(volume.throughput_bytes_per_second)} B/s`}</span>
                        <span>{volume.average_latency_seconds === null ? '—' : `${(volume.average_latency_seconds * 1000).toFixed(2)} ms`}</span>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </div>
          )}
        </TabsContent>
        <TabsContent value="updates">
          <div className="detail-panel unavailable-panel">
            <div className="unavailable-icon"><CircleHelp size={19} /></div>
            <h2>Update details are not available</h2>
            <p>
              Update availability, installation history, and progress are not inferred from the
              cluster resource. This monitor is read-only and never initiates update operations.
            </p>
          </div>
        </TabsContent>
      </Tabs>
    </>
  )
}

function DetailCard({
  icon,
  label,
  value,
  note,
}: {
  icon: ReactNode
  label: string
  value: string
  note: string
}) {
  return (
    <article className="detail-card">
      <div className="detail-card-heading"><span>{icon}</span><small>{label}</small></div>
      <strong>{value}</strong>
      <p>{note}</p>
    </article>
  )
}

function MetricCell({ label, value }: { label: string; value: string }) {
  return <div><span>{label}</span><strong>{value}</strong></div>
}

function StatusBadge({ status }: { status: string }) {
  const normalized = ['healthy', 'warning', 'critical'].includes(status.toLowerCase())
    ? status.toLowerCase()
    : 'unknown'
  const Icon = normalized === 'healthy' ? CheckCircle2 : normalized === 'warning' || normalized === 'critical' ? TriangleAlert : CircleHelp
  return <span className={`health-badge health-${normalized}`}><Icon size={13} /> {capitalize(normalized)}</span>
}

function AuthScreen({
  bootstrapAvailable,
  onLogin,
  onBootstrap,
  error,
}: {
  bootstrapAvailable: boolean
  onLogin: (email: string, password: string) => Promise<void>
  onBootstrap: (email: string, displayName: string, password: string, token: string) => Promise<void>
  error: string
}) {
  const [busy, setBusy] = useState(false)
  const [formError, setFormError] = useState('')
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [displayName, setDisplayName] = useState('')
  const [bootstrapToken, setBootstrapToken] = useState('')

  async function submit(event: FormEvent) {
    event.preventDefault()
    setBusy(true)
    setFormError('')
    try {
      if (bootstrapAvailable) {
        await onBootstrap(email, displayName, password, bootstrapToken)
      } else {
        await onLogin(email, password)
      }
    } catch (submitError) {
      setFormError((submitError as Error).message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="auth-page">
      <div className="auth-brand"><span className="brand-mark"><Activity size={19} /></span><span className="brand-name">Local<span>Ops</span></span></div>
      <div className="auth-card">
        <div className="auth-icon"><Server size={20} /></div>
        <div className="eyebrow">{bootstrapAvailable ? 'INITIAL SETUP' : 'SECURE WORKSPACE'}</div>
        <h1>{bootstrapAvailable ? 'Create administrator' : 'Welcome back'}</h1>
        <p>{bootstrapAvailable ? 'Use the one-time bootstrap token provided by your deployment administrator.' : 'Sign in to view the clusters assigned to your account.'}</p>
        <form onSubmit={submit}>
          {bootstrapAvailable && (
            <>
              <label>
                Administrator name
                <input value={displayName} onChange={(event) => setDisplayName(event.target.value)} required autoComplete="name" />
              </label>
              <label>
                One-time bootstrap token
                <input value={bootstrapToken} onChange={(event) => setBootstrapToken(event.target.value)} required autoComplete="off" />
              </label>
            </>
          )}
          <label>
            Email
            <input type="email" value={email} onChange={(event) => setEmail(event.target.value)} required autoComplete="username" />
          </label>
          <label>
            Password
            <input type="password" value={password} onChange={(event) => setPassword(event.target.value)} required minLength={bootstrapAvailable ? 12 : 1} autoComplete={bootstrapAvailable ? 'new-password' : 'current-password'} />
          </label>
          {(formError || error) && <div className="form-error" role="alert">{formError || error}</div>}
          <button className="button button-primary auth-submit" type="submit" disabled={busy}>
            {busy ? 'Please wait…' : bootstrapAvailable ? 'Create administrator' : 'Sign in'}
          </button>
        </form>
        <div className="auth-security"><span className="security-dot" /> Protected by secure, HTTP-only sessions</div>
      </div>
      <p className="auth-footer">Azure Local Operations Monitor · Authorized access only</p>
    </div>
  )
}

function LoadingScreen() {
  return (
    <div className="loading-screen">
      <span className="brand-mark"><Activity size={19} /></span>
      <div className="loading-line" />
    </div>
  )
}

function LoadingCards() {
  return <div className="cluster-grid">{[1, 2, 3].map((item) => <div className="cluster-skeleton" key={item} />)}</div>
}

const CHART_COLORS = ['#2f81f7', '#3fb950', '#d29922', '#a371f7', '#f85149', '#39c5cf']
const INSIGHTS_FRESHNESS_MS = 90 * 60 * 1000

function dimensionsLabel(raw: string) {
  try {
    const dimensions = JSON.parse(raw) as Record<string, unknown>
    const entries = Object.entries(dimensions)
    return entries.length
      ? entries.map(([name, value]) => `${name}: ${String(value)}`).join(' · ')
      : 'Cluster-level'
  } catch {
    return 'Dimensions unavailable'
  }
}

function buildCpuHistory(history: HistoryRecord[]) {
  const seriesByDimensions = new Map<string, { key: string; label: string }>()
  const dataByTimestamp = new Map<string, Record<string, string | number>>()
  for (const record of history) {
    if (
      record.metric_name !== 'Percentage CPU'
      || !['Average', 'Maximum'].includes(record.aggregation)
    ) continue
    const dimensions = record.dimensions_json || '{}'
    const seriesId = `${dimensions}\u001f${record.aggregation}`
    let series = seriesByDimensions.get(seriesId)
    if (!series) {
      series = {
        key: `series_${seriesByDimensions.size}`,
        label: `${dimensionsLabel(dimensions)} · ${record.aggregation}`,
      }
      seriesByDimensions.set(seriesId, series)
    }
    let point = dataByTimestamp.get(record.timestamp)
    if (!point) {
      point = {
        time: new Date(record.timestamp).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }),
      }
      dataByTimestamp.set(record.timestamp, point)
    }
    point[series.key] = record.value
  }
  return {
    series: [...seriesByDimensions.values()],
    data: [...dataByTimestamp.entries()]
      .sort(([left], [right]) => left.localeCompare(right))
      .map(([, point]) => point),
  }
}

function formatUptime(value: number | null) {
  if (value === null) return '—'
  const days = Math.floor(value / 86400)
  const hours = Math.floor((value % 86400) / 3600)
  return days ? `${days}d ${hours}h` : `${hours}h`
}

function snapshotTimestampLabel(value: string | undefined) {
  if (!value) return 'Not reported'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return 'Not reported'
  return `${formatDate(value)}${snapshotIsStale(value) ? ' · stale' : ''}`
}

function freshHealthStatus(timestamp: string | undefined, status: string) {
  return snapshotIsStale(timestamp) ? 'unknown' : status
}

function snapshotIsStale(timestamp: string | undefined) {
  const timestampMs = timestamp ? Date.parse(timestamp) : Number.NaN
  return !Number.isFinite(timestampMs) || Date.now() - timestampMs > INSIGHTS_FRESHNESS_MS
}

function unique(values: (string | null)[]) {
  return [...new Set(values.filter((value): value is string => Boolean(value)))].sort()
}

function monitoringState(lastCollectedAt: string | null) {
  if (!lastCollectedAt) return 'stale'
  return Date.now() - new Date(lastCollectedAt).getTime() > 15 * 60 * 1000 ? 'stale' : 'current'
}

function formatOptional(value: number | null | undefined) {
  return value === null || value === undefined ? '—' : new Intl.NumberFormat().format(value)
}

function formatOptionalBytes(value: number | null | undefined) {
  return value === null || value === undefined ? '—' : formatBytes(value)
}

function formatBytes(value: number) {
  if (!Number.isFinite(value)) return '—'
  if (value === 0) return '0 B'
  const units = ['B', 'KB', 'MB', 'GB', 'TB', 'PB']
  const index = Math.min(Math.floor(Math.log(value) / Math.log(1024)), units.length - 1)
  return `${(value / 1024 ** index).toFixed(index === 0 ? 0 : 1)} ${units[index]}`
}

function formatMetric(metric: MetricValue) {
  return metric.unit === 'Percent'
    ? `${metric.value.toFixed(1)}%`
    : metric.unit === 'Bytes'
      ? formatBytes(metric.value)
      : `${new Intl.NumberFormat(undefined, { maximumFractionDigits: 2 }).format(metric.value)} ${metric.unit}`
}

function formatDate(value: string | null) {
  if (!value) return 'Not reported'
  const date = new Date(value)
  return Number.isNaN(date.getTime())
    ? 'Not reported'
    : date.toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' })
}

function capitalize(value: string) {
  return value.charAt(0).toUpperCase() + value.slice(1)
}

export default App
