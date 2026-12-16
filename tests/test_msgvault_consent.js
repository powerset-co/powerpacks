const { test } = require("node:test");
const assert = require("node:assert/strict");
const { authorize, consentAction, validateRequest } = require("../packs/ingestion/primitives/setup/automations/gmail_consent.js");
const request = {
  email: "casey@example.com", clientId: "synthetic.apps.googleusercontent.com", clientName: "local-msg-vault",
  url: "https://accounts.google.com/o/oauth2/auth?client_id=synthetic.apps.googleusercontent.com&login_hint=casey%40example.com&redirect_uri=http%3A%2F%2Flocalhost%3A8089%2Fcallback&state=SYNTHETIC_STATE&scope=https%3A%2F%2Fwww.googleapis.com%2Fauth%2Fgmail.readonly+https%3A%2F%2Fwww.googleapis.com%2Fauth%2Fgmail.modify",
};
const consent = {
  url: "https://accounts.google.com/signin/oauth/consent",
  text: "local-msg-vault wants access to your Google Account\ncasey@example.com\nSee your email messages and settings\nRead, compose, and send emails from your Gmail account",
  accounts: [], buttons: ["Continue"], checkboxes: [],
};

test("exact msgvault request is approved; foreign client, account, origin, callback and scope are rejected", () => {
  assert.equal(validateRequest(request), "SYNTHETIC_STATE");
  for (const [key, value] of [["client_id", "other"], ["login_hint", "other@example.com"],
    ["redirect_uri", "https://example.com/callback"], ["scope", "https://mail.google.com/"], ["state", ""]]) {
    const url = new URL(request.url);
    url.searchParams.set(key, value);
    assert.throws(() => validateRequest({ ...request, url: url.href }));
  }
  assert.throws(() => validateRequest({ ...request, url: request.url.replace("accounts.google.com", "example.com") }));
});

test("saved account chooser picks only the requested account", () => {
  const chooser = { ...consent, text: "Choose an account", accounts: ["other@example.com", request.email] };
  assert.deepEqual(consentAction(chooser, request), { kind: "account", email: request.email });
  assert.equal(consentAction({ ...chooser, accounts: ["other@example.com"] }, request).kind, "human");
});

test("the known test-app warning can continue before account and app become visible", () => {
  const warning = { ...consent, url: "https://accounts.google.com/signin/oauth/warning",
    text: "Google hasn’t verified this app\nYou’ve been given access to an app that’s currently being tested. You should only continue if you know the developer that invited you.",
    buttons: ["Back to safety", "Continue"] };
  assert.deepEqual(consentAction(warning, request), { kind: "button", name: "Continue" });
  assert.equal(consentAction({ ...warning, url: "https://accounts.google.com/unknown" }, request).kind, "human");
  assert.equal(consentAction({ ...warning, text: "Google hasn’t verified this app" }, request).kind, "human");
  assert.equal(consentAction({ ...warning, url: warning.url + "?client_id=other" }, request).kind, "human");
});

test("known account consent and only known Gmail checkboxes can be clicked", () => {
  assert.deepEqual(consentAction(consent, request), { kind: "button", name: "Continue" });
  assert.deepEqual(consentAction({ ...consent, checkboxes: [{ name: "See your email messages and settings", checked: false }] }, request),
    { kind: "checkbox", name: "See your email messages and settings" });
  const detailed = { name: "Read, compose, and send emails from your Gmail account. See access details", checked: false, index: 2 };
  assert.deepEqual(consentAction({ ...consent, checkboxes: [{ name: "Select all", checked: false, index: 0 }, detailed] }, request),
    { kind: "checkbox", name: detailed.name, index: 2 });
  assert.equal(consentAction({ ...consent, checkboxes: [{ name: "", checked: false, index: 0 }] }, request).kind, "human");
  const box = { name: "Read, compose, send, and permanently delete all your email from Gmail", checked: false };
  assert.equal(consentAction({ ...consent, checkboxes: [box] }, request).kind, "human");
});

test("the observed collapsed consent can renew only the existing two Gmail permissions", () => {
  const existing = { ...consent, url: "https://accounts.google.com/signin/oauth/v3/consent",
    text: "local-msg-vault wants access to your Google Account\ncasey@example.com\nlocal-msg-vault already has some access\nSee the 2 services that local-msg-vault has some access to.\nMake sure you trust local-msg-vault" };
  assert.deepEqual(consentAction(existing, request), { kind: "button", name: "Continue" });
  assert.equal(consentAction({ ...existing, text: existing.text.replace("2 services", "3 services") }, request).kind, "human");
  assert.equal(consentAction({ ...existing, text: existing.text.replace(request.email, "other@example.com") }, request).kind, "human");
});

test("developer support email in consent text does not block renewal when active account matches", () => {
  const withChipAndDev = {
    ...consent,
    accounts: ["casey@example.com"],
    text: `${consent.text}\nDeveloper info\ndev@powerset.co\nContact dev@powerset.co`,
  };
  assert.deepEqual(consentAction(withChipAndDev, request), { kind: "button", name: "Continue" });

  const withProseDevNoChip = {
    ...consent,
    accounts: [],
    text: `${consent.text}\nYou can contact the developer at dev@powerset.co.`,
  };
  assert.deepEqual(consentAction(withProseDevNoChip, request), { kind: "button", name: "Continue" });

  const wrongChipWithMatchingDevText = {
    ...consent,
    accounts: ["other@example.com"],
    text: `local-msg-vault wants access to your Google Account\nother@example.com\nDeveloper: ${request.email}\nSee your email messages and settings`,
  };
  assert.deepEqual(consentAction(wrongChipWithMatchingDevText, request), {
    kind: "human",
    reason: "wrong_active_account",
    urlPath: "https://accounts.google.com/signin/oauth/consent",
  });

  const multipleChips = {
    ...consent,
    accounts: ["casey@example.com", "other@example.com"],
  };
  assert.deepEqual(consentAction(multipleChips, request), {
    kind: "human",
    reason: "multiple_active_accounts",
    urlPath: "https://accounts.google.com/signin/oauth/consent",
  });
});

test("password, MFA, captcha, unknown page, different account or app require a human", () => {
  for (const text of ["Password", "2-Step Verification", "CAPTCHA", "Unknown page", consent.text.replace(request.email, "other@example.com"),
    consent.text.replace(request.clientName, "other-client")]) {
    assert.equal(consentAction({ ...consent, text }, request).kind, "human", text);
  }
  for (const url of ["https://example.com/", "https://accounts.google.com/signin/oauth?client_id=other",
    "https://accounts.google.com/signin/oauth?scope=https%3A%2F%2Fmail.google.com%2F"]) {
    assert.equal(consentAction({ ...consent, url }, request).kind, "human");
  }
});

test("nonInteractive authorize stops immediately instead of opening a visible browser when Google asks for sign-in", async () => {
  const launches = [];
  const progressed = [];
  const fakePage = {
    url: () => "https://accounts.google.com/v3/signin/identifier?flowName=GlifWebSignIn&state=SYNTHETIC_STATE",
    goto: async () => {},
    evaluate: async (_fn, arg) => (arg ? {
      url: "https://accounts.google.com/v3/signin/identifier?flowName=GlifWebSignIn&state=SYNTHETIC_STATE",
      text: "Sign in\nPassword",
      accounts: [],
      buttons: ["Next"],
      checkboxes: [],
    } : "https://accounts.google.com/v3/signin/identifier\nSign in\nPassword"),
    on: () => {},
    off: () => {},
    isClosed: () => false,
    waitForLoadState: async () => {},
    waitForTimeout: async () => {},
  };
  const fakeContext = { pages: () => [fakePage], close: async () => {} };
  const result = await authorize(
    { ...request, profileDir: "/tmp/unused", timeoutSeconds: 5, nonInteractive: true },
    {
      launchChrome: async (_dir, headless) => {
        launches.push(headless);
        return fakeContext;
      },
      progress: (stage) => progressed.push(stage),
      returnFocus: () => {},
    },
  );
  assert.equal(result.status, "needs_user_action");
  assert.equal(result.reason, "google_sign_in_required");
  assert.equal(result.url_path, "https://accounts.google.com/v3/signin/identifier");
  assert.match(result.message, /google_sign_in_required/);
  assert.match(result.message, /https:\/\/accounts\.google\.com\/v3\/signin\/identifier/);
  assert.equal(JSON.stringify(result).includes("SYNTHETIC_STATE"), false);
  assert.deepEqual(launches, [true]);
  assert.deepEqual(progressed, []);
});

test("interactive authorize falls back to focused visible browser if headless launch fails", async () => {
  const launches = [];
  let focused = 0;
  let broughtToFront = 0;
  const fakePage = {
    url: () => "http://localhost:8089/callback?state=SYNTHETIC_STATE&code=abc",
    goto: async () => {},
    bringToFront: async () => { broughtToFront += 1; },
    evaluate: async () => "http://localhost:8089/callback\nAuthorization successful!",
    locator: () => ({ innerText: async () => "Authorization successful!" }),
    on: () => {},
    off: () => {},
    isClosed: () => false,
    waitForLoadState: async () => {},
    waitForTimeout: async () => {},
  };
  const fakeContext = { pages: () => [fakePage], close: async () => {} };
  const result = await authorize(
    { ...request, profileDir: "/tmp/unused", timeoutSeconds: 5 },
    {
      launchChrome: async (_dir, headless) => {
        launches.push(headless);
        if (headless) throw new Error("headless failed");
        return fakeContext;
      },
      progress: () => {},
      focusBrowser: () => { focused += 1; },
      returnFocus: () => {},
    },
  );
  assert.equal(result.status, "ok");
  assert.deepEqual(launches, [true, false]);
  assert.equal(focused, 1);
  assert.equal(broughtToFront, 1);
});

module.exports = { request, consent };
