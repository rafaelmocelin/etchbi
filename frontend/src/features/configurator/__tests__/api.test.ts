import { describe, expect, it, vi } from 'vitest'

import { authFetch } from '@/lib/auth'
import { ConfiguratorAlreadyRunningError, createDataset, startConfigurator } from '../api'

vi.mock('@/lib/auth', () => ({
  authFetch: vi.fn(),
  getActiveWorkspaceId: () => 'ws-1',
}))

function conflict(detail: unknown) {
  vi.mocked(authFetch).mockResolvedValueOnce(Response.json({ detail }, { status: 409 }))
}

describe('Configurator model setup', () => {
  it('requests a setup check before saving a new Dataset and carries the owner on conflict', async () => {
    const selection = {
      connection_id: 'conn-1', schema_name: 'sales', table_name: 'orders', kind: 'table' as const,
    }
    conflict({ model_setup: 'workspace' })
    await expect(createDataset(selection)).rejects.toMatchObject({
      name: 'ModelSetupRequiredError', setup: 'workspace',
    })
    expect(authFetch).toHaveBeenCalledWith('/api/workspaces/ws-1/datasets', expect.objectContaining({
      method: 'POST',
      body: JSON.stringify({ ...selection, for_configuration: true }),
    }))
  })

  it('distinguishes missing setup from an active session that can be joined', async () => {
    conflict({ model_setup: 'installation' })
    await expect(startConfigurator('d-1')).rejects.toMatchObject({
      name: 'ModelSetupRequiredError', setup: 'installation',
    })
    conflict('Configurator session already running for this dataset')
    await expect(startConfigurator('d-1')).rejects.toBeInstanceOf(ConfiguratorAlreadyRunningError)
  })
})
