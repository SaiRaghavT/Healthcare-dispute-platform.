import { InMemoryWebStorage, UserManager, WebStorageStateStore } from 'oidc-client-ts'

const API_BASE_URL = (import.meta.env.VITE_API_BASE_URL || 'http://127.0.0.1:8000').replace(/\/$/, '')
let managerPromise
let redirectPromise

export async function getOidcManager() {
  if (!managerPromise) {
    managerPromise = fetch(`${API_BASE_URL}/api/auth/config`)
      .then(async (response) => {
        if (!response.ok) throw new Error(`OIDC configuration request failed (${response.status}).`)
        return response.json()
      })
      .then((config) => {
        if (config.status !== 'ready') return null
        return new UserManager({
          authority: config.authority,
          client_id: config.client_id,
          redirect_uri: window.location.origin,
          post_logout_redirect_uri: window.location.origin,
          response_type: 'code',
          scope: 'openid profile email offline_access',
          automaticSilentRenew: true,
          accessTokenExpiringNotificationTime: Math.max(5, Number(import.meta.env.VITE_OIDC_REFRESH_WINDOW_SECONDS) || 60),
          loadUserInfo: false,
          monitorSession: false,
          userStore: new WebStorageStateStore({ store: new InMemoryWebStorage() }),
          stateStore: new WebStorageStateStore({ store: window.sessionStorage }),
        })
      })
      .catch((error) => {
        managerPromise = undefined
        throw error
      })
  }
  return managerPromise
}

export function handleOidcRedirect(manager) {
  if (!redirectPromise) {
    redirectPromise = manager.signinRedirectCallback().catch((error) => {
      redirectPromise = undefined
      throw error
    })
  }
  return redirectPromise
}
