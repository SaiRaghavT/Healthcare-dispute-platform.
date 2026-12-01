import { UserManager, WebStorageStateStore } from 'oidc-client-ts'

const API_BASE_URL = (import.meta.env.VITE_API_BASE_URL || 'http://127.0.0.1:8000').replace(/\/$/, '')
const managerPromises = {}
const redirectPromises = {}

export async function getOidcManager(appKey = 'crm') {
  if (!managerPromises[appKey]) {
    managerPromises[appKey] = fetch(`${API_BASE_URL}/api/auth/config`)
      .then(async (response) => {
        if (!response.ok) throw new Error(`OIDC configuration request failed (${response.status}).`)
        return response.json()
      })
      .then((config) => {
        if (config.status !== 'ready') return null
        return new UserManager({
          authority: config.authority,
          client_id: config.client_id,
          redirect_uri: `${window.location.origin}${window.location.pathname}`,
          post_logout_redirect_uri: `${window.location.origin}${window.location.pathname}`,
          response_type: 'code',
          scope: 'openid profile email offline_access',
          automaticSilentRenew: true,
          accessTokenExpiringNotificationTime: Math.max(5, Number(import.meta.env.VITE_OIDC_REFRESH_WINDOW_SECONDS) || 60),
          loadUserInfo: false,
          monitorSession: false,
          userStore: new WebStorageStateStore({ store: window.sessionStorage, prefix: `${appKey}.oidc.user.` }),
          stateStore: new WebStorageStateStore({ store: window.sessionStorage, prefix: `${appKey}.oidc.state.` }),
        })
      })
      .catch((error) => {
        delete managerPromises[appKey]
        throw error
      })
  }
  return managerPromises[appKey]
}

export function handleOidcRedirect(manager, appKey = 'crm') {
  if (!redirectPromises[appKey]) {
    redirectPromises[appKey] = manager.signinRedirectCallback().catch((error) => {
      delete redirectPromises[appKey]
      throw error
    })
  }
  return redirectPromises[appKey]
}
