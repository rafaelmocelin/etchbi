import {
  createContext,
  useContext,
  useEffect,
  type Dispatch,
  type SetStateAction,
} from 'react'

export interface WorkspaceSwitchGuard {
  scopeId: string
  title: string
  description: string
  confirmLabel: string
  pause: () => void
  resume: () => void
}

interface WorkspaceSwitchGuardContextValue {
  guard: WorkspaceSwitchGuard | null
  setGuard: Dispatch<SetStateAction<WorkspaceSwitchGuard | null>>
}

export const WorkspaceSwitchGuardContext =
  createContext<WorkspaceSwitchGuardContextValue>({
    guard: null,
    setGuard: () => {},
  })

export function useWorkspaceSwitchGuard(): WorkspaceSwitchGuard | null {
  return useContext(WorkspaceSwitchGuardContext).guard
}

export function useRegisterWorkspaceSwitchGuard(
  guard: WorkspaceSwitchGuard | null,
): void {
  const { setGuard } = useContext(WorkspaceSwitchGuardContext)

  useEffect(() => {
    if (guard === null) return
    setGuard(guard)
    return () => {
      setGuard((current) => (current === guard ? null : current))
    }
  }, [guard, setGuard])
}
