import { fireEvent, render, screen } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, expect, it, vi } from 'vitest'
import { EntraSettingsPage } from './Entra'

afterEach(() => {
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

function renderSettings() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(<QueryClientProvider client={client}><EntraSettingsPage clusters={[]} /></QueryClientProvider>)
}

it('guides a local admin from configuring Entra to running the installer', async () => {
  let status = 'not_configured'
  const request = vi.fn(async (path: string) => {
    if (path === '/api/admin/entra/installer') {
      status = 'awaiting_installer'
      return new Response('Installer content')
    }
    return Response.json({
      available: true, enabled: false, setup_status: status, tenant_id: 'tenant',
      setup_origin: window.location.origin, installer_expires_at: '2026-12-28T12:45:00Z',
      group_ids: {}, cluster_permissions: [],
    })
  })
  vi.stubGlobal('fetch', request)
  vi.spyOn(URL, 'createObjectURL').mockReturnValue('blob:setup')
  vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => {})
  const download = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})
  renderSettings()

  fireEvent.click(await screen.findByRole('button', { name: 'Configure Microsoft Entra ID' }))
  expect(screen.getByText('python3 localops-entra-setup.py')).toBeInTheDocument()
  expect(request.mock.calls.some(([path]) => path.endsWith('/installer'))).toBe(false)
  fireEvent.click(screen.getByRole('button', { name: 'Download installer' }))
  expect(await screen.findByRole('heading', { name: 'Waiting for the installer' })).toBeInTheDocument()
  expect(download.mock.contexts[0]).toHaveAttribute('download', 'localops-entra-setup.py')
  expect(screen.getByRole('button', { name: 'Check setup status' })).toBeInTheDocument()
})

it('explains how to unblock a deployment missing its tenant', async () => {
  vi.stubGlobal('fetch', vi.fn(async () => Response.json({
    available: false, enabled: false, setup_status: 'unavailable', tenant_id: null, setup_origin: null,
    installer_expires_at: null, group_ids: {}, cluster_permissions: [],
  })))
  renderSettings()

  expect(await screen.findByText(/Updating only the dashboard image/)).toBeInTheDocument()
  expect(screen.getByRole('link', { name: 'Open deployment guide' })).toHaveAttribute('href', '/docs/deployment')
  expect(screen.queryByRole('button', { name: 'Download installer' })).not.toBeInTheDocument()
})
