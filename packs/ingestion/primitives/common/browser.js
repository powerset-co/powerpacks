/* The one place the Chrome automation scripts pick a browser and act like it.
 *
 * Picks Powerpacks' own Chromium (oauth_browser.py ensure_chromium downloads it into
 * POWERPACKS_BROWSERS_DIR, default ~/.powerpacks/browsers), else Chrome, Brave, Edge, Arc.
 * A saved profile last written by a newer Chrome than that Chromium opens in the installed
 * browser instead: Chrome refuses a profile from a newer version.
 * A profile copied from the user's Chrome (chrome_profiles.py) opens in the installed browser
 * with the real Keychain, the only way its cookies and passwords decrypt.
 * The user agent matches the installed major
 * version so it agrees with the Sec-CH-UA hints the browser sends. After a login
 * window closes, returnFocus brings back the app that started the session:
 * macOS gives every process that app's bundle id in __CFBundleIdentifier
 * (Terminal, Ghostty, the Claude or Codex desktop app).
 *
 * Changelog:
 * 2026-10-30: Profiles copied from the user's Chrome.
 * 2026-10-27: Powerpacks' own Chromium first; the installed browsers are the fallback, and
 *   the browser for a profile made by a newer Chrome.
 * 2026-10-09: Share browser discovery with desktop preflight; include cached Chromium.
 * Created: 2026-10-03
 */
const fs = require("fs");
const os = require("os");
const path = require("path");
const { execFileSync } = require("child_process");

const BROWSER_APPS = [
  "Google Chrome", "Brave Browser", "Microsoft Edge", "Arc",
];
const FALLBACK_MAJOR = 149;

// Playwright's Chromium, newest revision first, in the layouts its versions have used.
function ownChromium() {
  const folder = process.env.POWERPACKS_BROWSERS_DIR || path.join(os.homedir(), ".powerpacks/browsers");
  if (!fs.existsSync(folder)) return null;
  const revisions = fs.readdirSync(folder).filter(name => /^chromium-\d+$/.test(name))
    .sort((a, b) => Number(b.split("-")[1]) - Number(a.split("-")[1]));
  for (const revision of revisions) {
    for (const suffix of [
      "chrome-mac-arm64/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing",
      "chrome-mac-x64/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing",
      "chrome-mac/Chromium.app/Contents/MacOS/Chromium",
    ]) {
      const executable = path.join(folder, revision, suffix);
      if (fs.existsSync(executable)) return { name: "Chromium", path: executable };
    }
  }
  return null;
}

function installedBrowser() {
  for (const name of BROWSER_APPS) {
    const executable = `/Applications/${name}.app/Contents/MacOS/${name}`;
    if (fs.existsSync(executable)) return { name, path: executable };
  }
  return null;
}

const majorOf = version => Number(/^(\d+)\./.exec(version || "")?.[1] || 0);

// The newest Chrome that wrote the profile; 0 for a profile not made yet.
function profileMajor(profileDir) {
  const preferences = profileDir && path.join(profileDir, "Default/Preferences");
  if (!preferences || !fs.existsSync(preferences)) return 0;
  const saved = JSON.parse(fs.readFileSync(preferences, "utf8"));
  return Math.max(majorOf(saved.profile?.created_by_version), majorOf(saved.extensions?.last_chrome_version));
}

// The app's Info.plist beside .../Contents/MacOS/<binary> names its version.
function chromiumMajor(executable) {
  const plist = fs.readFileSync(path.join(path.dirname(executable), "../Info.plist"), "utf8");
  return majorOf(/<key>CFBundleShortVersionString<\/key>\s*<string>([^<]+)<\/string>/.exec(plist)?.[1]);
}

const copiedFromChrome = profileDir => Boolean(profileDir) && fs.existsSync(path.join(profileDir, "chrome-profile.json"));

// The browser for `profileDir`: our Chromium, unless the profile is a copy from Chrome or a newer
// installed Chrome wrote it.
function whichBrowser(profileDir) {
  const own = ownChromium();
  const installed = installedBrowser();
  if (copiedFromChrome(profileDir)) return installed;
  if (own && installed && profileMajor(profileDir) > chromiumMajor(own.path)) return installed;
  return own || installed;
}

// Spread into launchPersistentContext options.
function browserTarget(profileDir) {
  const browser = whichBrowser(profileDir);
  if (browser) return { executablePath: browser.path };
  throw new Error("Powerpacks could not download its browser. Install Chrome, Brave, Microsoft Edge, or Arc to continue.");
}

// Spread into launchPersistentContext options, after browserTarget.
function ignoredArgs(profileDir) {
  const keychain = copiedFromChrome(profileDir) ? ["--use-mock-keychain", "--password-store=basic"] : [];
  return { ignoreDefaultArgs: ["--enable-automation", ...keychain] };
}

function desktopUserAgent(profileDir) {
  let major = FALLBACK_MAJOR;
  try {
    const binary = browserTarget(profileDir).executablePath;
    const match = /(\d+)\.\d+\.\d+/.exec(execFileSync(binary, ["--version"], { encoding: "utf8", timeout: 5000 }));
    if (match) major = Number(match[1]);
  } catch (_) {
    // keep the fallback major
  }
  return `Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/${major}.0.0.0 Safari/537.36`;
}

function focusBrowser(profileDir) {
  if (process.platform !== "darwin") return;
  try {
    const binary = whichBrowser(profileDir)?.path || "";
    const idx = binary.indexOf(".app/");
    if (idx === -1) return;
    execFileSync("open", ["-a", binary.slice(0, idx + 4)], { timeout: 5000 });
  } catch (_) {
    // focus is a nicety; the browser window is already open
  }
}

function returnFocus() {
  const bundle = process.env.__CFBundleIdentifier;
  if (!bundle) return;
  try {
    execFileSync("open", ["-b", bundle], { timeout: 5000 });
  } catch (_) {
    // focus is a nicety; the login already succeeded
  }
}

module.exports = { browserTarget, desktopUserAgent, focusBrowser, ignoredArgs, returnFocus, whichBrowser };

if (require.main === module && process.argv[2] === "--which") {
  console.log(JSON.stringify(whichBrowser()));
}
