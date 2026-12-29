export function formatNumber(value: number) {
  return new Intl.NumberFormat('en-US', { maximumFractionDigits: 1 }).format(value)
}

export function formatBytes(value: number) {
  if (!Number.isFinite(value)) return '—'
  if (value === 0) return '0 B'
  const units = ['B', 'KiB', 'MiB', 'GiB', 'TiB', 'PiB']
  const magnitude = Math.abs(value)
  const index = Math.max(
    0,
    Math.min(Math.floor(Math.log(magnitude) / Math.log(1024)), units.length - 1),
  )
  const formatted = new Intl.NumberFormat('en-US', {
    maximumFractionDigits: index === 0 ? 0 : 1,
  }).format(magnitude / 1024 ** index)
  return `${value < 0 ? '-' : ''}${formatted} ${units[index]}`
}

export function formatDate(value: string | null) {
  if (!value) return '—'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return '—'
  const parts = new Intl.DateTimeFormat('en-GB', {
    day: '2-digit',
    month: '2-digit',
    year: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  }).formatToParts(date)
  const part = (type: Intl.DateTimeFormatPartTypes) => parts.find((item) => item.type === type)?.value ?? ''
  return `${part('day')}-${part('month')}-${part('year')} ${part('hour')}:${part('minute')}`
}
