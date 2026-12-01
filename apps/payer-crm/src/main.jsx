import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import '../../payer-portal/src/index.css'
import '../../payer-portal/src/App.css'
import ClaimLifecycleCRM from '../../payer-portal/src/pages/ClaimLifecycleCRM'

createRoot(document.getElementById('root')).render(
  <StrictMode>
    <ClaimLifecycleCRM standalone />
  </StrictMode>,
)
