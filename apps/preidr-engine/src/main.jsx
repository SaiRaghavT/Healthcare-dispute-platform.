import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import '../../payer-portal/src/index.css'
import '../../payer-portal/src/App.css'
import PreIdrEngineApp from '../../payer-portal/src/pages/PreIdrEngineApp'

createRoot(document.getElementById('root')).render(
  <StrictMode>
    <PreIdrEngineApp standalone />
  </StrictMode>,
)
