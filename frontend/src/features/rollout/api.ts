export interface RolloutFlags {
  destructive_lifecycle: boolean
  public_share_resolution: boolean
  active_workspace_switching: boolean
  new_shell: boolean
}

export const CLOSED_ROLLOUT_FLAGS: Readonly<RolloutFlags> = {
  destructive_lifecycle: false,
  public_share_resolution: false,
  active_workspace_switching: false,
  new_shell: false,
}

export async function loadRolloutFlags(): Promise<RolloutFlags> {
  const response = await fetch('/api/rollout-flags', { credentials: 'include' })
  if (!response.ok) {
    throw new Error(`Unable to load rollout flags (${response.status}).`)
  }
  return response.json() as Promise<RolloutFlags>
}
