const en = {
  overview: 'Overview',
  clusters: 'Clusters',
  virtualMachines: 'Virtual machines',
  storage: 'Storage',
  events: 'Errors & warnings',
  updates: 'Updates',
  administration: 'Administration',
  documentation: 'Documentation',
  changelog: 'Changelog',
  architecture: 'Architecture',
  deploymentGuide: 'Deployment guide',
  search: 'Search clusters, VMs, and resource groups',
  timeRange: 'Time range',
  collected: 'Last collected',
  nextCollection: 'Next collection',
  source: 'Source',
  unavailable: 'Unavailable',
  notCollected: 'Not collected yet',
  noPermission: 'No permission',
  retry: 'Retry',
  noEvents: 'No events in this period',
  noClusters: 'No clusters available',
  loading: 'Loading',
  statusUnknown: 'Status unknown',
} as const

export type TranslationKey = keyof typeof en

export function t(key: TranslationKey): string {
  return en[key]
}
