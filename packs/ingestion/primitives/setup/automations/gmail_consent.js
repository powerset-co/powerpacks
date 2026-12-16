/* Gmail consent in the existing Google profile, hidden: a known account is let through without a screen. The moment Google needs the person, the window is theirs: no clicks, the wait is for the callback. */
const { waitUntil } = require("./page_wait.js");

const GMAIL_SCOPES = [
  "https://www.googleapis.com/auth/gmail.readonly",
  "https://www.googleapis.com/auth/gmail.modify",
];
const CALLBACK = "http://localhost:8089/callback";
// Google's consent page names each box by its permission followed by a "See access details" link.
const DETAILS = "(?:\\s*See access details)?";
const PERMISSIONS = [
  "See your email messages and settings",
  "View your email messages and settings",
  "Read, compose, and send emails from your Gmail account",
].map(text => new RegExp(`^${text}\\.?${DETAILS}$`, "i"));
const CHECKBOXES = "input[type=checkbox], [role=checkbox]";
const ACCOUNT_SELECTOR = "[data-identifier], [data-email], [data-profile-identifier]";
const EMAIL_RE = /[A-Z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Z0-9.-]+\.[A-Z]{2,}/gi;
const STANDALONE_EMAIL_RE = /^[A-Z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Z0-9.-]+\.[A-Z]{2,}$/i;

function sanitizeUrlPath(rawUrl) {
  try {
    const parsed = new URL(rawUrl);
    return `${parsed.origin}${parsed.pathname}`;
  } catch (_) {
    return "";
  }
}

function uniqueLower(values) {
  return [...new Set((values || []).map(value => String(value || "").trim().toLowerCase()).filter(Boolean))];
}

function activeAccountIssue(snapshot, email) {
  const chips = uniqueLower(snapshot.accounts);
  if (chips.length > 0) {
    if (chips.length > 1) return "multiple_active_accounts";
    return chips[0] === email ? null : "wrong_active_account";
  }
  const standalone = uniqueLower(
    String(snapshot.text || "").split(/\r?\n/).map(line => line.trim()).filter(line => STANDALONE_EMAIL_RE.test(line)),
  );
  if (standalone.length > 0) {
    if (standalone.length > 1) return "multiple_active_accounts";
    return standalone[0] === email ? null : "wrong_active_account";
  }
  const bodyEmails = uniqueLower(String(snapshot.text || "").match(EMAIL_RE) || []);
  if (bodyEmails.length === 0) return "missing_active_account";
  return bodyEmails.every(value => value === email) ? null : "wrong_active_account";
}

function validateRequest(request) {
  const url = new URL(request.url);
  const scopes = url.searchParams.get("scope")?.split(/\s+/).sort();
  if (url.origin !== "https://accounts.google.com" || url.pathname !== "/o/oauth2/auth" ||
      url.searchParams.get("client_id") !== request.clientId ||
      url.searchParams.get("login_hint")?.toLowerCase() !== request.email.toLowerCase() ||
      url.searchParams.get("redirect_uri") !== CALLBACK ||
      !url.searchParams.get("state") ||
      JSON.stringify(scopes) !== JSON.stringify([...GMAIL_SCOPES].sort())) {
    throw new Error("Unexpected msgvault OAuth client, account, scope, or callback.");
  }
  return url.searchParams.get("state");
}

function consentAction(snapshot, request) {
  const url = new URL(snapshot.url);
  const urlPath = `${url.origin}${url.pathname}`;
  const human = reason => ({ kind: "human", reason, urlPath });
  if (url.origin !== "https://accounts.google.com") return human("unexpected_origin");
  const client = url.searchParams.get("client_id");
  if (client && client !== request.clientId) return human("client_id_mismatch");
  const scopes = url.searchParams.get("scope");
  if (scopes && scopes.split(/\s+/).some(scope => !GMAIL_SCOPES.includes(scope))) return human("unexpected_scope");
  if (/password|verification|2-step|verify it.s you|captcha|couldn.t sign you in/i.test(snapshot.text) ||
      /challenge|\/signin\/(?:v2\/)?identifier|\/v3\/signin\/identifier/.test(url.pathname)) {
    return human("google_sign_in_required");
  }
  if (url.pathname === "/signin/oauth/warning" && /Google hasn.t verified this app/.test(snapshot.text) &&
      snapshot.text.includes("You’ve been given access to an app that’s currently being tested.") &&
      snapshot.buttons.includes("Back to safety") && snapshot.buttons.includes("Continue")) {
    return { kind: "button", name: "Continue" };
  }
  const email = request.email.toLowerCase();
  const account = (snapshot.accounts || []).find(value => String(value || "").toLowerCase() === email);
  if (/Choose an account/i.test(snapshot.text)) {
    return account ? { kind: "account", email: account } : human("account_not_in_chooser");
  }
  const accountIssue = activeAccountIssue(snapshot, email);
  if (accountIssue) return human(accountIssue);
  if (!snapshot.text.includes(request.clientName)) return human("missing_client_name");
  if (/Google hasn.t verified this app/i.test(snapshot.text)) {
    if (snapshot.buttons.includes("Advanced")) return { kind: "button", name: "Advanced" };
    const name = `Go to ${request.clientName} (unsafe)`;
    if (snapshot.buttons.includes(name)) return { kind: "button", name };
    return human("unverified_app_prompt");
  }
  if (snapshot.checkboxes.some(box => !PERMISSIONS.some(pattern => pattern.test(box.name)) &&
      !/^Select all$/i.test(box.name))) return human("unexpected_permission_checkbox");
  const unchecked = snapshot.checkboxes.find(box => !box.checked && PERMISSIONS.some(pattern => pattern.test(box.name)));
  if (unchecked) return { kind: "checkbox", name: unchecked.name, ...(unchecked.index === undefined ? {} : { index: unchecked.index }) };
  const existingAccess = url.pathname === "/signin/oauth/v3/consent" && snapshot.checkboxes.length === 0 &&
    snapshot.text.includes(`${request.clientName} already has some access`) &&
    snapshot.text.includes(`See the 2 services that ${request.clientName} has some access to.`);
  if (/wants access to your Google Account/i.test(snapshot.text) &&
      !existingAccess &&
      !snapshot.checkboxes.some(box => PERMISSIONS.some(pattern => pattern.test(box.name))) &&
      !PERMISSIONS.some(pattern => snapshot.text.split("\n").some(line => pattern.test(line.trim())))) {
    return human("missing_known_permissions");
  }
  if (/Sign in to|wants access to your Google Account|already has some access/i.test(snapshot.text)) {
    const name = snapshot.buttons.find(value => /^(Continue|Allow)$/i.test(value));
    if (name) return { kind: "button", name };
  }
  return human("unrecognized_consent_page");
}

async function snapshot(page) {
  return page.evaluate(({ checkboxSelector, accountSelector }) => {
    const visible = element => element.getClientRects().length > 0;
    const clean = text => (text || "").replace(/\s+/g, " ").trim();
    // A box on the consent page is named through aria-labelledby, not aria-label or a <label>.
    const labelledBy = element => clean((element.getAttribute("aria-labelledby") || "").split(/\s+/).filter(Boolean)
      .map(id => document.getElementById(id)?.innerText || "").join(" "));
    const name = element => element.getAttribute("aria-label") || labelledBy(element) || element.innerText || "";
    return {
      url: location.href,
      text: document.body.innerText,
      accounts: [...document.querySelectorAll(accountSelector)].filter(visible)
        .map(element => element.getAttribute("data-identifier") || element.getAttribute("data-email") ||
          element.getAttribute("data-profile-identifier"))
        .filter(Boolean),
      buttons: [...document.querySelectorAll("button, a, [role=button]")].filter(visible).map(name),
      checkboxes: [...document.querySelectorAll(checkboxSelector)].map((element, index) => ({ element, index }))
        .filter(({ element }) => visible(element))
        .map(({ element, index }) => ({ name: clean(name(element) || element.labels?.[0]?.innerText), index,
          checked: element.checked || element.getAttribute("aria-checked") === "true" })),
    };
  }, { checkboxSelector: CHECKBOXES, accountSelector: ACCOUNT_SELECTOR });
}

async function authorize(request, { launchChrome, progress, focusBrowser, returnFocus }) {
  const state = validateRequest(request);
  const deadline = Date.now() + request.timeoutSeconds * 1000;
  let context = null;
  let page = null;
  let human = false;
  const open = () => page.goto(request.url, { waitUntil: "domcontentloaded", timeout: 30000 }).catch(() => {});
  const done = url => {
    const current = new URL(url);
    return current.origin + current.pathname === CALLBACK;
  };
  const openVisible = async () => {
    progress("sign_in");
    if (context) await context.close().catch(() => {});
    context = await launchChrome(request.profileDir, false);
    page = context.pages()[0] || await context.newPage();
    human = true;
    await open();
    await page.bringToFront().catch(() => {});
    if (focusBrowser) focusBrowser(request.profileDir);
  };
  try {
    try {
      context = await launchChrome(request.profileDir, true);
      page = context.pages()[0] || await context.newPage();
      await open();
    } catch (headlessError) {
      if (request.nonInteractive) throw headlessError;
      await openVisible();
    }
    for (;;) {
      // Once the window is the person's, nothing is clicked for them: the wait is for the
      // callback, measured (page_wait.js): the page settled, the network alive, the person
      // still there.
      const wait = await waitUntil(page, { done, human, deadlineMs: deadline - Date.now() });
      if (wait.status === "ok") {
        const current = new URL(page.url());
        const text = await page.locator("body").innerText();
        return current.searchParams.get("state") === state && current.searchParams.has("code") &&
          /Authorization successful!/.test(text)
          ? { status: "ok" } : { status: "error", message: "msgvault rejected the OAuth callback." };
      }
      if (wait.status !== "act") {
        if (!human && !request.nonInteractive) {
          await openVisible();
          continue;
        }
        const urlPath = sanitizeUrlPath(page.url());
        return { ...wait, ...(urlPath ? { url_path: urlPath } : {}) };
      }
      // The page settled and is the script's: read it once, click once, measure again. A read
      // that throws means Google moved on between the settle and the read (a redirect after load).
      let action;
      try {
        action = consentAction(await snapshot(page), request);
      } catch (_) {
        continue;
      }
      if (action.kind === "human") {
        if (request.nonInteractive) {
          const reason = action.reason || "human_action_required";
          const urlPath = action.urlPath || sanitizeUrlPath(page.url());
          const where = urlPath ? ` at ${urlPath}` : "";
          return {
            status: "needs_user_action",
            reason,
            url_path: urlPath,
            message: `Google sign-in is needed to reconnect this mailbox (${reason}${where}).`,
          };
        }
        await openVisible();
        continue;
      }
      try {
        if (action.kind === "account") {
          await page.locator(
            `[data-identifier=${JSON.stringify(action.email)}], ` +
            `[data-email=${JSON.stringify(action.email)}], ` +
            `[data-profile-identifier=${JSON.stringify(action.email)}]`,
          ).first().click({ timeout: 2500 });
        } else if (action.kind === "checkbox") {
          // The box the snapshot read, by its place on the page: its name is not always an accessible name.
          await (action.index === undefined ? page.getByRole("checkbox", { name: action.name, exact: true })
            : page.locator(CHECKBOXES).nth(action.index)).check({ timeout: 2500 });
        } else {
          await page.getByRole("button", { name: action.name, exact: true }).or(
            page.getByRole("link", { name: action.name, exact: true })).first().click({ timeout: 2500 });
        }
      } catch (_) {
        // The element moved or the page changed under the click: look again.
      }
    }
  } catch (error) {
    return { status: "needs_user_action",
      message: `Google authorization could not finish (${error && error.message ? error.message.split("\n")[0] : error}). Retry and complete sign-in in Chrome.` };
  } finally {
    if (context) await context.close().catch(() => {});
    if (human) returnFocus();
  }
}

module.exports = { GMAIL_SCOPES, authorize, consentAction, sanitizeUrlPath, snapshot, validateRequest };
