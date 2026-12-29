import { Suspense, lazy, useCallback, useEffect, useMemo, useRef, useState, useSyncExternalStore } from 'react'
import type { FormEvent, ReactNode } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  Activity,
  AlertTriangle,
  ArrowLeft,
  Bell,
  BookOpen,
  Boxes,
  CheckCircle2,
  ChevronRight,
  CircleHelp,
  Clock3,
  Cpu,
  FileClock,
  HardDrive,
  LayoutDashboard,
  LogOut,
  Menu,
  Moon,
  Network,
  PackageCheck,
  Search,
  RefreshCw,
  Server,
  Settings,
  Sun,
  TriangleAlert,
  Users,
} from 'lucide-react'
import {
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  Legend,
  Line,
  LineChart,
  Pie,
  PieChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts'
import { Tabs, TabsContent, TabsList, TabsTrigger } from './components/ui/tabs'
import { api } from './api'
import type { ApiError } from './api'
import { NodeFailureScenarios, VmInventoryChanges, VmTopConsumers } from './ClusterAnalysis'
import { FavoriteClusterButton, PersonalDashboard } from './DashboardPreferences'
import { EntraSettingsPage, EntraSignInButton } from './Entra'
import { formatBytes, formatDate, formatNumber } from './formatting'
import { t } from './i18n'
import {
  buildMetricHistory,
  dimensionsLabel,
  historyMetricOptions,
  preferredMetricName,
} from './metricHistory'
import './App.css'

const DocumentationPage = lazy(() => import('./DocumentationPage'))
const STORAGE_CHART_COLORS = ['var(--accent)', 'var(--accent2)', 'var(--ok)', 'var(--violet)', 'var(--warn)']

type Role = 'Platform Admin' | 'Operations Admin' | 'Operator' | 'Viewer'

type User = {
  id: string
  display_name: string
  role: Role
  cluster_permissions: string[]
  identity_provider?: 'entra'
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
  used_percent: number | null
  iops: number | null
  throughput_bytes_per_second: number | null
  average_latency_seconds: number | null
}

type VmStates = Record<string, number>

type VirtualMachine = {
  id: string
  name: string
  resource_group: string | null
  location: string | null
  provisioning_state: string | null
  vm_size?: string | null
  cpu_count?: number | null
  memory_mb?: number | null
  image_id?: string | null
  image_name?: string | null
  os_type?: string | null
  data_disk_count?: number | null
}

type InsightsMetrics = {
  cpu_usage_percent: number | null
  used_memory_bytes: number | null
}

type UpdateRecord = {
  id: string | null
  name: string | null
  display_name: string | null
  version: string | null
  state: string | null
  installed_at: string | null
  health_state: string | null
  health_check_results: Record<string, unknown>[]
  package_type: string | null
  publisher: string | null
  availability_type: string | null
  release_link: string | null
  progress_percentage: number | null
}

type UpdateRun = {
  id: string | null
  name: string | null
  update_name: string
  time_started: string | null
  last_updated_at: string | null
  duration: string | null
  state: string | null
  progress: Record<string, unknown> | null
}

type Cluster = {
  id: string
  name: string
  subscription_id: string | null
  resource_group: string | null
  location: string | null
  health_status: 'healthy' | 'warning' | 'critical' | 'unknown' | string
  cluster_resource_status?: string | null
  connectivity_status?: string | null
  last_sync_timestamp?: string | null
  live_status_checked_at?: string | null
  live_status_collection_status?: string
  live_status_error?: string | null
  node_count: number | null
  vm_count: number | null
  running_vm_count?: number | null
  stopped_vm_count?: number | null
  total_storage_bytes: number | null
  used_storage_bytes: number | null
  storage_used_percent?: number | null
  active_errors: number | null
  active_warnings: number | null
  current_version: string | null
  available_version?: string | null
  update_status: string
  update_summary_state?: string | null
  update_last_checked_at?: string | null
  last_successful_update_at: string | null
  update_health_state?: string | null
  updates_collected_at?: string | null
  update_collection_attempted_at?: string | null
  update_collection_status?: string
  update_collection_error?: string | null
  updates?: UpdateRecord[]
  update_runs?: UpdateRun[]
  last_collected_at: string | null
  latest_metrics: Record<string, MetricValue>
  latest_metric_series?: MetricSeries[]
  insights_status?: 'available' | 'no_data' | 'unconfigured' | 'collection_failed' | string
  insights_reported_at?: string | null
  insights_event_timestamps?: Record<string, string>
  nodes?: NodeSnapshot[]
  volumes?: VolumeSnapshot[]
  vm_states?: VmStates | null
  virtual_machines?: VirtualMachine[]
  vm_inventory_status?: string
  vm_inventory_checked_at?: string | null
  insights_metrics?: InsightsMetrics | null
}

type DashboardData = {
  generated_at: string | null
  last_successful_collection: string | null
  collection_interval_minutes: number
  update_collection_interval_hours: number
  collection_failures: { cluster_id: string; error: string }[]
  total_clusters: number
  health_counts: Record<string, number>
  stale_clusters: number
  total_vms: number | null
  running_vms: number | null
  stopped_vms: number | null
  total_storage_bytes: number | null
  used_storage_bytes: number | null
  storage_used_percent: number | null
  metric_coverage: {
    expected_clusters: number
    vm_inventory_clusters: number
    vm_state_clusters: number
    storage_clusters: number
    event_clusters: number
  }
  storage_thresholds: StorageThresholds
  active_errors: number | null
  active_warnings: number | null
  updates_available: number | null
  average_uptime_seconds: number | null
  clusters: Cluster[]
}

type StorageThresholds = {
  storage_warning_percent: number
  storage_critical_percent: number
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

type MonitoringEvent = {
  id: string
  event_id: number
  severity: 'critical' | 'error' | 'warning'
  timestamp: string
  first_seen: string
  last_seen: string
  occurrence_count: number
  cluster_id: string
  cluster_name: string
  node: string | null
  message: string
  source: string | null
  resource_id: string
  raw_properties: Record<string, string | null>
}

type EventsResponse = {
  status: 'available' | 'empty' | 'unconfigured' | 'no_clusters' | 'partial' | string
  source: string
  queried_at: string | null
  start: string
  end: string
  events: MonitoringEvent[]
  warnings: string[]
  reason: string | null
  daily?: {
    status: 'available' | 'partial' | 'unavailable'
    points: { day: string; critical: number; error: number; warning: number }[]
  } | null
}

type MonitorAlert = {
  id: string
  name: string
  cluster_name: string
  target_resource_id: string
  severity: string
  condition: string
  fired_at: string
}

type StoragePoint = {
  timestamp: string
  used_bytes: number | null
  total_bytes: number | null
  used_percent: number | null
  available_clusters: number
  expected_clusters: number
}

type ClusterStorageSeries = {
  cluster_id: string
  cluster_name: string
  points: Omit<StoragePoint, 'available_clusters' | 'expected_clusters'>[]
}

type StorageHistory = {
  status: 'available' | 'empty' | 'no_clusters' | 'partial' | string
  source: string
  queried_at: string | null
  start: string
  end: string
  expected_clusters: number
  clusters: ClusterStorageSeries[]
  points: StoragePoint[]
  warnings: string[]
  reason: string | null
}

type VersionInfo = {
  version: string
  commit: string
  build_timestamp: string
}

type CollectorStatus = {
  generated_at: string | null
  manual_collection_available: boolean
  last_successful_collection: string | null
  update_collection_interval_hours: number
  collection_failures: { cluster_id: string; error: string }[]
  update_collection_failures: { cluster_id: string; error: string }[]
  configured_subscriptions: number
}

type ApplicationUpdateStatus = {
  current_version: string
  latest_version: string | null
  release_url: string | null
  release_published_at: string | null
  checked_at: string | null
  last_successful_check_at: string | null
  check_status: 'available' | 'up_to_date' | 'check_failed' | 'not_checked' | string
  update_available: boolean
  error_code?: string
  update_job_configured: boolean
  execution: {
    status?: string | null
    target_version?: string | null
    requested_at?: string | null
    completed_at?: string | null
    error_code?: string | null
    execution_id?: string | null
    execution_name?: string | null
  }
}

type MonitoringSettings = StorageThresholds & {
  updated_at: string | null
  updated_by: string | null
}

type AdminUser = {
  id: string
  display_name: string
  email?: string
  role: Role
  enabled: boolean
  cluster_permissions: string[]
}

type CreateUserInput = {
  display_name: string
  email: string
  password: string
  role: Role
  cluster_permissions: string[]
}

type AuditRecord = {
  id: string
  timestamp: string
  action: string
  actor_id: string
  subject_id: string
}

const EMPTY_DASHBOARD: DashboardData = {
  generated_at: null,
  last_successful_collection: null,
  collection_interval_minutes: 5,
  update_collection_interval_hours: 6,
  collection_failures: [],
  total_clusters: 0,
  health_counts: { healthy: 0, warning: 0, critical: 0, unknown: 0 },
  stale_clusters: 0,
  total_vms: null,
  running_vms: null,
  stopped_vms: null,
  total_storage_bytes: null,
  used_storage_bytes: null,
  storage_used_percent: null,
  metric_coverage: {
    expected_clusters: 0,
    vm_inventory_clusters: 0,
    vm_state_clusters: 0,
    storage_clusters: 0,
    event_clusters: 0,
  },
  storage_thresholds: { storage_warning_percent: 75, storage_critical_percent: 85 },
  active_errors: null,
  active_warnings: null,
  updates_available: null,
  average_uptime_seconds: null,
  clusters: [],
}

let currentTime = Date.now()
const currentTimeSubscribers = new Set<() => void>()
let currentTimeInterval: ReturnType<typeof setInterval> | null = null

function subscribeToCurrentTime(subscriber: () => void) {
  currentTimeSubscribers.add(subscriber)
  if (currentTimeInterval === null) {
    currentTimeInterval = setInterval(() => {
      currentTime = Date.now()
      currentTimeSubscribers.forEach((currentSubscriber) => currentSubscriber())
    }, 60_000)
  }
  return () => {
    currentTimeSubscribers.delete(subscriber)
    if (currentTimeSubscribers.size === 0 && currentTimeInterval !== null) {
      clearInterval(currentTimeInterval)
      currentTimeInterval = null
    }
  }
}

function useCurrentTime() {
  return useSyncExternalStore(
    subscribeToCurrentTime,
    () => currentTime,
    () => currentTime,
  )
}

const TIME_RANGES = [
  { value: '1h', label: '1h', milliseconds: 60 * 60 * 1000 },
  { value: '24h', label: '24h', milliseconds: 24 * 60 * 60 * 1000 },
  { value: '7d', label: '7d', milliseconds: 7 * 24 * 60 * 60 * 1000 },
  { value: '30d', label: '30d', milliseconds: 30 * 24 * 60 * 60 * 1000 },
  { value: '90d', label: '90d', milliseconds: 90 * 24 * 60 * 60 * 1000 },
  { value: '180d', label: '180d', milliseconds: 180 * 24 * 60 * 60 * 1000 },
  { value: '365d', label: '365d', milliseconds: 365 * 24 * 60 * 60 * 1000 },
  { value: 'custom', label: 'Custom', milliseconds: 24 * 60 * 60 * 1000 },
] as const

function App() {
  const queryClient = useQueryClient()
  const [user, setUser] = useState<User | null>(null)
  const [bootstrapAvailable, setBootstrapAvailable] = useState(false)
  const [entraAvailable, setEntraAvailable] = useState(false)
  const [loading, setLoading] = useState(true)
  const [authError, setAuthError] = useState('')
  const [searchValue, setSearchValue] = useState('')
  const [searchOpen, setSearchOpen] = useState(false)
  const [sidebarOpen, setSidebarOpen] = useState(false)
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false)
  const [selectedDetail, setSelectedDetail] = useState<{ title: string; body: string } | null>(null)
  const [url, setUrl] = useState(() => new URL(window.location.href))
  const [darkMode, setDarkMode] = useState(() => {
    const stored = localStorage.getItem('ops-theme')
    return stored ? stored === 'dark' : true
  })

  useEffect(() => {
    document.documentElement.dataset.theme = darkMode ? 'dark' : 'light'
    localStorage.setItem('ops-theme', darkMode ? 'dark' : 'light')
  }, [darkMode])

  useEffect(() => {
    const onPopState = () => setUrl(new URL(window.location.href))
    window.addEventListener('popstate', onPopState)
    return () => window.removeEventListener('popstate', onPopState)
  }, [])

  const navigate = useCallback((path: string) => {
    const next = new URL(path, window.location.origin)
    if (!next.searchParams.has('range') && url.searchParams.has('range')) {
      next.searchParams.set('range', url.searchParams.get('range') || '24h')
    }
    window.history.pushState(null, '', next)
    setUrl(next)
    setSidebarOpen(false)
    setSearchOpen(false)
    setSelectedDetail(null)
  }, [url])

  const updateQuery = useCallback((key: string, value: string) => {
    const next = new URL(window.location.href)
    if (value) next.searchParams.set(key, value)
    else next.searchParams.delete(key)
    window.history.pushState(null, '', next)
    setUrl(next)
  }, [])

  const range = url.searchParams.get('range') || '24h'
  const filters = {
    subscription: url.searchParams.get('subscription') || '',
    resourceGroup: url.searchParams.get('resource_group') || '',
    health: url.searchParams.get('health') || '',
  }
  const searchTerm = url.searchParams.get('search') || ''
  const isPlatformAdmin = user?.role === 'Platform Admin'
  const canManageEntra = isPlatformAdmin && user?.identity_provider !== 'entra'
  const isOperationsAdmin = user?.role === 'Operations Admin' || isPlatformAdmin
  const clusterId = url.pathname.startsWith('/clusters/')
    ? decodeURIComponent(url.pathname.slice('/clusters/'.length))
    : ''
  const virtualMachineId = url.searchParams.get('vm_id') || ''
  const currentTime = useCurrentTime()

  const refreshSession = useCallback(async () => {
    try {
      await api('/api/auth/csrf')
      const state = await api<{ bootstrap_available: boolean; entra_available?: boolean }>('/api/auth/status')
      setBootstrapAvailable(state.bootstrap_available)
      setEntraAvailable(Boolean(state.entra_available))
      try {
        const session = await api<{ user: User }>('/api/auth/session')
        setUser(session.user)
      } catch (sessionError) {
        if ((sessionError as ApiError).status !== 401) throw sessionError
        setUser(null)
      }
    } catch (sessionError) {
      setAuthError((sessionError as Error).message)
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    void refreshSession()
  }, [refreshSession])

  const collectionVersionQuery = useQuery({
    queryKey: ['collection-version'],
    queryFn: () => api<{ generated_at: string | null }>('/api/collection-version'),
    enabled: Boolean(user),
    refetchInterval: 60_000,
    refetchOnWindowFocus: true,
  })
  const collectionVersion = collectionVersionQuery.data?.generated_at
  const historyWindow = useMemo(
    () => ({ ...getHistoryWindow(url), collectionVersion }),
    [url, collectionVersion],
  )

  useEffect(() => {
    if (!user || !collectionVersionQuery.isSuccess) return
    const collectorQueries = new Set([
      'dashboard', 'cluster', 'collector-status', 'application-update',
    ])
    void queryClient.invalidateQueries({
      predicate: (query) => collectorQueries.has(String(query.queryKey[0])),
    })
  }, [user, collectionVersionQuery.isSuccess, collectionVersion, queryClient])

  const dashboardParams = new URLSearchParams()
  if (filters.subscription) dashboardParams.set('subscription', filters.subscription)
  if (filters.resourceGroup) dashboardParams.set('resource_group', filters.resourceGroup)
  if (filters.health) dashboardParams.set('health', filters.health)
  const dashboardQuery = useQuery({
    queryKey: ['dashboard', filters],
    queryFn: () => api<DashboardData>(`/api/dashboard?${dashboardParams.toString()}`),
    enabled: Boolean(user),
  })
  const dashboard = dashboardQuery.data ?? EMPTY_DASHBOARD
  useEffect(() => {
    if ([dashboardQuery.error, collectionVersionQuery.error].some((error) => (error as ApiError | null)?.status === 401)) setUser(null)
  }, [dashboardQuery.error, collectionVersionQuery.error])
  const clusterQuery = useQuery({
    queryKey: ['cluster', clusterId],
    queryFn: () => api<Cluster>(`/api/cluster?cluster_id=${encodeURIComponent(clusterId)}`),
    enabled: Boolean(user && clusterId),
  })
  const selectedCluster = clusterQuery.data
    ?? dashboard.clusters.find((cluster) => cluster.id.toLowerCase() === clusterId.toLowerCase())
    ?? null
  const selectedVirtualMachine = selectedCluster?.virtual_machines?.find(
    (virtualMachine) => virtualMachine.id.toLowerCase() === virtualMachineId.toLowerCase(),
  ) ?? null
  const historyQuery = useQuery({
    queryKey: ['history', clusterId, historyWindow.start, historyWindow.end, historyWindow.collectionVersion],
    queryFn: () => {
      const params = new URLSearchParams({
        cluster_id: clusterId,
        start: historyWindow.start.toISOString(),
        end: historyWindow.end.toISOString(),
      })
      return api<{ records: HistoryRecord[] }>(`/api/history?${params.toString()}`)
    },
    enabled: Boolean(user && clusterId && (url.searchParams.get('tab') !== 'vms' || virtualMachineId)),
  })
  const eventSeverity = url.searchParams.get('severity') || 'all'
  const eventClusterId = url.pathname === '/events'
    ? url.searchParams.get('cluster_id') || ''
    : clusterId && url.searchParams.get('tab') === 'events' ? clusterId : ''
  const eventsEnabled = url.pathname === '/'
    || url.pathname === '/events'
    || Boolean(clusterId && url.searchParams.get('tab') === 'events')
  const eventParams = new URLSearchParams({
    start: historyWindow.start.toISOString(),
    end: historyWindow.end.toISOString(),
    severity: eventSeverity,
    limit: url.pathname === '/' ? '20' : '250',
  })
  if (url.pathname === '/') eventParams.set('include_daily', 'true')
  if (eventClusterId) eventParams.set('cluster_id', eventClusterId)
  const eventsQuery = useQuery({
    queryKey: ['events', eventClusterId, eventSeverity, url.pathname === '/', historyWindow.start.toISOString(), historyWindow.end.toISOString(), historyWindow.collectionVersion],
    queryFn: () => api<EventsResponse>(`/api/events?${eventParams.toString()}`),
    enabled: Boolean(user && eventsEnabled),
    refetchInterval: 5 * 60 * 1000,
  })
  const storageClusterId = url.pathname === '/storage'
    ? url.searchParams.get('cluster_id') || ''
    : clusterId && url.searchParams.get('tab') === 'storage' ? clusterId : ''
  const storageEnabled = url.pathname === '/'
    || url.pathname === '/storage'
    || Boolean(clusterId && url.searchParams.get('tab') === 'storage')
  const storageParams = new URLSearchParams({
    start: historyWindow.start.toISOString(),
    end: historyWindow.end.toISOString(),
  })
  if (storageClusterId) storageParams.set('cluster_id', storageClusterId)
  const storageQuery = useQuery({
    queryKey: ['storage-history', storageClusterId, historyWindow.start.toISOString(), historyWindow.end.toISOString(), historyWindow.collectionVersion],
    queryFn: () => api<StorageHistory>(`/api/storage/history?${storageParams.toString()}`),
    enabled: Boolean(user && storageEnabled),
    refetchInterval: 5 * 60 * 1000,
  })
  const versionQuery = useQuery({
    queryKey: ['version'],
    queryFn: () => api<VersionInfo>('/api/version'),
    enabled: Boolean(user),
    staleTime: 60 * 60 * 1000,
  })
  const collectorQuery = useQuery({
    queryKey: ['collector-status'],
    queryFn: () => api<CollectorStatus>('/api/admin/collector'),
    enabled: Boolean(user && isOperationsAdmin),
    refetchInterval: 60_000,
  })
  const startCollectorMutation = useMutation({
    mutationFn: () => api('/api/admin/collector/start', { method: 'POST' }),
  })
  const refreshClusterMutation = useMutation({
    mutationFn: (id: string) => api(`/api/cluster/refresh?cluster_id=${encodeURIComponent(id)}`, { method: 'POST' }),
    onSettled: async (_, error, id) => {
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['cluster', id] }),
        queryClient.invalidateQueries({ queryKey: ['events', id] }),
        queryClient.invalidateQueries({ queryKey: ['monitor-alerts', id] }),
        ...(!error ? [
          queryClient.invalidateQueries({ queryKey: ['dashboard'] }),
          queryClient.invalidateQueries({ queryKey: ['collector-status'] }),
        ] : []),
      ])
    },
  })
  const applicationUpdateQuery = useQuery({
    queryKey: ['application-update'],
    queryFn: () => api<ApplicationUpdateStatus>('/api/admin/application-update'),
    enabled: Boolean(user && isPlatformAdmin && ['/collector', '/updates'].includes(url.pathname)),
    refetchInterval: 60_000,
  })
  const checkApplicationUpdateMutation = useMutation({
    mutationFn: () => api('/api/admin/application-update/check', { method: 'POST' }),
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: ['application-update'] })
    },
  })
  const startApplicationUpdateMutation = useMutation({
    mutationFn: () => api('/api/admin/application-update/start', { method: 'POST' }),
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: ['application-update'] })
    },
  })
  const usersQuery = useQuery({
    queryKey: ['admin-users'],
    queryFn: () => api<AdminUser[]>('/api/admin/users'),
    enabled: Boolean(user && isPlatformAdmin && url.pathname === '/admin/users'),
  })
  const auditQuery = useQuery({
    queryKey: ['admin-audit'],
    queryFn: () => api<AuditRecord[]>('/api/admin/audit'),
    enabled: Boolean(user && isPlatformAdmin && url.pathname === '/admin/audit'),
  })
  const monitoringSettingsQuery = useQuery({
    queryKey: ['monitoring-settings'],
    queryFn: () => api<MonitoringSettings>('/api/admin/monitoring-settings'),
    enabled: Boolean(user && isOperationsAdmin && url.pathname === '/collector'),
  })

  async function saveMonitoringSettings(settings: StorageThresholds) {
    const updated = await api<MonitoringSettings>('/api/admin/monitoring-settings', {
      method: 'PUT',
      body: JSON.stringify(settings),
    })
    queryClient.setQueryData(['monitoring-settings'], updated)
    await queryClient.invalidateQueries({ queryKey: ['dashboard'] })
    return updated
  }

  async function handleCreateUser(input: CreateUserInput) {
    await api<AdminUser>('/api/admin/users', {
      method: 'POST',
      body: JSON.stringify(input),
    })
    await queryClient.invalidateQueries({ queryKey: ['admin-users'] })
  }

  async function handleLogin(email: string, password: string) {
    setLoading(true)
    try {
      const result = await api<{ user: User }>('/api/auth/login', {
        method: 'POST',
        body: JSON.stringify({ email, password }),
      })
      setUser(result.user)
      setAuthError('')
    } catch (loginError) {
      setLoading(false)
      throw loginError
    }
    setLoading(false)
  }

  async function handleBootstrap(email: string, displayName: string, password: string, token: string) {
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
    setLoading(false)
  }

  async function handleLogout() {
    try {
      await api('/api/auth/logout', { method: 'POST' })
    } finally {
      setUser(null)
      queryClient.clear()
      navigate('/')
      void refreshSession()
    }
  }

  function submitSearch() {
    const term = searchValue.trim()
    if (!term) return
    const matchedCluster = dashboard.clusters.find((cluster) =>
      `${cluster.name} ${cluster.resource_group || ''}`.toLocaleLowerCase('en-US').includes(term.toLocaleLowerCase('en-US')),
    )
    if (matchedCluster) {
      navigate(`/clusters/${encodeURIComponent(matchedCluster.id)}`)
    } else {
      navigate(`/clusters?search=${encodeURIComponent(term)}&range=${encodeURIComponent(range)}`)
    }
  }

  function changeRange(value: string) {
    const next = new URL(window.location.href)
    next.searchParams.set('range', value)
    if (value === 'custom') {
      const end = new Date()
      const start = new Date(end.getTime() - 24 * 60 * 60 * 1000)
      next.searchParams.set('start', dateInputValue(start))
      next.searchParams.set('end', dateInputValue(end))
    } else {
      next.searchParams.delete('start')
      next.searchParams.delete('end')
    }
    window.history.pushState(null, '', next)
    setUrl(next)
  }

  if (loading && !user) return <LoadingScreen />
  if (!user) {
    return (
      <AuthScreen
        bootstrapAvailable={bootstrapAvailable}
        entraAvailable={entraAvailable}
        onLogin={handleLogin}
        onBootstrap={handleBootstrap}
        error={authError}
      />
    )
  }

  const isClusterRoute = Boolean(clusterId)
  const alertsPanel = <MonitorAlertsPanel clusterId={eventClusterId} start={historyWindow.start} end={historyWindow.end} />
  const isOverviewRoute = url.pathname === '/' || url.pathname === '/clusters'
  const subscriptions = unique(dashboard.clusters.map((cluster) => cluster.subscription_id))
  const resourceGroups = unique(dashboard.clusters.map((cluster) => cluster.resource_group))
  const staleLimitMs = dashboard.collection_interval_minutes * 2 * 60_000
  const collectionAge = dashboard.last_successful_collection ? currentTime - Date.parse(dashboard.last_successful_collection) : Number.NaN
  const collectionIsStale = !Number.isFinite(collectionAge) || collectionAge > staleLimitMs
  const searchNeedle = searchValue.toLocaleLowerCase('en-US')
  const searchClusters = dashboard.clusters.filter((cluster) =>
    `${cluster.name} ${cluster.resource_group || ''}`.toLocaleLowerCase('en-US').includes(searchNeedle),
  )
  const searchResourceGroups = resourceGroups.filter((resourceGroup) =>
    resourceGroup.toLocaleLowerCase('en-US').includes(searchNeedle),
  )
  const version = versionQuery.data
  const collectorLastCollected = collectorQuery.data?.last_successful_collection ?? null
  const collectorFooter = (
    <>
      <span className={`status-led ${collectorQuery.isError ? 'status-led-warn' : ''}`} />
      <span>{isOperationsAdmin ? collectorQuery.isError ? 'Collector: error' : collectorLastCollected ? `Collected ${formatDate(collectorLastCollected)}` : 'Collector status unknown' : 'Collector: no permission'}</span>
      {isOperationsAdmin && <ChevronRight size={14} />}
    </>
  )

  return (
    <div className={`app-shell ${sidebarCollapsed ? 'app-shell-collapsed' : ''}`}>
      {sidebarOpen && <button className="sidebar-backdrop" aria-label="Close navigation menu" onClick={() => setSidebarOpen(false)} />}
      <aside className={`sidebar ${sidebarOpen ? 'sidebar-open' : ''}`}>
        <button className="brand sidebar-brand" onClick={() => navigate('/')} aria-label="Go to overview">
          <span className="brand-mark"><Activity size={19} strokeWidth={2.5} /></span>
          <span className="brand-name">Local<span>Ops</span></span>
        </button>
        <nav className="sidebar-nav" aria-label="Hoofdnavigatie">
          <NavItem href="/" active={url.pathname === '/'} icon={<LayoutDashboard size={17} />} label={t('overview')} onNavigate={navigate} />
          <NavItem href="/clusters" active={url.pathname.startsWith('/clusters')} icon={<Boxes size={17} />} label={t('clusters')} onNavigate={navigate} />
          <NavItem href="/vms" active={url.pathname === '/vms'} icon={<Cpu size={17} />} label={t('virtualMachines')} onNavigate={navigate} />
          <NavItem href="/storage" active={url.pathname === '/storage'} icon={<HardDrive size={17} />} label={t('storage')} onNavigate={navigate} />
          <NavItem href="/events" active={url.pathname === '/events'} icon={<TriangleAlert size={17} />} label={t('events')} onNavigate={navigate} badge={null} />
          <NavItem href="/updates" active={url.pathname === '/updates'} icon={<FileClock size={17} />} label={t('updates')} onNavigate={navigate} badge={dashboard.updates_available} violet />
          {isOperationsAdmin && (
            <section className="nav-section">
              <h2>{t('administration')}</h2>
              {isPlatformAdmin && <NavItem href="/admin/users" active={url.pathname === '/admin/users'} icon={<Users size={16} />} label="Users" onNavigate={navigate} />}
              {canManageEntra && <NavItem href="/admin/entra" active={url.pathname === '/admin/entra'} icon={<Settings size={16} />} label="Microsoft Entra ID" onNavigate={navigate} />}
              {isPlatformAdmin && <NavItem href="/admin/audit" active={url.pathname === '/admin/audit'} icon={<FileClock size={16} />} label="Audit log" onNavigate={navigate} />}
              <NavItem href="/collector" active={url.pathname === '/collector'} icon={<Settings size={16} />} label="Collector" onNavigate={navigate} />
            </section>
          )}
          <section className="nav-section">
            <h2>{t('documentation')}</h2>
            <NavItem href="/docs/changelog" active={url.pathname === '/docs/changelog'} icon={<BookOpen size={16} />} label={t('changelog')} onNavigate={navigate} />
            <NavItem href="/docs/architecture" active={url.pathname === '/docs/architecture'} icon={<Network size={16} />} label={t('architecture')} onNavigate={navigate} />
            <NavItem href="/docs/deployment" active={url.pathname === '/docs/deployment'} icon={<FileClock size={16} />} label={t('deploymentGuide')} onNavigate={navigate} />
          </section>
        </nav>
        <div className="sidebar-footer">
          <div className="sidebar-app-name">Azure Local Operations Monitor</div>
          <div className="build-line" title={versionQuery.isError ? errorReason(versionQuery.error) : undefined}>
            <span>Version</span><strong>{version?.version ?? '—'}</strong>
          </div>
          <div className="build-line">
            <span>Commit</span><strong>{version?.commit ?? '—'}</strong>
          </div>
          <div className="build-line">
            <span>Build time</span><strong>{version?.build_timestamp ? formatDate(version.build_timestamp) : '—'}</strong>
          </div>
          {isOperationsAdmin
            ? <button className="collector-link" onClick={() => navigate('/collector')} title="Open collector status">{collectorFooter}</button>
            : <div className="collector-link" title={t('noPermission')}>{collectorFooter}</div>}
        </div>
      </aside>

      <div className="app-main">
        <header className="topbar">
          <button
            className="collapse-sidebar icon-button"
            aria-label={sidebarCollapsed ? 'Expand sidebar' : 'Collapse sidebar'}
            aria-expanded={!sidebarCollapsed}
            onClick={() => setSidebarCollapsed((value) => !value)}
          >
            <Menu size={17} />
          </button>
          <button className="mobile-menu icon-button" aria-label="Open navigation menu" aria-expanded={sidebarOpen} onClick={() => setSidebarOpen(true)}>
            <Menu size={19} />
          </button>
          <form className="global-search" role="search" onSubmit={(event) => { event.preventDefault(); submitSearch() }}>
            <Search size={16} />
            <input
              aria-label={t('search')}
              placeholder={t('search')}
              value={searchValue}
              onChange={(event) => setSearchValue(event.target.value)}
              onFocus={() => setSearchOpen(true)}
              onBlur={() => setSearchOpen(false)}
            />
            <button type="submit" className="search-submit" aria-label="Search"><Search size={15} /></button>
            {searchOpen && searchValue.trim() && (
              <div className="search-results" role="listbox" aria-label="Search results">
                <strong>Clusters</strong>
                {searchClusters.slice(0, 5).map((cluster) => (
                  <button key={cluster.id} type="button" role="option" onMouseDown={(event) => event.preventDefault()} onClick={() => navigate(`/clusters/${encodeURIComponent(cluster.id)}`)}>
                    <Server size={14} /><span>{cluster.name}<small>{cluster.resource_group || 'Resource group unavailable'}</small></span>
                  </button>
                ))}
                <strong>Resource groups</strong>
                {searchResourceGroups.slice(0, 5).map((resourceGroup) => (
                  <button key={resourceGroup} type="button" role="option" onMouseDown={(event) => event.preventDefault()} onClick={() => navigate(`/clusters?resource_group=${encodeURIComponent(resourceGroup)}`)}>
                    <Boxes size={14} /><span>{resourceGroup}</span>
                  </button>
                ))}
                <strong>Virtual machines</strong>
                <p>Unavailable: the API does not provide a VM inventory.</p>
              </div>
            )}
          </form>
          <div className="topbar-tools">
            <NotificationBell
              clusters={dashboard.clusters}
              loading={dashboardQuery.isLoading}
              error={dashboardQuery.isError ? dashboardQuery.error : undefined}
              onRetry={() => void dashboardQuery.refetch()}
              onOpenRoute={navigate}
            />
            <label className="range-select">
              <Clock3 size={15} />
              <span className="sr-only">{t('timeRange')}</span>
              <select aria-label={t('timeRange')} value={range} onChange={(event) => changeRange(event.target.value)}>
                {TIME_RANGES.map((item) => <option key={item.value} value={item.value}>{item.label}</option>)}
              </select>
            </label>
            {range === 'custom' && (
              <div className="custom-range" aria-label="Custom date range">
                <input type="date" aria-label="Start date" value={url.searchParams.get('start') || ''} onChange={(event) => updateQuery('start', event.target.value)} />
                <span>–</span>
                <input type="date" aria-label="End date" value={url.searchParams.get('end') || ''} onChange={(event) => updateQuery('end', event.target.value)} />
              </div>
            )}
            <span className="collection-indicator" title={`Source: collector · ${t('collected')}: ${formatDate(dashboard.last_successful_collection)}`}>
              <span className={`status-led ${collectionIsStale ? 'status-led-warn' : ''}`} />
              <span>{dashboard.last_successful_collection ? formatDate(dashboard.last_successful_collection) : '—'}</span>
            </span>
            {isOperationsAdmin
              ? <button className="next-collection" title="Unavailable: the API does not publish a scheduled collection time" onClick={() => navigate('/collector')}>Next: —</button>
              : <span className="next-collection" title="No permission">Next: —</span>}
            <span className="role-label">{user.role}</span>
            <div className="user-menu">
              <span className="user-avatar" aria-hidden="true">{user.display_name.trim().charAt(0).toUpperCase()}</span>
              <span className="user-name">{user.display_name}</span>
              <button className="icon-button" title="Sign out" aria-label="Sign out" onClick={() => void handleLogout()}>
                <LogOut size={17} />
              </button>
            </div>
            <button
              className="theme-toggle"
              type="button"
              role="switch"
              aria-checked={darkMode}
              aria-label="Dark mode"
              title={darkMode ? 'Dark mode enabled. Switch to light mode' : 'Light mode enabled. Switch to dark mode'}
              onClick={() => setDarkMode((value) => !value)}
            >
              <span className="theme-toggle-label">{darkMode ? 'Dark mode' : 'Light mode'}</span>
              <span className="theme-switch-track" aria-hidden="true">
                <span className="theme-switch-thumb">{darkMode ? <Moon size={11} /> : <Sun size={11} />}</span>
              </span>
            </button>
          </div>
        </header>

        <main className="page-content">
          {collectionVersionQuery.isError && (
            <div className="warning-banner" role="alert">
              Automatic refresh unavailable: {errorReason(collectionVersionQuery.error)}
            </div>
          )}
          {dashboardQuery.isError && (isOverviewRoute || ['/vms', '/storage', '/events', '/updates'].includes(url.pathname)) ? (
            <ErrorState error={dashboardQuery.error} onRetry={() => void dashboardQuery.refetch()} />
          ) : isClusterRoute ? (
            clusterQuery.isLoading && !selectedCluster ? (
              <DetailSkeleton />
            ) : virtualMachineId ? (
              selectedCluster && selectedVirtualMachine ? (
                <VirtualMachineDetail
                  cluster={selectedCluster}
                  virtualMachine={selectedVirtualMachine}
                  history={historyQuery.data?.records ?? []}
                  historyLoading={historyQuery.isLoading}
                  historyError={historyQuery.isError ? historyQuery.error : undefined}
                  onHistoryRetry={() => void historyQuery.refetch()}
                  range={range}
                  onBack={() => navigate(
                    url.searchParams.get('source') === 'inventory'
                      ? '/vms'
                      : `/clusters/${encodeURIComponent(clusterId)}?tab=vms`,
                  )}
                  collectionIntervalMinutes={dashboard.collection_interval_minutes}
                />
              ) : (
                <EmptyState
                  title="Virtual machine unavailable"
                  reason="This VM is not present in the selected cluster inventory, or the inventory has not been collected."
                  action="Back to VMs"
                  onAction={() => navigate('/vms')}
                />
              )
            ) : selectedCluster ? (
              <ClusterDetail
                cluster={selectedCluster}
                favoriteButton={<FavoriteClusterButton key={user.id} userId={user.id} cluster={selectedCluster} />}
                collectionVersion={collectionVersion}
                onRefresh={isOperationsAdmin ? () => refreshClusterMutation.mutate(clusterId) : undefined}
                refreshPending={refreshClusterMutation.isPending}
                refreshMessage={refreshClusterMutation.variables === clusterId && refreshClusterMutation.isSuccess
                  ? 'Version and update data refreshed.' : undefined}
                refreshError={refreshClusterMutation.variables === clusterId ? refreshClusterMutation.error : undefined}
                alertsPanel={alertsPanel}
                storageThresholds={dashboard.storage_thresholds}
                history={historyQuery.data?.records ?? []}
                events={eventsQuery.data}
                eventsLoading={eventsQuery.isLoading}
                eventsError={eventsQuery.isError ? eventsQuery.error : undefined}
                eventSeverity={eventSeverity}
                storageHistory={storageQuery.data}
                storageLoading={storageQuery.isLoading}
                storageError={storageQuery.isError ? storageQuery.error : undefined}
                historyUnavailable={historyQuery.isError}
                historyError={historyQuery.error}
                historyLoading={historyQuery.isLoading}
                range={range}
                tab={url.searchParams.get('tab') || 'overview'}
                collectionIntervalMinutes={dashboard.collection_interval_minutes}
                updateCollectionIntervalMinutes={dashboard.update_collection_interval_hours * 60}
                onBack={() => navigate('/clusters')}
                onTabChange={(tab) => updateQuery('tab', tab)}
                onOpenDetail={(title, body) => setSelectedDetail({ title, body })}
                onOpenEvent={(event) => setSelectedDetail({ title: `Event ${event.event_id}`, body: JSON.stringify(event, null, 2) })}
                onHistoryRetry={() => void historyQuery.refetch()}
                onEventsRetry={() => void eventsQuery.refetch()}
                onOpenRoute={navigate}
                onSeverityChange={(value) => navigate(`/clusters/${encodeURIComponent(clusterId)}?tab=events${value === 'all' ? '' : `&severity=${value}`}`)}
                onStorageRetry={() => void storageQuery.refetch()}
                onStoragePoint={(timestamp) => navigate(storageDateRoute(timestamp, `/clusters/${encodeURIComponent(clusterId)}?tab=storage`))}
              />
            ) : clusterQuery.isError ? (
              <ErrorState error={clusterQuery.error} onRetry={() => void clusterQuery.refetch()} />
            ) : (
              <EmptyState title="Cluster unavailable" reason="No cluster data was found, or you do not have permission to view it." />
            )
          ) : isOverviewRoute ? (
            <Dashboard
              data={dashboard}
              personalPanel={url.pathname === '/' && <PersonalDashboard key={user.id} userId={user.id} url={url} onNavigate={navigate} />}
              loading={dashboardQuery.isLoading}
              filters={filters}
              subscriptions={subscriptions}
              resourceGroups={resourceGroups}
              route={url.pathname}
              searchTerm={searchTerm}
              collectionIntervalMinutes={dashboard.collection_interval_minutes}
              updateCollectionIntervalMinutes={dashboard.update_collection_interval_hours * 60}
              staleLimitMs={staleLimitMs}
              events={eventsQuery.data}
              eventsLoading={eventsQuery.isLoading}
              eventsError={eventsQuery.error}
              eventsUnavailable={eventsQuery.isError}
              eventSeverity={eventSeverity}
              storageHistory={storageQuery.data}
              storageLoading={storageQuery.isLoading}
              storageError={storageQuery.error}
              storageUnavailable={storageQuery.isError}
              onFilterChange={(field, value) => updateQuery(field === 'resourceGroup' ? 'resource_group' : field, value)}
              onSelectCluster={(cluster) => navigate(`/clusters/${encodeURIComponent(cluster.id)}?range=${encodeURIComponent(range)}&tab=overview`)}
              onOpenRoute={navigate}
              onOpenEvent={(event) => setSelectedDetail({ title: `Event ${event.event_id}`, body: JSON.stringify(event, null, 2) })}
              onEventsRetry={() => void eventsQuery.refetch()}
              onSeverityChange={(value) => navigate(`/events${value === 'all' ? '' : `?severity=${value}`}`)}
              onStorageRetry={() => void storageQuery.refetch()}
              onStoragePoint={(timestamp) => navigate(storageDateRoute(timestamp))}
              onRefresh={() => void dashboardQuery.refetch()}
            />
          ) : url.pathname === '/collector' ? (
            isOperationsAdmin
              ? <CollectorPage
                  query={collectorQuery}
                  onRetry={() => void collectorQuery.refetch()}
                  onStartCollector={() => startCollectorMutation.mutate()}
                  startingCollector={startCollectorMutation.isPending}
                  collectorStartMessage={startCollectorMutation.isSuccess ? 'Collection requested. The status will update when results are available.' : undefined}
                  collectorStartError={startCollectorMutation.error}
                  interval={dashboard.collection_interval_minutes}
                  settingsQuery={monitoringSettingsQuery}
                  onSettingsRetry={() => void monitoringSettingsQuery.refetch()}
                  onSaveSettings={saveMonitoringSettings}
                  isPlatformAdmin={isPlatformAdmin}
                  applicationUpdateQuery={{ ...applicationUpdateQuery, checking: checkApplicationUpdateMutation.isPending }}
                  onApplicationUpdateRetry={() => checkApplicationUpdateMutation.mutate()}
                  onStartApplicationUpdate={() => startApplicationUpdateMutation.mutate()}
                  startingApplicationUpdate={startApplicationUpdateMutation.isPending}
                  applicationUpdateError={checkApplicationUpdateMutation.error ?? startApplicationUpdateMutation.error}
                />
              : <EmptyState title={t('noPermission')} reason="This page requires the Operations Admin role." />
          ) : url.pathname === '/admin/users' ? (
            isPlatformAdmin
              ? <UsersPage
                  query={usersQuery}
                  clusters={dashboard.clusters}
                  onRetry={() => void usersQuery.refetch()}
                  onCreateUser={handleCreateUser}
                />
              : <EmptyState title={t('noPermission')} reason="This page requires the Platform Admin role." />
          ) : url.pathname === '/admin/entra' ? (
            canManageEntra
              ? <EntraSettingsPage clusters={dashboard.clusters} />
              : <EmptyState title={t('noPermission')} reason="This page requires a local Platform Admin." />
          ) : url.pathname === '/admin/audit' ? (
            isPlatformAdmin
              ? <AuditPage query={auditQuery} onRetry={() => void auditQuery.refetch()} onOpenDetail={(record) => setSelectedDetail({ title: record.action, body: JSON.stringify(record, null, 2) })} />
              : <EmptyState title={t('noPermission')} reason="This page requires the Platform Admin role." />
          ) : url.pathname.startsWith('/docs/') ? (
            <Suspense fallback={<DetailSkeleton />}><DocumentationPage path={url.pathname} /></Suspense>
          ) : dashboardQuery.isLoading ? (
            <DetailSkeleton />
          ) : (
            <UnavailablePage
              path={url.pathname}
              alertsPanel={alertsPanel}
              onOpenRoute={navigate}
              data={dashboard}
              events={eventsQuery.data}
              eventsLoading={eventsQuery.isLoading}
              eventsError={eventsQuery.error}
              eventsUnavailable={eventsQuery.isError}
              eventSeverity={eventSeverity}
              storageHistory={storageQuery.data}
              storageLoading={storageQuery.isLoading}
              storageError={storageQuery.error}
              storageUnavailable={storageQuery.isError}
              onEventsRetry={() => void eventsQuery.refetch()}
              onOpenEvent={(event) => setSelectedDetail({ title: `Event ${event.event_id}`, body: JSON.stringify(event, null, 2) })}
              onSeverityChange={(value) => updateQuery('severity', value === 'all' ? '' : value)}
              onStorageRetry={() => void storageQuery.refetch()}
              onStoragePoint={(timestamp) => navigate(storageDateRoute(timestamp))}
              isPlatformAdmin={isPlatformAdmin}
              applicationUpdateQuery={{ ...applicationUpdateQuery, checking: checkApplicationUpdateMutation.isPending }}
              onApplicationUpdateRetry={() => checkApplicationUpdateMutation.mutate()}
              onStartApplicationUpdate={() => startApplicationUpdateMutation.mutate()}
              startingApplicationUpdate={startApplicationUpdateMutation.isPending}
              applicationUpdateError={checkApplicationUpdateMutation.error ?? startApplicationUpdateMutation.error}
            />
          )}
        </main>

        <footer className="footer">
          <span>Azure Local Operations Monitor</span>
          <span className="footer-separator">·</span>
          <span>v{version?.version ?? '—'}</span>
          <span className="footer-separator">·</span>
          <button onClick={() => navigate('/docs/changelog')}>Changelog</button>
          <span className="footer-separator">·</span>
          {isOperationsAdmin
            ? <button onClick={() => navigate('/collector')}>Collectorstatus</button>
            :             <span>Collector status: no permission</span>}
            <span className="footer-note">{version?.commit ? `Commit ${version.commit}` : 'Build information unavailable'}</span>
        </footer>
      </div>
      {selectedDetail && (
        <DetailDrawer title={selectedDetail.title} body={selectedDetail.body} onClose={() => setSelectedDetail(null)} />
      )}
    </div>
  )
}

function NavItem({
  href,
  active,
  icon,
  label,
  onNavigate,
  badge,
  violet = false,
}: {
  href: string
  active: boolean
  icon: ReactNode
  label: string
  onNavigate: (path: string) => void
  badge?: number | null
  violet?: boolean
}) {
  return (
    <button
      className={`nav-item ${active ? 'nav-item-active' : ''}`}
      aria-current={active ? 'page' : undefined}
      onClick={() => onNavigate(href)}
    >
      <span className="nav-icon">{icon}</span>
      <span>{label}</span>
      {badge !== undefined && <span className={`nav-badge ${violet ? 'nav-badge-violet' : ''}`}>{badge ?? '—'}</span>}
    </button>
  )
}

export function ErrorState({ error, onRetry }: { error: unknown; onRetry: () => void }) {
  const apiError = error as ApiError
  return (
    <div className="error-state" role="alert">
      <AlertTriangle size={19} />
      <div>
        <strong>Could not load data</strong>
        <p>{apiError instanceof Error ? apiError.message : 'Unknown API error'}</p>
        <small>Correlation ID: {apiError.correlationId ?? '—'}</small>
      </div>
      <button className="button button-secondary" onClick={onRetry}>{t('retry')}</button>
    </div>
  )
}

export function EmptyState({
  title,
  reason,
  action,
  onAction,
}: {
  title: string
  reason: string
  action?: string
  onAction?: () => void
}) {
  return (
    <div className="empty-state">
      <div className="empty-icon"><CircleHelp size={22} /></div>
      <h2>{title}</h2>
      <p>{reason}</p>
      {action && onAction && <button className="button button-secondary" onClick={onAction}>{action}</button>}
    </div>
  )
}

export function LoadingKpis() {
  return <div className="kpi-grid kpi-skeletons" aria-label="Loading">{[0, 1, 2, 3, 4, 5].map((item) => <div key={item} />)}</div>
}

export function DataFreshness({
  source,
  timestamp,
  intervalMinutes,
  timestampLabel,
}: {
  source: string
  timestamp: string | null
  intervalMinutes: number
  timestampLabel?: string
}) {
  const currentTime = useCurrentTime()
  const age = timestamp ? currentTime - Date.parse(timestamp) : Number.NaN
  const stale = !Number.isFinite(age) || age > intervalMinutes * 2 * 60_000
  const freshnessLabel = timestampLabel || t('collected')
  const label = timestamp ? formatDate(timestamp) : t('notCollected')
  return (
    <div className={`data-freshness ${stale ? 'data-freshness-stale' : ''}`} title={`${t('source')}: ${source}; ${freshnessLabel}: ${label}`}>
      <span>{t('source')}: {source}</span>
      <span>{freshnessLabel}: {label}</span>
      {stale && <strong><AlertTriangle size={12} /> Stale</strong>}
    </div>
  )
}

export function StorageMeter({
  percent,
  usedBytes,
  totalBytes,
  warningThreshold,
  criticalThreshold,
}: {
  percent: number | null
  usedBytes: number | null
  totalBytes: number | null
  warningThreshold: number
  criticalThreshold: number
}) {
  const threshold = percent === null
    ? 'unknown'
    : percent >= criticalThreshold
      ? 'critical'
      : percent >= warningThreshold ? 'warning' : 'healthy'
  return (
    <div className="storage-meter" title={percent === null ? 'Unavailable: no capacity metric in Log Analytics' : `${formatOptionalBytes(usedBytes)} / ${formatOptionalBytes(totalBytes)}`}>
      <div className="storage-meter-label"><span>Storage</span><strong>{percent === null ? '—' : `${formatNumber(percent)}%`}</strong></div>
      <div className="storage-track" aria-label={percent === null ? 'Storage unavailable' : `Storage ${formatNumber(percent)} percent`}>
        <span className={`storage-fill storage-${threshold}`} style={{ width: `${percent === null ? 0 : Math.min(Math.max(percent, 0), 100)}%` }} />
      </div>
    </div>
  )
}

export function KpiCard({
  label,
  value,
  detail,
  icon,
  accent,
  title,
  onClick,
  chips,
}: {
  label: string
  value: string
  detail: string
  icon: ReactNode
  accent: string
  title?: string
  onClick: () => void
  chips?: { label: string; path: string; tone?: string; onNavigate: (path: string) => void }[]
}) {
  return (
    <article className={`kpi-card accent-${accent}`}>
      <button className="kpi-main" onClick={onClick} title={title}>
        <span className="kpi-head"><span>{label}</span><span className="kpi-icon">{icon}</span></span>
        <strong>{value}</strong>
        <small>{detail}</small>
      </button>
      {chips && (
        <div className="kpi-chips">
          {chips.map((chip) => (
            <button key={chip.label} className={`kpi-chip ${chip.tone || ''}`} onClick={() => chip.onNavigate(chip.path)}>
              {chip.label}
            </button>
          ))}
        </div>
      )}
    </article>
  )
}

export function UpdateBadge({
  status,
  currentVersion,
  availableVersion,
  collectionStatus,
  collectionError,
  onClick,
}: {
  status: string
  currentVersion: string | null
  availableVersion?: string | null
  collectionStatus?: string
  collectionError?: string | null
  onClick: () => void
}) {
  const label = status === 'available'
    ? `Update available: ${currentVersion ?? '—'} → ${availableVersion ?? '—'}`
    : status === 'up_to_date'
      ? 'Up-to-date'
      : status === 'in_progress'
        ? 'Update in progress'
        : status === 'failed'
          ? 'Update requires attention'
          : t('statusUnknown')
  const tone = status === 'available'
    ? 'update-available'
    : status === 'up_to_date'
      ? 'update-current'
      : status === 'in_progress'
        ? 'update-in-progress'
        : status === 'failed'
          ? 'update-failed'
          : 'update-unknown'
  const title = collectionStatus === 'permission_denied'
    ? 'No rights: the collector cannot read Azure Local update resources.'
    : collectionStatus === 'collection_failed'
      ? `Update query failed: ${collectionError ?? 'unknown error'}`
      : status === 'unavailable'
        ? 'Unavailable: update data has not been collected'
        : label
  return (
    <button className={`update-badge ${tone}`} onClick={onClick} title={title}>
      <CircleHelp size={14} /> {label}
    </button>
  )
}

export function Timeline({
  items,
  emptyReason,
  onSelect,
}: {
  items: TimelineItem[]
  emptyReason: string
  onSelect: (item: TimelineItem) => void
}) {
  if (!items.length) return <EmptyState title="No update history" reason={emptyReason} />
  return (
    <div className="timeline">
      {items.map((item) => (
        <button key={item.id} className={`timeline-item timeline-${item.status}`} onClick={() => onSelect(item)}>
          <span className="timeline-marker" />
          <span><strong>{item.label}</strong><small>{formatDate(item.timestamp)}</small></span>
          <span>{item.status}</span>
        </button>
      ))}
    </div>
  )
}

type TimelineItem = {
  id: string
  label: string
  timestamp: string
  status: string
  detail: string
}

function updateTimelineItems(cluster: Cluster): TimelineItem[] {
  const runs = (cluster.update_runs ?? []).map((run, index) => {
    const state = run.state ?? 'Unknown'
    const normalizedState = state.toLocaleLowerCase('en-US')
    return {
      id: run.id ?? `${run.update_name}:${run.time_started ?? index}`,
      label: `${run.update_name} · ${state}`,
      timestamp: run.time_started ?? run.last_updated_at ?? '',
      status: ['failed', 'failure'].includes(normalizedState)
        ? 'failed'
        : ['succeeded', 'success'].includes(normalizedState)
          ? 'success'
          : ['inprogress', 'in_progress'].includes(normalizedState)
            ? 'in-progress'
            : 'unknown',
      detail: JSON.stringify({
        state: run.state,
        time_started: run.time_started,
        last_updated_at: run.last_updated_at,
        duration: run.duration,
        progress: run.progress,
      }, null, 2),
    }
  })
  const installed = (cluster.updates ?? [])
    .filter((update) => update.installed_at)
    .map((update, index) => ({
      id: `${update.id ?? update.name ?? 'update'}:installed:${index}`,
      label: `${update.display_name ?? update.version ?? update.name ?? 'Update'} · Installed`,
      timestamp: update.installed_at ?? '',
      status: 'success',
      detail: JSON.stringify(update, null, 2),
    }))
  return [...runs, ...installed].sort((left, right) => Date.parse(right.timestamp) - Date.parse(left.timestamp))
}

export function ChartPlaceholder({
  title,
  description,
  source,
  timestamp,
  intervalMinutes,
  target,
  onOpenRoute,
}: {
  title: string
  description: string
  source: string
  timestamp: string | null
  intervalMinutes: number
  target: string
  onOpenRoute: (path: string) => void
}) {
  return (
    <button className="chart-placeholder detail-panel" onClick={() => onOpenRoute(target)} aria-label={`${title}. ${description}`}>
      <span className="chart-placeholder-heading"><strong>{title}</strong><ChevronRight size={15} /></span>
      <span className="chart-placeholder-empty"><Activity size={20} /><span>{description}</span></span>
      <DataFreshness source={source} timestamp={timestamp} intervalMinutes={intervalMinutes} />
    </button>
  )
}

export function TrendChart({
  result,
  loading,
  error,
  intervalMinutes,
  onRetry,
  onPoint,
}: {
  result?: StorageHistory
  loading: boolean
  error: unknown
  intervalMinutes: number
  onRetry: () => void
  onPoint: (timestamp: string) => void
}) {
  const points = result?.points ?? []
  const clusterSeries = (result?.clusters ?? []).filter((cluster) =>
    cluster.points.some((point) => point.used_bytes !== null || point.total_bytes !== null),
  )
  const chartRows = new Map<
    string,
    { timestamp: string; [key: string]: string | number | null }
  >()
  clusterSeries.forEach((cluster, index) => {
    for (const point of cluster.points) {
      const row = chartRows.get(point.timestamp) ?? { timestamp: point.timestamp }
      row[`used_${index}`] = point.used_bytes
      row[`total_${index}`] = point.total_bytes
      chartRows.set(point.timestamp, row)
    }
  })
  const chartPoints = clusterSeries.length
    ? [...chartRows.values()].sort((first, second) =>
      String(first.timestamp).localeCompare(String(second.timestamp)),
    )
    : points
  const hasData = clusterSeries.length > 0
    || points.some((point) => point.used_bytes !== null || point.total_bytes !== null)
  return (
    <section className="detail-panel chart-panel storage-trend-panel">
      <div className="panel-title-row">
        <div><h2>Storage trend</h2><p>Per-cluster capacity from Azure Monitor measurements.</p></div>
      </div>
      {result?.status === 'partial' && (
        <div className="warning-banner" role="status">
          <AlertTriangle size={16} /><span>{result.warnings.join('. ') || 'Some storage measurements are incomplete.'}</span>
        </div>
      )}
      {loading ? (
        <div className="chart-empty"><span className="loading-line" /> Loading storage history…</div>
      ) : error ? (
        <ErrorState error={error} onRetry={onRetry} />
      ) : result?.status === 'no_clusters' ? (
        <div className="chart-empty"><CircleHelp size={20} /><span>No accessible clusters are available.</span></div>
      ) : !hasData ? (
        <div className="chart-empty"><CircleHelp size={20} /><span>{result?.reason || 'Storage history has not been collected for this period.'}</span></div>
      ) : (
        <>
          <div className="chart-wrap" role="img" aria-label="Storage capacity and used bytes over time">
            <ResponsiveContainer width="100%" height="100%">
              <LineChart
                data={chartPoints}
                onClick={(state) => {
                  if (typeof state.activeLabel === 'string') onPoint(state.activeLabel)
                }}
              >
                <CartesianGrid strokeDasharray="3 5" vertical={false} stroke="var(--chart-grid)" />
                <XAxis dataKey="timestamp" tickLine={false} axisLine={false} tick={{ fill: 'var(--muted)', fontSize: 9 }} tickFormatter={(value: string) => formatChartTime(value)} />
                <YAxis tickLine={false} axisLine={false} tick={{ fill: 'var(--muted)', fontSize: 9 }} tickFormatter={(value: number) => formatOptionalBytes(value)} />
                <Legend verticalAlign="bottom" height={28} wrapperStyle={{ fontSize: 10 }} />
                <Tooltip
                  contentStyle={{ background: 'var(--surface)', border: '1px solid var(--border)', borderRadius: 9, color: 'var(--text)' }}
                  labelFormatter={(value) => formatDate(String(value))}
                  formatter={(value, name) => [value === null || value === undefined ? '—' : formatOptionalBytes(Number(value)), String(name)]}
                />
                {clusterSeries.length ? clusterSeries.flatMap((cluster, index) => {
                  const color = STORAGE_CHART_COLORS[index % STORAGE_CHART_COLORS.length]
                  return [
                    <Line
                      key={`${cluster.cluster_id}-used`}
                      dataKey={`used_${index}`}
                      name={`${cluster.cluster_name} used`}
                      stroke={color}
                      strokeWidth={2}
                      dot={{ r: 2 }}
                      connectNulls={false}
                      activeDot={{ r: 4 }}
                    />,
                    <Line
                      key={`${cluster.cluster_id}-total`}
                      dataKey={`total_${index}`}
                      name={`${cluster.cluster_name} capacity`}
                      stroke={color}
                      strokeDasharray="4 4"
                      strokeWidth={2}
                      dot={{ r: 2 }}
                      connectNulls={false}
                      activeDot={{ r: 4 }}
                    />,
                  ]
                }) : (
                  <>
                    <Line
                      dataKey="used_bytes"
                      name="Used"
                      stroke="var(--accent)"
                      strokeWidth={2}
                      dot={{ r: 2 }}
                      connectNulls={false}
                      activeDot={{ r: 4 }}
                    />
                    <Line
                      dataKey="total_bytes"
                      name="Capacity"
                      stroke="var(--accent2)"
                      strokeWidth={2}
                      dot={{ r: 2 }}
                      connectNulls={false}
                      activeDot={{ r: 4 }}
                    />
                  </>
                )}
              </LineChart>
            </ResponsiveContainer>
          </div>
          <div className="sr-only" aria-label="Storage trend data points">
            {chartPoints.map((point) => (
              <button key={point.timestamp} onClick={() => onPoint(point.timestamp)}>
                Open storage view at {formatDate(point.timestamp)}
              </button>
            ))}
          </div>
        </>
      )}
      <DataFreshness
        source={result?.source || 'Azure Monitor Metrics'}
        timestamp={result?.queried_at ?? null}
        intervalMinutes={intervalMinutes}
        timestampLabel={result?.queried_at ? 'Last checked' : undefined}
      />
    </section>
  )
}

export function EventCharts({
  result, loading, error, onRetry, clusters, activeErrors, activeWarnings, coverage, onOpenRoute,
}: {
  result?: EventsResponse
  loading: boolean
  error: unknown
  onRetry: () => void
  clusters: Cluster[]
  activeErrors: number | null
  activeWarnings: number | null
  coverage: { event_clusters: number; expected_clusters: number }
  onOpenRoute: (path: string) => void
}) {
  const daily = result?.daily
  const dailyPoints = useMemo(() => {
    if (!result || !daily?.points.length) return []
    const start = Date.parse(`${result.start.slice(0, 10)}T00:00:00Z`)
    const end = Date.parse(`${result.end.slice(0, 10)}T00:00:00Z`)
    if (!Number.isFinite(start) || !Number.isFinite(end) || end < start || end - start > 366 * 86_400_000) return daily.points
    const byDay = new Map(daily.points.map((point) => [point.day, point]))
    const points = []
    for (let time = start; time <= end; time += 86_400_000) {
      const day = new Date(time).toISOString().slice(0, 10)
      points.push(byDay.get(day) ?? { day, critical: 0, error: 0, warning: 0 })
    }
    return points
  }, [daily, result])
  const active = [
    { name: 'Critical', value: activeErrors, color: 'var(--crit)' },
    { name: 'Warning', value: activeWarnings, color: 'var(--warn)' },
  ]
  const affected = clusters.filter((cluster) =>
    (cluster.active_errors ?? 0) > 0 || (cluster.active_warnings ?? 0) > 0,
  )
  return (
    <>
      <section className="detail-panel chart-panel">
        <div className="panel-title-row"><div><h2>Errors & warnings per day</h2><p>Log Analytics event occurrences per UTC day in the selected period; not current health counts.</p></div><button className="text-button" onClick={() => onOpenRoute('/events')}>Events <ChevronRight size={14} /></button></div>
        {loading ? <div className="chart-empty">Loading event history…</div>
          : error ? <ErrorState error={error} onRetry={onRetry} />
          : result?.status === 'unconfigured' ? <div className="chart-empty">No Log Analytics workspace is configured.</div>
          : result?.status === 'no_clusters' ? <div className="chart-empty">No accessible clusters are available.</div>
          : !daily || daily.status === 'unavailable' ? <div className="chart-empty">Daily event history could not be queried.</div>
          : <>
              {daily.status === 'partial' && <div className="warning-banner" role="status">Some workspaces could not be queried; event counts are partial.</div>}
              {daily.points.length === 0 ? <div className="chart-empty">No matching events in this period. Current health counts can still be nonzero.</div>
                : <div className="chart-wrap" role="img" aria-label="Daily Log Analytics event occurrences by severity">
                    <ResponsiveContainer width="100%" height="100%">
                      <BarChart data={dailyPoints}>
                        <CartesianGrid strokeDasharray="3 5" vertical={false} stroke="var(--chart-grid)" />
                        <XAxis dataKey="day" tickLine={false} axisLine={false} tick={{ fill: 'var(--muted)', fontSize: 9 }} />
                        <YAxis allowDecimals={false} tickLine={false} axisLine={false} tick={{ fill: 'var(--muted)', fontSize: 9 }} />
                        <Tooltip contentStyle={{ background: 'var(--surface)', border: '1px solid var(--border)', color: 'var(--text)' }} />
                        <Legend wrapperStyle={{ fontSize: 10 }} />
                        <Bar dataKey="critical" name="Critical" stackId="events" fill="var(--crit)" />
                        <Bar dataKey="error" name="Error" stackId="events" fill="var(--crit2)" />
                        <Bar dataKey="warning" name="Warning" stackId="events" fill="var(--warn)" />
                      </BarChart>
                    </ResponsiveContainer>
                  </div>}
            </>}
        <p className="chart-source">Source: Log Analytics Event table{result?.queried_at ? ` · Last checked: ${formatDate(result.queried_at)}` : ''} · workspace retention and ingestion delay apply. Overlapping workspaces may count events more than once.</p>
      </section>
      <section className="detail-panel chart-panel">
        <div className="panel-title-row"><div><h2>Current health severity</h2><p>Latest Azure Local Insights critical and warning health counts, not event history or Azure Monitor alerts.</p></div></div>
        <p className="chart-source">{coverage.event_clusters}/{coverage.expected_clusters} clusters report health counts.</p>
        {activeErrors === null && activeWarnings === null
          ? <div className="chart-empty">Current Insights health counts are unavailable.</div>
          : <>
              <div className="health-distribution" role="img" aria-label={`Current health counts: ${formatOptional(activeErrors)} critical, ${formatOptional(activeWarnings)} warning`}>
                {(activeErrors ?? 0) + (activeWarnings ?? 0) > 0 && <div className="health-donut">
                  <ResponsiveContainer width="100%" height="100%">
                    <PieChart><Pie data={active.filter((item) => item.value !== null)} dataKey="value" nameKey="name" innerRadius="60%" outerRadius="85%">
                      {active.filter((item) => item.value !== null).map((item) => <Cell key={item.name} fill={item.color} />)}
                    </Pie><Tooltip /></PieChart>
                  </ResponsiveContainer>
                </div>}
                <div className="health-counts">{active.map((item) => <span key={item.name}><i style={{ background: item.color }} />{item.name}: <strong>{formatOptional(item.value)}</strong></span>)}</div>
              </div>
              {affected.map((cluster) => <button className="health-cluster" key={cluster.id} onClick={() => onOpenRoute(`/clusters/${encodeURIComponent(cluster.id)}`)}>
                <span>{cluster.name}</span><span>{formatOptional(cluster.active_errors)} critical · {formatOptional(cluster.active_warnings)} warning</span><ChevronRight size={14} />
              </button>)}
            </>}
        <p className="chart-source">Source: Azure Local Insights · details of individual health faults are not included in these counts.</p>
      </section>
    </>
  )
}

export function NotificationBell({
  clusters, loading, error, onRetry, onOpenRoute,
}: {
  clusters: Cluster[]
  loading: boolean
  error?: unknown
  onRetry: () => void
  onOpenRoute: (path: string) => void
}) {
  const [open, setOpen] = useState(false)
  const container = useRef<HTMLDivElement>(null)
  const button = useRef<HTMLButtonElement>(null)
  useEffect(() => {
    if (!open) return
    const closeOutside = (event: PointerEvent) => {
      if (event.target instanceof Node && !container.current?.contains(event.target)) setOpen(false)
    }
    document.addEventListener('pointerdown', closeOutside)
    return () => document.removeEventListener('pointerdown', closeOutside)
  }, [open])
  const notifications = clusters.flatMap((cluster) => {
    const path = `/clusters/${encodeURIComponent(cluster.id)}`
    const items = []
    if (typeof cluster.active_errors === 'number' && cluster.active_errors > 0) items.push({
      id: `${cluster.id}:error`, label: `${formatNumber(cluster.active_errors)} critical health error(s)`,
      source: 'Azure Local Insights', name: cluster.name, path: `${path}?tab=events`, tone: 'error',
    })
    if (typeof cluster.active_warnings === 'number' && cluster.active_warnings > 0) items.push({
      id: `${cluster.id}:warning`, label: `${formatNumber(cluster.active_warnings)} health warning(s)`,
      source: 'Azure Local Insights', name: cluster.name, path: `${path}?tab=events`, tone: 'warning',
    })
    if (cluster.update_status === 'available') items.push({
      id: `${cluster.id}:update`, label: 'Cluster update available',
      source: 'Azure Local update summary', name: cluster.name, path: `${path}?tab=updates`, tone: 'update',
    })
    return items
  })
  const incomplete = clusters.some((cluster) =>
    cluster.active_errors === null || cluster.active_warnings === null
    || !['available', 'up_to_date'].includes(cluster.update_status),
  )
  return (
    <div className="notification-menu" ref={container} onBlur={(event) => {
      if (!event.currentTarget.contains(event.relatedTarget)) setOpen(false)
    }} onKeyDown={(event) => {
      if (event.key === 'Escape') {
        setOpen(false)
        button.current?.focus()
      }
    }}>
      <button className="icon-button notification-bell" ref={button} aria-label={`Notifications: ${notifications.length} items`} aria-expanded={open} aria-controls="notifications-panel" onClick={() => setOpen((value) => !value)}>
        <Bell size={18} />
        {!loading && !error && notifications.length > 0 && <span className="notification-badge" aria-hidden="true">{notifications.length > 99 ? '99+' : notifications.length}</span>}
      </button>
      {open && <section className="notification-panel" id="notifications-panel" aria-label="Notifications">
        <h2>Notifications</h2>
        <p>Current cluster health and updates for the accessible clusters in this view. Not an unread-message count.</p>
        {loading ? <p>Loading notifications…</p>
          : error ? <ErrorState error={error} onRetry={onRetry} />
          : <>
              {incomplete && <p role="status">Some health or update data is unavailable; this list may be incomplete.</p>}
              {notifications.length === 0 && <p>{clusters.length === 0 ? 'No accessible clusters in this view.' : incomplete ? 'No notifications in the available data.' : 'No current errors, warnings or cluster updates.'}</p>}
              {notifications.map((item) => <button key={item.id} className={`notification-item notification-${item.tone}`} onClick={() => {
                setOpen(false)
                onOpenRoute(item.path)
              }}>
                {item.tone === 'update' ? <PackageCheck size={17} /> : <TriangleAlert size={17} />}
                <span><strong>{item.name}</strong><span>{item.label}</span><small>{item.source}</small></span><ChevronRight size={14} />
              </button>)}
              <p>Health counts do not include individual fault details or guarantee matching historical events.</p>
            </>}
      </section>}
    </div>
  )
}

const ALERT_SEVERITIES: Record<string, string> = {
  Sev0: 'Critical', Sev1: 'Error', Sev2: 'Warning', Sev3: 'Informational', Sev4: 'Verbose',
}

export function MetricHistoryChart({
  history,
  title,
  description,
  loading,
  error,
  onRetry,
  preference,
  nodeName,
  virtualMachine,
  showMetricPicker = false,
}: {
  history: HistoryRecord[]
  title: string
  description: string
  loading: boolean
  error: unknown
  onRetry: () => void
  preference: 'cpu' | 'vm-cpu' | 'memory' | 'all'
  nodeName?: string
  virtualMachine?: VirtualMachine
  showMetricPicker?: boolean
}) {
  const [selectedMetric, setSelectedMetric] = useState('')
  const metrics = historyMetricOptions(
    history,
    nodeName,
    preference === 'memory',
    virtualMachine,
  )
  const defaultMetric = preferredMetricName(metrics, preference)
  const metric = metrics.includes(selectedMetric) ? selectedMetric : defaultMetric
  const chart = metric
    ? buildMetricHistory(history, metric, nodeName, virtualMachine)
    : { series: [], data: [] }
  const unit = chart.series[0]?.unit ?? ''
  const isPercent = unit.toLowerCase().includes('percent')

  return (
    <section className="detail-panel chart-panel">
      <div className="panel-title-row">
        <div><h2>{title}</h2><p>{description}</p>{metric && <p>Metric: {metric} · Unit: {unit || 'Unavailable'}</p>}</div>
        {showMetricPicker && metrics.length > 0 && (
          <label className="metric-picker">
            <span>Metric</span>
            <select
              aria-label="Metric"
              value={metric}
              onChange={(event) => setSelectedMetric(event.target.value)}
            >
              {metrics.map((name) => <option key={name} value={name}>{name}</option>)}
            </select>
          </label>
        )}
      </div>
      {/^vm memory assigned$/i.test(metric) && <p className="chart-source">Assigned memory is runtime allocation, not guest usage or configured startup memory. Historical Total/Count samples are excluded because they sum measurements rather than report capacity.</p>}
      {loading ? (
        <div className="chart-empty"><span className="loading-line" /> Loading metric history…</div>
      ) : error ? (
        <ErrorState error={error} onRetry={onRetry} />
      ) : !chart.data.length ? (
        <div className="chart-empty">
          <Activity size={21} />
          <span>
            {preference === 'cpu' || preference === 'vm-cpu'
              ? `No historical CPU data is available${virtualMachine ? ` for ${virtualMachine.name}` : ''} in this period.`
              : nodeName || virtualMachine
              ? `No historical ${preference === 'memory' ? 'memory' : 'metric'} data is available for ${nodeName ?? virtualMachine?.name} in this period.`
              : preference === 'memory'
                ? 'No historical memory data is available for this period.'
                : 'No metric history is available for this period.'}
          </span>
        </div>
      ) : (
        <div className="chart-wrap" role="img" aria-label={`${metric} history (${unit || 'unit unavailable'})`}>
          <ResponsiveContainer width="100%" height="100%">
            <LineChart data={chart.data}>
              <CartesianGrid strokeDasharray="3 5" vertical={false} stroke="var(--chart-grid)" />
              <XAxis dataKey="timestamp" tickLine={false} axisLine={false} tick={{ fill: 'var(--muted)', fontSize: 10 }} tickFormatter={formatChartTime} />
              <YAxis
                domain={isPercent ? [0, 100] : ['auto', 'auto']}
                tickLine={false}
                axisLine={false}
                tick={{ fill: 'var(--muted)', fontSize: 10 }}
                tickFormatter={(value: number) => formatMetricHistoryValue(value, unit)}
              />
              <Legend verticalAlign="bottom" height={28} wrapperStyle={{ fontSize: 10 }} />
              <Tooltip
                contentStyle={{ background: 'var(--surface)', border: '1px solid var(--border)', borderRadius: 9, color: 'var(--text)' }}
                labelStyle={{ color: 'var(--muted)' }}
                labelFormatter={(value) => formatDate(String(value))}
                formatter={(value, name) => {
                  const series = chart.series.find((item) => item.label === String(name))
                  return [
                    formatMetricHistoryValue(Number(value), series?.unit ?? unit),
                    String(name),
                  ]
                }}
              />
              {chart.series.map((series, index) => (
                <Line
                  key={series.key}
                  type="monotone"
                  dataKey={series.key}
                  name={series.label}
                  stroke={CHART_COLORS[index % CHART_COLORS.length]}
                  strokeWidth={2}
                  dot={false}
                  connectNulls={false}
                  activeDot={{ r: 4 }}
                />
              ))}
            </LineChart>
          </ResponsiveContainer>
        </div>
      )}
    </section>
  )
}

function MonitorAlertsPanel({ clusterId, start, end }: { clusterId: string; start: Date; end: Date }) {
  const [condition, setCondition] = useState('Fired')
  const [severity, setSeverity] = useState('all')
  const params = new URLSearchParams({ start: start.toISOString(), end: end.toISOString(), condition, severity })
  if (clusterId) params.set('cluster_id', clusterId)
  const query = useQuery({
    queryKey: ['monitor-alerts', clusterId, params.toString()],
    queryFn: () => api<{ status: string; alerts: MonitorAlert[]; truncated: boolean }>(`/api/alerts?${params}`),
    refetchInterval: 5 * 60 * 1000,
  })
  return (
    <section className="detail-panel events-panel" aria-label="Azure Monitor alerts">
      <div className="panel-title-row"><div>
        <h2>Azure Monitor alerts</h2>
        <p>Alert instances fired in the selected time range. Azure retains these for 30 days.</p>
      </div></div>
      <div className="filters">
        <select aria-label="Alert condition" value={condition} onChange={(event) => setCondition(event.target.value)}>
          <option value="all">All conditions</option><option>Fired</option><option>Resolved</option>
        </select>
        <select aria-label="Alert severity" value={severity} onChange={(event) => setSeverity(event.target.value)}>
          <option value="all">All severities</option>
          {Object.entries(ALERT_SEVERITIES).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
        </select>
      </div>
      {query.isLoading ? <div className="event-empty">Loading alerts…</div>
        : query.isError ? <ErrorState error={query.error} onRetry={() => void query.refetch()} />
        : query.data?.status === 'no_clusters' ? <div className="event-empty">No accessible clusters are available.</div>
        : !query.data?.alerts.length ? <div className="event-empty">No Azure Monitor alerts match this period and these filters.</div>
        : (
          <div className="inventory-table">
            <div className="inventory-row inventory-heading alert-row"><span>Alert name</span><span>Severity</span><span>Condition</span><span>Cluster</span><span>Target</span><span>Fired at</span></div>
            {query.data.alerts.map((alert) => (
              <div className="inventory-row alert-row" key={`${alert.id}:${alert.target_resource_id}`}>
                <strong>{alert.name}</strong><span>{ALERT_SEVERITIES[alert.severity] ?? alert.severity}</span>
                <span>{alert.condition}</span><span>{alert.cluster_name}</span>
                <span>{targetResourceName(alert.target_resource_id ?? '') || alert.cluster_name}</span>
                <span>{formatDate(alert.fired_at)}</span>
              </div>
            ))}
            {query.data.truncated && <p role="status">Showing the latest {query.data.alerts.length} matches. Narrow the time range to see more.</p>}
          </div>
        )}
    </section>
  )
}

export function EventsTable({
  result,
  intervalMinutes,
  onOpenRoute,
  onOpenEvent,
  onRetry,
  selectedSeverity = 'all',
  onSeverityChange,
  loading = false,
  error,
}: {
  result?: EventsResponse
  intervalMinutes: number
  onOpenRoute: (path: string) => void
  onOpenEvent: (event: MonitoringEvent) => void
  onRetry: () => void
  selectedSeverity?: string
  onSeverityChange?: (severity: string) => void
  loading?: boolean
  error?: unknown
}) {
  const queryError = error as ApiError | undefined
  const events = result?.events ?? []
  return (
    <section className="detail-panel events-panel">
      <div className="panel-title-row">
        <div><h2>Recent errors & warnings</h2><p>Log Analytics events in the selected period. Current Insights health counts are separate and may not have a matching event here.</p></div>
        <button className="text-button" onClick={() => onOpenRoute('/events')}>All events <ChevronRight size={14} /></button>
      </div>
      {onSeverityChange && (
        <div className="event-filters" aria-label="Filter by severity">
          {[
            ['all', 'All'],
            ['critical', 'Critical'],
            ['error', 'Errors'],
            ['warning', 'Warnings'],
          ].map(([value, label]) => (
            <button
              key={value}
              className={selectedSeverity === value ? 'event-filter-active' : ''}
              aria-pressed={selectedSeverity === value}
              onClick={() => onSeverityChange(value)}
            >
              {label}
            </button>
          ))}
        </div>
      )}
      {result?.status === 'partial' && (
        <div className="warning-banner" role="status">
          <AlertTriangle size={16} /><span>Some configured workspaces could not be queried; the results are partial.</span>
        </div>
      )}
      {loading ? (
        <div className="event-empty" aria-label="Loading events"><span className="loading-line" /> Loading events…</div>
      ) : error ? (
        <div className="event-empty event-error" role="alert">
          <CircleHelp size={18} />
          <span>{queryError?.message || 'Event query failed'}{queryError?.correlationId ? ` · Correlation ID: ${queryError.correlationId}` : ''}</span>
          <button className="button button-secondary" onClick={onRetry}>{t('retry')}</button>
        </div>
      ) : result?.status === 'unconfigured' ? (
        <div className="event-empty"><CircleHelp size={18} /><span>Unavailable: no Log Analytics workspace is configured.</span></div>
      ) : result?.status === 'no_clusters' ? (
        <div className="event-empty"><CircleHelp size={18} /><span>No accessible clusters are available.</span></div>
      ) : events.length === 0 ? (
        <div className="event-empty"><CircleHelp size={18} /><span>{result?.reason || t('noEvents')}</span></div>
      ) : (
        <>
          <div className="inventory-table event-table">
            <div className="inventory-row inventory-heading event-table-row">
              <span>Severity</span><span>Time</span><span>Cluster</span><span>Node</span><span>Message</span><span>Source</span>
            </div>
            {events.map((event) => (
              <button
                className="inventory-row inventory-row-button event-table-row"
                key={event.id}
                onClick={() => onOpenEvent(event)}
                aria-label={`Open ${event.severity} event for ${event.cluster_name}: ${event.message}`}
              >
                <span><StatusPill status={event.severity} /></span>
                <span>{formatDate(event.last_seen)}</span>
                <span>{event.cluster_name}</span>
                <span>{event.node || '—'}</span>
                <span className="event-message">{event.message || '—'}</span>
                <span>{event.source || '—'}</span>
              </button>
            ))}
          </div>
        </>
      )}
      <DataFreshness
        source={result?.source || 'Log Analytics Event table'}
        timestamp={result?.queried_at ?? null}
        intervalMinutes={intervalMinutes}
        timestampLabel={result?.queried_at ? 'Last checked' : undefined}
      />
    </section>
  )
}

export function DetailDrawer({ title, body, onClose }: { title: string; body: string; onClose: () => void }) {
  return (
    <>
      <button className="drawer-backdrop" onClick={onClose} aria-label="Close details" />
      <aside className="detail-drawer" role="dialog" aria-modal="true" aria-labelledby="drawer-title">
        <div className="drawer-heading"><h2 id="drawer-title">{title}</h2><button className="icon-button" onClick={onClose} aria-label="Close">×</button></div>
        <pre>{body}</pre>
      </aside>
    </>
  )
}

function Dashboard({
  data,
  personalPanel,
  events,
  eventsLoading,
  eventsError,
  eventSeverity,
  eventsUnavailable,
  storageHistory,
  storageLoading,
  storageError,
  storageUnavailable,
  loading,
  filters,
  subscriptions,
  resourceGroups,
  route,
  searchTerm,
  collectionIntervalMinutes,
  updateCollectionIntervalMinutes,
  staleLimitMs,
  onFilterChange,
  onSelectCluster,
  onOpenRoute,
  onOpenEvent,
  onEventsRetry,
  onSeverityChange,
  onStorageRetry,
  onStoragePoint,
  onRefresh,
}: {
  data: DashboardData
  personalPanel: ReactNode
  events?: EventsResponse
  eventsLoading: boolean
  eventsError: unknown
  eventsUnavailable: boolean
  eventSeverity: string
  storageHistory?: StorageHistory
  storageLoading: boolean
  storageError: unknown
  storageUnavailable: boolean
  loading: boolean
  filters: { subscription: string; resourceGroup: string; health: string }
  subscriptions: string[]
  resourceGroups: string[]
  route: string
  searchTerm: string
  collectionIntervalMinutes: number
  updateCollectionIntervalMinutes: number
  staleLimitMs: number
  onFilterChange: (field: 'subscription' | 'resourceGroup' | 'health', value: string) => void
  onSelectCluster: (cluster: Cluster) => void
  onOpenRoute: (path: string) => void
  onOpenEvent: (event: MonitoringEvent) => void
  onEventsRetry: () => void
  onSeverityChange: (severity: string) => void
  onStorageRetry: () => void
  onStoragePoint: (timestamp: string) => void
  onRefresh: () => void
}) {
  const clusters = data.clusters.filter((cluster) => {
    if (!searchTerm) return true
    return `${cluster.name} ${cluster.resource_group || ''}`.toLocaleLowerCase('en-US').includes(searchTerm.toLocaleLowerCase('en-US'))
  })
  const overview = route === '/'
  const dataReason = 'Unavailable: not collected by the current API'
  const coverageText = (reported: number, metric: string) => (
    data.metric_coverage.expected_clusters === 0
      ? `No cluster ${metric} data`
      : `${reported}/${data.metric_coverage.expected_clusters} clusters report ${metric}`
  )

  return (
    <>
      <div className="page-heading">
        <div>
          <div className="eyebrow"><span className="eyebrow-dot" /> AZURE LOCAL · OPERATIONS</div>
          <h1>{overview ? 'Overview' : 'Clusters'}</h1>
          <p className="page-subtitle">{overview ? 'Operational status and capacity for the clusters you can access.' : 'Cluster inventory from the latest collected Azure data.'}</p>
        </div>
        <button className="button button-secondary refresh-button" onClick={onRefresh} disabled={loading}>
          <RefreshCw size={15} className={loading ? 'spin' : ''} /> Refresh
        </button>
      </div>

      {personalPanel}
      {overview && (
        loading ? (
          <>
            <LoadingKpis />
            <div className="charts-grid chart-skeletons"><div /><div /><div /></div>
          </>
        ) : (
        <>
          <section className="kpi-grid" aria-label="Fleet KPIs">
            <KpiCard label="Clusters" value={formatNumber(data.total_clusters)} detail={`${formatOptional(data.health_counts.healthy)} healthy · ${formatOptional(data.stale_clusters)} stale`} icon={<Server size={17} />} accent="blue" onClick={() => onOpenRoute('/clusters')} chips={[
              { label: `${formatOptional(data.health_counts.critical)} critical`, path: '/clusters?health=critical', tone: 'crit', onNavigate: onOpenRoute },
              { label: `${formatOptional(data.health_counts.warning)} warning`, path: '/clusters?health=warning', tone: 'warn', onNavigate: onOpenRoute },
            ]} />
            <KpiCard label="Running VMs (Insights)" value={formatOptional(data.running_vms)} detail={`${formatOptional(data.total_vms)} total (inventory or Insights) · ${coverageText(data.metric_coverage.vm_state_clusters, 'VM states')}`} icon={<Cpu size={17} />} accent="green" title="Insights counts may include infrastructure VMs and cannot be compared directly with Azure Local VM inventory." onClick={() => onOpenRoute('/vms')} />
            <KpiCard label="Storage used" value={data.storage_used_percent === null ? '—' : `${formatNumber(data.storage_used_percent)}%`} detail={data.storage_used_percent === null ? coverageText(data.metric_coverage.storage_clusters, 'storage values') : `${formatOptionalBytes(data.used_storage_bytes)} of ${formatOptionalBytes(data.total_storage_bytes)} · ${coverageText(data.metric_coverage.storage_clusters, 'storage values')}`} icon={<HardDrive size={17} />} accent="amber" title={data.storage_used_percent === null ? dataReason : undefined} onClick={() => onOpenRoute('/storage')} />
            <KpiCard label="Current critical / warning" value={`${formatOptional(data.active_errors)} / ${formatOptional(data.active_warnings)}`} detail={`Insights health counts · ${coverageText(data.metric_coverage.event_clusters, 'health counts')}`} icon={<TriangleAlert size={17} />} accent="red" title="Current Insights health counts, not event history or Azure Monitor alert instances." onClick={() => onOpenRoute('/clusters')} />
            <KpiCard label="Cluster updates available" value={formatOptional(data.updates_available)} detail={data.updates_available === null ? 'Status unknown: update data has not been collected' : 'Available Azure Local cluster updates'} icon={<FileClock size={17} />} accent="violet" onClick={() => onOpenRoute('/updates')} />
            <KpiCard label="Average uptime" value={formatUptime(data.average_uptime_seconds)} detail={data.average_uptime_seconds === null ? 'Unavailable: uptime has not been collected' : 'Average across reported nodes'} icon={<Clock3 size={17} />} accent="slate" title={data.average_uptime_seconds === null ? 'Not collected yet' : undefined} onClick={() => onOpenRoute('/clusters')} />
          </section>
          <DataFreshness source="Azure Local collector" timestamp={data.last_successful_collection} intervalMinutes={collectionIntervalMinutes} />
          {data.collection_failures.length > 0 && (
            <button className="warning-banner" onClick={() => onOpenRoute('/collector')}>
              <AlertTriangle size={17} />
              <span>{formatNumber(data.collection_failures.length)} collection error(s). Open collector status.</span>
              <ChevronRight size={15} />
            </button>
          )}
          <div className="charts-grid" aria-label="Monitoring charts">
            <TrendChart
              result={storageHistory}
              loading={storageLoading}
              error={storageUnavailable ? storageError : undefined}
              intervalMinutes={collectionIntervalMinutes}
              onRetry={onStorageRetry}
              onPoint={onStoragePoint}
            />
            <EventCharts result={events} loading={eventsLoading} error={eventsUnavailable ? eventsError : undefined} onRetry={onEventsRetry} clusters={data.clusters} activeErrors={data.active_errors} activeWarnings={data.active_warnings} coverage={data.metric_coverage} onOpenRoute={onOpenRoute} />
          </div>
          <EventsTable
            result={events}
            intervalMinutes={collectionIntervalMinutes}
            onOpenRoute={onOpenRoute}
            onOpenEvent={onOpenEvent}
            onRetry={onEventsRetry}
            selectedSeverity={eventSeverity}
            onSeverityChange={onSeverityChange}
            loading={eventsLoading}
            error={eventsUnavailable ? eventsError : undefined}
          />
        </>
        )
      )}

      <section className="cluster-section">
        <div className="section-heading">
          <div>
            <h2>Clusters <span className="count-chip">{loading ? '—' : formatNumber(clusters.length)}</span></h2>
            <p>Health is shown only when reported by Insights.</p>
          </div>
          <div className="filters" aria-label="Clusterfilters">
            <div className="filter-chips">
              {[
                { label: 'All', value: '' },
                { label: 'Critical', value: 'critical' },
                { label: 'Warning', value: 'warning' },
                { label: 'Update available', value: 'updates' },
              ].map((chip) => (
                <button
                  key={chip.value}
                  className={`filter-chip ${filters.health === chip.value ? 'filter-chip-active' : ''}`}
                  onClick={() => chip.value === 'updates' ? onOpenRoute('/updates') : onFilterChange('health', chip.value)}
                >
                  {chip.label}
                </button>
              ))}
            </div>
            <select aria-label="Filter by subscription" value={filters.subscription} onChange={(event) => onFilterChange('subscription', event.target.value)}>
              <option value="">All subscriptions</option>
              {subscriptions.map((subscription) => <option key={subscription} value={subscription}>{subscription}</option>)}
            </select>
            <select aria-label="Filter by resource group" value={filters.resourceGroup} onChange={(event) => onFilterChange('resourceGroup', event.target.value)}>
              <option value="">All resource groups</option>
              {resourceGroups.map((resourceGroup) => <option key={resourceGroup} value={resourceGroup}>{resourceGroup}</option>)}
            </select>
          </div>
        </div>

        {loading && clusters.length === 0 ? (
          <LoadingCards />
        ) : clusters.length === 0 ? (
          <EmptyState
            title={searchTerm || filters.health || filters.resourceGroup || filters.subscription ? 'No results' : t('noClusters')}
            reason={data.total_clusters === 0 ? 'No accessible cluster data has been received. Check the subscription scope and collector status.' : 'No clusters match the selected filters.'}
            action="Clear filters"
            onAction={() => onOpenRoute('/clusters')}
          />
        ) : (
          <div className="cluster-grid">
            {clusters.map((cluster) => (
              <ClusterTile
                key={cluster.id}
                cluster={cluster}
                storageThresholds={data.storage_thresholds}
                collectionIntervalMinutes={collectionIntervalMinutes}
                updateCollectionIntervalMinutes={updateCollectionIntervalMinutes}
                staleLimitMs={staleLimitMs}
                onSelect={() => onSelectCluster(cluster)}
                onOpenRoute={onOpenRoute}
              />
            ))}
          </div>
        )}
      </section>
    </>
  )
}

export function ClusterTile({
  cluster,
  storageThresholds,
  collectionIntervalMinutes,
  updateCollectionIntervalMinutes,
  staleLimitMs,
  onSelect,
  onOpenRoute,
}: {
  cluster: Cluster
  storageThresholds: StorageThresholds
  collectionIntervalMinutes: number
  updateCollectionIntervalMinutes: number
  staleLimitMs: number
  onSelect: () => void
  onOpenRoute: (path: string) => void
}) {
  const currentTime = useCurrentTime()
  const collectedAge = cluster.last_collected_at ? currentTime - Date.parse(cluster.last_collected_at) : Number.NaN
  const stale = !Number.isFinite(collectedAge) || collectedAge > staleLimitMs
  const storagePercent = cluster.storage_used_percent ?? null
  const path = `/clusters/${encodeURIComponent(cluster.id)}`

  return (
    <article className={`cluster-card cluster-${cluster.health_status || 'unknown'}`}>
      <button className="cluster-card-open" onClick={onSelect} aria-label={`Open cluster ${cluster.name}`}>
        <span className="cluster-card-heading">
          <span className="cluster-icon"><Server size={18} /></span>
          <span className="cluster-title"><strong>{cluster.name}</strong><small>{cluster.location || 'Location unavailable'}</small></span>
          <ChevronRight className="card-chevron" size={18} />
        </span>
        <span className="cluster-meta">{cluster.resource_group || 'Resource group unavailable'}</span>
        <span className="badge-row">
          <StatusBadge status={cluster.health_status} />
          <ConnectivityBadge cluster={cluster} />
          <span className={`monitor-badge ${stale ? 'monitor-stale' : ''}`} title={stale ? 'Collection is older than twice the configured interval' : 'Collection is current'}>
            <span className="small-dot" /> {stale ? 'Stale' : 'Current'}
          </span>
        </span>
      </button>
      <div className="cluster-metrics">
        <button onClick={() => onOpenRoute(`${path}?tab=nodes`)}><span>Nodes</span><strong title={cluster.node_count === null ? 'Not collected yet' : undefined}>{formatOptional(cluster.node_count)}</strong></button>
        <button onClick={() => onOpenRoute(`${path}?tab=vms`)}><span>VMs <small>{formatOptional(cluster.running_vm_count)} running</small></span><strong title={cluster.vm_count === null ? 'Not collected yet' : 'Total virtual machines'}>{formatOptional(cluster.vm_count)}</strong></button>
        <button onClick={() => onOpenRoute(`${path}?tab=events&severity=critical`)} className="metric-critical"><span>Errors</span><strong title={cluster.active_errors === null ? 'Unavailable: no event metrics in Log Analytics' : undefined}>{formatOptional(cluster.active_errors)}</strong></button>
        <button onClick={() => onOpenRoute(`${path}?tab=events&severity=warning`)} className="metric-warning"><span>Warnings</span><strong title={cluster.active_warnings === null ? 'Unavailable: no event metrics in Log Analytics' : undefined}>{formatOptional(cluster.active_warnings)}</strong></button>
      </div>
      <button className="storage-action" onClick={() => onOpenRoute(`${path}?tab=storage`)}>
        <StorageMeter
          percent={storagePercent}
          usedBytes={cluster.used_storage_bytes}
          totalBytes={cluster.total_storage_bytes}
          warningThreshold={storageThresholds.storage_warning_percent}
          criticalThreshold={storageThresholds.storage_critical_percent}
        />
      </button>
      <div className="cluster-footer-actions">
        <UpdateBadge
          status={cluster.update_status}
          currentVersion={cluster.current_version}
          availableVersion={cluster.available_version}
          collectionStatus={cluster.update_collection_status}
          collectionError={cluster.update_collection_error}
          onClick={() => onOpenRoute(`${path}?tab=updates`)}
        />
        <span className="uptime-value" title="Average uptime of nodes reporting through Azure Local Insights">
          Avg. uptime {formatUptime(clusterUptime(cluster))}
        </span>
      </div>
      <button
        className="text-button last-update-link"
        onClick={() => onOpenRoute(`${path}?tab=updates`)}
        title={cluster.last_successful_update_at ? 'Source: Azure Local update summary' : 'Unavailable: Azure did not report lastUpdated'}
      >
        <Clock3 size={13} /> Last successful update: {formatDate(cluster.last_successful_update_at)}
      </button>
      <DataFreshness
        source="Azure Local Updates API"
        timestamp={cluster.updates_collected_at ?? null}
        intervalMinutes={updateCollectionIntervalMinutes}
      />
      <DataFreshness source="Azure Local collector" timestamp={cluster.last_collected_at} intervalMinutes={collectionIntervalMinutes} />
    </article>
  )
}

function ClusterDetail({
  cluster,
  favoriteButton,
  collectionVersion,
  onRefresh,
  refreshPending,
  refreshMessage,
  refreshError,
  alertsPanel,
  storageThresholds,
  history,
  events,
  eventsLoading,
  eventsError,
  eventSeverity,
  storageHistory,
  storageLoading,
  storageError,
  historyUnavailable,
  historyError,
  historyLoading,
  range,
  tab,
  collectionIntervalMinutes,
  updateCollectionIntervalMinutes,
  onBack,
  onTabChange,
  onOpenDetail,
  onOpenEvent,
  onHistoryRetry,
  onEventsRetry,
  onOpenRoute,
  onSeverityChange,
  onStorageRetry,
  onStoragePoint,
}: {
  cluster: Cluster
  favoriteButton: ReactNode
  collectionVersion: string | null | undefined
  onRefresh?: () => void
  refreshPending: boolean
  refreshMessage?: string
  refreshError: unknown
  alertsPanel: ReactNode
  storageThresholds: StorageThresholds
  history: HistoryRecord[]
  events?: EventsResponse
  eventsLoading: boolean
  eventsError: unknown
  eventSeverity: string
  storageHistory?: StorageHistory
  storageLoading: boolean
  storageError: unknown
  historyUnavailable: boolean
  historyError: unknown
  historyLoading: boolean
  range: string
  tab: string
  collectionIntervalMinutes: number
  updateCollectionIntervalMinutes: number
  onBack: () => void
  onTabChange: (tab: string) => void
  onOpenDetail: (title: string, body: string) => void
  onOpenEvent: (event: MonitoringEvent) => void
  onHistoryRetry: () => void
  onEventsRetry: () => void
  onOpenRoute: (path: string) => void
  onSeverityChange: (severity: string) => void
  onStorageRetry: () => void
  onStoragePoint: (timestamp: string) => void
}) {
  const [expandedNodes, setExpandedNodes] = useState<Set<string>>(() => new Set())
  const latestMetricSeries = cluster.latest_metric_series ?? []
  const nodes = cluster.nodes ?? []
  const volumes = cluster.volumes ?? []
  const updateHistory = updateTimelineItems(cluster)
  const hasInsightsSnapshot = ['available', 'stale'].includes(cluster.insights_status ?? '')
    || (cluster.insights_status === 'collection_failed' && Boolean(cluster.insights_reported_at))
  const metricSeries: MetricSeries[] = latestMetricSeries.length
    ? latestMetricSeries
    : Object.entries(cluster.latest_metrics).map(([metric_name, metric]) => ({
        ...metric,
        metric_name,
        dimensions_json: '{}',
      }))
  const updateBannerTone = cluster.update_status === 'available'
    ? 'available'
    : cluster.update_status === 'up_to_date'
      ? 'current'
      : cluster.update_status === 'failed'
        ? 'failed'
        : cluster.update_status === 'in_progress'
          ? 'in-progress'
          : 'unknown'
  const updateBannerTitle = cluster.update_status === 'available'
    ? `Update available: ${cluster.available_version ?? 'version unavailable'}`
    : cluster.update_status === 'up_to_date'
      ? 'Up to date'
      : cluster.update_status === 'failed'
        ? 'Update requires attention'
        : cluster.update_status === 'in_progress'
          ? 'Update in progress'
          : t('statusUnknown')
  const updateBannerNote = cluster.update_collection_status === 'permission_denied'
    ? 'No rights: the collector cannot read Azure Local update resources.'
    : cluster.update_collection_status === 'collection_failed'
      ? `The latest update query failed (${cluster.update_collection_error ?? 'unknown error'}); the previous snapshot, if any, remains visible.`
      : cluster.update_collection_status === 'unavailable'
        ? 'The update summary is unavailable for this cluster.'
        : `Current version: ${cluster.current_version ?? '—'} · Last checked by Azure: ${formatDate(cluster.update_last_checked_at ?? null)}`

  function exportCsv() {
    const rows = [
      ['Field', 'Value'],
      ['Cluster', cluster.name],
      ['Resource ID', cluster.id],
      ['Resource group', cluster.resource_group ?? ''],
      ['Subscription', cluster.subscription_id ?? ''],
      ['Location', cluster.location ?? ''],
      ['Status', cluster.health_status],
      ['Connectivity', cluster.connectivity_status ?? ''],
      ['Running VMs', formatOptional(cluster.running_vm_count)],
      ['Version', cluster.current_version ?? ''],
      ['Last collected', cluster.last_collected_at ?? ''],
      ...metricSeries.map((metric) => [
        `${metric.metric_name} ${dimensionsLabel(metric.dimensions_json)}`,
        formatMetric(metric),
      ]),
    ]
    const csv = rows.map((row) => row.map(csvCell).join(',')).join('\r\n')
    const url = URL.createObjectURL(new Blob([csv], { type: 'text/csv;charset=utf-8' }))
    const link = document.createElement('a')
    link.href = url
    link.download = `${cluster.name.replace(/[^a-z0-9-_]/gi, '-')}-report.csv`
    link.click()
    URL.revokeObjectURL(url)
  }

  return (
    <>
      <div className="breadcrumb">
        <button onClick={onBack}><ArrowLeft size={15} /> Clusters</button>
        <ChevronRight size={14} />
        <span>{cluster.name}</span>
      </div>
      <div className="detail-heading">
        <div>
          <div className="eyebrow">AZURE LOCAL · CLUSTER</div>
          <h1>{cluster.name}</h1>
          <p className="page-subtitle">
            {cluster.subscription_id || 'Subscription unavailable'} · {cluster.resource_group || 'Resource group unavailable'} · {cluster.current_version || 'Version —'}
          </p>
        </div>
        <div className="detail-actions">
          <StatusBadge status={cluster.health_status} />
          <ConnectivityBadge cluster={cluster} />
          {favoriteButton}
          {onRefresh && <button className="button button-secondary" disabled={refreshPending} onClick={onRefresh}>{refreshPending ? 'Refreshing…' : 'Refresh cluster data'}</button>}
          <a className="button button-secondary" href={`https://portal.azure.com/#@/resource/${encodeURIComponent(cluster.id)}`} target="_blank" rel="noreferrer">Open in Azure portal</a>
          <button className="button button-secondary" onClick={exportCsv}>Export report (CSV)</button>
          <button className="button button-secondary" onClick={() => window.print()}>Save as PDF</button>
        </div>
      </div>

      {refreshError ? <p role="alert">{errorReason(refreshError)}</p> : refreshMessage && <p role="status">{refreshMessage}</p>}
      <div className={`update-banner update-${updateBannerTone}`}>
        <CircleHelp size={18} />
        <div>
          <strong>{updateBannerTitle}</strong>
          <span>{updateBannerNote}</span>
        </div>
        <button className="text-button" onClick={() => onTabChange('updates')}>Details <ChevronRight size={14} /></button>
      </div>

      <Tabs value={tab} onValueChange={onTabChange} className="detail-tabs">
        <TabsList aria-label="Clusteronderdelen">
          <TabsTrigger value="overview">Overview</TabsTrigger>
          <TabsTrigger value="nodes">Nodes</TabsTrigger>
          <TabsTrigger value="vms">VM's</TabsTrigger>
          <TabsTrigger value="storage">Storage</TabsTrigger>
          <TabsTrigger value="events">Events</TabsTrigger>
          <TabsTrigger value="updates">Updates</TabsTrigger>
        </TabsList>
        <TabsContent value="overview">
          <div className="detail-grid">
            <DetailCard icon={<Activity size={17} />} label="Status" value={capitalize(cluster.health_status)} note={hasInsightsSnapshot ? 'Reported by Azure Local Insights.' : 'Status is not inferred from resource presence alone.'} />
            <DetailCard icon={<Clock3 size={17} />} label="Average node uptime" value={formatUptime(clusterUptime(cluster))} note="Based on nodes reporting uptime through Azure Local Insights." />
            <DetailCard
              icon={<Network size={17} />}
              label="Azure connectivity"
              value={connectivityLabel(cluster)}
              note={cluster.live_status_collection_status === 'available'
                ? `Live ARM status checked ${formatDate(cluster.live_status_checked_at ?? null)} · Last sync ${formatDate(cluster.last_sync_timestamp ?? null)}`
                : cluster.live_status_collection_status === 'permission_denied'
                  ? 'The application identity cannot read this cluster status.'
                  : cluster.live_status_collection_status === 'unconfigured'
                    ? 'Live Azure status is not configured for this deployment.'
                    : cluster.live_status_collection_status === 'collection_failed'
                      ? `Live status query failed (${cluster.live_status_error ?? 'unknown error'}).`
                      : 'Live Azure connectivity is unknown.'}
            />
            <DetailCard icon={<Server size={17} />} label="Nodes" value={formatOptional(cluster.node_count)} note={hasInsightsSnapshot ? `Reported by event 3000 · ${snapshotTimestampLabel(cluster.insights_event_timestamps?.['3000'], collectionIntervalMinutes)}` : 'Not collected yet: Azure Local Insights is unavailable.'} />
            <DetailCard icon={<Cpu size={17} />} label="Virtual machines" value={formatOptional(cluster.vm_count)} note={`${formatOptional(cluster.running_vm_count)} running per Insights (may include infrastructure VMs) · ${cluster.vm_inventory_status === 'available' ? 'Inventory from Azure Resource Graph.' : cluster.vm_states ? 'Aggregated state from event 3003.' : 'VM state counts are unavailable.'}`} />
            <DetailCard icon={<HardDrive size={17} />} label="Storage used" value={formatOptionalBytes(cluster.used_storage_bytes)} note={hasInsightsSnapshot ? `Reported by Insights · ${snapshotTimestampLabel(cluster.insights_event_timestamps?.['3002'], collectionIntervalMinutes)}` : 'Unavailable: no capacity metric in Log Analytics.'} />
          </div>
          <details className="detail-panel latest-metrics-panel">
            <summary className="latest-metrics-summary">
              <ChevronRight className="latest-metrics-chevron" size={14} />
              <div className="panel-title-row">
                <div><h2>Latest metric readings (snapshot only)</h2><p>These are point-in-time values, not trends. Use metric history below to review changes over time.</p></div>
                <span className="timestamp-label">{t('collected')} {formatDate(cluster.last_collected_at)}</span>
              </div>
            </summary>
            {metricSeries.length === 0 ? (
              <EmptyState title="No metrics available" reason="Unavailable: Azure Monitor returned no supported metric values." />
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
            <DataFreshness source="Azure Monitor Metrics" timestamp={cluster.last_collected_at} intervalMinutes={collectionIntervalMinutes} />
          </details>
          <MetricHistoryChart
            history={history}
            title="Metric history"
            description={`Select any collected Azure Monitor metric. The default chart is CPU; range: ${rangeLabel(range)}.`}
            loading={historyLoading}
            error={historyUnavailable ? historyError : undefined}
            onRetry={onHistoryRetry}
            preference="all"
            showMetricPicker
          />
          <MetricHistoryChart
            history={history}
            title="Memory usage history"
            description={`Historical memory measurements for this cluster, split by reported dimensions. Range: ${rangeLabel(range)}.`}
            loading={historyLoading}
            error={historyUnavailable ? historyError : undefined}
            onRetry={onHistoryRetry}
            preference="memory"
          />
          <DataFreshness source="Azure Monitor Metrics" timestamp={history.at(-1)?.timestamp ?? cluster.last_collected_at} intervalMinutes={collectionIntervalMinutes} />
        </TabsContent>
        <TabsContent value="nodes">
          <NodeFailureScenarios clusterId={cluster.id} collectionVersion={collectionVersion} />
          {!hasInsightsSnapshot ? (
            <EmptyState title="Node data unavailable" reason={insightsReason(cluster)} />
          ) : (
            <div className="inventory-panels">
              {cluster.insights_status === 'stale' && (
                <div className="inline-empty">
                Insights data is stale; health is shown as unknown. Latest event: {formatDate(cluster.insights_reported_at ?? null)}.
                </div>
              )}
              {cluster.insights_status === 'collection_failed' && (
                <div className="inline-empty">
                The latest Log Analytics query failed. The last received snapshot remains visible; status and totals are unknown.
                </div>
              )}
              <div className="detail-panel">
                <div className="panel-title-row">
                  <div><h2>Nodes</h2><p>Latest server snapshot from event 3000.</p></div>
                  <span className="timestamp-label">Reported {snapshotTimestampLabel(cluster.insights_event_timestamps?.['3000'], collectionIntervalMinutes)}</span>
                </div>
                {nodes.length === 0 ? (
                  <EmptyState title="No nodes in snapshot" reason="The latest snapshot contains no node data." />
                ) : (
                  <div className="inventory-table">
                    <div className="inventory-row inventory-heading"><span>Node</span><span>Status</span><span>CPU</span><span>Geheugen</span><span>Uptime</span></div>
                    {nodes.map((node) => {
                      const expanded = expandedNodes.has(node.name)
                      const metricPanelId = `node-metrics-${node.name.replace(/[^a-z0-9_-]/gi, '-')}`
                      return (
                        <div className="node-row-group" key={node.name}>
                          <button
                            className="inventory-row inventory-row-button"
                            aria-expanded={expanded}
                            aria-controls={metricPanelId}
                            aria-label={`${expanded ? 'Collapse' : 'Expand'} node ${node.name}`}
                            onClick={() => setExpandedNodes((previous) => {
                              const next = new Set(previous)
                              if (next.has(node.name)) next.delete(node.name)
                              else next.add(node.name)
                              return next
                            })}
                          >
                            <span className="node-name-cell">
                              <ChevronRight className={expanded ? 'node-chevron expanded' : 'node-chevron'} size={13} />
                              <span><strong>{node.name}</strong><small>{node.os_version || 'OS version unavailable'}</small></span>
                            </span>
                            <StatusBadge status={freshHealthStatus(cluster.insights_event_timestamps?.['3000'], node.health_status, collectionIntervalMinutes)} />
                            <span title={node.cpu_usage_percent === null ? 'Unavailable: no metric in Log Analytics' : undefined}>{node.cpu_usage_percent === null ? '—' : `${formatNumber(node.cpu_usage_percent)}%`}</span>
                            <span>{formatOptionalBytes(node.used_memory_bytes)} / {formatOptionalBytes(node.total_memory_bytes)}</span>
                            <span>{formatUptime(node.uptime_seconds)}</span>
                          </button>
                          {expanded && (
                            <div className="node-metric-panel" id={metricPanelId}>
                              <MetricHistoryChart
                                history={history}
                                title={`${node.name} memory history`}
                                description={`Historical memory metrics reported for this node. Range: ${rangeLabel(range)}.`}
                                loading={historyLoading}
                                error={historyUnavailable ? historyError : undefined}
                                onRetry={onHistoryRetry}
                                preference="memory"
                                nodeName={node.name}
                              />
                            </div>
                          )}
                        </div>
                      )
                    })}
                  </div>
                )}
                <DataFreshness source="Azure Local Insights · event 3000" timestamp={cluster.insights_event_timestamps?.['3000'] ?? null} intervalMinutes={collectionIntervalMinutes} />
              </div>
            </div>
          )}
        </TabsContent>
        <TabsContent value="vms">
          <VmTopConsumers
            clusterId={cluster.id} collectionVersion={collectionVersion}
            onOpenVm={(vmId) => onOpenRoute(`/clusters/${encodeURIComponent(cluster.id)}?tab=vms&vm_id=${encodeURIComponent(vmId)}`)}
          />
          <VmInventoryChanges clusterId={cluster.id} collectionVersion={collectionVersion} />
          <div className="inventory-panels">
            {cluster.vm_inventory_status === 'collection_failed' && (
              <div className="warning-banner" role="status">
                <AlertTriangle size={16} /><span>The latest VM inventory query failed; previously collected records may be stale.</span>
              </div>
            )}
            {cluster.virtual_machines?.length ? (
              <div className="detail-panel inventory-table vm-inventory-table">
                <div className="panel-title-row"><div><h2>VM inventory</h2><p>{cluster.virtual_machines.length} VM{cluster.virtual_machines.length === 1 ? '' : 's'} reported for this cluster.</p></div></div>
                <div className="inventory-row inventory-heading vm-cluster-row">
                  <span>Virtual machine</span><span>Resource group</span><span>Location</span><span>Provisioning state</span>
                </div>
                {cluster.virtual_machines.map((virtualMachine) => (
                  <button
                    className="inventory-row inventory-row-button vm-cluster-row"
                    key={virtualMachine.id}
                    aria-label={`Open ${virtualMachine.name} details`}
                    onClick={() => onOpenRoute(
                      `/clusters/${encodeURIComponent(cluster.id)}?tab=vms&vm_id=${encodeURIComponent(virtualMachine.id)}`,
                    )}
                  >
                    <span>{virtualMachine.name}</span>
                    <span>{virtualMachine.resource_group ?? 'Unavailable'}</span>
                    <span>{virtualMachine.location ?? 'Unavailable'}</span>
                    <span>{virtualMachine.provisioning_state ?? 'Unavailable'}</span>
                  </button>
                ))}
                <DataFreshness source="Azure Resource Graph · Azure Local VM instances" timestamp={cluster.vm_inventory_checked_at ?? null} intervalMinutes={collectionIntervalMinutes} />
              </div>
            ) : (
              <div className="detail-panel">
                {cluster.vm_inventory_status === 'available'
                  ? <EmptyState title="No VMs found" reason="Azure Resource Graph returned no VM instances for this cluster." />
                  : <EmptyState title="VM inventory unavailable" reason={cluster.vm_inventory_status === 'collection_failed' ? 'The latest Resource Graph query failed and no previous VM records are available.' : 'The collector has not completed an Azure Resource Graph inventory for this cluster.'} />}
              </div>
            )}
          </div>
          <div className="detail-panel">
            <div className="panel-title-row"><div><h2>VM states</h2><p>Aggregated counts from Azure Local Insights event 3003 may include infrastructure VMs not in the Azure Local inventory. Snapshotting is a temporary VM state, not a count of existing snapshots.</p></div></div>
            {cluster.vm_states ? (
              <div className="state-counts">
                {Object.entries(cluster.vm_states).map(([state, count]) => (
                  <button key={state} onClick={() => onOpenDetail(`VM state: ${capitalize(state)}`, `Count: ${formatNumber(count)}\n${state === 'snapshotting' ? 'VMs currently in the snapshotting state; existing snapshots are not listed.\n' : ''}Source: Azure Local Insights event 3003`)}>
                    <span>{capitalize(state)}</span><strong>{formatNumber(count)}</strong>
                  </button>
                ))}
              </div>
            ) : <EmptyState title="VM state counts unavailable" reason="Not collected yet: Azure Local Insights event 3003 is missing." />}
            <DataFreshness source="Azure Local Insights · event 3003" timestamp={cluster.insights_event_timestamps?.['3003'] ?? null} intervalMinutes={collectionIntervalMinutes} />
          </div>
        </TabsContent>
        <TabsContent value="storage">
          <div className="detail-panel">
            <div className="panel-title-row"><div><h2>Volumes</h2><p>Volume data from the latest collected Insights snapshot.</p></div></div>
            {volumes.length === 0 ? (
              <EmptyState title="No volumes available" reason={insightsReason(cluster)} />
            ) : (
              <div className="inventory-table volume-table">
                <div className="inventory-row inventory-heading"><span>Volume</span><span>Status</span><span>Used / total</span><span>IOPS</span><span>Throughput</span><span>Latency</span></div>
                {volumes.map((volume) => {
                  return (
                    <button className="inventory-row inventory-row-button" key={volume.id} onClick={() => onOpenDetail(volume.name, JSON.stringify(volume, null, 2))}>
                      <span><strong>{volume.name}</strong><small>{volume.path || 'Path unavailable'}</small></span>
                      <StatusBadge status={freshHealthStatus(cluster.insights_event_timestamps?.['3002'], volume.health_status, collectionIntervalMinutes)} />
                      <span>
                        <StorageMeter
                          percent={volume.used_percent}
                          usedBytes={volume.used_bytes}
                          totalBytes={volume.total_bytes}
                          warningThreshold={storageThresholds.storage_warning_percent}
                          criticalThreshold={storageThresholds.storage_critical_percent}
                        />
                      </span>
                      <span>{volume.iops === null ? '—' : formatOptional(volume.iops)}</span>
                      <span>{volume.throughput_bytes_per_second === null ? '—' : `${formatNumber(volume.throughput_bytes_per_second)} B/s`}</span>
                      <span>{volume.average_latency_seconds === null ? '—' : `${formatNumber(volume.average_latency_seconds * 1000)} ms`}</span>
                    </button>
                  )
                })}
              </div>
            )}
            <DataFreshness source="Azure Local Insights · event 3002" timestamp={cluster.insights_event_timestamps?.['3002'] ?? null} intervalMinutes={collectionIntervalMinutes} />
          </div>
          <TrendChart
            result={storageHistory}
            loading={storageLoading}
            error={storageError}
            intervalMinutes={collectionIntervalMinutes}
            onRetry={onStorageRetry}
            onPoint={onStoragePoint}
          />
        </TabsContent>
        <TabsContent value="events">
          {alertsPanel}
          <EventsTable
            result={events}
            intervalMinutes={collectionIntervalMinutes}
            onOpenRoute={onOpenRoute}
            onOpenEvent={onOpenEvent}
            onRetry={onEventsRetry}
            selectedSeverity={eventSeverity}
            onSeverityChange={onSeverityChange}
            loading={eventsLoading}
            error={eventsError}
          />
        </TabsContent>
        <TabsContent value="updates">
          <div className="detail-grid">
            <DetailCard icon={<Activity size={17} />} label="Current version" value={cluster.current_version ?? '—'} note={cluster.current_version ? 'Source: Azure Local update summary.' : 'Unavailable: currentVersion was not reported by Azure.'} />
            <DetailCard icon={<Clock3 size={17} />} label="Last successful update" value={formatDate(cluster.last_successful_update_at)} note={cluster.last_successful_update_at ? 'Source: update summary lastUpdated.' : 'Unavailable: Azure did not report lastUpdated.'} />
            <DetailCard icon={<Clock3 size={17} />} label="Azure last checked" value={formatDate(cluster.update_last_checked_at ?? null)} note={cluster.update_last_checked_at ? 'Source: update summary lastChecked.' : 'Unavailable: Azure did not report lastChecked.'} />
          </div>
          {cluster.updates?.length ? (
            <div className="detail-panel">
              <div className="panel-title-row"><div><h2>Update packages</h2><p>Read-only state from the Azure Local updates API.</p></div></div>
              <div className="inventory-table">
                {cluster.updates.map((update, index) => (
                  <button
                    className="inventory-row inventory-row-button update-package-row"
                    key={update.id ?? update.name ?? `${update.version ?? 'update'}-${index}`}
                    onClick={() => onOpenDetail(update.display_name ?? update.version ?? 'Update details', JSON.stringify(update, null, 2))}
                  >
                    <span><strong>{update.display_name ?? update.name ?? 'Update'}</strong><small>{update.package_type ?? 'Package type unavailable'}</small></span>
                    <span>{update.version ?? '—'}</span>
                    <span>{update.state ?? 'Unknown'}</span>
                    <span>{formatDate(update.installed_at)}</span>
                  </button>
                ))}
              </div>
              <DataFreshness
                source="Azure Local Updates API"
                timestamp={cluster.updates_collected_at ?? null}
                intervalMinutes={updateCollectionIntervalMinutes}
              />
            </div>
          ) : (
            <EmptyState
              title="No update packages"
              reason={cluster.update_collection_status === 'permission_denied'
                ? 'No rights: the collector cannot read Azure Local update resources.'
                : cluster.update_collection_status === 'collection_failed'
                  ? `The latest update query failed (${cluster.update_collection_error ?? 'unknown error'}).`
                  : cluster.update_collection_status === 'unavailable'
                    ? 'The Azure Local update summary is unavailable for this cluster.'
                    : 'No update resources were returned by Azure.'}
            />
          )}
          <div className="detail-panel">
            <div className="panel-title-row"><div><h2>Update run history</h2><p>Run state and progress are read-only; this monitor never starts or applies updates.</p></div></div>
            <Timeline
              items={updateHistory}
              emptyReason="No update runs or installed-date records were returned by Azure."
              onSelect={(item) => onOpenDetail(item.label, item.detail)}
            />
            <DataFreshness
              source="Azure Local Update Runs API"
              timestamp={cluster.updates_collected_at ?? null}
              intervalMinutes={updateCollectionIntervalMinutes}
            />
          </div>
        </TabsContent>
      </Tabs>
      <DataFreshness source="Azure Local collector" timestamp={cluster.last_collected_at} intervalMinutes={collectionIntervalMinutes} />
    </>
  )
}

type QueryState<T> = {
  data: T | undefined
  error: unknown
  isError: boolean
  isLoading: boolean
  checking?: boolean
}

function CollectorPage({
  query,
  onRetry,
  onStartCollector,
  startingCollector,
  collectorStartMessage,
  collectorStartError,
  interval,
  settingsQuery,
  onSettingsRetry,
  onSaveSettings,
  isPlatformAdmin,
  applicationUpdateQuery,
  onApplicationUpdateRetry,
  onStartApplicationUpdate,
  startingApplicationUpdate,
  applicationUpdateError,
}: {
  query: QueryState<CollectorStatus>
  onRetry: () => void
  onStartCollector: () => void
  startingCollector: boolean
  collectorStartMessage?: string
  collectorStartError: unknown
  interval: number
  settingsQuery: QueryState<MonitoringSettings>
  onSettingsRetry: () => void
  onSaveSettings: (settings: StorageThresholds) => Promise<MonitoringSettings>
  isPlatformAdmin: boolean
  applicationUpdateQuery: QueryState<ApplicationUpdateStatus>
  onApplicationUpdateRetry: () => void
  onStartApplicationUpdate: () => void
  startingApplicationUpdate: boolean
  applicationUpdateError: unknown
}) {
  return (
    <section className="page-section">
      <div className="page-heading"><div><div className="eyebrow">ADMINISTRATION</div><h1>Collector status</h1><p className="page-subtitle">Status from the protected collector API.</p></div>
        <button className="button button-secondary" onClick={onRetry}>Refresh status</button>
        {query.data?.manual_collection_available && (
          <button className="button button-secondary" disabled={startingCollector} onClick={onStartCollector}>{startingCollector ? 'Requesting…' : 'Run collector now'}</button>
        )}
      </div>
      {isPlatformAdmin && query.data && !query.data.manual_collection_available && <p>Manual collection is not configured for this deployment.</p>}
      {collectorStartError ? <p role="alert">{errorReason(collectorStartError)}</p> : collectorStartMessage && <p role="status">{collectorStartMessage}</p>}
      {query.isError ? <ErrorState error={query.error} onRetry={onRetry} /> : query.isLoading ? <DetailSkeleton /> : query.data ? (
        <div className="detail-grid">
          <DetailCard icon={<Clock3 size={17} />} label="Last successful collection" value={formatDate(query.data.last_successful_collection)} note="Source: /api/admin/collector." />
          <DetailCard icon={<Activity size={17} />} label="Summary generated" value={formatDate(query.data.generated_at)} note="Latest collector summary." />
          <DetailCard icon={<Settings size={17} />} label="Interval" value={`${formatNumber(interval)} min`} note="Stale after twice this interval." />
          <DetailCard icon={<Clock3 size={17} />} label="Update API interval" value={`${formatNumber(query.data.update_collection_interval_hours)} h`} note="Read-only update checks; Azure's lastChecked time is shown separately." />
          <DetailCard icon={<Boxes size={17} />} label="Configured subscriptions" value={formatNumber(query.data.configured_subscriptions)} note="Number of configured scopes." />
          <div className="detail-panel wide-panel">
            <h2>Collection errors</h2>
            {query.data.collection_failures.length ? query.data.collection_failures.map((failure) => (
              <button className="failure-row" key={failure.cluster_id} onClick={() => navigator.clipboard.writeText(failure.cluster_id)}>
                <strong>{failure.cluster_id}</strong><span>{failure.error}</span>
              </button>
            )) : <EmptyState title="No reported errors" reason="The collector summary contains no errors." />}
          </div>
          <div className="detail-panel wide-panel">
            <h2>Update collection errors</h2>
            {query.data.update_collection_failures.length ? query.data.update_collection_failures.map((failure) => (
              <button className="failure-row" key={failure.cluster_id} onClick={() => navigator.clipboard.writeText(failure.cluster_id)}>
                <strong>{failure.cluster_id}</strong><span>{failure.error}</span>
              </button>
            )) : <EmptyState title="No update collection errors" reason="No update API collection failures are reported." />}
          </div>
        </div>
      ) : <EmptyState title={t('statusUnknown')} reason="Collector status has not been collected yet." />}
      <DataFreshness source="/api/admin/collector" timestamp={query.data?.last_successful_collection ?? null} intervalMinutes={interval} />
      {isPlatformAdmin && (
        <ApplicationUpdatePanel
          query={applicationUpdateQuery}
          onRetry={onApplicationUpdateRetry}
          onStart={onStartApplicationUpdate}
          starting={startingApplicationUpdate}
          startError={applicationUpdateError}
        />
      )}
      <MonitoringSettingsForm
        query={settingsQuery}
        onRetry={onSettingsRetry}
        onSave={onSaveSettings}
      />
    </section>
  )
}

export function ApplicationUpdatePanel({
  query,
  onRetry,
  onStart,
  starting,
  startError,
}: {
  query: QueryState<ApplicationUpdateStatus>
  onRetry: () => void
  onStart: () => void
  starting: boolean
  startError: unknown
}) {
  const status = query.data
  const executionStatus = status?.execution.status
  const installedAheadOfCachedRelease = Boolean(
    status?.current_version.match(/^\d+\.\d+\.\d+$/)
    && status.latest_version?.match(/^\d+\.\d+\.\d+$/)
    && (() => {
      const current = status.current_version.split('.').map(Number)
      const latest = status.latest_version!.split('.').map(Number)
      return current[0] > latest[0]
        || (current[0] === latest[0] && current[1] > latest[1])
        || (current[0] === latest[0] && current[1] === latest[1] && current[2] > latest[2])
    })(),
  )
  const updateRunning = executionStatus === 'starting' || executionStatus === 'queued' || executionStatus === 'running'
  const canStart = Boolean(
    status?.update_job_configured
    && status.update_available
    && !updateRunning
    && !starting,
  )

  return (
    <div className="detail-panel wide-panel application-update-panel">
      <div className="panel-heading">
        <div>
          <h2>Application updates</h2>
          <p>Stable GitHub releases are checked hourly by the scheduled collector.</p>
        </div>
        <button className="button button-secondary" disabled={query.checking} onClick={onRetry}>
          {query.checking ? 'Checking online…' : 'Check online for updates'}
        </button>
      </div>
      {query.isError ? <ErrorState error={query.error} onRetry={onRetry} /> : query.isLoading ? (
        <div className="chart-empty"><span className="loading-line" /> Checking release status…</div>
      ) : status ? (
        <>
          <div className="detail-grid">
            <DetailCard icon={<PackageCheck size={17} />} label="Installed version" value={status.current_version} note="Version reported by this deployment." />
            <DetailCard icon={<RefreshCw size={17} />} label="Latest stable release" value={status.latest_version ?? '—'} note={status.check_status === 'check_failed' ? `Check failed: ${status.error_code ?? 'unknown error'}` : status.check_status === 'not_checked' ? 'Waiting for the first scheduled check.' : status.update_available ? 'A newer release is available.' : installedAheadOfCachedRelease ? 'Installed version is newer than the cached release. Check online.' : 'This deployment is up to date.'} />
            <DetailCard icon={<Clock3 size={17} />} label="Last checked" value={formatDate(status.checked_at)} note={status.last_successful_check_at ? `Last successful check: ${formatDate(status.last_successful_check_at)}` : 'No successful release check yet.'} />
            <DetailCard icon={<Activity size={17} />} label="Update job" value={executionStatus ?? 'Not started'} note={status.execution.target_version ? `Target: ${status.execution.target_version}` : status.execution.error_code ?? 'Updates require Platform Admin access.'} />
          </div>
          {status.release_url && (
            <p><a href={status.release_url} target="_blank" rel="noreferrer">View GitHub release</a></p>
          )}
          {startError instanceof Error && <p className="form-error" role="alert">{startError.message}</p>}
          {!status.update_job_configured && <p className="panel-note">The updater job is not configured for this deployment. Redeploy with the current template to enable it.</p>}
          <button
            className="button button-secondary"
            disabled={!canStart}
            onClick={onStart}
          >
            {starting
              ? 'Starting update…'
              : updateRunning
                ? 'Update in progress'
                : !status.update_job_configured
                  ? 'Updater not configured'
                  : status.update_available
                    ? `Start update to ${status.latest_version}`
                    : 'No update available'}
          </button>
        </>
      ) : <EmptyState title={t('statusUnknown')} reason="Application release status is unavailable." action="Retry" onAction={onRetry} />}
    </div>
  )
}

export function MonitoringSettingsForm({
  query,
  onRetry,
  onSave,
}: {
  query: QueryState<MonitoringSettings>
  onRetry: () => void
  onSave: (settings: StorageThresholds) => Promise<MonitoringSettings>
}) {
  return (
    <div className="detail-panel monitoring-settings-panel">
      <div className="panel-title-row">
        <div><h2>Storage warning thresholds</h2><p>Thresholds from the monitoring settings API; updates are audited.</p></div>
      </div>
      {query.isError ? <ErrorState error={query.error} onRetry={onRetry} /> : query.isLoading ? (
        <div className="chart-empty"><span className="loading-line" /> Loading monitoring settings…</div>
      ) : query.data ? (
        <MonitoringSettingsEditor
          key={query.data.updated_at ?? 'default-settings'}
          settings={query.data}
          onSave={onSave}
        />
      ) : <EmptyState title={t('statusUnknown')} reason="Monitoring settings are unavailable." action="Retry" onAction={onRetry} />}
    </div>
  )
}

function MonitoringSettingsEditor({
  settings,
  onSave,
}: {
  settings: MonitoringSettings
  onSave: (settings: StorageThresholds) => Promise<MonitoringSettings>
}) {
  const [warningThreshold, setWarningThreshold] = useState(String(settings.storage_warning_percent))
  const [criticalThreshold, setCriticalThreshold] = useState(String(settings.storage_critical_percent))
  const [saving, setSaving] = useState(false)
  const [saveError, setSaveError] = useState<unknown>(null)

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const warning = Number(warningThreshold)
    const critical = Number(criticalThreshold)
    if (!Number.isInteger(warning) || !Number.isInteger(critical) || warning >= critical) {
      setSaveError(new Error('Critical threshold must be greater than the warning threshold.'))
      return
    }

    setSaving(true)
    setSaveError(null)
    try {
      await onSave({
        storage_warning_percent: warning,
        storage_critical_percent: critical,
      })
    } catch (error) {
      setSaveError(error)
    } finally {
      setSaving(false)
    }
  }

  return (
    <form className="monitoring-settings-form" onSubmit={(event) => void submit(event)}>
      <label>
        Warning at (%)
        <input
          aria-label="Storage warning threshold percent"
          type="number"
          min={1}
          max={98}
          step={1}
          required
          value={warningThreshold}
          onChange={(event) => setWarningThreshold(event.target.value)}
        />
      </label>
      <label>
        Critical at (%)
        <input
          aria-label="Storage critical threshold percent"
          type="number"
          min={2}
          max={99}
          step={1}
          required
          value={criticalThreshold}
          onChange={(event) => setCriticalThreshold(event.target.value)}
        />
      </label>
      <button className="button button-primary" type="submit" disabled={saving}>
        {saving ? 'Saving…' : 'Save thresholds'}
      </button>
      {saveError ? <div className="settings-error" role="alert">{errorReason(saveError)}</div> : null}
      <p className="settings-source">
        Source: /api/admin/monitoring-settings · Last changed: {settings.updated_at ? formatDate(settings.updated_at) : 'default values'}
      </p>
    </form>
  )
}

export function UsersPage({
  query,
  clusters,
  onRetry,
  onCreateUser,
}: {
  query: QueryState<AdminUser[]>
  clusters: Pick<Cluster, 'id' | 'name'>[]
  onRetry: () => void
  onCreateUser: (input: CreateUserInput) => Promise<void>
}) {
  const [createFormOpen, setCreateFormOpen] = useState(false)
  if (query.isError) return <ErrorState error={query.error} onRetry={onRetry} />
  return (
    <section className="page-section">
      <div className="page-heading">
        <div><div className="eyebrow">ADMINISTRATION</div><h1>Users</h1><p className="page-subtitle">Manage accounts and cluster permissions.</p></div>
        <div className="page-actions">
          <button className="button button-secondary" onClick={onRetry}>{t('retry')}</button>
          <button className="button button-primary" onClick={() => setCreateFormOpen((open) => !open)}>
            {createFormOpen ? 'Close' : 'Create user'}
          </button>
        </div>
      </div>
      {createFormOpen && (
        <CreateUserForm
          clusters={clusters}
          onCancel={() => setCreateFormOpen(false)}
          onCreateUser={onCreateUser}
        />
      )}
      {query.isLoading ? <DetailSkeleton /> : query.data?.length ? (
        <div className="detail-panel inventory-table">
          <div className="inventory-row inventory-heading user-table-row"><span>Name / email</span><span>Role</span><span>Status</span><span>Cluster permissions</span><span>Details</span></div>
          {query.data.map((item) => (
            <div className="inventory-row user-table-row" key={item.id}>
              <span><strong>{item.display_name}</strong><small>{item.email || item.id}</small></span>
              <span>{item.role}</span><StatusBadge status={item.enabled ? 'healthy' : 'unknown'} />
              <span>{formatNumber(item.cluster_permissions.length)}</span>
              <span>{item.enabled ? 'Active' : 'Disabled'}</span>
            </div>
          ))}
          <DataFreshness source="/api/admin/users" timestamp={null} intervalMinutes={5} />
        </div>
      ) : <EmptyState title="No users found" reason="The users API returned no accounts." />}
    </section>
  )
}

export function CreateUserForm({
  clusters,
  onCancel,
  onCreateUser,
}: {
  clusters: Pick<Cluster, 'id' | 'name'>[]
  onCancel: () => void
  onCreateUser: (input: CreateUserInput) => Promise<void>
}) {
  const [displayName, setDisplayName] = useState('')
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [role, setRole] = useState<Role>('Operator')
  const [clusterPermissions, setClusterPermissions] = useState<string[]>([])
  const [saving, setSaving] = useState(false)
  const [formError, setFormError] = useState('')
  const [success, setSuccess] = useState('')

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setSaving(true)
    setFormError('')
    setSuccess('')
    try {
      await onCreateUser({
        display_name: displayName.trim(),
        email: email.trim(),
        password,
        role,
        cluster_permissions: role === 'Platform Admin' ? [] : clusterPermissions,
      })
      setDisplayName('')
      setEmail('')
      setPassword('')
      setClusterPermissions([])
      setSuccess('User created.')
    } catch (error) {
      setFormError(errorReason(error))
    } finally {
      setSaving(false)
    }
  }

  return (
    <form className="detail-panel admin-user-form" aria-label="Create user" onSubmit={(event) => void submit(event)}>
      <div className="admin-user-fields">
        <label>
          Full name
          <input aria-label="Full name" autoComplete="name" maxLength={120} required value={displayName} onChange={(event) => setDisplayName(event.target.value)} />
        </label>
        <label>
          Email address
          <input aria-label="Email address" autoComplete="email" maxLength={254} required type="email" value={email} onChange={(event) => setEmail(event.target.value)} />
        </label>
        <label>
          Initial password
          <input aria-label="Initial password" autoComplete="new-password" maxLength={128} minLength={12} required type="password" value={password} onChange={(event) => setPassword(event.target.value)} />
        </label>
        <label>
          Role
          <select
            aria-label="Role"
            value={role}
            onChange={(event) => {
              const nextRole = event.target.value
              if (nextRole === 'Platform Admin' || nextRole === 'Operations Admin' || nextRole === 'Operator' || nextRole === 'Viewer') {
                setRole(nextRole)
              }
            }}
          >
            <option>Platform Admin</option>
            <option>Operations Admin</option>
            <option>Operator</option>
            <option>Viewer</option>
          </select>
        </label>
      </div>
      <fieldset className="admin-user-clusters">
        <legend>Cluster access</legend>
        {role === 'Platform Admin' ? (
          <p>Platform Admins can access all clusters.</p>
        ) : clusters.length ? (
          <div className="admin-user-cluster-list">
            {clusters.map((cluster) => (
              <label className="admin-user-cluster" key={cluster.id}>
                <input
                  aria-label={`Allow access to ${cluster.name}`}
                  type="checkbox"
                  checked={clusterPermissions.includes(cluster.id)}
                  onChange={(event) => setClusterPermissions((current) => event.target.checked
                    ? [...current, cluster.id]
                    : current.filter((id) => id !== cluster.id))}
                />
                <span><strong>{cluster.name}</strong><small>{cluster.id}</small></span>
              </label>
            ))}
          </div>
        ) : <p>No clusters are currently available to assign.</p>}
      </fieldset>
      <div className="admin-user-form-actions">
        <button className="button button-primary" type="submit" disabled={saving}>
          {saving ? 'Creating…' : 'Create user'}
        </button>
        <button className="button button-secondary" type="button" disabled={saving} onClick={onCancel}>Cancel</button>
      </div>
      {formError && <p className="settings-error" role="alert">{formError}</p>}
      {success && <p className="admin-user-success" role="status">{success}</p>}
    </form>
  )
}

function AuditPage({
  query,
  onRetry,
  onOpenDetail,
}: {
  query: QueryState<AuditRecord[]>
  onRetry: () => void
  onOpenDetail: (record: AuditRecord) => void
}) {
  if (query.isError) return <ErrorState error={query.error} onRetry={onRetry} />
  return (
    <section className="page-section">
      <div className="page-heading"><div><div className="eyebrow">ADMINISTRATION</div><h1>Audit log</h1><p className="page-subtitle">Recent security and administrative actions.</p></div><button className="button button-secondary" onClick={onRetry}>{t('retry')}</button></div>
      {query.isLoading ? <DetailSkeleton /> : query.data?.length ? (
        <div className="detail-panel inventory-table">
          <div className="inventory-row inventory-heading audit-table-row"><span>Time</span><span>Action</span><span>Actor</span><span>Subject</span></div>
          {query.data.map((record) => (
            <button className="inventory-row inventory-row-button audit-table-row" key={record.id} onClick={() => onOpenDetail(record)}>
              <span>{formatDate(record.timestamp)}</span><strong>{record.action}</strong><span>{record.actor_id}</span><span>{record.subject_id}</span>
            </button>
          ))}
          <DataFreshness source="/api/admin/audit" timestamp={query.data[0]?.timestamp ?? null} intervalMinutes={5} />
        </div>
      ) : <EmptyState title="No audit records" reason="The audit API returned no records." />}
    </section>
  )
}

function UnavailablePage({
  path,
  alertsPanel,
  onOpenRoute,
  data,
  events,
  eventsLoading,
  eventsError,
  eventsUnavailable,
  eventSeverity,
  storageHistory,
  storageLoading,
  storageError,
  storageUnavailable,
  onEventsRetry,
  onOpenEvent,
  onSeverityChange,
  onStorageRetry,
  onStoragePoint,
  isPlatformAdmin,
  applicationUpdateQuery,
  onApplicationUpdateRetry,
  onStartApplicationUpdate,
  startingApplicationUpdate,
  applicationUpdateError,
}: {
  path: string
  alertsPanel: ReactNode
  onOpenRoute: (path: string) => void
  data: DashboardData
  events?: EventsResponse
  eventsLoading: boolean
  eventsError: unknown
  eventsUnavailable: boolean
  eventSeverity: string
  storageHistory?: StorageHistory
  storageLoading: boolean
  storageError: unknown
  storageUnavailable: boolean
  onEventsRetry: () => void
  onOpenEvent: (event: MonitoringEvent) => void
  onSeverityChange: (severity: string) => void
  onStorageRetry: () => void
  onStoragePoint: (timestamp: string) => void
  isPlatformAdmin: boolean
  applicationUpdateQuery: QueryState<ApplicationUpdateStatus>
  onApplicationUpdateRetry: () => void
  onStartApplicationUpdate: () => void
  startingApplicationUpdate: boolean
  applicationUpdateError: unknown
}) {
  if (path === '/events') {
    return (
      <>
        <div className="page-heading"><div><div className="eyebrow">MONITORING</div><h1>Errors & warnings</h1><p className="page-subtitle">Azure Monitor alerts and Windows health events for the selected time range.</p></div></div>
        {alertsPanel}
        <EventsTable
          result={events}
          intervalMinutes={data.collection_interval_minutes}
          onOpenRoute={onOpenRoute}
          onOpenEvent={onOpenEvent}
          onRetry={onEventsRetry}
          selectedSeverity={eventSeverity}
          onSeverityChange={onSeverityChange}
          loading={eventsLoading}
          error={eventsUnavailable ? eventsError : undefined}
        />
      </>
    )
  }
  if (path === '/vms') {
    return (
      <VirtualMachinesOverview
        clusters={data.clusters}
        totalVms={data.total_vms}
        runningVms={data.running_vms}
        stoppedVms={data.stopped_vms}
        intervalMinutes={data.collection_interval_minutes}
        onOpenRoute={onOpenRoute}
      />
    )
  }
  if (path === '/storage') {
    return (
      <section className="page-section">
        <div className="page-heading"><div><div className="eyebrow">CAPACITY</div><h1>Storage</h1><p className="page-subtitle">Capacity from the latest cluster and volume snapshots.</p></div></div>
        <div className="detail-grid">
          <DetailCard icon={<HardDrive size={17} />} label="Used" value={formatOptionalBytes(data.used_storage_bytes)} note={`${data.metric_coverage.storage_clusters}/${data.metric_coverage.expected_clusters} clusters report storage values.`} />
          <DetailCard icon={<Boxes size={17} />} label="Total" value={formatOptionalBytes(data.total_storage_bytes)} note={`${data.metric_coverage.storage_clusters}/${data.metric_coverage.expected_clusters} clusters report storage values.`} />
          <DetailCard icon={<Activity size={17} />} label="Usage percentage" value={data.storage_used_percent === null ? '—' : `${formatNumber(data.storage_used_percent)}%`} note={data.storage_used_percent === null ? 'Unavailable: no complete storage values were reported.' : `Calculated from ${data.metric_coverage.storage_clusters} reporting clusters.`} />
        </div>
        <TrendChart
          result={storageHistory}
          loading={storageLoading}
          error={storageUnavailable ? storageError : undefined}
          intervalMinutes={data.collection_interval_minutes}
          onRetry={onStorageRetry}
          onPoint={onStoragePoint}
        />
        {storageHistory?.clusters.length ? (
          <div className="detail-panel inventory-table">
            <div className="panel-title-row"><div><h2>Authorized cluster storage</h2><p>Select a cluster for volume-level details.</p></div></div>
            {storageHistory.clusters.map((cluster) => (
              <button
                className="inventory-row inventory-row-button"
                key={cluster.cluster_id}
                onClick={() => onOpenRoute(`/clusters/${encodeURIComponent(cluster.cluster_id)}?tab=storage`)}
              >
                <strong>{cluster.cluster_name}</strong>
                <span>{formatNumber(cluster.points.length)} historical measurements</span>
                <ChevronRight size={14} />
              </button>
            ))}
          </div>
        ) : null}
      </section>
    )
  }
  if (path === '/updates') {
    return (
      <UpdatesOverview
        clusters={data.clusters}
        intervalMinutes={data.update_collection_interval_hours * 60}
        onOpenRoute={onOpenRoute}
        isPlatformAdmin={isPlatformAdmin}
        applicationUpdateQuery={applicationUpdateQuery}
        onApplicationUpdateRetry={onApplicationUpdateRetry}
        onStartApplicationUpdate={onStartApplicationUpdate}
        startingApplicationUpdate={startingApplicationUpdate}
        applicationUpdateError={applicationUpdateError}
      />
    )
  }
  return <EmptyState title="Page not found" reason="This route does not exist." action="Go to overview" onAction={() => onOpenRoute('/')} />
}

type VmInventoryCluster = Pick<Cluster, 'id' | 'name'> & {
  vm_count?: number | null
  running_vm_count?: number | null
  stopped_vm_count?: number | null
  virtual_machines?: VirtualMachine[]
  vm_inventory_status?: string
  vm_inventory_checked_at?: string | null
}

function VirtualMachineDetail({
  cluster,
  virtualMachine,
  history,
  historyLoading,
  historyError,
  onHistoryRetry,
  range,
  onBack,
  collectionIntervalMinutes,
}: {
  cluster: Cluster
  virtualMachine: VirtualMachine
  history: HistoryRecord[]
  historyLoading: boolean
  historyError: unknown
  onHistoryRetry: () => void
  range: string
  onBack: () => void
  collectionIntervalMinutes: number
}) {
  const memoryBytes = typeof virtualMachine.memory_mb === 'number'
    ? virtualMachine.memory_mb * 1024 * 1024
    : null
  return (
    <section className="page-section">
      <div className="breadcrumb">
        <button onClick={onBack}><ArrowLeft size={15} /> Virtual machines</button>
        <ChevronRight size={14} />
        <span>{cluster.name}</span>
        <ChevronRight size={14} />
        <span>{virtualMachine.name}</span>
      </div>
      <div className="detail-heading">
        <div>
          <div className="eyebrow">AZURE LOCAL · VIRTUAL MACHINE</div>
          <h1>{virtualMachine.name}</h1>
          <p className="page-subtitle">{cluster.name} · {virtualMachine.resource_group ?? 'Resource group unavailable'}</p>
        </div>
        <button className="button button-secondary" onClick={onBack}><ArrowLeft size={15} /> Back to VMs</button>
      </div>
      <div className="detail-grid vm-detail-grid">
        <DetailCard
          icon={<Cpu size={17} />}
          label="CPU"
          value={virtualMachine.cpu_count === null || virtualMachine.cpu_count === undefined ? '—' : `${formatNumber(virtualMachine.cpu_count)} vCPU`}
          note={virtualMachine.vm_size ?? 'CPU configuration unavailable'}
        />
        <DetailCard
          icon={<Activity size={17} />}
          label="Configured memory"
          value={formatOptionalBytes(memoryBytes)}
          note={virtualMachine.memory_mb === null || virtualMachine.memory_mb === undefined ? 'Memory configuration unavailable' : `${formatNumber(virtualMachine.memory_mb)} MB configured`}
        />
        <DetailCard
          icon={<Boxes size={17} />}
          label="Image"
          value={virtualMachine.image_name ?? 'Unavailable'}
          note={virtualMachine.image_id ?? 'Image reference unavailable'}
        />
        <DetailCard
          icon={<CheckCircle2 size={17} />}
          label="Provisioning"
          value={virtualMachine.provisioning_state ?? 'Unknown'}
          note={virtualMachine.os_type ?? 'Operating system type unavailable'}
        />
      </div>
      <div className="detail-panel vm-properties">
        <div className="panel-title-row"><div><h2>VM properties</h2><p>Configuration reported by the Azure Local VM instance resource.</p></div></div>
        <dl>
          <div><dt>Resource ID</dt><dd>{virtualMachine.id}</dd></div>
          <div><dt>VM size</dt><dd>{virtualMachine.vm_size ?? 'Unavailable'}</dd></div>
          <div><dt>Data disks</dt><dd>{virtualMachine.data_disk_count === null || virtualMachine.data_disk_count === undefined ? 'Unavailable' : formatNumber(virtualMachine.data_disk_count)}</dd></div>
          <div><dt>Location</dt><dd>{virtualMachine.location ?? 'Unavailable'}</dd></div>
        </dl>
        <DataFreshness
          source="Azure Resource Graph · Azure Local VM instances"
          timestamp={cluster.vm_inventory_checked_at ?? null}
          intervalMinutes={collectionIntervalMinutes}
        />
      </div>
      <MetricHistoryChart
        history={history}
        title="CPU history"
        description={`Azure Monitor measurements for this VM. Range: ${rangeLabel(range)}.`}
        loading={historyLoading}
        error={historyError}
        onRetry={onHistoryRetry}
        preference="vm-cpu"
        virtualMachine={virtualMachine}
      />
      <MetricHistoryChart
        history={history}
        title="Memory history"
        description={`Azure Monitor memory measurements for this VM. Range: ${rangeLabel(range)}.`}
        loading={historyLoading}
        error={historyError}
        onRetry={onHistoryRetry}
        preference="memory"
        virtualMachine={virtualMachine}
      />
      <MetricHistoryChart
        history={history}
        title="All VM metrics"
        description="Select any collected Azure Monitor metric associated with this VM."
        loading={historyLoading}
        error={historyError}
        onRetry={onHistoryRetry}
        preference="all"
        virtualMachine={virtualMachine}
        showMetricPicker
      />
    </section>
  )
}

export function VirtualMachinesOverview({
  clusters,
  totalVms,
  runningVms,
  stoppedVms,
  intervalMinutes,
  onOpenRoute,
}: {
  clusters: VmInventoryCluster[]
  totalVms: number | null
  runningVms: number | null
  stoppedVms: number | null
  intervalMinutes: number
  onOpenRoute: (path: string) => void
}) {
  const inventoryComplete = clusters.length > 0
    && clusters.every((cluster) => cluster.vm_inventory_status === 'available')
  const failedInventoryClusters = clusters.filter(
    (cluster) => cluster.vm_inventory_status === 'collection_failed',
  ).length
  const vmCountReportingClusters = clusters.filter((cluster) =>
    cluster.vm_inventory_status === 'available'
      ? Array.isArray(cluster.virtual_machines)
      : typeof cluster.vm_count === 'number',
  ).length
  const vmStateReportingClusters = clusters.filter((cluster) =>
    typeof cluster.running_vm_count === 'number' && typeof cluster.stopped_vm_count === 'number',
  ).length
  const inventory = clusters.flatMap((cluster) =>
    (cluster.virtual_machines ?? []).map((virtualMachine) => ({ cluster, virtualMachine })),
  )
  const inventoryTimestamps = clusters
    .map((cluster) => cluster.vm_inventory_checked_at)
    .filter((timestamp): timestamp is string => Boolean(timestamp))
    .sort()
  const latestInventoryAt = inventoryTimestamps[inventoryTimestamps.length - 1] ?? null

  return (
    <section className="page-section">
      <div className="page-heading"><div><div className="eyebrow">INVENTORY</div><h1>Virtual machines</h1><p className="page-subtitle">Azure Local VM instances across accessible clusters.</p></div></div>
      <div className="detail-grid">
        <DetailCard icon={<Cpu size={17} />} label="VM total" value={formatOptional(totalVms)} note={`${vmCountReportingClusters}/${clusters.length} clusters report totals from inventory or Insights.`} />
        <DetailCard icon={<CheckCircle2 size={17} />} label="Running (Insights)" value={formatOptional(runningVms)} note={`${vmStateReportingClusters}/${clusters.length} clusters report VM state counts; may include infrastructure VMs.`} />
        <DetailCard icon={<CircleHelp size={17} />} label="Stopped (Insights)" value={formatOptional(stoppedVms)} note={`${vmStateReportingClusters}/${clusters.length} clusters report VM state counts; may include infrastructure VMs.`} />
      </div>
      {!inventoryComplete && clusters.length > 0 && (
        <div className="warning-banner" role="status">
          <AlertTriangle size={16} /><span>
            {failedInventoryClusters > 0
              ? `VM inventory collection failed for ${failedInventoryClusters} accessible cluster${failedInventoryClusters === 1 ? '' : 's'}; displayed results may be stale.`
              : 'VM inventory has not been collected successfully for every accessible cluster.'}
          </span>
        </div>
      )}
      {inventory.length ? (
        <div className="detail-panel inventory-table vm-inventory-table">
          <div className="panel-title-row"><div><h2>VM inventory</h2><p>{inventory.length} VM{inventory.length === 1 ? '' : 's'} reported across accessible clusters.</p></div></div>
          <div className="inventory-row inventory-heading vm-inventory-row">
            <span>Virtual machine</span><span>Cluster</span><span>Resource group</span><span>Location</span><span>Provisioning state</span><span />
          </div>
          {inventory.map(({ cluster, virtualMachine }) => (
            <button
              className="inventory-row inventory-row-button vm-inventory-row"
              key={virtualMachine.id}
              aria-label={`Open ${virtualMachine.name} details`}
              onClick={() => onOpenRoute(
                `/clusters/${encodeURIComponent(cluster.id)}?tab=vms&vm_id=${encodeURIComponent(virtualMachine.id)}&source=inventory`,
              )}
            >
              <span>{virtualMachine.name}</span>
              <span>{cluster.name}</span>
              <span>{virtualMachine.resource_group ?? 'Unavailable'}</span>
              <span>{virtualMachine.location ?? 'Unavailable'}</span>
              <span>{virtualMachine.provisioning_state ?? 'Unavailable'}</span>
              <ChevronRight size={14} />
            </button>
          ))}
        </div>
      ) : clusters.length === 0 ? (
        <EmptyState title="No accessible clusters" reason="No Azure Local clusters are available to this account." action="View clusters" onAction={() => onOpenRoute('/clusters')} />
      ) : inventoryComplete ? (
        <EmptyState title="No VMs found" reason="Azure Resource Graph returned no VM instances for the accessible clusters." action="View clusters" onAction={() => onOpenRoute('/clusters')} />
      ) : (
        <EmptyState
          title="VM inventory unavailable"
          reason={failedInventoryClusters > 0
            ? 'The latest Azure Resource Graph query failed and no previous inventory is available.'
            : 'The collector has not completed an Azure Resource Graph inventory for the accessible clusters.'}
          action="View clusters"
          onAction={() => onOpenRoute('/clusters')}
        />
      )}
      <DataFreshness source="Azure Resource Graph · Azure Local VM instances" timestamp={latestInventoryAt} intervalMinutes={intervalMinutes} />
    </section>
  )
}

export function UpdatesOverview({
  clusters,
  intervalMinutes,
  onOpenRoute,
  isPlatformAdmin,
  applicationUpdateQuery,
  onApplicationUpdateRetry,
  onStartApplicationUpdate,
  startingApplicationUpdate,
  applicationUpdateError,
}: {
  clusters: Cluster[]
  intervalMinutes: number
  onOpenRoute: (path: string) => void
  isPlatformAdmin: boolean
  applicationUpdateQuery: QueryState<ApplicationUpdateStatus>
  onApplicationUpdateRetry: () => void
  onStartApplicationUpdate: () => void
  startingApplicationUpdate: boolean
  applicationUpdateError: unknown
}) {
  return (
    <section className="page-section">
      <div className="page-heading">
        <div><div className="eyebrow">LIFECYCLE</div><h1>Updates</h1><p className="page-subtitle">Azure Local cluster updates, plus application release controls for Platform Admins.</p></div>
      </div>
      {isPlatformAdmin && (
        <ApplicationUpdatePanel
          query={applicationUpdateQuery}
          onRetry={onApplicationUpdateRetry}
          onStart={onStartApplicationUpdate}
          starting={startingApplicationUpdate}
          startError={applicationUpdateError}
        />
      )}
      {clusters.length === 0 ? (
        <EmptyState title="No accessible clusters" reason="No cluster update data is available for this account." action="View clusters" onAction={() => onOpenRoute('/clusters')} />
      ) : (
        <div className="update-cluster-list">
          {clusters.map((cluster) => {
            const detailsPath = `/clusters/${encodeURIComponent(cluster.id)}?tab=updates`
            const unavailableReason = cluster.update_collection_status === 'permission_denied'
              ? 'No rights: the collector cannot read Azure Local update resources.'
              : cluster.update_collection_status === 'collection_failed'
                ? `The latest update query failed (${cluster.update_collection_error ?? 'unknown error'}); the previous snapshot, if any, remains visible.`
                : cluster.update_collection_status === 'unavailable'
                  ? 'The update summary is unavailable for this cluster.'
                  : cluster.update_collection_status === 'available' && cluster.update_status === 'unavailable'
                    ? `Azure returned an unknown update state (${cluster.update_summary_state ?? 'not reported'}).`
                    : 'Update information has not been collected yet.'
            return (
              <article className="detail-panel update-cluster-card" key={cluster.id}>
                <div className="panel-title-row">
                  <div><h2>{cluster.name}</h2><p>{cluster.resource_group ?? 'Resource group unavailable'} · {cluster.subscription_id ?? 'Subscription unavailable'}</p></div>
                  <UpdateBadge
                    status={cluster.update_status}
                    currentVersion={cluster.current_version}
                    availableVersion={cluster.available_version}
                    collectionStatus={cluster.update_collection_status}
                    collectionError={cluster.update_collection_error}
                    onClick={() => onOpenRoute(detailsPath)}
                  />
                </div>
                <div className="update-summary-grid">
                  <DetailCard icon={<Activity size={17} />} label="Current version" value={cluster.current_version ?? '—'} note={cluster.current_version ? 'Azure Local update summary.' : 'Unavailable: currentVersion was not reported by Azure.'} />
                  <DetailCard
                    icon={<PackageCheck size={17} />}
                    label="Available version"
                    value={cluster.available_version ?? '—'}
                    note={cluster.update_status === 'available'
                      ? 'Unavailable when Azure does not identify one unique candidate version.'
                      : cluster.update_status === 'up_to_date'
                        ? 'Azure reports that updates have been applied successfully.'
                        : 'Unavailable: update state is unknown or inaccessible.'}
                  />
                  <DetailCard icon={<Clock3 size={17} />} label="Last successful update" value={formatDate(cluster.last_successful_update_at)} note={cluster.last_successful_update_at ? 'Source: update summary lastUpdated.' : 'Unavailable: Azure did not report lastUpdated.'} />
                  <DetailCard icon={<Clock3 size={17} />} label="Azure last checked" value={formatDate(cluster.update_last_checked_at ?? null)} note={cluster.update_last_checked_at ? 'Source: update summary lastChecked.' : 'Unavailable: Azure did not report lastChecked.'} />
                </div>
                {cluster.update_status === 'unavailable' || cluster.update_collection_status === 'permission_denied' || cluster.update_collection_status === 'collection_failed' ? (
                  <p className="update-reason">{unavailableReason}</p>
                ) : null}
                <DataFreshness
                  source="Azure Local Updates API"
                  timestamp={cluster.updates_collected_at ?? null}
                  intervalMinutes={intervalMinutes}
                />
                <button className="text-button update-details-link" onClick={() => onOpenRoute(detailsPath)}>
                  View update packages and run history <ChevronRight size={14} />
                </button>
              </article>
            )
          })}
        </div>
      )}
    </section>
  )
}

function DetailSkeleton() {
  return <div className="detail-skeletons" aria-label="Loading"><div /><div /><div /></div>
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

export function StatusPill({ status }: { status: string }) {
  const normalized = ['healthy', 'warning', 'critical', 'error'].includes(status.toLowerCase())
    ? status.toLowerCase()
    : 'unknown'
  const Icon = normalized === 'healthy' ? CheckCircle2 : ['warning', 'critical', 'error'].includes(normalized) ? TriangleAlert : CircleHelp
  const label = normalized === 'healthy' ? 'Healthy' : normalized === 'warning' ? 'Warning' : normalized === 'critical' ? 'Critical' : normalized === 'error' ? 'Error' : 'Unknown'
  return <span className={`health-badge health-${normalized}`}><Icon size={13} /> {label}</span>
}

function StatusBadge({ status }: { status: string }) {
  return <StatusPill status={status} />
}

function connectivityLabel(cluster: Cluster) {
  if (cluster.live_status_collection_status === 'permission_denied') return 'Access denied'
  if (cluster.live_status_collection_status === 'collection_failed') return 'Query failed'
  if (cluster.live_status_collection_status === 'unconfigured') return 'Not configured'
  if (cluster.live_status_collection_status === 'unavailable') return 'Unavailable'
  return cluster.connectivity_status ? capitalize(cluster.connectivity_status) : 'Unknown'
}

function ConnectivityBadge({ cluster }: { cluster: Cluster }) {
  const label = connectivityLabel(cluster)
  const normalized = cluster.connectivity_status?.toLowerCase()
  const tone = cluster.live_status_collection_status === 'permission_denied'
    || cluster.live_status_collection_status === 'collection_failed'
    || normalized === 'disconnected'
    ? 'error'
    : cluster.live_status_collection_status === 'available' && normalized === 'connected'
      ? 'connected'
      : 'unknown'
  return (
    <span
      className={`connectivity-badge connectivity-${tone}`}
      title={`Azure connectivity: ${label}${cluster.live_status_checked_at ? ` · checked ${formatDate(cluster.live_status_checked_at)}` : ''}`}
      aria-label={`Azure connectivity: ${label}`}
    >
      <Network size={12} /> Azure {label}
    </span>
  )
}

function AuthScreen({
  bootstrapAvailable,
  entraAvailable,
  onLogin,
  onBootstrap,
  error,
}: {
  bootstrapAvailable: boolean
  entraAvailable: boolean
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
        <div className="eyebrow">{bootstrapAvailable ? 'INITIAL SETUP' : 'SECURE ENVIRONMENT'}</div>
        <h1>{bootstrapAvailable ? 'Create administrator' : 'Welcome back'}</h1>
        <p>{bootstrapAvailable ? 'Enter the one-time bootstrap token provided by the deployment administrator.' : 'Sign in to view the clusters you are authorized to access.'}</p>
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
            Email address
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
        {entraAvailable && !bootstrapAvailable && (
          <EntraSignInButton busy={busy} onBusyChange={setBusy} onError={setFormError} />
        )}
        <div className="auth-security"><span className="security-dot" /> Secured with HTTP-only sessions</div>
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

function targetResourceName(resourceId: string) {
  const parts = resourceId.split('/').filter(Boolean)
  const instanceIndex = parts.findIndex((part) => part.toLowerCase() === 'virtualmachineinstances')
  return instanceIndex >= 3 ? parts[instanceIndex - 3] : parts.at(-1) ?? ''
}

function formatMetricHistoryValue(value: number, unit: string) {
  if (!Number.isFinite(value)) return '—'
  const normalizedUnit = unit.toLowerCase()
  if (normalizedUnit.includes('percent')) return `${formatNumber(value)}%`
  if (normalizedUnit.includes('bytespersecond') || normalizedUnit.includes('bytepersecond')) {
    return `${formatOptionalBytes(value)}/s`
  }
  if (normalizedUnit.includes('byte')) return formatOptionalBytes(value)
  return unit && normalizedUnit !== 'count'
    ? `${formatNumber(value)} ${unit}`
    : formatNumber(value)
}

function clusterUptime(cluster: Cluster) {
  const uptimes = (cluster.nodes ?? []).flatMap(({ uptime_seconds }) =>
    typeof uptime_seconds === 'number' && Number.isFinite(uptime_seconds) && uptime_seconds >= 0
      ? [uptime_seconds] : [],
  )
  return uptimes.length ? uptimes.reduce((sum, seconds) => sum + seconds, 0) / uptimes.length : null
}

function formatUptime(value: number | null) {
  if (value === null) return '—'
  const days = Math.floor(value / 86400)
  const hours = Math.floor((value % 86400) / 3600)
  const minutes = Math.floor((value % 3600) / 60)
  return days ? `${days}d ${hours}h` : hours ? `${hours}h` : `${minutes}m`
}

function snapshotTimestampLabel(value: string | undefined, intervalMinutes: number) {
  if (!value) return 'Not collected'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return 'Not collected'
  return `${formatDate(value)}${snapshotIsStale(value, intervalMinutes) ? ' · stale' : ''}`
}

function freshHealthStatus(timestamp: string | undefined, status: string, intervalMinutes: number) {
  return snapshotIsStale(timestamp, intervalMinutes) ? 'unknown' : status
}

function snapshotIsStale(timestamp: string | undefined, intervalMinutes: number) {
  const timestampMs = timestamp ? Date.parse(timestamp) : Number.NaN
  return !Number.isFinite(timestampMs) || Date.now() - timestampMs > intervalMinutes * 2 * 60_000
}

function unique(values: (string | null)[]) {
  return [...new Set(values.filter((value): value is string => Boolean(value)))].sort()
}

function getHistoryWindow(url: URL) {
  const end = new Date()
  const range = TIME_RANGES.find((item) => item.value === (url.searchParams.get('range') || '24h'))
  if (range?.value === 'custom') {
    const startValue = url.searchParams.get('start')
    const endValue = url.searchParams.get('end')
    const customStart = startValue ? new Date(`${startValue}T00:00:00`) : null
    const customEnd = endValue ? new Date(`${endValue}T23:59:59`) : null
    if (customStart && customEnd && Number.isFinite(customStart.getTime()) && Number.isFinite(customEnd.getTime()) && customStart <= customEnd) {
      return { start: customStart, end: customEnd }
    }
  }
  return {
    start: new Date(end.getTime() - (range?.milliseconds ?? 24 * 60 * 60 * 1000)),
    end,
  }
}

function rangeLabel(value: string) {
  return TIME_RANGES.find((range) => range.value === value)?.label ?? '24h'
}

function dateInputValue(date: Date) {
  const year = date.getFullYear()
  const month = String(date.getMonth() + 1).padStart(2, '0')
  const day = String(date.getDate()).padStart(2, '0')
  return `${year}-${month}-${day}`
}

function storageDateRoute(timestamp: string, basePath = '/storage') {
  const parsed = new Date(timestamp)
  if (!Number.isFinite(parsed.getTime())) return basePath
  const date = dateInputValue(parsed)
  const separator = basePath.includes('?') ? '&' : '?'
  return `${basePath}${separator}range=custom&start=${date}&end=${date}`
}

function formatChartTime(timestamp: string) {
  const parsed = new Date(timestamp)
  if (!Number.isFinite(parsed.getTime())) return '—'
  return new Intl.DateTimeFormat('en-GB', {
    day: '2-digit',
    month: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
  }).format(parsed)
}

function csvCell(value: string) {
  return `"${value.replaceAll('"', '""')}"`
}

function insightsReason(cluster: Cluster) {
  if (cluster.insights_status === 'collection_failed') {
    return 'The latest Log Analytics query failed; no earlier Insights snapshot is available.'
  }
  if (cluster.insights_status === 'no_data') {
    return 'No supported Insights events were received. Check Insights and the data collection rule.'
  }
  if (cluster.insights_status === 'stale') {
    return `Insights snapshot is stale. Last reported: ${formatDate(cluster.insights_reported_at ?? null)}.`
  }
  return 'Unavailable: configure an Insights-enabled Log Analytics workspace and DCR.'
}

function errorReason(error: unknown) {
  return error instanceof Error ? error.message : 'API response unavailable'
}

function formatOptional(value: number | null | undefined) {
  return value === null || value === undefined ? '—' : formatNumber(value)
}

function formatOptionalBytes(value: number | null | undefined) {
  return value === null || value === undefined ? '—' : formatBytes(value)
}

function formatMetric(metric: MetricValue) {
  return metric.unit === 'Percent'
    ? `${formatNumber(metric.value)}%`
    : metric.unit === 'Bytes'
      ? formatBytes(metric.value)
      : `${new Intl.NumberFormat('en-US', { maximumFractionDigits: 2 }).format(metric.value)} ${metric.unit}`
}

function capitalize(value: string) {
  return value.charAt(0).toUpperCase() + value.slice(1)
}

export default App
