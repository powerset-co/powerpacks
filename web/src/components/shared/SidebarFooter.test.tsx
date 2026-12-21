import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react"
import { MemoryRouter, Route, Routes } from "react-router-dom"
import { afterEach, beforeEach, expect, it, vi } from "vitest"

import { must } from "@/lib/must"
import { writeStored } from "@/lib/storage"

import { SidebarFooter } from "./SidebarFooter"

const auth = vi.hoisted(() => ({ fetchAccount: vi.fn(), signIn: vi.fn(), sendAppFeedback: vi.fn() }))
const accountsApi = vi.hoisted(() => ({ fetchAccounts: vi.fn() }))
vi.mock("@/lib/api/account", () => ({ ...auth, ACCOUNT_KEY: ["account"] }))
vi.mock("@/lib/api/accounts", () => accountsApi)
vi.mock("@/lib/api/feedback", () => ({ signIn: auth.signIn, sendAppFeedback: auth.sendAppFeedback }))
const desktop = vi.hoisted(() => ({ invoke: vi.fn(), listen: vi.fn() }))
vi.mock("@/lib/desktop", () => ({ isDesktop: () => true, invoke: desktop.invoke, listen: desktop.listen }))
vi.mock("@/lib/api/relay", () => ({ connectRelay: vi.fn() }))
vi.mock("./RelayDot", () => ({ RelayDot: () => null }))
const setup = vi.hoisted(() => ({ done: false }))
vi.mock("@/hooks/useSetupDone", () => ({ useSetupDone: () => setup.done }))
const install = vi.hoisted(() => ({ fetchInstall: vi.fn(), installAction: vi.fn() }))
vi.mock("@/lib/api/install", () => install)

const SIGNED_IN = { signed_in: true, email: "casey@example.com", name: "Casey", picture: null }

function mount(rail = false) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={["/agent"]}>
        <Routes>
          <Route path="/settings" element={<p>Settings page</p>} />
          <Route path="/hillclimb" element={<p>Hill climb page</p>} />
          <Route path="*" element={null} />
        </Routes>
        <SidebarFooter rail={rail} />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}
// A finished run whose import pane was dismissed, so the sources prompt has the spot.
const FINISHED = {
  status: "completed",
  step: "ready",
  message: "Search is ready",
  updated_at: "2026-10-30T07:37:30Z",
  steps: {},
  retry_command: "bin/onboard",
}
function dismissImport() {
  writeStored("local", "import-pane-dismissed", FINISHED.updated_at)
}

beforeEach(() => {
  desktop.invoke.mockResolvedValue({ current: "3.27.0", latest: "3.27.0", available: false })
  setup.done = false
  install.fetchInstall.mockResolvedValue(FINISHED)
  accountsApi.fetchAccounts.mockResolvedValue({ accounts: [], jobs: {}, scheduled: null })
})
afterEach(() => {
  cleanup()
  vi.resetAllMocks()
  localStorage.clear()
})

/** The app with 3.28.0 out: update_install waits until the test settles it, and the download's
 *  progress events go to `progress`. */
function appWithUpdate() {
  let report: (payload: unknown) => void = () => undefined
  let done: () => void = () => undefined
  let fail: (error: string) => void = () => undefined
  desktop.listen.mockImplementation((event: string, handler: (payload: unknown) => void) => {
    if (event === "update:progress") report = handler
    return () => undefined
  })
  desktop.invoke.mockImplementation((command: string) => {
    if (command === "update_check") {
      return Promise.resolve({ current: "3.27.0", latest: "3.28.0", available: true })
    }
    if (command === "update_install") {
      return new Promise<void>((resolve, reject) => {
        done = () => resolve()
        fail = reject
      })
    }
    return Promise.resolve(null)
  })
  return {
    progress: (downloaded: number, total: number | null) => act(() => report({ downloaded, total })),
    done: () => act(() => done()),
    fail: (error: string) => act(() => fail(error)),
  }
}

function invoked(command: string): number {
  return desktop.invoke.mock.calls.filter(([name]) => name === command).length
}

it("reports the real native login failure", async () => {
  auth.fetchAccount.mockResolvedValue({ signed_in: false, email: null, name: null, picture: null })
  auth.signIn.mockRejectedValue(new Error("Sign-in did not complete. Try again."))
  mount()
  fireEvent.click(await screen.findByRole("button", { name: "Sign in" }))
  expect(await screen.findByRole("alert")).toHaveProperty(
    "textContent",
    "Sign-in did not complete. Try again.",
  )
  expect(auth.signIn).toHaveBeenCalledOnce()
})

it.each([false, true])("keeps reauthentication reachable with stored identity, rail=%s", async (rail) => {
  auth.fetchAccount.mockResolvedValue({
    signed_in: true,
    email: "casey@example.com",
    name: "Casey",
    picture: null,
  })
  auth.signIn.mockResolvedValue(undefined)
  mount(rail)
  fireEvent.click(await screen.findByRole("button", { name: "Account" }))
  fireEvent.click(await screen.findByRole("menuitem", { name: "Switch Accounts" }))
  await waitFor(() => expect(auth.signIn).toHaveBeenCalledOnce())
  expect(screen.queryByRole("menu")).toBeNull()
})

it("opens Settings and sends feedback about the app from the account menu", async () => {
  auth.fetchAccount.mockResolvedValue({
    signed_in: true,
    email: "casey@example.com",
    name: "Casey",
    picture: null,
  })
  auth.sendAppFeedback.mockResolvedValue(undefined)
  mount()
  fireEvent.click(await screen.findByRole("button", { name: "Account" }))
  fireEvent.click(screen.getByRole("menuitem", { name: "Send feedback" }))
  fireEvent.change(await screen.findByRole("textbox"), { target: { value: "The picker is slow." } })
  fireEvent.click(screen.getByRole("button", { name: "Send" }))
  expect(await screen.findByText("Sent. Thank you.")).toBeTruthy()
  expect(auth.sendAppFeedback).toHaveBeenCalledWith("The picker is slow.", "/agent")
  fireEvent.click(screen.getByRole("button", { name: "Done" }))
  fireEvent.click(screen.getByRole("button", { name: "Account" }))
  fireEvent.click(screen.getByRole("menuitem", { name: "Settings" }))
  expect(await screen.findByText("Settings page")).toBeTruthy()
})

it("shows who is signed in by picture, name and email", async () => {
  auth.fetchAccount.mockResolvedValue({
    signed_in: true,
    email: "casey@example.com",
    name: "Casey Bravo",
    picture: "https://pictures.example.test/casey.jpg",
  })
  mount()
  expect(await screen.findByText("Casey Bravo")).toBeTruthy()
  expect(screen.getByText("casey@example.com")).toBeTruthy()
  const picture = must(document.querySelector("img"), "the picture")
  expect(picture.getAttribute("src")).toBe("https://pictures.example.test/casey.jpg")
  fireEvent.error(picture)
  expect(document.querySelector("img")).toBeNull()
  expect(screen.getByText("CB")).toBeTruthy()
})

it("keeps the version out of the account menu", async () => {
  mount()
  fireEvent.click(await screen.findByRole("button", { name: "Account" }))
  expect(screen.queryByTitle("Powerpacks version")).toBeNull()
})

it("names a login that stored no name by its email", async () => {
  auth.fetchAccount.mockResolvedValue({
    signed_in: true,
    email: "casey@example.com",
    name: null,
    picture: null,
  })
  mount()
  expect(await screen.findByText("casey@example.com")).toBeTruthy()
  expect(document.querySelector("img")).toBeNull()
})

it("installs the update with a progress bar, then restarts into it", async () => {
  auth.fetchAccount.mockResolvedValue(SIGNED_IN)
  const app = appWithUpdate()
  mount()
  expect(await screen.findByText("v3.28.0 · from v3.27.0")).toBeTruthy()
  fireEvent.click(screen.getByRole("button", { name: "Install update" }))
  await waitFor(() => expect(invoked("update_install")).toBe(1))
  expect(screen.getByText("Downloading…")).toBeTruthy()
  expect(screen.queryByRole("button", { name: "Dismiss this update" })).toBeNull()

  const bar = screen.getByRole("progressbar", { name: "Downloading the update" })
  app.progress(42, 100)
  expect(screen.getByText("Downloading… 42%")).toBeTruthy()
  expect(bar.getAttribute("aria-valuenow")).toBe("42")
  app.progress(100, 100)
  expect(screen.getByText("Installing…")).toBeTruthy()
  expect(bar.getAttribute("aria-valuenow")).toBe("100")

  app.done()
  expect(localStorage.getItem("update.checked")).toBeNull()
  fireEvent.click(await screen.findByRole("button", { name: "Restart now" }))
  expect(invoked("update_restart")).toBe(1)
  expect(localStorage.getItem("update.checked")).toBeNull()
})

it("says Downloading without a share while the download's size is unknown", async () => {
  auth.fetchAccount.mockResolvedValue(SIGNED_IN)
  const app = appWithUpdate()
  mount()
  fireEvent.click(await screen.findByRole("button", { name: "Install update" }))
  await waitFor(() => expect(invoked("update_install")).toBe(1))
  app.progress(5_000, null)
  expect(await screen.findByText("Downloading…")).toBeTruthy()
  expect(screen.getByRole("progressbar").getAttribute("aria-valuenow")).toBeNull()
})

it("shows why an install failed and offers Install update again", async () => {
  auth.fetchAccount.mockResolvedValue(SIGNED_IN)
  const app = appWithUpdate()
  mount()
  fireEvent.click(await screen.findByRole("button", { name: "Install update" }))
  await waitFor(() => expect(invoked("update_install")).toBe(1))
  app.progress(10, 100)
  app.fail("The signature does not match.")
  expect((await screen.findByRole("alert")).textContent).toBe("The signature does not match.")
  expect(screen.queryByRole("progressbar")).toBeNull()

  fireEvent.click(screen.getByRole("button", { name: "Install update" }))
  await waitFor(() => expect(invoked("update_install")).toBe(2))
  expect(screen.getByText("Downloading…")).toBeTruthy()
  expect(screen.queryByRole("alert")).toBeNull()
})

it("Later closes the pane; the new version waits for the next launch", async () => {
  auth.fetchAccount.mockResolvedValue(SIGNED_IN)
  const app = appWithUpdate()
  mount()
  fireEvent.click(await screen.findByRole("button", { name: "Install update" }))
  await waitFor(() => expect(invoked("update_install")).toBe(1))
  app.done()
  fireEvent.click(await screen.findByRole("button", { name: "Later" }))
  expect(screen.queryByText("Update available")).toBeNull()
  expect(invoked("update_restart")).toBe(0)
})

it("installs from the rail's icon, its tip following along, and restarts on the next click", async () => {
  auth.fetchAccount.mockResolvedValue(SIGNED_IN)
  const app = appWithUpdate()
  mount(true)
  const icon = await screen.findByRole("button", { name: "Update available · v3.28.0. Install update" })
  const tip = () => within(icon).getByRole("tooltip").textContent
  fireEvent.click(icon)
  await waitFor(() => expect(invoked("update_install")).toBe(1))
  app.progress(42, 100)
  expect(tip()).toBe("Downloading… 42%")
  fireEvent.click(icon)
  await new Promise((resolve) => setTimeout(resolve, 0))
  expect(invoked("update_install")).toBe(1)

  app.done()
  await waitFor(() => expect(tip()).toBe("Restart to update"))
  expect(icon.getAttribute("aria-label")).toBe("Restart to update")
  fireEvent.click(icon)
  expect(invoked("update_restart")).toBe(1)
  expect(localStorage.getItem("update.checked")).toBeNull()
})

it("ignores an old saved check and checks the installed version on launch", async () => {
  auth.fetchAccount.mockResolvedValue(SIGNED_IN)
  localStorage.setItem(
    "update.checked",
    JSON.stringify({ at: Date.now(), update: { current: "3.26.0", latest: "3.27.0", available: true } }),
  )
  localStorage.setItem("update.dismissed", JSON.stringify("3.26.0"))
  mount()
  await waitFor(() => expect(invoked("update_check")).toBe(1))
  expect(screen.queryByText("Update available")).toBeNull()
  expect(localStorage.getItem("update.dismissed")).toBe(JSON.stringify("3.26.0"))
  cleanup()
  mount()
  await waitFor(() => expect(invoked("update_check")).toBe(2))
})

it("prompts for more sources once setup is done with LinkedIn alone, and opens the Sources screen", async () => {
  setup.done = true
  dismissImport()
  auth.fetchAccount.mockResolvedValue(SIGNED_IN)
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={["/agent"]}>
        <Routes>
          <Route path="/accounts" element={<p>Sources screen</p>} />
          <Route path="*" element={null} />
        </Routes>
        <SidebarFooter rail={false} />
      </MemoryRouter>
    </QueryClientProvider>,
  )
  fireEvent.click(await screen.findByRole("button", { name: "Add sources" }))
  await screen.findByText("Sources screen")
})

it("the prompt dismisses for good on this machine, and never shows once a message import ran", async () => {
  setup.done = true
  dismissImport()
  auth.fetchAccount.mockResolvedValue(SIGNED_IN)
  mount()
  fireEvent.click(await screen.findByRole("button", { name: "Dismiss this prompt" }))
  expect(screen.queryByText("Add more sources")).toBeNull()
  cleanup()
  mount()
  await waitFor(() => expect(auth.fetchAccount).toHaveBeenCalled())
  expect(screen.queryByText("Add more sources")).toBeNull()
  localStorage.clear()
  dismissImport()
  cleanup()
  install.fetchInstall.mockResolvedValue({ ...FINISHED, steps: { gmail_import: { status: "completed" } } })
  mount()
  await waitFor(() => expect(install.fetchInstall).toHaveBeenCalled())
  expect(screen.queryByText("Add more sources")).toBeNull()
})

it("shows the running import instead of the sources prompt, never both", async () => {
  setup.done = true
  auth.fetchAccount.mockResolvedValue(SIGNED_IN)
  install.fetchInstall.mockResolvedValue({ ...FINISHED, status: "running", step: "gmail_sync" })
  mount()
  expect(await screen.findByText("Importing")).toBeTruthy()
  expect(screen.queryByText("Add more sources")).toBeNull()
})

it("Cancel asks first, then stops the running import", async () => {
  setup.done = true
  auth.fetchAccount.mockResolvedValue(SIGNED_IN)
  install.fetchInstall.mockResolvedValue({ ...FINISHED, status: "running", step: "deep_context" })
  install.installAction.mockResolvedValue(undefined)
  const confirm = vi.spyOn(window, "confirm").mockReturnValue(false)
  mount()
  fireEvent.click(await screen.findByRole("button", { name: "Cancel" }))
  expect(install.installAction).not.toHaveBeenCalled()
  confirm.mockReturnValue(true)
  fireEvent.click(screen.getByRole("button", { name: "Cancel" }))
  await waitFor(() => expect(install.installAction).toHaveBeenCalledWith("cancel"))
  confirm.mockRestore()
})

it("leaves a refresh to Scheduled tasks: no import notice when it stops", async () => {
  setup.done = true
  auth.fetchAccount.mockResolvedValue(SIGNED_IN)
  install.fetchInstall.mockResolvedValue({
    ...FINISHED,
    status: "failed",
    step: "deep_context",
    plan: ["sources", "gmail_sync", "gmail_import", "deep_context", "ready"],
    retry_command: "bin/onboard --source gmail --refresh",
  })
  mount()
  await waitFor(() => expect(install.fetchInstall).toHaveBeenCalled())
  await new Promise((resolve) => setTimeout(resolve, 50))
  expect(screen.queryByText("Import stopped")).toBeNull()
  expect(screen.queryByText("Add more sources")).toBeNull()
})

it("never flashes Add more sources during a refresh at sources.selected (status completed) when steps are wiped", async () => {
  setup.done = true
  auth.fetchAccount.mockResolvedValue(SIGNED_IN)
  install.fetchInstall.mockResolvedValue({
    ...FINISHED,
    status: "completed",
    step: "sources",
    event: "sources.selected",
    steps: { sources: { status: "completed" } },
    plan: ["sources", "linkedin", "ready"],
    retry_command: "bin/onboard --source linkedin --refresh",
  })
  mount()
  await waitFor(() => expect(install.fetchInstall).toHaveBeenCalled())
  await waitFor(() => expect(accountsApi.fetchAccounts).toHaveBeenCalled())
  expect(screen.queryByText("Add more sources")).toBeNull()
})

it("hides Add more sources when any message source is linked (including not-yet-imported iMessage or WhatsApp), but shows for LinkedIn-only with unconnected iMessage", async () => {
  setup.done = true
  dismissImport()
  auth.fetchAccount.mockResolvedValue(SIGNED_IN)

  // Linked-but-not-imported iMessage (Full Disk Access granted, _import_health(None) -> health "off")
  accountsApi.fetchAccounts.mockResolvedValue({
    accounts: [
      {
        source: "imessage",
        name: "iMessage",
        health: "off",
        note: "Not imported yet",
        messages: 42,
        contacts: 0,
        latest_message_at: "2026-10-30T00:00:00Z",
        last_sync_at: null,
      },
    ],
    jobs: {},
    scheduled: null,
  })
  mount()
  await waitFor(() => expect(accountsApi.fetchAccounts).toHaveBeenCalled())
  expect(screen.queryByText("Add more sources")).toBeNull()

  // Linked-but-not-imported WhatsApp (wacli.db present, _import_health(None) -> health "off", 0 contacts)
  cleanup()
  accountsApi.fetchAccounts.mockResolvedValue({
    accounts: [
      {
        source: "whatsapp",
        name: "WhatsApp",
        health: "off",
        note: "Not imported yet",
        messages: 0,
        contacts: 0,
        latest_message_at: null,
        last_sync_at: null,
      },
    ],
    jobs: {},
    scheduled: null,
  })
  mount()
  await waitFor(() => expect(accountsApi.fetchAccounts).toHaveBeenCalled())
  expect(screen.queryByText("Add more sources")).toBeNull()

  // Linked Gmail
  cleanup()
  accountsApi.fetchAccounts.mockResolvedValue({
    accounts: [
      {
        source: "gmail",
        name: "casey@example.com",
        health: "ok",
        note: "Up to date",
        messages: 500,
        contacts: 80,
        latest_message_at: "2026-10-30T00:00:00Z",
        last_sync_at: "2026-10-30T00:00:00Z",
      },
    ],
    jobs: {},
    scheduled: null,
  })
  mount()
  await waitFor(() => expect(accountsApi.fetchAccounts).toHaveBeenCalled())
  expect(screen.queryByText("Add more sources")).toBeNull()

  // LinkedIn-only with unconnected Gmail and unconnected iMessage (no Full Disk Access)
  cleanup()
  accountsApi.fetchAccounts.mockResolvedValue({
    accounts: [
      {
        source: "gmail",
        name: "Gmail",
        health: "off",
        note: "Not connected",
        messages: 0,
        contacts: 0,
        latest_message_at: null,
        last_sync_at: null,
      },
      {
        source: "whatsapp",
        name: "WhatsApp",
        health: "off",
        note: "Not connected",
        messages: 0,
        contacts: 0,
        latest_message_at: null,
        last_sync_at: null,
      },
      {
        source: "imessage",
        name: "iMessage",
        health: "error",
        note: "Needs Full Disk Access.",
        messages: 0,
        contacts: 0,
        latest_message_at: null,
        last_sync_at: null,
      },
    ],
    jobs: {},
    scheduled: null,
  })
  mount()
  expect(await screen.findByText("Add more sources")).toBeTruthy()
})

it("shows Hill climb in the profile dropdown ONLY for arthur@powerset.co and navigates to /hillclimb", async () => {
  auth.fetchAccount.mockResolvedValue({
    signed_in: true,
    email: "teammate@powerset.co",
    name: "Teammate",
    picture: null,
  })
  mount()
  fireEvent.click(await screen.findByRole("button", { name: "Account" }))
  expect(screen.queryByRole("menuitem", { name: "Hill climb" })).toBeNull()

  cleanup()
  auth.fetchAccount.mockResolvedValue({
    signed_in: true,
    email: "Arthur@Powerset.co",
    name: "Arthur",
    picture: null,
  })
  mount()
  fireEvent.click(await screen.findByRole("button", { name: "Account" }))
  const item = await screen.findByRole("menuitem", { name: "Hill climb" })
  fireEvent.click(item)
  expect(await screen.findByText("Hill climb page")).toBeTruthy()
  expect(screen.queryByRole("menu")).toBeNull()
})
