import { createRoot } from 'react-dom/client'
import { PortableViewer } from './PortableViewer'
import './portable.css'

const root = document.getElementById('root')
if (root) createRoot(root).render(<PortableViewer />)
