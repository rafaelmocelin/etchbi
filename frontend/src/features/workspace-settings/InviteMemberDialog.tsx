import { useId, useState, type FormEvent } from 'react'

import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Select } from '@/components/ui/select'
import {
  createInvitation,
  type CreateInvitationInput,
  type CreatedInvitation,
  type PendingInvitation,
  type WorkspaceRole,
} from '@/features/workspace-settings/api'

interface InviteMemberDialogProps {
  disabled: boolean
  onCreated: (invitation: PendingInvitation) => void
}

const buildEmptyForm = (): CreateInvitationInput => ({
  email: '',
  role: 'member',
  expires_in_days: 7,
})

export function InviteMemberDialog({ disabled, onCreated }: InviteMemberDialogProps) {
  const [open, setOpen] = useState(false)

  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogTrigger asChild>
        <Button type="button" disabled={disabled}>Invite member</Button>
      </DialogTrigger>
      {open ? <InvitationEditor onCreated={onCreated} /> : null}
    </Dialog>
  )
}

function InvitationEditor({ onCreated }: Pick<InviteMemberDialogProps, 'onCreated'>) {
  const fieldId = useId()
  const [form, setForm] = useState<CreateInvitationInput>(buildEmptyForm)
  const [createdInvite, setCreatedInvite] = useState<CreatedInvitation | null>(null)
  const [isSaving, setIsSaving] = useState(false)
  const [isCopying, setIsCopying] = useState(false)
  const [errorMessage, setErrorMessage] = useState<string | null>(null)

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (isSaving) return
    setIsSaving(true)
    setErrorMessage(null)

    try {
      const { invite_url, ...pending } = await createInvitation(form)
      // Keep late successes revocable. The link belongs only to this opening.
      onCreated(pending)
      setCreatedInvite({ ...pending, invite_url })
    } catch (error) {
      setErrorMessage(
        error instanceof Error ? error.message : 'Failed to create invitation.',
      )
    } finally {
      setIsSaving(false)
    }
  }

  async function handleCopyInviteLink() {
    if (!createdInvite || isCopying) return
    setIsCopying(true)
    setErrorMessage(null)
    try {
      await navigator.clipboard.writeText(createdInvite.invite_url)
    } catch {
      setErrorMessage('Could not copy the link. Select it and copy it manually.')
    } finally {
      setIsCopying(false)
    }
  }

  const errorNotice = errorMessage ? (
    <div role="alert" className="rounded-none border border-negative bg-raised px-4 py-3 text-sm text-ink">
      {errorMessage}
    </div>
  ) : null

  return (
    <DialogContent className="workspace-settings-dialog border-rule bg-raised text-ink sm:max-w-xl">
      <DialogHeader>
        <DialogTitle>Invite member</DialogTitle>
        <DialogDescription aria-live="polite">
          {isSaving
            ? 'Closing now won’t cancel the request. You can revoke the invitation under Pending invites.'
            : 'Copy the one-time invite link before closing. It only appears here.'}
        </DialogDescription>
      </DialogHeader>

      {createdInvite ? (
        <div className="grid gap-4">
          <div className="rounded-none border border-rule bg-raised p-4">
            <p className="text-sm font-medium text-ink">{createdInvite.email}</p>
            <p className="mt-1 text-sm text-ink-soft">
              Invite link ready for the {createdInvite.role} role.
            </p>
          </div>
          <label className="grid gap-2 text-sm font-medium" htmlFor={`${fieldId}-invite-url`}>
            Invite link
            <Input
              id={`${fieldId}-invite-url`}
              readOnly
              value={createdInvite.invite_url}
            />
          </label>
          {errorNotice}
          <DialogFooter>
            <DialogClose asChild>
              <Button type="button" variant="ghost">Done</Button>
            </DialogClose>
            <Button
              type="button"
              variant="outline"
              disabled={isCopying}
              onClick={() => void handleCopyInviteLink()}
            >
              {isCopying ? 'Copying...' : 'Copy invite link'}
            </Button>
          </DialogFooter>
        </div>
      ) : (
        <form className="grid gap-4" onSubmit={handleSubmit}>
          <label className="grid gap-2 text-sm font-medium" htmlFor={`${fieldId}-email`}>
            Invitee email
            <Input
              id={`${fieldId}-email`}
              type="email"
              disabled={isSaving}
              value={form.email}
              onChange={(event) => setForm({ ...form, email: event.target.value })}
            />
          </label>

          <label className="grid gap-2 text-sm font-medium" htmlFor={`${fieldId}-role`}>
            Workspace role
            <Select
              id={`${fieldId}-role`}
              disabled={isSaving}
              className="w-full"
              options={[
                { value: 'admin', label: 'Admin' },
                { value: 'member', label: 'Member' },
                { value: 'viewer', label: 'Viewer' },
              ]}
              value={form.role}
              onValueChange={(role) =>
                setForm({ ...form, role: role as WorkspaceRole })
              }
            />
          </label>

          <label className="grid gap-2 text-sm font-medium" htmlFor={`${fieldId}-expires`}>
            Expires in
            <Select
              id={`${fieldId}-expires`}
              disabled={isSaving}
              className="w-full"
              options={[
                { value: '7', label: '7 days' },
                { value: '14', label: '14 days' },
                { value: '30', label: '30 days' },
              ]}
              value={String(form.expires_in_days)}
              onValueChange={(expiresInDays) =>
                setForm({
                  ...form,
                  expires_in_days: Number(expiresInDays),
                })
              }
            />
          </label>

          {errorNotice}

          <DialogFooter>
            <DialogClose asChild>
              <Button type="button" variant="ghost">
                {isSaving ? 'Dismiss' : 'Cancel'}
              </Button>
            </DialogClose>
            <Button type="submit" disabled={isSaving}>
              {isSaving ? 'Creating...' : 'Create invite link'}
            </Button>
          </DialogFooter>
        </form>
      )}
    </DialogContent>
  )
}
