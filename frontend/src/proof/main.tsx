import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'

import type { ProofAnswerPayload } from '@/lib/answerParts'
import '../styles/index.css'
import './proof.css'
import { ProofAnswer } from './ProofAnswer'

declare global {
  interface Window {
    __PROOF_ANSWER__?: ProofAnswerPayload
  }
}

const payload = window.__PROOF_ANSWER__
const root = createRoot(document.getElementById('root')!)
root.render(
  <StrictMode>
    <main style={{ maxWidth: 820, margin: '0 auto', padding: 24 }}>
      {payload ? <ProofAnswer payload={payload} /> : <p>No answer injected.</p>}
    </main>
  </StrictMode>,
)
