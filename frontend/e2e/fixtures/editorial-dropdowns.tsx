import React, { useState } from 'react'
import { createRoot } from 'react-dom/client'
import { Select } from '../../src/components/ui/select'
import { Dialog, DialogContent, DialogTitle, DialogDescription, DialogTrigger } from '../../src/components/ui/dialog'
import '../../src/styles/index.css'

export function Example() {
  const [group, setGroup] = useState('region')
  const [column, setColumn] = useState('')
  const [result, setResult] = useState('')
  const [requiredValue, setRequiredValue] = useState('')
  const [submitted, setSubmitted] = useState('Not submitted')
  return <main style={{ padding: 24, maxWidth: '100%' }}>
    <h1>Dropdown interaction fixture</h1>
    <Select aria-label="Group by" size="compact" value={group} onValueChange={setGroup} options={[{ value: 'region', label: 'Region' }, { value: 'operator', label: 'Operator' }]} />
    <p role="status" aria-label="Selected group">{group}</p>
    <form aria-label="Required selection" onSubmit={(event) => { event.preventDefault(); setSubmitted(String(new FormData(event.currentTarget).get('requiredGroup'))) }}>
      <Select aria-label="Required group" name="requiredGroup" required value={requiredValue} onValueChange={setRequiredValue} options={[{ value: '', label: 'None' }, { value: 'region', label: 'Region' }]} />
      <button type="submit">Save required group</button>
      <output aria-label="Required submission">{submitted}</output>
    </form>
    <Dialog>
      <DialogTrigger>Settings</DialogTrigger>
      <DialogContent>
        <DialogTitle>Filter settings</DialogTitle>
        <DialogDescription>Choose a column.</DialogDescription>
        <form onSubmit={(event) => { event.preventDefault(); setResult(String(new FormData(event.currentTarget).get('column'))) }}>
          <label htmlFor="column">Narrow by</label>
          <Select id="column" name="column" value={column} onValueChange={setColumn} options={[{ value: '', label: 'None' }, ...Array.from({ length: 35 }, (_, index) => ({ value: `column-${index}`, label: index === 34 ? 'A particularly long descriptive column label that must fit on a small screen' : `Column ${index}` }))]} />
          <button type="submit">Apply</button>
          <output aria-label="Submitted value">{result === '' ? 'None' : result}</output>
        </form>
      </DialogContent>
    </Dialog>
  </main>
}
createRoot(document.getElementById('root')!).render(<Example />)
