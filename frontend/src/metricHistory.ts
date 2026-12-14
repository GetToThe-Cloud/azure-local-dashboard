type MetricHistoryRecord = {
  timestamp: string
  metric_name: string
  unit: string
  aggregation: string
  value: number
  dimensions_json: string
}

type VirtualMachineIdentity = {
  id: string
  name: string
}

const CPU_REST_METRIC_NAME = 'hyper-v hypervisor logical processor\\% total run time'
const MEMORY_METRIC_PRIORITY = [
  'percentage memory',
  'memory used',
  'used memory bytes',
  'vm memory used',
  'vm memory available',
  'vm memory assigned',
]

export function dimensionsLabel(raw: string) {
  try {
    const dimensions = JSON.parse(raw) as Record<string, unknown>
    const entries = Object.entries(dimensions)
    return entries.length
      ? entries.map(([name, value]) => `${name}: ${String(value)}`).join(' · ')
      : 'Cluster level'
  } catch {
    return 'Dimensions unavailable'
  }
}

function canonicalMetricName(name: string) {
  const normalized = name.trim().toLowerCase()
  return normalized === CPU_REST_METRIC_NAME || normalized === 'percentage cpu'
    ? 'Percentage CPU'
    : name
}

function isMemoryMetric(name: string) {
  return name.toLowerCase().includes('memory')
}

export function historyMetricOptions(
  history: MetricHistoryRecord[],
  nodeName?: string,
  memoryOnly = false,
  virtualMachine?: VirtualMachineIdentity,
) {
  return [...new Set(
    history
      .filter((record) => {
        if (nodeName) return recordMatchesNode(record, nodeName)
        if (virtualMachine) return recordMatchesVm(record, virtualMachine)
        return true
      })
      .map((record) => canonicalMetricName(record.metric_name))
      .filter((name) => !memoryOnly || isMemoryMetric(name)),
  )].sort((left, right) => left.localeCompare(right))
}

export function preferredMetricName(
  metrics: string[],
  preference: 'cpu' | 'vm-cpu' | 'memory' | 'all',
) {
  if (preference === 'cpu') {
    return metrics.find((name) => name === 'Percentage CPU') ?? ''
  }
  if (preference === 'vm-cpu') {
    return metrics.find((name) => name.toLowerCase() === 'vm percentage cpu')
      ?? ''
  }
  if (preference === 'memory') {
    for (const preferred of MEMORY_METRIC_PRIORITY) {
      const match = metrics.find((name) => name.toLowerCase() === preferred)
      if (match) return match
    }
    return metrics[0] ?? ''
  }
  return metrics.includes('Percentage CPU') ? 'Percentage CPU' : metrics[0] ?? ''
}

function recordMatchesNode(record: MetricHistoryRecord, nodeName: string) {
  let dimensions: Record<string, unknown>
  try {
    dimensions = JSON.parse(record.dimensions_json || '{}') as Record<string, unknown>
  } catch {
    return false
  }
  const normalizedNode = nodeName.trim().toLowerCase()
  const shortNode = normalizedNode.split('.')[0]
  return Object.entries(dimensions).some(([name, value]) => {
    const dimensionName = name.toLowerCase().replace(/[^a-z0-9]/g, '')
    if (
      !dimensionName.includes('node')
      && !['computer', 'computername', 'host', 'hostname'].includes(dimensionName)
    ) return false
    const normalizedValue = String(value).trim().toLowerCase()
    return normalizedValue === normalizedNode || normalizedValue.split('.')[0] === shortNode
  })
}

function recordMatchesVm(record: MetricHistoryRecord, virtualMachine: VirtualMachineIdentity) {
  let dimensions: Record<string, unknown>
  try {
    dimensions = JSON.parse(record.dimensions_json || '{}') as Record<string, unknown>
  } catch {
    return false
  }
  const resourceName = virtualMachine.id.split('/').filter(Boolean).at(-1)?.toLowerCase()
  const candidates = [virtualMachine.name.toLowerCase(), resourceName].filter(
    (value): value is string => Boolean(value),
  )
  return Object.entries(dimensions).some(([name, value]) => {
    const dimensionName = name.toLowerCase().replace(/[^a-z0-9]/g, '')
    if (!['instance', 'vm', 'vmname', 'virtualmachine', 'virtualmachineid'].includes(dimensionName)) {
      return false
    }
    const normalizedValue = String(value).trim().toLowerCase()
    return candidates.some((candidate) =>
      normalizedValue === candidate
      || normalizedValue.split('/').at(-1) === candidate
      || normalizedValue.split('.')[0] === candidate.split('.')[0],
    )
  })
}

export function buildMetricHistory(
  history: MetricHistoryRecord[],
  metricName: string,
  nodeName?: string,
  virtualMachine?: VirtualMachineIdentity,
) {
  const seriesByDimensions = new Map<string, { key: string; label: string; unit: string }>()
  const dataByTimestamp = new Map<string, Record<string, string | number>>()
  const capacityMetric = /^(vm )?memory (assigned|available|used|maximum|minimum|startup|total)$/i.test(metricName)
    || metricName.toLowerCase() === 'used memory bytes'
  for (const record of history) {
    if (
      canonicalMetricName(record.metric_name) !== metricName
      || (nodeName && !recordMatchesNode(record, nodeName))
      || (virtualMachine && !recordMatchesVm(record, virtualMachine))
    ) continue
    const dimensions = record.dimensions_json || '{}'
    const aggregation = record.aggregation || 'Observed'
    if (capacityMetric && ['total', 'sum', 'count'].includes(aggregation.toLowerCase())) continue
    const seriesId = `${dimensions}\u001f${aggregation}\u001f${record.unit}`
    let series = seriesByDimensions.get(seriesId)
    if (!series) {
      series = {
        key: `series_${seriesByDimensions.size}`,
        label: `${dimensionsLabel(dimensions)} · ${aggregation}`,
        unit: record.unit,
      }
      seriesByDimensions.set(seriesId, series)
    }
    let point = dataByTimestamp.get(record.timestamp)
    if (!point) {
      point = {
        timestamp: record.timestamp,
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
