import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { api } from './api'
import { formatBytes, formatDate, formatNumber } from './formatting'

type ClusterContext = { clusterId: string; collectionVersion: string | null | undefined }
type RankMetric = 'cpu' | 'memory' | 'disk'
type VmRank = { vm_id: string; name: string; average: number; samples: number }
type Rankings = Record<RankMetric, VmRank[]> & { inventory_status: string; start: string; end: string }
type VmChange = {
  vm_id: string
  name: string
  kind: 'newly_seen' | 'configuration_changed' | 'not_seen'
  observed_at: string
  fields?: Record<string, { before: number; after: number }>
}
type VmChanges = { started_at: string | null; checked_at: string | null; stale: boolean; changes: VmChange[]; truncated: boolean }
type NodeFailure = {
  status: 'available' | 'insufficient_data'
  last_sample_at?: string
  scenarios: { node: string; cpu_margin: number; memory_margin_bytes: number }[]
}

function RequestError({ error, retry }: { error: Error; retry: () => void }) {
  return <div><p role="alert">{error.message}</p><button className="button button-secondary" onClick={retry}>Retry</button></div>
}

export function VmTopConsumers({ clusterId, collectionVersion, onOpenVm }: ClusterContext & { onOpenVm: (vmId: string) => void }) {
  const [metric, setMetric] = useState<RankMetric>('cpu')
  const query = useQuery({
    queryKey: ['vm-top', clusterId, collectionVersion],
    queryFn: () => api<Rankings>(`/api/cluster/vm-top?cluster_id=${encodeURIComponent(clusterId)}`),
  })
  const formatValue = (value: number) => metric === 'cpu'
    ? `${formatNumber(value)}%`
    : `${formatBytes(value)}${metric === 'disk' ? '/s' : ''}`
  const ranks = query.data?.[metric] ?? []
  return (
    <section className="detail-panel analysis-panel">
      <div className="panel-title-row">
        <div><h2>Top VM consumers</h2><p>Average of reported measurements over the last 24 hours. CPU is relative to each VM.</p></div>
        <select aria-label="Resource metric" value={metric} onChange={(event) => {
          const value = event.target.value
          if (value === 'cpu' || value === 'memory' || value === 'disk') setMetric(value)
        }}>
          <option value="cpu">CPU</option><option value="memory">Used memory</option><option value="disk">Disk I/O</option>
        </select>
      </div>
      {query.isPending && <p role="status">Loading VM metrics…</p>}
      {query.error && <RequestError error={query.error} retry={() => void query.refetch()} />}
      {query.data && (
        <>
          {query.data.inventory_status !== 'available' && <p role="status">VM inventory is unavailable or stale; the ranking may be incomplete.</p>}
          {ranks.length ? (
            <div className="analysis-table-wrap">
              <table className="analysis-table">
                <thead><tr><th scope="col">Virtual machine</th><th scope="col">Average</th><th scope="col">Samples</th></tr></thead>
                <tbody>{ranks.map((rank) => (
                  <tr key={rank.vm_id}>
                    <th scope="row"><button className="text-button" onClick={() => onOpenVm(rank.vm_id)}>{rank.name}</button></th>
                    <td>{formatValue(rank.average)}</td><td>{rank.samples}</td>
                  </tr>
                ))}</tbody>
              </table>
            </div>
          ) : <p>{metric === 'disk' ? 'No disk measurements could be assigned to individual VMs.' : 'No comparable measurements for this metric.'}</p>}
          <small>{formatDate(query.data.start)} to {formatDate(query.data.end)} · Azure Monitor Metrics</small>
        </>
      )}
    </section>
  )
}

const changeLabels = { newly_seen: 'Newly seen', configuration_changed: 'Configuration changed', not_seen: 'No longer seen' }
const fieldLabels: Record<string, string> = { cpu_count: 'vCPU', memory_mb: 'Memory (MB)', data_disk_count: 'Data disks' }

export function VmInventoryChanges({ clusterId, collectionVersion }: ClusterContext) {
  const [days, setDays] = useState('1')
  const query = useQuery({
    queryKey: ['vm-changes', clusterId, collectionVersion, days],
    queryFn: () => api<VmChanges>(`/api/cluster/vm-changes?cluster_id=${encodeURIComponent(clusterId)}&days=${days}`),
  })
  const result = query.data
  return (
    <section className="detail-panel analysis-panel">
      <div className="panel-title-row">
        <div><h2>VM inventory changes</h2><p>Differences between collected inventories. “No longer seen” does not mean deleted.</p></div>
        <select aria-label="Inventory changes period" value={days} onChange={(event) => setDays(event.target.value)}>
          <option value="1">Last 24 hours</option><option value="30">Last 30 days</option>
        </select>
      </div>
      {query.isPending && <p role="status">Loading inventory changes…</p>}
      {query.error && <RequestError error={query.error} retry={() => void query.refetch()} />}
      {result && (
        <>
          {result.stale && <p role="status">Inventory or change history is stale. Last inventory: {formatDate(result.checked_at)}.</p>}
          {!result.started_at ? <p>History starts after the first successful inventory collection.</p> : result.changes.length ? (
            <div className="analysis-table-wrap">
              <table className="analysis-table">
                <thead><tr><th scope="col">Observed</th><th scope="col">Virtual machine</th><th scope="col">Change</th></tr></thead>
                <tbody>{result.changes.map((change) => (
                  <tr key={`${change.observed_at}:${change.vm_id}:${change.kind}`}>
                    <td>{formatDate(change.observed_at)}</td><th scope="row">{change.name}</th>
                    <td>{changeLabels[change.kind]}
                      {change.fields && <ul>{Object.entries(change.fields).map(([field, values]) => <li key={field}>{fieldLabels[field] ?? field}: {formatNumber(values.before)} → {formatNumber(values.after)}</li>)}</ul>}
                    </td>
                  </tr>
                ))}</tbody>
              </table>
            </div>
          ) : <p>No inventory changes observed in this period.</p>}
          {result.truncated && <p>Showing the latest 100 changes.</p>}
        </>
      )}
    </section>
  )
}

export function NodeFailureScenarios({ clusterId, collectionVersion }: ClusterContext) {
  const query = useQuery({
    queryKey: ['node-failure', clusterId, collectionVersion],
    queryFn: () => api<NodeFailure>(`/api/cluster/node-failure?cluster_id=${encodeURIComponent(clusterId)}`),
  })
  const scenarios = query.data?.scenarios ?? []
  const lowestCpu = Math.min(...scenarios.map((scenario) => scenario.cpu_margin))
  const lowestMemory = Math.min(...scenarios.map((scenario) => scenario.memory_margin_bytes))
  return (
    <section className="detail-panel analysis-panel">
      <div className="panel-title-row">
        <div><h2>What if a node goes offline?</h2><p>Remaining capacity minus the peak cluster load from aligned measurements in the last 24 hours. Planning estimate, not a failover guarantee.</p></div>
      </div>
      {query.isPending && <p role="status">Calculating capacity margins…</p>}
      {query.error && <RequestError error={query.error} retry={() => void query.refetch()} />}
      {query.data?.status === 'insufficient_data' && <p>Insufficient data: this estimate needs current node capacities from Insights and recent, aligned CPU and memory measurements for all nodes.</p>}
      {scenarios.length > 0 && (
        <>
          <div className="analysis-table-wrap">
            <table className="analysis-table">
              <thead><tr><th scope="col">Offline node</th><th scope="col">CPU margin (logical processors)</th><th scope="col">Memory margin</th></tr></thead>
              <tbody>{scenarios.map((scenario) => (
                <tr key={scenario.node}>
                  <th scope="row">{scenario.node}</th>
                  <td>{scenario.cpu_margin.toLocaleString('en-US', { maximumFractionDigits: 2 })}{scenario.cpu_margin === lowestCpu && ' (lowest)'}</td>
                  <td>{formatBytes(scenario.memory_margin_bytes)}{scenario.memory_margin_bytes === lowestMemory && ' (lowest)'}</td>
                </tr>
              ))}</tbody>
            </table>
          </div>
          <small>Negative margins indicate a shortfall. Latest aligned sample: {formatDate(query.data?.last_sample_at ?? null)}.</small>
        </>
      )}
    </section>
  )
}
