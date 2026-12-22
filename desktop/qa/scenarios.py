"""The flows a person clicks through, each a list of checks with a time budget.

Each one is the shape of a bug that passed unit tests and was found by hand in the app: a menu
under the drawer (#963), a rename field that ate keystrokes (#963), a LinkedIn link that did
nothing (#1002), Keep/Skip and delete taking seconds (#901, #902), a set pick that didn't take
(#803). Budgets are for one person's local data on a laptop.
"""

from __future__ import annotations

import json
import time

from app import App, Failed

# Time budgets, ms.
PAGE = 1500  # a page's first rows
CLICK = 300  # the page answers a click (a drawer opens, a menu shows)
WRITE = 800  # a saved change shows

DRAWER = {"css": "[aria-label='Edit decision']"}
ROW = {"css": "[data-viewport] .row .who"}  # a row, clicked on its name as a person does


def people_open(app: App) -> None:
    """People opens with rows, and a row opens its drawer."""
    app.go("/people", {"css": "[data-viewport] .row"}, PAGE)
    if not app.shows(DRAWER):  # the page reopens the last person on a reload
        app.click(ROW)
        app.wait_for(DRAWER, CLICK, "the drawer opens")


def people_menus(app: App) -> None:
    """The drawer's Decision and Relationship menus open above the drawer and take a pick."""
    people_open(app)
    for menu in ("Edit decision", "Edit relationship"):
        app.click({"css": f"[aria-label='{menu}']"})
        app.wait_for({"css": "[role=listbox] [role=option]"}, CLICK, f"{menu} opens its menu")
        app.click({"css": "[role=listbox] [role=option]"})
        app.wait_for("!document.querySelector('[role=listbox]')", WRITE, f"{menu} takes the pick")


def people_keep_skip(app: App) -> None:
    """Keep and Skip on the drawer's bar save fast and leave the drawer on the same person."""
    people_open(app)
    name = app.js("document.querySelector('.name-pencil')?.closest('h2')?.innerText")
    for button, shown in (("Keep", "Keep"), ("Skip", "Skip")):
        app.click({"css": ".action-bar button", "text": button})
        app.wait_for(
            f"document.querySelector(\"[aria-label='Edit decision']\")?.innerText.trim() === {shown!r}",
            WRITE,
            f"{button} shows on the person",
        )
        app.wait_for(
            "[...document.querySelectorAll('.action-bar button')].every((button) => !button.disabled)",
            WRITE,
            f"after {button} the bar takes the next click",
        )
        now = app.js("document.querySelector('.name-pencil')?.closest('h2')?.innerText")
        if now != name:
            raise Failed(f"after {button} the drawer moved from {name!r} to {now!r}")


def people_rename(app: App) -> None:
    """The pencil opens the name field with the name selected; every letter typed then stays
    (the field once re-selected the name on each keystroke, so only the last letter survived)."""
    people_open(app)
    app.click({"text": "Rename", "exact": True})
    app.wait_for({"css": "input.name-edit"}, CLICK, "the name field opens")
    app.type("Jordan Bravo")
    typed = app.value("input.name-edit")
    if typed != "Jordan Bravo":
        raise Failed(f"typed 'Jordan Bravo' over the selected name, the field reads {typed!r}")
    app.key("Escape")
    app.wait_for("!document.querySelector('input.name-edit')", CLICK, "Escape closes the field")


def people_linkedin(app: App) -> None:
    """A LinkedIn link leaves the app for the browser."""
    app.go("/people", {"css": "[data-viewport] .row"}, PAGE)
    rows = app.js("document.querySelectorAll('[data-viewport] .row').length")
    for index in range(min(rows, 20)):
        app.click(ROW, index)
        try:
            app.wait_for({"css": "a[href*='linkedin.com/in']"}, WRITE, "the drawer shows a LinkedIn link", patience=1.5)
            break
        except Failed:
            continue
    else:
        raise Failed("none of the first 20 people has a LinkedIn link")
    app.opened()
    app.click({"css": "a[href*='linkedin.com/in']"})
    opened: list[str] = []
    deadline = time.time() + 1
    while time.time() < deadline and not any("linkedin.com/in" in url for url in opened):
        opened += app.opened()
        time.sleep(0.05)
    if not any("linkedin.com/in" in url for url in opened):
        raise Failed(f"the click opened nothing in the browser (opened: {opened})")


def people_delete(app: App) -> None:
    """Delete asks in the bar, and the person leaves the list fast."""
    people_open(app)
    count = app.js("document.querySelector('[aria-rowcount]').getAttribute('aria-rowcount')")
    app.click({"css": ".action-bar button", "text": "Delete"})
    app.wait_for({"css": ".confirming"}, CLICK, "Delete asks first")
    app.click({"css": ".confirming button"})
    app.wait_for(
        f"document.querySelector('[aria-rowcount]').getAttribute('aria-rowcount') !== {count!r}",
        WRITE,
        "the person leaves the list",
    )


LOADING = "document.querySelectorAll('[data-viewport] .row-loading').length === 0"
ROW_COUNT = "Number(document.querySelector('[aria-rowcount]').getAttribute('aria-rowcount')) - 1"


def people_scroll(app: App) -> None:
    """Scrolling past the first slice fills the rows in fast (the list loads 200 at a time)."""
    app.go("/people", {"css": "[data-viewport] .row"}, PAGE)
    for fraction in (0.5, 1):
        app.mark = app.js("performance.now()")
        app.js(f"(() => {{ const v = document.querySelector('[data-viewport]'); v.scrollTop = v.scrollHeight * {fraction}; return true }})()")
        app.wait_for(f"({LOADING}) && document.querySelectorAll('[data-viewport] .row').length > 0", WRITE,
                     f"the rows {int(fraction * 100)}% down load")


def people_search(app: App) -> None:
    """Typing in the search box narrows the list fast."""
    app.go("/people", {"css": "[data-viewport] .row"}, PAGE)
    total = app.js(ROW_COUNT)
    app.click({"css": "[data-bar] input[type=search]"})
    app.type("aaron")
    app.wait_for(f"({ROW_COUNT}) < {total} && ({LOADING})", WRITE, "the search narrows the list")
    names = app.js("[...document.querySelectorAll('[data-viewport] .row .who')].map((n) => n.innerText.toLowerCase())")
    if not names or not all("aaron" in name for name in names):
        raise Failed(f"rows that don't match 'aaron': {[n for n in names if 'aaron' not in n][:3]}")


def people_tab(app: App) -> None:
    """Picking Skip in the Decision filter shows only skipped people, fast."""
    app.go("/people", {"css": "[data-viewport] .row"}, PAGE)
    app.click({"css": "[data-bar] [aria-label='Decision']"})
    app.wait_for({"css": "[role=listbox] [role=option]"}, CLICK, "the Decision filter opens")
    app.click({"css": "[role=listbox] [role=option]", "text": "Skip"})
    app.wait_for("location.search.includes('tab=no')", CLICK, "the tab changes")
    app.wait_for(f"({LOADING}) && [...document.querySelectorAll('[data-viewport] .row')].every((r) => r.innerText.includes('Skip'))",
                 WRITE, "only skipped people show")


def people_select_all(app: App) -> None:
    """Select-all selects every matching person, not just the loaded rows."""
    app.go("/people", {"css": "[data-viewport] .row"}, PAGE)
    total = app.js(ROW_COUNT)
    app.click({"css": "[data-select-all]"})
    app.wait_for(f"(document.querySelector('[data-action-bar]')?.innerText ?? '').includes('{total:,} selected')",
                 WRITE, f"{total:,} selected")


def people_not_assessed(app: App) -> None:
    """Not assessed counts only people with more than a LinkedIn: an undecided LinkedIn-only
    person counts (and lists) as Keep. They were counted as Not assessed, a count nobody could act on."""
    app.go("/people", {"css": "[data-viewport] .row"}, PAGE)
    count = ("JSON.parse((() => { const r = new XMLHttpRequest(); r.open('GET', '/api/people/page?limit=1&show=linkedin_only&' + %s, false); "
             "r.send(); return r.responseText })()).matching")
    stray = app.js(count % "'tab=unjudged&filter.evidence=No%20relationship%20labels'")
    if stray:
        raise Failed(f"{stray:,} LinkedIn-only people count as Not assessed")
    unjudged = app.js(count % "'tab=unjudged'")
    app.click({"css": "[data-bar] [aria-label='Decision']"})
    app.wait_for({"css": "[role=listbox] [role=option]"}, CLICK, "the Decision filter opens")
    options = app.js("[...document.querySelectorAll('[role=listbox] [role=option]')].map((o) => o.innerText.trim())")
    app.key("Escape")
    shown = next((o for o in options if o.startswith("Not assessed")), "Not assessed · 0")
    if shown != f"Not assessed · {unjudged:,}" and (unjudged or shown != "Not assessed · 0"):
        raise Failed(f"the Decision filter reads {shown!r}, the list has {unjudged:,} not assessed")


def _matching(app: App, query: str) -> int:
    """How many people the page's own list endpoint matches for `query`."""
    return app.js(f"JSON.parse((() => {{ const r = new XMLHttpRequest(); r.open('GET', '/api/people/page?limit=1&{query}', false); "
                  "r.send(); return r.responseText })()).matching")


def people_hide_linkedin(app: App) -> None:
    """The Filters menu's "Hide LinkedIn-only people" does what its box shows: checked, no
    LinkedIn-only person is listed; unchecked, everyone is. It read checked yet hid no one when
    everyone was LinkedIn-only (a network right after its LinkedIn import). Flips both ways."""
    app.go("/people", {"css": "[data-viewport] .row"}, PAGE)
    everyone = _matching(app, "show=linkedin_only")
    linkedin_only = _matching(app, "show=linkedin_only&filter.evidence=No%20relationship%20labels")
    box = "[data-radix-popper-content-wrapper] [role=checkbox]"  # the menu's, not a row's select box
    checked = f"document.querySelector({box!r})?.getAttribute('aria-checked')"
    listed = "(document.querySelector('[aria-rowcount]') ? " + ROW_COUNT + " : 0)"  # the empty page has no table
    for flip in (True, True, False):
        app.click({"css": "[data-filters]"})
        app.wait_for({"css": box}, CLICK, "the Filters menu opens")
        state = app.js(checked)
        want = everyone - linkedin_only if state == "true" else everyone
        app.wait_for(f"({LOADING}) && {listed} === {want}", WRITE,
                     f"with the box {'checked' if state == 'true' else 'unchecked'}, {want:,} of {everyone:,} people list")
        if flip:
            app.click({"css": box})
            app.wait_for(f"{checked} !== {state!r}", CLICK, "the box flips")
        app.key("Escape")
        app.wait_for(f"!document.querySelector({box!r})", CLICK, "the Filters menu closes")


def search_set_picker(app: App) -> None:
    """The chat's Search in picker opens, and a pick shows at once."""
    app.go("/agent", {"text": "Search in"}, PAGE)
    app.click({"text": "Search in"})
    app.wait_for({"css": "[role=listbox] [role=option]"}, CLICK, "the picker opens")
    options = app.js("[...document.querySelectorAll('[role=listbox] [role=option]')].map((o) => o.innerText.trim())")
    current = app.js("document.querySelector('[role=listbox] [aria-selected=true]')?.innerText.trim()")
    pick = next((option for option in options if option != current), None)
    if pick is None:
        raise Failed(f"only one place to search: {options}")
    app.click({"text": pick, "exact": True})
    app.wait_for({"text": pick.split("·")[0].strip()}, CLICK, f"the picker shows {pick!r}")


REFINED = "ML infra engineers · Bay Area"  # the root's quick search, refined twice in its chat
GO_BACK = 15000  # `rerank --use` on the chat: uv starts and copies a saved step; no model turn
REFINE = 120000  # a chat turn that runs `rerank --criteria` (the model picks it, then scores)
TAGS = "[...document.querySelectorAll('[data-step-trail] [data-step-tag]')].map((tag) => tag.innerText.replace('✕', '').trim())"
ROW_IDS = "[...document.querySelectorAll('.result-row')].map((row) => row.dataset.personId + ':' + (row.querySelector('.result-score')?.innerText ?? ''))"


def search_refine(app: App) -> None:
    """A refined search shows its tags; the first tag goes back to the search (the rows and the tags
    change), and a message refines what shows (a new tag, new rows). Needs the root's refined search
    linked to its chat and ChatGPT signed in; the second step spends model tokens."""
    app.go("/agent", {"text": REFINED}, PAGE)
    app.click({"text": REFINED})
    app.wait_for(f"{TAGS}.length >= 2", PAGE, "the refined search shows its tags")
    tags, rows = app.js(TAGS), app.js(ROW_IDS)
    if tags[0] != REFINED:
        raise Failed(f"the first tag is {tags[0]!r}, not the search's title")
    app.click({"css": "[data-step-trail] button[data-step-tag]"})
    app.wait_for(f"{TAGS}.length === 1 && {TAGS}[0] === {json.dumps(REFINED)}", GO_BACK,
                 "going back leaves only the search's tag")
    if app.js(ROW_IDS) == rows:
        raise Failed("went back to the search, but the rows and scores are the same")
    rows = app.js(ROW_IDS)
    app.click({"css": "#agent-message"})
    app.type("prefer people who mentor junior engineers")
    app.click({"css": "[aria-label='Send']"})
    app.wait_for(f"{TAGS}.length === 2 && /mentor/i.test({TAGS}[1])", REFINE, "the refinement adds its tag")
    if app.js(ROW_IDS) == rows:
        raise Failed("the refinement added its tag, but the rows and scores are the same")


PREPARE = 120000  # a chat turn that prepares a search: the model picks the skill, the expander runs
CARD = "section[aria-label='Search filters']"
KEYWORD_REMOVES = f"[...document.querySelectorAll(\"{CARD} button[aria-label^='Remove ']\")].filter((b) => b.closest('div').previousElementSibling?.innerText === 'Role Keywords')"
RUN_DISABLED = "[...document.querySelectorAll('button')].find((b) => b.innerText.trim() === 'Run Search')?.disabled"


def search_no_keywords(app: App) -> None:
    """A search with its role keywords all removed asks for one and won't run (without them the
    run screens everyone the other filters let through, or fails); adding one back runs it.
    Prepares a search in a new chat (a model turn) and never clicks Run Search."""
    app.go("/agent", {"css": "#agent-message"}, PAGE)
    app.click({"css": "[aria-label='New chat']"})
    app.click({"css": "#agent-message"})
    app.type("software engineers in the Bay Area")
    app.click({"css": "[aria-label='Send']"})
    app.wait_for(f"{KEYWORD_REMOVES}.length > 0", PREPARE, "the search card shows its role keywords")
    if app.js(RUN_DISABLED) is not False:
        raise Failed("Run Search is not ready on the prepared search")
    while app.js(f"{KEYWORD_REMOVES}.length") > 0:
        app.js(f"{KEYWORD_REMOVES}[0].click()")
    app.wait_for({"text": "Add a role keyword to run this search."}, CLICK, "the card asks for a role keyword")
    if app.js(RUN_DISABLED) is not True:
        raise Failed("Run Search still runs a search with no role keywords")
    app.click({"css": f"{CARD} button[aria-label='Add Keywords']"})
    app.click({"css": "input[aria-label='Add Keywords']"})
    app.type("software engineer")
    app.key("Enter")
    app.wait_for(f"{RUN_DISABLED} === false", CLICK, "a keyword added back lets the search run")
    if app.shows({"text": "Add a role keyword to run this search."}):
        raise Failed("the warning stays after a keyword was added back")


RUN = 300000  # Run Search on a prepared search: the cloud ranks it, the app downloads and saves it
SAID = "[...document.querySelectorAll('[aria-live=polite] p')].map((p) => p.innerText.trim())"
ASKS = "Search prepared. Execute or modify?"


def search_run_done(app: App) -> None:
    """Run Search runs the prepared search with no agent turn, so the chat said nothing after it:
    the agent's "Search prepared. Execute or modify?" stayed under a finished search and only "Ran
    1 command" followed, with Run Search and Edit Filters still on the card (the run's stderr landed
    after its printed result, so the app did not see the search had run). Now the buttons and the
    question go and the agent replies once
    the search ends (the app tells it; that note never shows). Prepares a search in a new chat (a
    model turn), runs it (a real search) and waits for the reply (a second model turn)."""
    app.go("/agent", {"css": "#agent-message"}, PAGE)
    app.click({"css": "[aria-label='New chat']"})
    app.click({"css": "#agent-message"})
    app.type("software engineers in the Bay Area")
    app.click({"css": "[aria-label='Send']"})
    app.wait_for(f"{RUN_DISABLED} === false && {SAID}.includes({json.dumps(ASKS)})", PREPARE,
                 "the prepared search asks Execute or modify")
    before = json.dumps(app.js(SAID))
    app.js("[...document.querySelectorAll('button')].find((b) => b.innerText.trim() === 'Run Search').click()")
    app.wait_for(f"document.querySelector(\"[aria-label='Send']\") && {SAID}.some((line) => line && line !== 'Working' && !{before}.includes(line))",
                 RUN, "the agent replies once the search has run")
    said = app.js(SAID)
    if ASKS in said:
        raise Failed("the finished search still asks Execute or modify")
    if app.js("[...document.querySelectorAll('button')].some((b) => ['Run Search', 'Edit Filters'].includes(b.innerText.trim()))"):
        raise Failed("the finished search still offers Run Search and Edit Filters")
    if any(line.startswith("Run Search ") for line in said):
        raise Failed("the app's note to the agent shows in the chat")
    app.wait_for({"css": "[aria-label='Search results'] .result-row"}, PAGE, "the results open beside the chat")


FAILED_CARDS = "[...document.querySelectorAll(\"[aria-label='Refinement']\")].filter((card) => card.innerText.includes('Refine failed'))"
RETRIES = f"{FAILED_CARDS}.flatMap((card) => [...card.querySelectorAll('button')].filter((b) => b.innerText.trim() === 'Retry'))"


def search_refine_retry(app: App) -> None:
    """A refinement that fails shows a failed card with Retry, and Retry runs it again (a second
    failed card; the first one's Retry goes). The refine is SQL that returns no person_id: it fails
    before any write and costs no OpenAI tokens. Needs the root's refined search and ChatGPT."""
    app.go("/agent", {"text": REFINED}, PAGE)
    app.click({"text": REFINED})
    run_id = app.js(
        "(() => { const x = new XMLHttpRequest(); x.open('GET', '/searches/api/catalog', false); x.send();"
        f" return JSON.parse(x.responseText).searches.find((card) => card.title === {json.dumps(REFINED)})?.run_id }})()"
    )
    if not run_id:
        raise Failed(f"no saved search titled {REFINED!r}")
    before = app.js(f"{FAILED_CARDS}.length")
    command = ("uv run --env-file .env --project . python packs/search/primitives/search_network_pipeline/"
               f"search_network_pipeline.py rerank --run-dir .powerpacks/search/{run_id} --criteria qa-failure --sql 'SELECT 1'")
    app.click({"css": "#agent-message"})
    app.type(f"Run exactly this command once and nothing else, then stop: {command}")
    app.click({"css": "[aria-label='Send']"})
    app.wait_for(f"{FAILED_CARDS}.length === {before + 1} && {RETRIES}.length >= 1", REFINE, "the failed refine shows Retry")
    app.wait_for(f"{RETRIES}.at(-1)?.disabled === false", REFINE, "Retry waits only for the turn")
    app.js(f"{RETRIES}.at(-1).click()")
    app.wait_for(f"{FAILED_CARDS}.length === {before + 2}", GO_BACK, "Retry runs the refine again")
    app.wait_for(f"{FAILED_CARDS}.at(-2).querySelector('button') === null", CLICK, "the first card's Retry goes")


# The pieces of each search card's header row (the query, "+N filters", the set, the step, the
# chevron) as boxes, and the pairs that overlap.
HEADER_OVERLAPS = """(() => {
  const pairs = [];
  for (const card of document.querySelectorAll("section[aria-label=Search]")) {
    const header = card.firstElementChild;
    const parts = [...header.children]
      .flatMap((el) => (el.tagName === "DIV" ? [...el.children] : [el]))
      .filter((el) => el.getClientRects().length);
    const boxes = parts.map((el) => [el.innerText.trim() || el.getAttribute("aria-label"), el.getBoundingClientRect()]);
    for (let i = 0; i < boxes.length; i++)
      for (let j = i + 1; j < boxes.length; j++) {
        const [a, p] = boxes[i], [b, q] = boxes[j];
        if (p.left < q.right - 1 && q.left < p.right - 1 && p.top < q.bottom - 1 && q.top < p.bottom - 1) pairs.push(a + " / " + b);
      }
  }
  return pairs;
})()"""


def search_card_narrow(app: App) -> None:
    """With the chat at its narrowest beside the results, the search card's header stacks its
    pieces instead of drawing the query, the set, "+N filters" and "Showing now" over each other,
    folded and opened. Needs the root's refined search linked to its chat."""
    app.js("localStorage.setItem('agent.results-share', '0.95')")  # the chat keeps its 320 px floor
    app.go("/people", {"css": "main"}, PAGE)
    app.go("/agent", {"text": REFINED}, PAGE)
    app.click({"text": REFINED})
    app.wait_for({"css": "section[aria-label=Search]"}, PAGE, "the chat shows its search card")
    try:
        overlaps = app.js(HEADER_OVERLAPS)
        if overlaps:
            raise Failed(f"folded, the card's header overlaps: {overlaps}")
        app.click({"css": "section[aria-label=Search] [aria-label='Show filters']"})
        app.wait_for({"text": "Search Filters"}, CLICK, "the card opens")
        overlaps = app.js(HEADER_OVERLAPS)
        if overlaps:
            raise Failed(f"opened, the card's header overlaps: {overlaps}")
    finally:
        app.js("localStorage.removeItem('agent.results-share')")
MUTUALS = 5000  # Get Mutuals: a profile clone, a headless Chrome and up to two LinkedIn requests


def search_mutuals(app: App) -> None:
    """A search result's drawer has Get Mutuals; a click answers (a count and names, connected, or
    why not) within five seconds. Spends up to two of the day's LinkedIn requests; a person
    already looked up answers from the 30-day cache."""
    app.go("/agent", {"text": REFINED}, PAGE)
    app.click({"text": REFINED})
    app.wait_for({"css": ".result-row .result-line"}, PAGE, "the search shows its rows")
    app.click({"css": ".result-row .result-line"})
    button = {"css": "button[data-mutuals]"}
    app.wait_for(button, CLICK, "the drawer shows Get Mutuals")
    app.click(button)
    app.wait_for("document.querySelector('div[data-mutuals], [data-mutuals-list]')",
                 MUTUALS, "the mutuals show")


RESULT_SEARCH = "input[data-results-search]"
RESULT_NAMES = "[...document.querySelectorAll('.result-row .result-name > b')].map((name) => name.innerText.trim())"


def search_results_search(app: App) -> None:
    """The results toolbar has a search box: a name typed into it leaves that person's row and the
    count reads "N of M"; text nobody has says no one matches; clearing it brings every row back.
    Needs the root's refined search."""
    app.go("/agent", {"text": REFINED}, PAGE)
    app.click({"text": REFINED})
    app.wait_for({"css": ".result-row .result-line"}, PAGE, "the search shows its rows")
    names = app.js(RESULT_NAMES)
    if len(set(names)) < 2:
        raise Failed("the search needs two people to check a filter")
    wanted = names[-1]
    app.click({"css": RESULT_SEARCH})
    app.type(wanted.upper())  # whatever the case
    app.wait_for(f"{RESULT_NAMES}.length > 0 && {RESULT_NAMES}.length < {len(names)}"
                 f" && {RESULT_NAMES}.includes({json.dumps(wanted)})", CLICK, "the name typed keeps that person's row")
    app.wait_for("/ of /.test(document.querySelector('[data-result-count] [role=status]').innerText)", CLICK,
                 "the count reads N of M")
    app.type(" zzqx")
    app.wait_for({"text": "No one here matches these filters."}, CLICK, "text nobody has says no one matches")
    app.js(f"document.querySelector({json.dumps(RESULT_SEARCH)}).select()")
    app.key("Backspace")
    app.wait_for(f"{RESULT_NAMES}.length === {len(names)}", CLICK, "clearing the box brings every row back")


RUN_ITEM = {"css": "[data-run-list] [data-run-id]"}


def search_switch_fast(app: App) -> None:
    """Picking a second saved search before the first has loaded shows the second, with no error.
    The page cancels the first load; the server used to log that hang-up as a failed request, and
    the app filed each one as feedback. Needs two saved searches."""
    app.go("/searches", RUN_ITEM, PAGE)
    ids = app.js("[...document.querySelectorAll('[data-run-list] [data-run-id]')].map((run) => run.dataset.runId)")
    if len(ids) < 2:
        raise Failed("needs two saved searches")
    app.click(RUN_ITEM)
    app.click(RUN_ITEM, nth=1)
    app.wait_for(f"document.querySelector('.run-pane[data-run=' + {json.dumps(json.dumps(ids[1]))} + '] h1')",
                 2 * PAGE, "the second search shows")
    if app.shows({"text": "Couldn't load search."}):
        raise Failed("the page shows an error after switching searches")


def refresh_toggle(app: App) -> None:
    """Scheduled tasks' automatic refresh switch flips on the click and the flip is saved (it survives a
    reload); it is put back as it was."""
    switch = {"css": "[role=switch][aria-label='Refresh automatically']"}
    checked = "document.querySelector('[role=switch]')?.getAttribute('aria-checked')"
    app.go("/tasks", switch, PAGE)
    before = app.js(checked)
    for state in ("false" if before == "true" else "true", before):
        app.click(switch)
        app.wait_for(f"{checked} === {state!r}", CLICK, f"the switch shows {state}")
        time.sleep(WRITE / 1000)
        app.go("/tasks", switch, PAGE)
        if app.js(checked) != state:
            raise Failed(f"the switch went back to {app.js(checked)!r} after a reload")



# Answers Accounts' checks as if WhatsApp were linked and never imported (no last sync), until
# `window.__qaImported` is set, then as if imported. A page reload drops it.
FAKE_WHATSAPP = """(() => {
  if (!window.__qaFetch) window.__qaFetch = window.fetch;
  window.__qaImported = false;
  const json = (body) => new Response(JSON.stringify(body), { headers: { 'Content-Type': 'application/json' } });
  window.fetch = async (input, init) => {
    const url = String(input);
    const response = await window.__qaFetch(input, init);
    if (url.startsWith('/accounts/api/signed-in')) return json({ ...(await response.json()), whatsapp: true });
    if (!url.startsWith('/accounts/api/accounts')) return response;
    const body = await response.json();
    const whatsapp = { source: 'whatsapp', name: 'WhatsApp', health: 'ok', note: 'Up to date', messages: 0, contacts: 0,
      latest_message_at: null, last_sync_at: window.__qaImported ? new Date().toISOString() : null };
    const others = body.accounts.filter((a) => a.source !== 'whatsapp' && (a.source === 'linkedin' || a.last_sync_at));
    return json({ ...body, accounts: [...others, whatsapp] });
  };
  return true;
})()"""
PROMPT = {"css": "section[aria-label='Refresh after connecting']"}


def accounts_refresh_prompt(app: App) -> None:
    """While a linked message source has never been imported, the bottom of Accounts offers
    Refresh now (no way to dismiss it); once it has been imported the card is gone. Simulated
    through Accounts' own checks (WhatsApp linked, no last sync, then a last sync), so no real
    refresh starts."""
    try:
        app.go("/people", {"css": "main"}, PAGE)
        app.js(FAKE_WHATSAPP)
        app.go("/accounts", PROMPT, PAGE)
        app.picture("accounts-refresh-prompt")
        if app.shows({"text": "Later", "exact": True}):
            raise Failed("the card can be put off with Later")
        app.go("/people", {"css": "main"}, PAGE)
        app.js("(window.__qaImported = true, true)")
        app.go("/accounts", {"text": "Your sources"}, PAGE)
        app.wait_for(f"!document.querySelector({json.dumps(PROMPT['css'])})", PAGE, "the card goes once WhatsApp is imported")
    finally:
        app.js("(window.__qaFetch && (window.fetch = window.__qaFetch), true)")


# Answers Accounts as if Gmail held two mailboxes, one signed in and one whose sign-in expired, and
# answers Reconnect and Remove without reaching Google or msgvault: Remove drops the mailbox from
# later reads. `window.__qaPosts` records what was sent. A page reload drops it.
FAKE_MAILBOXES = """(() => {
  if (!window.__qaFetch) window.__qaFetch = window.fetch;
  window.__qaPosts = [];
  const removed = new Set();
  const json = (body) => new Response(JSON.stringify(body), { headers: { 'Content-Type': 'application/json' } });
  const mailbox = (name, health, note) => ({ source: 'gmail', name, health, note, messages: 1572, contacts: 40,
    latest_message_at: new Date().toISOString(), last_sync_at: new Date().toISOString() });
  window.fetch = async (input, init) => {
    const url = String(input);
    if (url.startsWith('/accounts/api/reconnect') || url.startsWith('/accounts/api/remove')) {
      const email = new URLSearchParams(String(init?.body ?? '')).get('email');
      window.__qaPosts.push(`${url.split('/').pop()} ${email}`);
      if (url.startsWith('/accounts/api/remove')) removed.add(email);
      return json({ status: 'started' });
    }
    if (!url.startsWith('/accounts/api/accounts')) return window.__qaFetch(input, init);
    // The other sources as the page server reads them, or none where it can't (no Messages store).
    const body = await window.__qaFetch(input, init).then((r) => r.json())
      .catch(() => ({ accounts: [], jobs: {}, scheduled: null }));
    const gmail = [mailbox('casey@example.com', 'ok', 'Up to date'),
                   mailbox('casey@oldjob.example.com', 'error', 'Sign-in expired')].filter((m) => !removed.has(m.name));
    return json({ ...body, accounts: [...gmail, ...body.accounts.filter((a) => a.source !== 'gmail')] });
  };
  return true;
})()"""
EXPIRED = "[...document.querySelectorAll('[data-account=gmail]')].find((m) => m.textContent.includes('casey@oldjob.example.com'))"


def accounts_gmail_remove(app: App) -> None:
    """Gmail on Accounts reconnects an expired mailbox in place (it only pointed to Scheduled
    tasks) and removes any mailbox, so one that can never sign in again (an old job's) can go.
    Simulated through Accounts' own routes, so nothing reaches Google or the archive."""
    try:
        app.go("/people", {"css": "main"}, PAGE)
        app.js(FAKE_MAILBOXES)
        app.go("/accounts", {"text": "Gmail", "exact": True}, PAGE)
        app.click({"text": "Gmail", "exact": True})
        app.wait_for(f"!!{EXPIRED}", PAGE, "both mailboxes show")
        if app.shows({"text": "Reconnect in Scheduled tasks"}):
            raise Failed("an expired mailbox still sends the person to Scheduled tasks")
        buttons = "[...document.querySelectorAll('[data-account=gmail] button')].map((b) => b.textContent.trim())"
        if app.js(buttons) != ["Remove", "Reconnect", "Remove"]:
            raise Failed(f"Gmail's buttons read {app.js(buttons)}, not Remove; Reconnect and Remove on the expired one")
        app.picture("accounts-gmail-remove")
        app.click({"css": "[data-account=gmail]:last-of-type button", "text": "Reconnect"})
        app.wait_for("window.__qaPosts.includes('reconnect casey@oldjob.example.com')", CLICK, "Reconnect starts the sign-in")
        app.click({"css": "[data-account=gmail]:last-of-type button", "text": "Remove"})
        app.wait_for(f"!{EXPIRED}", WRITE, "the removed mailbox goes from the list")
        if not app.js("document.body.textContent.includes('casey@example.com')"):
            raise Failed("removing one mailbox dropped the other")
    finally:
        app.js("(window.__qaFetch && (window.fetch = window.__qaFetch), true)")


# Answers Accounts as if Gmail held one signed-in mailbox with a finished job from earlier (the server
# keeps every job until it restarts) and, once `window.__qaExpired` is set, one expired mailbox too;
# Reconnect signs it straight back in. A page reload drops it.
FAKE_STALE_JOB = """(() => {
  if (!window.__qaFetch) window.__qaFetch = window.fetch;
  const json = (body) => new Response(JSON.stringify(body), { headers: { 'Content-Type': 'application/json' } });
  const mailbox = (name, health, note) => ({ source: 'gmail', name, health, note, messages: 1572, contacts: 40,
    latest_message_at: new Date().toISOString(), last_sync_at: new Date().toISOString() });
  window.fetch = async (input, init) => {
    const url = String(input);
    if (url.startsWith('/accounts/api/reconnect')) return (window.__qaFixed = true, json({ status: 'started' }));
    if (!url.startsWith('/accounts/api/accounts')) return window.__qaFetch(input, init);
    const body = await window.__qaFetch(input, init).then((r) => r.json())
      .catch(() => ({ accounts: [], jobs: {}, scheduled: null }));
    const gmail = [mailbox('casey@example.com', 'ok', 'Up to date')];
    if (window.__qaExpired) gmail.push(window.__qaFixed ? mailbox('casey@oldjob.example.com', 'ok', 'Up to date')
                                                        : mailbox('casey@oldjob.example.com', 'error', 'Sign-in expired'));
    window.__qaAccountsRead = true;
    return json({ ...body, jobs: { 'casey@example.com': { state: 'done', step: 'Synced.' } },
      accounts: [...gmail, ...body.accounts.filter((a) => a.source !== 'gmail')] });
  };
  return true;
})()"""
GMAIL_BLOCK = {"css": "section[aria-label='Gmail sign-in']"}


def tasks_gmail_stale(app: App) -> None:
    """Scheduled tasks' Gmail sign-in block shows only while a mailbox is expired: a signed-in mailbox
    with a finished sync from earlier kept it up, "expired" over "Signed in", with no way to close
    it. Its marker is a warning icon (not a colored left edge) and Reconnect is green. Once the
    reconnected mailbox reads Signed in, × closes the block without a reload. Simulated through
    Accounts' own routes, so nothing reaches Google."""
    try:
        app.go("/people", {"css": "main"}, PAGE)
        app.js(FAKE_STALE_JOB)
        app.go("/tasks", {"text": "Scheduled tasks", "exact": True}, PAGE)
        app.wait_for("window.__qaAccountsRead === true", PAGE, "the page reads the accounts")
        time.sleep(0.3)  # the read's answer renders
        if app.shows(GMAIL_BLOCK):
            raise Failed("the Gmail sign-in block shows while every mailbox is signed in")
        app.picture("tasks-gmail-signed-in")
        app.go("/people", {"css": "main"}, PAGE)
        app.js("(window.__qaExpired = true, true)")
        app.go("/tasks", GMAIL_BLOCK, PAGE)
        block = json.dumps(GMAIL_BLOCK["css"])
        if app.js(f"document.querySelector({block}).textContent.includes('casey@example.com')"):
            raise Failed("the signed-in mailbox is listed under Gmail sign-in expired")
        if not app.js(f"!!document.querySelector({block} + ' h2 svg')"):
            raise Failed("the block has no icon beside its title")
        if app.js(f"getComputedStyle(document.querySelector({block})).borderLeftWidth") != "1px":
            raise Failed("the block still has a thick colored left edge")
        app.picture("tasks-gmail-expired")
        if app.shows({"css": "button[aria-label='Dismiss']"}):
            raise Failed("an expired mailbox can be dismissed before it is signed in")
        app.click({"css": f"{GMAIL_BLOCK['css']} button", "text": "Reconnect"})
        app.wait_for({"css": "button[aria-label='Dismiss']"}, PAGE, "× shows once the mailbox reads Signed in")
        app.picture("tasks-gmail-signed-in-dismiss")
        app.click({"css": "button[aria-label='Dismiss']"})
        app.wait_for(f"!document.querySelector({block})", CLICK, "× closes the block")
    finally:
        app.js("(window.__qaFetch && (window.fetch = window.__qaFetch), true)")


ACCESS = "[...document.querySelectorAll('form button[aria-pressed]')].find((b) => /^(Full Access|Ask First)$/.test(b.getAttribute('aria-label')))"


def chat_access_pill(app: App) -> None:
    """The chat's access pill names the access the chat has: Full Access when on, Ask First when
    off (it read Full Access either way). Flips both ways and is put back as it was."""
    app.go("/agent", {"css": "#agent-message"}, PAGE)
    app.wait_for(f"!!{ACCESS}", PAGE, "the access pill shows")
    before = app.js(f"{ACCESS}.getAttribute('aria-label')")
    for label in ("Ask First" if before == "Full Access" else "Full Access", before):
        app.click({"text": "Full Access" if label == "Ask First" else "Ask First", "exact": True})
        app.wait_for(f"{ACCESS}?.getAttribute('aria-label') === {label!r}", CLICK, f"the pill reads {label}")
        pressed = app.js(f"{ACCESS}.getAttribute('aria-pressed')")
        if pressed != ("true" if label == "Full Access" else "false"):
            raise Failed(f"the pill reads {label} but aria-pressed is {pressed}")


# Answers the Logbook routes with synthetic saved logbooks, so the page and reader show the same
# on any root. A page reload drops it.
FAKE_LOGBOOKS = """(() => {
  if (!window.__qaFetch) window.__qaFetch = window.fetch;
  const json = (body) => new Response(JSON.stringify(body), { headers: { 'Content-Type': 'application/json' } });
  const entry = (slug, name, kind, channels, messages, last_at) => ({ slug, name, kind,
    parent_id: kind === 'person' ? slug : null, messages, channels, first_at: '2019-03-01T12:00:00Z', last_at });
  const entries = [
    entry('quinn-ivers', 'Quinn Ivers', 'person', ['gmail', 'imessage', 'whatsapp'], 412, '2026-12-01T12:00:00Z'),
    entry('family', 'Family', 'group', ['imessage'], 1320, '2026-11-30T12:00:00Z'),
    entry('jordan-bravo', 'Jordan Bravo', 'person', ['gmail', 'imessage'], 286, '2026-11-29T12:00:00Z'),
    entry('casey-delta', 'Casey Delta', 'person', ['gmail', 'whatsapp'], 143, '2026-11-24T12:00:00Z'),
  ];
  window.fetch = async (input, init) => {
    const url = new URL(String(input), location.origin);
    if (url.pathname === '/api/people/logbook/entries') return json({ entries });
    if (url.pathname === '/api/people/logbook/entry') {
      const found = entries.find((e) => e.slug === url.searchParams.get('slug'));
      const path = `${found.slug}/gmail/coffee.md`;
      return json({ ...found, conversations: [{ path, channel: 'gmail', kind: 'thread', title: 'Coffee next week?',
        messages: 2, first_at: found.last_at, last_at: found.last_at }] });
    }
    if (url.pathname === '/api/people/logbook/conversation') {
      return json({ participants: null, messages: [
        { at: '2026-11-20 09:12', sender: 'Jordan Bravo', text: 'Are you around next week?' },
        { at: '2026-11-20 09:40', sender: 'me', text: 'Tuesday works. Lunch?' }] });
    }
    return window.__qaFetch(input, init);
  };
  return true;
})()"""
LOGBOOK_ROW = {"css": "[data-logbook-row='jordan-bravo']"}


def logbook_open(app: App) -> None:
    """Logbook in the side nav lists the saved logbooks; a row opens the reader on that person,
    Back returns to the list with its search as it was, and Add opens a name search."""
    try:
        # From a page that reads no logbook, so no real read is in flight when the fake goes in.
        app.go("/tasks", {"css": "main"}, PAGE)
        app.js(FAKE_LOGBOOKS)
        app.click({"css": "[data-nav=logbook]"})
        app.wait_for(LOGBOOK_ROW, PAGE, "the saved logbooks list")
        app.picture("logbook-list")
        app.click({"css": "input[aria-label='Search logbooks']"})
        app.type("jor")
        app.wait_for("document.querySelectorAll('[data-logbook-row]').length === 1", CLICK, "the search narrows the list")
        app.click(LOGBOOK_ROW)
        app.wait_for({"css": "[data-logbook] .logbook-main", "text": "Tuesday works"}, PAGE, "the reader opens on the conversation")
        app.picture("logbook-reader")
        app.click({"css": "[data-back]"})
        app.wait_for(LOGBOOK_ROW, CLICK, "Back returns to the list")
        if app.value("input[aria-label='Search logbooks']") != "jor":
            raise Failed("Back lost the list's search")
        app.click({"text": "Add", "exact": True})
        app.wait_for(
            "document.activeElement?.getAttribute('aria-label') === 'Search people by name'",
            CLICK,
            "Add opens the name search, ready to type",
        )
        app.key("Escape")
        app.wait_for("!document.querySelector('[role=dialog]')", CLICK, "Escape closes Add")
    finally:
        app.js("(window.__qaFetch && (window.fetch = window.__qaFetch), true)")


# Answers /accounts/api/signed-in and /api/install/connect as if LinkedIn is signed in while
# connect.json still holds an older stopped linkedin_login record.
FAKE_LINKEDIN_SESSION = """(() => {
  if (!window.__qaFetch) window.__qaFetch = window.fetch;
  window.__qaSignedInCalls = 0;
  let linked = 'Default';
  const json = (body) => new Response(JSON.stringify(body), { headers: { 'Content-Type': 'application/json' } });
  const profiles = [
    { folder: 'Default', name: 'Personal', email: 'casey@example.com', linkedin: true, google: true },
    { folder: 'Profile 1', name: 'Work', email: 'work@example.com', linkedin: false, google: true },
  ];
  window.fetch = async (input, init) => {
    const url = String(input);
    if (url.startsWith('/accounts/api/signed-in')) {
      window.__qaSignedInCalls += 1;
      return json({ linkedin: true, gmail: false, imessage: false, whatsapp: false, mailboxes: [], healthy_mailboxes: [] });
    }
    if (url.startsWith('/api/install/connect')) {
      return json({
        primitive: 'powerpacks_install', updated_at: new Date().toISOString(),
        status: 'failed', step: 'linkedin_login', event: 'linkedin.login.failed',
        installer_pid: 0, message: 'LinkedIn sign-in stopped.', plan: ['linkedin_login'],
        steps: { linkedin_login: { status: 'failed', message: 'LinkedIn sign-in stopped.' } },
        log_path: '/tmp/qa.log', retry_command: 'bin/onboard', action: null, prose: { page: {} },
      });
    }
    if (url.startsWith('/accounts/api/chrome-profiles')) return json({ profiles, linked });
    if (url.startsWith('/accounts/api/chrome-profile') && init?.method === 'POST') {
      linked = new URLSearchParams(String(init.body ?? '')).get('folder') || linked;
      return json({ status: 'copied' });
    }
    if (url.startsWith('/accounts/api/accounts')) {
      return json({
        accounts: [{ source: 'linkedin', name: 'LinkedIn', health: 'ok', note: 'Up to date',
          messages: 0, contacts: 42, latest_message_at: null, last_sync_at: new Date().toISOString() }],
        jobs: {}, scheduled: null,
      });
    }
    return window.__qaFetch(input, init);
  };
  return true;
})()"""


def linkedin_session_standing(app: App) -> None:
    """LinkedIn shows Connected (and Continue, not Try again) when signed in, even if connect.json
    holds an older failed linkedin_login record."""
    try:
        app.go("/people", {"css": "main"}, PAGE)
        app.js(FAKE_LINKEDIN_SESSION)
        app.go("/onboarding/linkedin", {"text": "LinkedIn is connected."}, PAGE)
        if app.shows({"text": "Try again"}):
            raise Failed("LinkedIn still offers Try again when already signed in")
        app.wait_for(
            "[...document.querySelectorAll('button')].some((b) => b.textContent.trim() === 'Continue')",
            CLICK,
            "Continue button shows for a live LinkedIn session",
        )
    finally:
        app.js("(window.__qaFetch && (window.fetch = window.__qaFetch), true)")


def accounts_linkedin_session(app: App) -> None:
    """LinkedIn stays Connected on Accounts despite a stale failed connect.json, and picking a
    Chrome profile under Browser re-checks /accounts/api/signed-in."""
    try:
        app.go("/people", {"css": "main"}, PAGE)
        app.js("(localStorage.setItem('accounts.howItWorks', 'true'), true)")
        app.js(FAKE_LINKEDIN_SESSION)
        app.go("/accounts", {"text": "Your sources"}, PAGE)
        app.wait_for(
            "[...document.querySelectorAll('button')].some((b) => b.textContent.includes('LinkedIn') && b.textContent.includes('Connected'))",
            PAGE,
            "LinkedIn shows Connected despite stale failed connect.json",
        )
        if app.shows({"text": "Try again LinkedIn"}):
            raise Failed("LinkedIn still offers Try again when already signed in")
        before = app.js("window.__qaSignedInCalls")
        app.click({"text": "Browser"}, "Browser row")
        app.click({"text": "work@example.com"}, "Work Chrome profile")
        app.wait_for(
            f"window.__qaSignedInCalls > {before}",
            CLICK,
            "picking a Chrome profile re-checks /accounts/api/signed-in",
        )
        app.wait_for(
            "[...document.querySelectorAll('button')].some((b) => b.textContent.includes('LinkedIn') && b.textContent.includes('Connected'))",
            CLICK,
            "LinkedIn stays Connected after picking a Google-only Chrome profile",
        )
    finally:
        app.js("(window.__qaFetch && (window.fetch = window.__qaFetch), true)")


FAKE_RELINK_STATE = """(() => {
  if (!window.__qaFetch) window.__qaFetch = window.fetch;
  window.__qaWhatsappLinked = false;
  window.__qaLogoutCalls = 0;
  const json = (body) => new Response(JSON.stringify(body), { headers: { 'Content-Type': 'application/json' } });
  const now = new Date().toISOString();
  window.fetch = async (input, init) => {
    const url = String(input);
    if (url.startsWith('/accounts/api/whatsapp-logout')) {
      window.__qaLogoutCalls += 1;
      window.__qaWhatsappLinked = false;
      return json({ status: 'logged_out' });
    }
    if (url.startsWith('/accounts/api/signed-in')) {
      return json({
        linkedin: false,
        gmail: true,
        imessage: false,
        whatsapp: window.__qaWhatsappLinked,
        mailboxes: ['casey@example.com'],
        healthy_mailboxes: ['casey@example.com'],
      });
    }
    if (url.startsWith('/accounts/api/accounts')) {
      return json({
        accounts: [
          { source: 'gmail', name: 'casey@example.com', health: 'ok', note: 'Up to date', messages: 1200, contacts: 85, latest_message_at: now, last_sync_at: now },
          { source: 'imessage', name: 'iMessage', health: 'error', note: 'Needs Full Disk Access.', messages: 0, contacts: 0, latest_message_at: null, last_sync_at: null },
          {
            source: 'whatsapp',
            name: 'WhatsApp',
            health: window.__qaWhatsappLinked ? 'ok' : 'error',
            note: window.__qaWhatsappLinked ? 'Up to date' : 'WhatsApp unlinked this Mac. Link it again on Accounts.',
            messages: 580,
            contacts: 95,
            latest_message_at: now,
            last_sync_at: now,
          },
          {
            source: 'linkedin',
            name: 'LinkedIn',
            health: 'error',
            note: 'LinkedIn signed out. Sign in again to keep connections in sync.',
            messages: 0,
            contacts: 412,
            latest_message_at: null,
            last_sync_at: now,
          },
        ],
        jobs: {},
        scheduled: 'weekly on Monday at 9:00 AM',
      });
    }
    if (url.startsWith('/api/install/connect')) {
      return json({ step: 'runtime', status: 'waiting', installer_pid: 0, message: '', steps: {}, action: null });
    }
    if (url.startsWith('/accounts/api/chrome-profiles')) {
      return json({ profiles: [], linked: null });
    }
    return window.__qaFetch(input, init);
  };
  return true;
})()"""


def accounts_relink_states(app: App) -> None:
    """Lapsed LinkedIn and WhatsApp sessions flag Accounts in the sidebar, show amber Needs sign-in
    pills while preserving stats/details, and offer Reconnect/Relink and Reset WhatsApp link."""
    try:
        app.go("/people", {"css": "main"}, PAGE)
        app.js("(localStorage.setItem('accounts.howItWorks', 'true'), true)")
        app.js(FAKE_RELINK_STATE)
        app.go("/accounts?source=linkedin", {"text": "Your connections"}, PAGE)
        app.wait_for(
            "document.querySelector('[data-nav=\"accounts\"]')?.getAttribute('data-needs-attention') === 'true'",
            PAGE,
            "Sidebar flags Accounts with amber attention dot",
        )
        app.wait_for(
            "[...document.querySelectorAll('button')].some((b) => b.textContent.includes('LinkedIn') && b.textContent.includes('Needs sign-in'))",
            PAGE,
            "LinkedIn row shows Needs sign-in pill",
        )
        app.wait_for(
            "[...document.querySelectorAll('button')].some((b) => b.textContent.includes('WhatsApp') && b.textContent.includes('Needs sign-in'))",
            PAGE,
            "WhatsApp row shows Needs sign-in pill",
        )
        app.wait_for(
            "[...document.querySelectorAll('button')].some((b) => b.textContent.trim() === 'Reconnect LinkedIn') && document.body.textContent.includes('412')",
            CLICK,
            "Lapsed LinkedIn shows Reconnect LinkedIn and preserves 412 contacts",
        )
        app.picture("accounts-relink-linkedin")
        app.click({"text": "WhatsApp", "exact": True})
        app.wait_for(
            "[...document.querySelectorAll('button')].some((b) => b.textContent.trim() === 'Relink WhatsApp') && document.body.textContent.includes('580')",
            CLICK,
            "Lapsed WhatsApp shows Relink WhatsApp and preserves 580 messages",
        )
        app.picture("accounts-relink-whatsapp")
        app.js("(window.__qaWhatsappLinked = true, true)")
        app.go("/people", {"css": "main"}, PAGE)
        app.go("/accounts?source=whatsapp", {"text": "Reset WhatsApp link"}, PAGE)
        app.click({"text": "Reset WhatsApp link", "exact": True})
        app.wait_for(
            "window.__qaLogoutCalls === 1",
            CLICK,
            "Reset WhatsApp link calls /accounts/api/whatsapp-logout",
        )
    finally:
        app.js("(window.__qaFetch && (window.fetch = window.__qaFetch), true)")


def accounts_sidebar_attention(app: App) -> None:
    """In browser mode too, Sidebar flags Accounts with data-needs-attention when a previously
    synced source has health=error, and AccountsSettings drops the old LinkedIn download link."""
    try:
        app.go("/people", {"css": "main"}, PAGE)
        app.js(FAKE_RELINK_STATE)
        app.go("/accounts", {"text": "LinkedIn", "exact": True}, PAGE)
        app.wait_for(
            "document.querySelector('[data-nav=\"accounts\"]')?.getAttribute('data-needs-attention') === 'true'",
            PAGE,
            "Sidebar flags Accounts with amber attention dot",
        )
        app.click({"text": "LinkedIn", "exact": True})
        app.wait_for(
            "document.body.textContent.includes('LinkedIn signed out') && document.body.textContent.includes('412')",
            CLICK,
            "LinkedIn card shows signed-out note and 412 connections",
        )
        if app.shows({"text": "Download from LinkedIn"}):
            raise Failed("LinkedIn card still shows outdated Download from LinkedIn link")
        app.picture("accounts-sidebar-attention")
    finally:
        app.js("(window.__qaFetch && (window.fetch = window.__qaFetch), true)")


def feedback_button(app: App) -> None:
    """The persistent bottom-right Feedback button sits above open drawers, auto-detects the open
    person context, accepts typing without triggering page shortcuts, and posts context + activity."""
    people_open(app)
    name = app.js("document.querySelector('.name-pencil')?.closest('h2')?.innerText.trim() || ''")
    if not name:
        raise Failed("could not read open person name from drawer")
    if app.shows({"css": f"[aria-label='Send feedback about {name}']"}):
        raise Failed("legacy inline person feedback flag still present in drawer")
    app.click({"css": "[data-feedback-button]"})
    app.wait_for({"css": "[role='dialog']"}, CLICK, "feedback dialog opens above the open drawer")
    app.wait_for(
        f"document.querySelector('[role=\"dialog\"]')?.textContent.includes({name!r})",
        CLICK,
        "feedback dialog auto-detects the open person",
    )
    app.picture("feedback-button")
    app.js(
        """(() => {
            window.__qaFeedbackPost = null;
            window.__qaFetch = window.fetch;
            window.fetch = async (input, init) => {
                const url = typeof input === 'string' ? input : input.url;
                if (url === '/api/feedback') {
                    window.__qaFeedbackPost = JSON.parse(String(init?.body || 'null'));
                    return new Response(JSON.stringify({ status: 'submitted', feedback_id: 'qa-1' }), {
                        status: 200,
                        headers: { 'Content-Type': 'application/json' },
                    });
                }
                return window.__qaFetch(input, init);
            };
            return true;
        })()"""
    )
    try:
        app.click({"css": "[role='dialog'] textarea"})
        app.type("Wrong company shown (jkyd test)")
        app.click({"css": "[role='dialog'] button[type='submit']"})
        app.wait_for(
            "document.querySelector('[role=\"dialog\"]')?.textContent.includes('Sent. Thank you.')",
            WRITE,
            "feedback form submits and confirms",
        )
        sent = app.js("window.__qaFeedbackPost")
        if not isinstance(sent, dict) or sent.get("context", {}).get("kind") != "person":
            raise Failed(f"expected person feedback context, got: {sent!r}")
        if sent.get("context", {}).get("person", {}).get("name") != name:
            raise Failed(f"expected context person {name!r}, got: {sent.get('context')!r}")
        if not sent.get("activity"):
            raise Failed("expected buffered semantic activity trail on feedback payload")
        app.click({"css": "[role='dialog'] button", "text": "Done"})
        app.wait_for("!document.querySelector('[role=\"dialog\"]')", CLICK, "feedback dialog closes")
    finally:
        app.js("(window.__qaFetch && (window.fetch = window.__qaFetch), true)")


SCENARIOS = {
    "feedback-button": feedback_button,
    "people-open": people_open,
    "people-menus": people_menus,
    "people-keep-skip": people_keep_skip,
    "people-rename": people_rename,
    "people-linkedin": people_linkedin,
    "people-delete": people_delete,
    "people-scroll": people_scroll,
    "people-search": people_search,
    "people-tab": people_tab,
    "people-select-all": people_select_all,
    "people-not-assessed": people_not_assessed,
    "people-hide-linkedin": people_hide_linkedin,
    "search-set-picker": search_set_picker,
    "search-refine": search_refine,
    "search-no-keywords": search_no_keywords,
    "search-run-done": search_run_done,
    "search-refine-retry": search_refine_retry,
    "search-card-narrow": search_card_narrow,
    "search-mutuals": search_mutuals,
    "search-results-search": search_results_search,
    "search-switch-fast": search_switch_fast,
    "refresh-toggle": refresh_toggle,
    "accounts-refresh-prompt": accounts_refresh_prompt,
    "linkedin-session-standing": linkedin_session_standing,
    "accounts-linkedin-session": accounts_linkedin_session,
    "accounts-relink-states": accounts_relink_states,
    "accounts-sidebar-attention": accounts_sidebar_attention,
    "accounts-gmail-remove": accounts_gmail_remove,
    "tasks-gmail-stale": tasks_gmail_stale,
    "chat-access-pill": chat_access_pill,
    "logbook-open": logbook_open,
}

# Need the desktop bridge (chat and desktop AccountsPanel run only in the app): left out of a --browser run.
NATIVE_ONLY = {"search-set-picker", "accounts-linkedin-session", "accounts-relink-states"}
