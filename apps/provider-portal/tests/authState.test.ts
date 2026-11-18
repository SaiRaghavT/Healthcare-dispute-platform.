import assert from "node:assert/strict";
import test from "node:test";
import {
  authHttpEffect,
  authReducer,
  initialAuthState,
  protectedViewAllowed,
} from "../src/auth/authState";

const user = {
  user_id: "user-1",
  email: "provider@example.com",
  display_name: "Provider One",
  roles: ["PROVIDER"],
  permissions: ["claim:view"],
};

test("successful login opens protected portal views without storing tokens in auth state", () => {
  const state = authReducer(initialAuthState, { type: "AUTHENTICATED", user });
  assert.equal(protectedViewAllowed(state), true);
  assert.equal(state.user?.user_id, "user-1");
  assert.equal("access_token" in (state.user ?? {}), false);
  assert.equal("refresh_token" in (state.user ?? {}), false);
});

test("failed login leaves protected views closed", () => {
  const loading = authReducer(initialAuthState, { type: "BOOTSTRAP_STARTED" });
  const failed = authReducer(loading, { type: "ANONYMOUS" });
  assert.equal(protectedViewAllowed(failed), false);
});

test("logout and session expiry return the portal to the login state", () => {
  const authenticated = authReducer(initialAuthState, { type: "AUTHENTICATED", user });
  assert.equal(protectedViewAllowed(authReducer(authenticated, { type: "LOGOUT" })), false);
  assert.equal(protectedViewAllowed(authReducer(authenticated, { type: "SESSION_EXPIRED" })), false);
});

test("401 expires the local session but 403 preserves it", () => {
  assert.equal(authHttpEffect(401), "session-expired");
  assert.equal(authHttpEffect(403), "forbidden");
  assert.equal(authHttpEffect(500), "none");
  const authenticated = authReducer(initialAuthState, { type: "AUTHENTICATED", user });
  assert.equal(protectedViewAllowed(authenticated), true);
});
