import { useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'

import { Banner } from '@/components/ui/banner'
import { Button } from '@/components/ui/button'
import {
  Dialog, DialogClose, DialogContent, DialogDescription, DialogFooter,
  DialogHeader, DialogTitle, DialogTrigger,
} from '@/components/ui/dialog'
import { routePath } from '@/lib/routePolicy'
import { removeImport } from './api'
import { fileImportPath, fileOverview, importError, type FileSource } from './importModel'

export function FileSourceSettings({ datasetId, file }: { datasetId: string; file: FileSource }) {
  const navigate = useNavigate()
  const [removing, setRemoving] = useState(false)
  const [error, setError] = useState('')

  async function remove() {
    if (removing) return
    setRemoving(true)
    setError('')
    try {
      await removeImport(datasetId, file.digest)
      await navigate(routePath('datasets'), { replace: true })
    } catch (cause) {
      setError(importError(cause))
      setRemoving(false)
    }
  }

  return (
    <section aria-label="File snapshot" className="flex flex-wrap items-center justify-between gap-3 border-y border-[var(--rule)] py-3">
      <div className="min-w-0 space-y-1">
        <h2 className="text-sm font-semibold">File snapshot</h2>
        <p className="break-words text-sm text-[var(--muted)]">{fileOverview(file)}</p>
      </div>
      <div className="flex gap-2">
        <Button asChild size="sm" variant="secondary">
          <Link to={fileImportPath(datasetId)}>Replace file</Link>
        </Button>
        <Dialog onOpenChange={() => setError('')}>
          <DialogTrigger asChild><Button size="sm" variant="ghost">Remove dataset</Button></DialogTrigger>
          <DialogContent>
            <DialogHeader>
              <DialogTitle className="break-words">Remove {file.name}?</DialogTitle>
              <DialogDescription>
                This permanently deletes the imported rows, definitions and file connection.
                Saved or recoverable work prevents removal. The original file stays on your device.
              </DialogDescription>
            </DialogHeader>
            {error && <Banner variant="negative">{error}</Banner>}
            <DialogFooter>
              <DialogClose asChild><Button variant="secondary">Cancel</Button></DialogClose>
              <Button disabled={removing} onClick={() => void remove()} variant="destructive-solid">
                {removing ? 'Removing…' : 'Delete permanently'}
              </Button>
            </DialogFooter>
          </DialogContent>
        </Dialog>
      </div>
    </section>
  )
}
