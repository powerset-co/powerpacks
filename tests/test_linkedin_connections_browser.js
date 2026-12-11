// connections_browser.js sessionState and --no-login behavior, without launching Chrome.
const { test } = require("node:test");
const assert = require("node:assert/strict");
const {
  sessionState,
  resolveSession,
} = require("../packs/ingestion/primitives/discover/linkedin/connections_browser.js");

function fakePage({ cookies = [], url = "https://www.linkedin.com/mynetwork/invite-connect/connections/",
                    cardVisible = true, gotoError = null, redirectUrl = null } = {}) {
  const cleared = [];
  let currentUrl = url;
  const context = {
    cookies: async () => cookies,
    clearCookies: async (filter) => cleared.push(filter),
    cleared,
  };
  const page = {
    context: () => context,
    url: () => currentUrl,
    goto: async () => {
      if (gotoError) throw gotoError;
      if (redirectUrl) currentUrl = redirectUrl;
    },
    locator: () => ({
      first: () => ({
        waitFor: async () => {
          if (cardVisible) return undefined;
          await new Promise(() => {});
        },
      }),
    }),
    waitForURL: async (pattern) => {
      if (redirectUrl && pattern.test(redirectUrl)) return undefined;
      throw new Error("timeout");
    },
  };
  return { page, context };
}

test("sessionState distinguishes signed_in, signed_out and timeout", async () => {
  const missing = fakePage({ cookies: [] });
  assert.equal(await sessionState(missing.page), "signed_out");

  const ok = fakePage({ cookies: [{ name: "li_at" }], cardVisible: true });
  assert.equal(await sessionState(ok.page), "signed_in");

  const redirected = fakePage({
    cookies: [{ name: "li_at" }],
    cardVisible: false,
    redirectUrl: "https://www.linkedin.com/login",
  });
  assert.equal(await sessionState(redirected.page), "signed_out");

  const slow = fakePage({ cookies: [{ name: "li_at" }], cardVisible: false });
  assert.equal(await sessionState(slow.page), "timeout");
});

test("resolveSession with noLogin clears dead li_at on signed_out and never clears on timeout", async () => {
  const redirected = fakePage({
    cookies: [{ name: "li_at" }],
    cardVisible: false,
    redirectUrl: "https://www.linkedin.com/login",
  });
  const out = await resolveSession(redirected.page, { allowLogin: false });
  assert.equal(out.status, "needs_user_action");
  assert.equal(out.signed_out, true);
  assert.deepEqual(redirected.context.cleared, [{ name: "li_at" }]);

  const slow = fakePage({ cookies: [{ name: "li_at" }], cardVisible: false });
  const timedOut = await resolveSession(slow.page, { allowLogin: false });
  assert.equal(timedOut.status, "error");
  assert.deepEqual(slow.context.cleared, []);
});
