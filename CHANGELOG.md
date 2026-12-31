# Changelog

## [3.90.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.89.0...powerpacks-v3.90.0) (2026-12-31)


### Features

* **notes:** workspace copy, Workspace/Local visibility switcher, and Search ResultDrawer notes ([#1401](https://github.com/powerset-co/powerpacks/issues/1401)) ([6bf6c5c](https://github.com/powerset-co/powerpacks/commit/6bf6c5ccdb8ec91750e564f7d53874dacdca8014))
* **web:** local-first SQLite entity notes with set cloud mirror/relay ([#1394](https://github.com/powerset-co/powerpacks/issues/1394)) ([105774f](https://github.com/powerset-co/powerpacks/commit/105774f59660bd2aec65d5c0feace7fad7f52eea))

## [3.89.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.88.0...powerpacks-v3.89.0) (2026-12-30)


### Features

* **location:** expand city_to_metro to 4,283 entries, fix dirty city/metro parsing, and track unmapped cities ([#1395](https://github.com/powerset-co/powerpacks/issues/1395)) ([9154699](https://github.com/powerset-co/powerpacks/commit/91546992be65fb41b20678fd8e81e45ac63fb3af))
* **search,indexing:** holistic Career Synthesis summaries and summary-primary fusion weights ([#1398](https://github.com/powerset-co/powerpacks/issues/1398)) ([843b71b](https://github.com/powerset-co/powerpacks/commit/843b71b933cd92df385daf20bb30ca36f9a50939))
* **web:** make feedback trigger a compact square icon-only button ([#1396](https://github.com/powerset-co/powerpacks/issues/1396)) ([535b4bd](https://github.com/powerset-co/powerpacks/commit/535b4bd1891be71f6190367cdb705778975509fe))
* **web:** make feedback widget dockable and draggable to left or right side ([#1380](https://github.com/powerset-co/powerpacks/issues/1380)) ([8081f63](https://github.com/powerset-co/powerpacks/commit/8081f63186a949303ea3e549d1e7fc2fd0b318f4))
* **web:** make seniority selector explicit when query omits seniority ([#1387](https://github.com/powerset-co/powerpacks/issues/1387)) ([7c68f59](https://github.com/powerset-co/powerpacks/commit/7c68f59009d4c77570ff99292d0037091a43f4d1))


### Bug Fixes

* **location:** replace LLM city_to_metro with deterministic GeoNames + US Census CBSA map ([#1397](https://github.com/powerset-co/powerpacks/issues/1397)) ([b2a16d7](https://github.com/powerset-co/powerpacks/commit/b2a16d713ec0ce221b0e897e50f1f79d1edd105e))
* perf(search): fast-path filter modifications on /agent without full ([#1382](https://github.com/powerset-co/powerpacks/issues/1382)) ([9275a9d](https://github.com/powerset-co/powerpacks/commit/9275a9d9de176703d1d277b650189bfb8f6fbf43))
* **search:** resolve top 4 systemic search recall gaps ([#1393](https://github.com/powerset-co/powerpacks/issues/1393)) ([9fd847e](https://github.com/powerset-co/powerpacks/commit/9fd847ee3dd69e951ce90831396a17803e10b073))
* **search:** retry and isolate partial person-attribution failures ([#1391](https://github.com/powerset-co/powerpacks/issues/1391)) ([a4aa18d](https://github.com/powerset-co/powerpacks/commit/a4aa18dcb15098f98e9bd5ca635e9d261958ff13))
* **search:** stop widening state filters to country and showing 'Based i ([#1383](https://github.com/powerset-co/powerpacks/issues/1383)) ([adef856](https://github.com/powerset-co/powerpacks/commit/adef856b036326bbc4f4cc0fb8a2f7bd7045579e))
* **web:** prevent running chat messages from bleeding into New chat ([#1384](https://github.com/powerset-co/powerpacks/issues/1384)) ([d0df80d](https://github.com/powerset-co/powerpacks/commit/d0df80d51dc1c6982093d4127a17964f3ba8456d))
* **web:** show current temporal on location hard traits and allow editin ([#1385](https://github.com/powerset-co/powerpacks/issues/1385)) ([d1f87b6](https://github.com/powerset-co/powerpacks/commit/d1f87b632a7742a8fea3d1c5dc7245ca6d7a6a4c))
* **web:** show unknown-warmth indicator for unscored connected people ([#1390](https://github.com/powerset-co/powerpacks/issues/1390)) ([531c496](https://github.com/powerset-co/powerpacks/commit/531c4960ce39ef0194745a714175a6d7970d8dbc))
* **web:** stop querying /searches/api/search.json before prepared search materializes ([#1381](https://github.com/powerset-co/powerpacks/issues/1381)) ([28fd20e](https://github.com/powerset-co/powerpacks/commit/28fd20e72678dc30db6041405cc909acde7ac691))
* **web:** unify People row hover background and remove name underline ([#1379](https://github.com/powerset-co/powerpacks/issues/1379)) ([094056d](https://github.com/powerset-co/powerpacks/commit/094056d3d360439af1f7d2c744a5a08b91f069d9))

## [3.88.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.87.0...powerpacks-v3.88.0) (2026-12-23)


### Features

* **web:** rename Sets to Workspaces across native app UI ([#1377](https://github.com/powerset-co/powerpacks/issues/1377)) ([d1d6062](https://github.com/powerset-co/powerpacks/commit/d1d606235755362fd6569508ed1c44873474be16))


### Bug Fixes

* **privacy:** shrink cloud suppress batches, boot-time backfill, and alert on stuck retries ([#1374](https://github.com/powerset-co/powerpacks/issues/1374)) ([267d79a](https://github.com/powerset-co/powerpacks/commit/267d79afd4352f29f9bdedd5e3db6060c185a09b))
* **web:** resolve manual QA UI bugs (Thought it through, card edits, bad-result alignment/flicker, People loading, Tasks label) ([#1378](https://github.com/powerset-co/powerpacks/issues/1378)) ([149c6ce](https://github.com/powerset-co/powerpacks/commit/149c6ce8a99a9061dc6dc3246f3b04be4f3427a5))
* **web:** unify Radix primitives on radix-ui to prevent split DismissableLayer freeze ([#1376](https://github.com/powerset-co/powerpacks/issues/1376)) ([546f494](https://github.com/powerset-co/powerpacks/commit/546f49477c28b09ea5f33096ad1fcc749380fc41))

## [3.87.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.86.0...powerpacks-v3.87.0) (2026-12-22)


### Features

* **web:** reorder sidebar navigation items ([#1368](https://github.com/powerset-co/powerpacks/issues/1368)) ([bf90db4](https://github.com/powerset-co/powerpacks/commit/bf90db426cd763f26a4ad83bbf9c0c177dce7d20))


### Bug Fixes

* **companies:** hide zero-people companies from Local Companies directory ([#1372](https://github.com/powerset-co/powerpacks/issues/1372)) ([7918e7a](https://github.com/powerset-co/powerpacks/commit/7918e7a17156c2e9c51283d1dd1cb8f9719e7080))
* **desktop:** keep Codex MCP OAuth credentials out of macOS Keychain ([#1373](https://github.com/powerset-co/powerpacks/issues/1373)) ([4e08b75](https://github.com/powerset-co/powerpacks/commit/4e08b75591525570f34e3ab56c8874daa6e80db8))
* **people:** filter Show deleted people to deleted contacts only ([#1371](https://github.com/powerset-co/powerpacks/issues/1371)) ([f9c3322](https://github.com/powerset-co/powerpacks/commit/f9c332258aacd3bfca7ff284e071d8358ecd31f2))
* **web,people:** match full-width layout across local and cloud set People views ([#1370](https://github.com/powerset-co/powerpacks/issues/1370)) ([f3da900](https://github.com/powerset-co/powerpacks/commit/f3da90010cdfeda0f90a7f8e32bdaa4d59b6a96b))

## [3.86.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.85.0...powerpacks-v3.86.0) (2026-12-22)


### Features

* **indexing,search:** expand curated company canon to 9,822 companies and normalize local customer_types aliases ([#1361](https://github.com/powerset-co/powerpacks/issues/1361)) ([c9c96da](https://github.com/powerset-co/powerpacks/commit/c9c96dad1e50c5a7b7002732d108da5b15991030))
* **privacy,people:** restore Skip vs Delete, durable suppression ledger, real-time scrub, and Show deleted filter ([#1366](https://github.com/powerset-co/powerpacks/issues/1366)) ([6303dd5](https://github.com/powerset-co/powerpacks/commit/6303dd59c5303c89394ec1da2805e1b33599b77f))
* **web,feedback:** unify feedback button with activity log ([#1365](https://github.com/powerset-co/powerpacks/issues/1365)) ([a8fe032](https://github.com/powerset-co/powerpacks/commit/a8fe032df62c3f694de60563dd84623fb686f64d))


### Bug Fixes

* **search:** align local founder COMPANY_UNION mode with Cloud and route &lt;City&gt;-based roles to person location ([#1364](https://github.com/powerset-co/powerpacks/issues/1364)) ([a9c6e34](https://github.com/powerset-co/powerpacks/commit/a9c6e34ddfe42bc97024d4dd88bce4446bd6aed3))
* **search:** disable customer_types filtering, fix location/seniority extraction and city-state/metro fallbacks ([#1363](https://github.com/powerset-co/powerpacks/issues/1363)) ([8038739](https://github.com/powerset-co/powerpacks/commit/8038739150d4605ea866999929d6143a86656b06))

## [3.85.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.84.0...powerpacks-v3.85.0) (2026-12-21)


### Features

* **indexing:** add 870-company curated canon and enforce VBS disqualification rules ([#1360](https://github.com/powerset-co/powerpacks/issues/1360)) ([a7ba7a8](https://github.com/powerset-co/powerpacks/commit/a7ba7a8960d33c2275ca2671864fb4265693cfcf))
* **web:** add Arthur-only Hill climb profile dropdown item and embedded iframe page ([#1359](https://github.com/powerset-co/powerpacks/issues/1359)) ([4f7c726](https://github.com/powerset-co/powerpacks/commit/4f7c726c442dc6e3b0d20b1582a1d1b1ce28e61a))


### Bug Fixes

* **indexing:** neutralize generic placeholders, reject insufficient-info cache rows, and invalidate stale company vectors ([#1357](https://github.com/powerset-co/powerpacks/issues/1357)) ([47f5e82](https://github.com/powerset-co/powerpacks/commit/47f5e82ec6854e8cfd65e18df44a7c9fcdfaac9c))

## [3.84.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.83.0...powerpacks-v3.84.0) (2026-12-20)


### Features

* **directory,sidebar:** add local relationship tabs to company drawer and fix mid-refresh source prompt ([#1353](https://github.com/powerset-co/powerpacks/issues/1353)) ([8f73153](https://github.com/powerset-co/powerpacks/commit/8f7315391fe225c98cc0acf7e38330ddf9186c32))


### Bug Fixes

* **indexing:** prevent bare-name company poisoning and fetch RapidAPI details for all uncached misses ([#1356](https://github.com/powerset-co/powerpacks/issues/1356)) ([31d8311](https://github.com/powerset-co/powerpacks/commit/31d8311c8c5194cae5e67ab439c85054bf2fefdd))
* **people,sync:** unify Skip into Delete soft-delete across People, DuckDB, and Cloud ([#1355](https://github.com/powerset-co/powerpacks/issues/1355)) ([d8e9d1a](https://github.com/powerset-co/powerpacks/commit/d8e9d1a0a0cde755f875662c5a2f4cc69eb5d24e))

## [3.83.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.82.0...powerpacks-v3.83.0) (2026-12-20)


### Features

* **search-core,gmail:** unify seniority/recency scoring and canonical Gmail attribution ([#1351](https://github.com/powerset-co/powerpacks/issues/1351)) ([0e7b12f](https://github.com/powerset-co/powerpacks/commit/0e7b12f80edba1d07de9e2af3dc9626ffce265cc))

## [3.82.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.81.0...powerpacks-v3.82.0) (2026-12-20)


### Features

* **directory:** unified hydrated person drawer across People & Companies (cloud & local) ([#1348](https://github.com/powerset-co/powerpacks/issues/1348)) ([ba7f8a7](https://github.com/powerset-co/powerpacks/commit/ba7f8a72efb21ba02d4412b2f26a830264263604))


### Bug Fixes

* **search,attribution:** leadership-aware BM25/patterns, explicit-only seniority, and per-mailbox Gmail attribution ([#1350](https://github.com/powerset-co/powerpacks/issues/1350)) ([d679366](https://github.com/powerset-co/powerpacks/commit/d6793667be121f2889ad9eddedf6bb75ce5429de))
* **search,indexing:** align local hydration schema, company backfill, and warmth with cloud ([#1347](https://github.com/powerset-co/powerpacks/issues/1347)) ([edfce83](https://github.com/powerset-co/powerpacks/commit/edfce83e7f0261e20156c758491d1ffdee8b6699))

## [3.81.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.80.1...powerpacks-v3.81.0) (2026-12-19)


### Features

* **ui,people,companies,search:** unify Option C operator attribution badges, warmth column, source popovers, and avatars ([#1346](https://github.com/powerset-co/powerpacks/issues/1346)) ([670d03c](https://github.com/powerset-co/powerpacks/commit/670d03c8d0431a6e0e1d9aa902cb02bf5a97919f))


### Bug Fixes

* **indexing:** halve timed-out role batches, cap Modal role batch size at 40, and rescue role chunks into shared cache ([#1341](https://github.com/powerset-co/powerpacks/issues/1341)) ([9d7074f](https://github.com/powerset-co/powerpacks/commit/9d7074f13b73776c1aea980b02396c9fd1fcf72e))
* **indexing:** preserve existing work_experiences and education when gateway profile returns empty lists ([#1343](https://github.com/powerset-co/powerpacks/issues/1343)) ([c4b2599](https://github.com/powerset-co/powerpacks/commit/c4b2599e3c3b9b3131afb4003fcaa64c43c7bffd))

## [3.80.1](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.80.0...powerpacks-v3.80.1) (2026-12-18)


### Bug Fixes

* **indexing,accounts:** add 30-day Modal profile cache TTL, monthly Modal refresh cron, and protect existing LinkedIn Chrome session ([#1339](https://github.com/powerset-co/powerpacks/issues/1339)) ([6ac7e69](https://github.com/powerset-co/powerpacks/commit/6ac7e692c024c0edbcdc86cff7c4e8e9472bf60f))

## [3.80.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.79.2...powerpacks-v3.80.0) (2026-12-18)


### Features

* **search,people,companies:** retrieve all current+past positions, search whole company, and browse Powerset sets in People ([#1337](https://github.com/powerset-co/powerpacks/issues/1337)) ([1d38deb](https://github.com/powerset-co/powerpacks/commit/1d38deb650a01aa13573ff8e3fbb3bdc035c0a2c))

## [3.79.2](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.79.1...powerpacks-v3.79.2) (2026-12-18)


### Bug Fixes

* **search-ui:** hide soft_union sector fallback and dedupe mirrored hard-trait pills ([#1335](https://github.com/powerset-co/powerpacks/issues/1335)) ([a77622a](https://github.com/powerset-co/powerpacks/commit/a77622a5f7b57a909f655c38073825b44d62eb11))

## [3.79.1](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.79.0...powerpacks-v3.79.1) (2026-12-18)


### Bug Fixes

* **search:** make hard traits strictly UI/UX with zero scoring impact ([#1333](https://github.com/powerset-co/powerpacks/issues/1333)) ([b97f642](https://github.com/powerset-co/powerpacks/commit/b97f642673b53a1a86e99289233fb918785f2bc9))

## [3.79.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.78.0...powerpacks-v3.79.0) (2026-12-18)


### Features

* **leaderboard:** add [@powerset](https://github.com/powerset).co-only Leaderboard page and sidebar link ([#1327](https://github.com/powerset-co/powerpacks/issues/1327)) ([334f199](https://github.com/powerset-co/powerpacks/commit/334f1999b5179f29ba3c1c3df92d7bf8bfc88b89))
* **leaderboard:** show linked Gmail, WhatsApp, and iMessage accounts on hover ([#1332](https://github.com/powerset-co/powerpacks/issues/1332)) ([f858708](https://github.com/powerset-co/powerpacks/commit/f8587089fd3973fdfdd47e23b97416abfb00c358))
* **search:** show filters as hard traits and never LLM-score them ([#1330](https://github.com/powerset-co/powerpacks/issues/1330)) ([56247db](https://github.com/powerset-co/powerpacks/commit/56247dbe1062cecf7413dbf564f5bf8f0a5d00f1))


### Bug Fixes

* **search,support:** accept pure-filter expands with hard traits and pass support prompt on stdin ([#1331](https://github.com/powerset-co/powerpacks/issues/1331)) ([e73fa49](https://github.com/powerset-co/powerpacks/commit/e73fa49628478a24d9029d4b10de8c6e82d44f04))
* **search:** never reuse executed run dirs on duplicate searches ([#1328](https://github.com/powerset-co/powerpacks/issues/1328)) ([21fa0ed](https://github.com/powerset-co/powerpacks/commit/21fa0edec210a4600bb6390253afcd0c44ea2abd))

## [3.78.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.77.1...powerpacks-v3.78.0) (2026-12-17)


### Features

* **gmail,chat:** preset inbox mining (4-tab XLSX) and in-chat artifact viewer with native Save As ([#1326](https://github.com/powerset-co/powerpacks/issues/1326)) ([653910f](https://github.com/powerset-co/powerpacks/commit/653910f63d2182a08919fa217e3965fced2869c8))


### Bug Fixes

* **gmail:** verify active account chip on OAuth consent and log renew_gmail failures ([#1323](https://github.com/powerset-co/powerpacks/issues/1323)) ([f312a29](https://github.com/powerset-co/powerpacks/commit/f312a292032a03508d29459839b8ff212ba632f1))
* **indexing:** make Modal indexing, transfers, and validation resilient to failures ([#1325](https://github.com/powerset-co/powerpacks/issues/1325)) ([0d017a4](https://github.com/powerset-co/powerpacks/commit/0d017a4c5f5c595637c9d887f13f3f5f7add9267))

## [3.77.1](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.77.0...powerpacks-v3.77.1) (2026-12-16)


### Bug Fixes

* **sync-cloud:** raise timeout to 3h and double batch size to 100 with 413 halving ([#1321](https://github.com/powerset-co/powerpacks/issues/1321)) ([875c9fd](https://github.com/powerset-co/powerpacks/commit/875c9fd46f7b350b596fc58e0faa2d0936284fbe))

## [3.77.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.76.4...powerpacks-v3.77.0) (2026-12-16)


### Features

* **gmail:** the person's own Codex and Claude Code get the msgvault MCP server ([#1261](https://github.com/powerset-co/powerpacks/issues/1261)) ([7affe91](https://github.com/powerset-co/powerpacks/commit/7affe914ab004f9aad21e64c4cae59e493d71c4b))
* relay_ask lets cloud sessions ask a teammate's install through the relay key ([#1272](https://github.com/powerset-co/powerpacks/issues/1272)) ([25e71f0](https://github.com/powerset-co/powerpacks/commit/25e71f08701ca58445f06ce831c814ba8a6cd923))


### Bug Fixes

* **indexing:** retry all 5xx (including Cloudflare 520) and preserve Modal caches on pipeline failure ([#1319](https://github.com/powerset-co/powerpacks/issues/1319)) ([b63afa0](https://github.com/powerset-co/powerpacks/commit/b63afa02becf5bc545a63d6aac2ccc44d7b0c2f9))
* **linkedin:** LinkedIn's own Connections.csv export is read past its Notes lines everywhere ([#1269](https://github.com/powerset-co/powerpacks/issues/1269)) ([1f48803](https://github.com/powerset-co/powerpacks/commit/1f488031749e77053bd1b832e1071045ce831e06))

## [3.76.4](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.76.3...powerpacks-v3.76.4) (2026-12-15)


### Bug Fixes

* **accounts:** finish Gmail Reconnect after sign-in without blocking on sync ([#1317](https://github.com/powerset-co/powerpacks/issues/1317)) ([9c89c7a](https://github.com/powerset-co/powerpacks/commit/9c89c7a42d6151999003db7a6604143a4bd3567c))

## [3.76.3](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.76.2...powerpacks-v3.76.3) (2026-12-15)


### Bug Fixes

* **accounts:** show yellow Needs sign-in status on lapsed sources ([#1313](https://github.com/powerset-co/powerpacks/issues/1313)) ([852f824](https://github.com/powerset-co/powerpacks/commit/852f824c2def2c81d986111bafdff77a102dafbb))
* **desktop:** persist setup-done so failed refreshes never reopen onboarding ([#1315](https://github.com/powerset-co/powerpacks/issues/1315)) ([43fb74e](https://github.com/powerset-co/powerpacks/commit/43fb74e1228295cb8d17841847f3ad15bc6ff680))


### Performance Improvements

* **gmail:** eliminate unindexed msgvault sync scans and bump msgvault to 0.22.3-powerset.1 ([#1314](https://github.com/powerset-co/powerpacks/issues/1314)) ([c2c33c8](https://github.com/powerset-co/powerpacks/commit/c2c33c83e072a9cc6143e36f5125e72d33537ddf))

## [3.76.2](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.76.1...powerpacks-v3.76.2) (2026-12-14)


### Bug Fixes

* **gmail:** serialize OAuth callback port and reclaim stale msgvault listeners ([#1311](https://github.com/powerset-co/powerpacks/issues/1311)) ([f47720a](https://github.com/powerset-co/powerpacks/commit/f47720af7a073ec89cb6f5afe07e465b749dfe32))

## [3.76.1](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.76.0...powerpacks-v3.76.1) (2026-12-14)


### Bug Fixes

* **accounts:** eliminate 30s msgvault scan on Accounts, surface Reconnect errors, and focus OAuth browser ([#1309](https://github.com/powerset-co/powerpacks/issues/1309)) ([254caab](https://github.com/powerset-co/powerpacks/commit/254caaba161966cd4ad42bee1ca971e5c7d11994))

## [3.76.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.75.0...powerpacks-v3.76.0) (2026-12-13)


### Features

* **accounts:** make lapsed sign-ins obvious and one-click to relink ([#1307](https://github.com/powerset-co/powerpacks/issues/1307)) ([30224e4](https://github.com/powerset-co/powerpacks/commit/30224e444a9874d84b513a2ff8fc691080077626))


### Bug Fixes

* **refresh:** resilient refresh, real error/cloud reporting, onboard FD limit, and remote-assist diagnostics ([#1306](https://github.com/powerset-co/powerpacks/issues/1306)) ([c2a26d5](https://github.com/powerset-co/powerpacks/commit/c2a26d589eca7870f1cffc0410864685837abd90))

## [3.75.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.74.0...powerpacks-v3.75.0) (2026-12-10)


### Features

* **search:** Climb C2 JD/CE scoring cascade, cached multi-Q screen, calibrated domain judge, and Flex pin confidence ([#1303](https://github.com/powerset-co/powerpacks/issues/1303)) ([5ccd4b2](https://github.com/powerset-co/powerpacks/commit/5ccd4b262c155dcd584f96f99ff007ad34292333))
* **search:** Option 2 flag-free gpt-6-luna low rerank + shared tie-break core (search-core 0.7.0) ([#1305](https://github.com/powerset-co/powerpacks/issues/1305)) ([c360bb6](https://github.com/powerset-co/powerpacks/commit/c360bb632f74b2846ba8dff16d24245765ada3ef))

## [3.74.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.73.0...powerpacks-v3.74.0) (2026-12-09)


### Features

* **search-core:** extract pure company search & people sort helpers (0.5.1) ([#1300](https://github.com/powerset-co/powerpacks/issues/1300)) ([d2c0225](https://github.com/powerset-co/powerpacks/commit/d2c0225cf7f0df0753c2255c3c47195575c34bc5))
* **search:** Climb C1 fast regular-search Decisions pipeline and Layer 0 role exclusion ([#1301](https://github.com/powerset-co/powerpacks/issues/1301)) ([d3a3dcb](https://github.com/powerset-co/powerpacks/commit/d3a3dcb7bf61a43272339a68175103f9a49cd140))
* **sourcing:** school Sales Nav filters, CSV Talent Index/Apollo enrichment, and desktop CSV export ([#1298](https://github.com/powerset-co/powerpacks/issues/1298)) ([1dbc514](https://github.com/powerset-co/powerpacks/commit/1dbc514e22935f6bf5977ef28b3ba9e271f1b9ee))

## [3.73.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.72.0...powerpacks-v3.73.0) (2026-12-08)


### Features

* **accounts:** WhatsApp links by phone number first, with the QR one click away ([#1283](https://github.com/powerset-co/powerpacks/issues/1283)) ([90e7a2a](https://github.com/powerset-co/powerpacks/commit/90e7a2ac0adee226ea5b7ee3b525d7ff1f93221d))
* **companies:** show operator attribution in CompanyView Connected column ([#1299](https://github.com/powerset-co/powerpacks/issues/1299)) ([163dfc7](https://github.com/powerset-co/powerpacks/commit/163dfc7431282a2b5e70e2edb8185b89e060083f))
* **gmail:** every Gmail sync adds Google projects while the mail it has left needs them ([#1277](https://github.com/powerset-co/powerpacks/issues/1277)) ([9a5da78](https://github.com/powerset-co/powerpacks/commit/9a5da78ff4ddf5279ced44b165356da17171f8c3))
* **search-core:** unify location normalization & resolution into packs.search.core.location (0.4.0) ([#1297](https://github.com/powerset-co/powerpacks/issues/1297)) ([fb04557](https://github.com/powerset-co/powerpacks/commit/fb045573a40fea1e9c89fcea9f90b9cbab7778a6))


### Bug Fixes

* **indexing:** no company id 0; a company without a LinkedIn page keys by name with no link ([#1291](https://github.com/powerset-co/powerpacks/issues/1291)) ([bc56a6c](https://github.com/powerset-co/powerpacks/commit/bc56a6c5a1e521c0a6ce0159934dccfbdfc4cda3))
* **whatsapp:** a left group in the participants cache adds no members or counts ([#1295](https://github.com/powerset-co/powerpacks/issues/1295)) ([681ead1](https://github.com/powerset-co/powerpacks/commit/681ead19165af4bf9ccefd12f70fc68650c551c7))
* **whatsapp:** count group members' own messages so active group-only contacts import ([#1293](https://github.com/powerset-co/powerpacks/issues/1293)) ([b428bf8](https://github.com/powerset-co/powerpacks/commit/b428bf893e47b1634df5c42e28ab5f353fc90d44))


### Documentation

* add canonical Search & Entity Product Spec and remove retired docs ([#1296](https://github.com/powerset-co/powerpacks/issues/1296)) ([efb457c](https://github.com/powerset-co/powerpacks/commit/efb457c086585492bce97169ef9b412bcd439610))

## [3.72.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.71.0...powerpacks-v3.72.0) (2026-12-07)


### Features

* **indexing:** deterministic offline company canonicalization, checked-in company_canonical.jsonl, and accent-folded locations ([#1287](https://github.com/powerset-co/powerpacks/issues/1287)) ([87b21d1](https://github.com/powerset-co/powerpacks/commit/87b21d1836490aa90e789e6e2dbea6566d1f6f71))
* sales nav search can load a full roster and filter by time in role ([#1279](https://github.com/powerset-co/powerpacks/issues/1279)) ([a24a6a3](https://github.com/powerset-co/powerpacks/commit/a24a6a35d301a4407b885449b2b740d5d9b6b7d9))


### Bug Fixes

* realize fills warmth for the cloud sync; the scheduled refresh is on by default, weekly ([#1292](https://github.com/powerset-co/powerpacks/issues/1292)) ([7672e76](https://github.com/powerset-co/powerpacks/commit/7672e760fbe7514f4e54cffbfdeba9d48d6f2859))

## [3.71.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.70.0...powerpacks-v3.71.0) (2026-12-06)


### Features

* **design:** rebrand the app to the Powerset site's style ([#1284](https://github.com/powerset-co/powerpacks/issues/1284)) ([70e8a24](https://github.com/powerset-co/powerpacks/commit/70e8a242b0637a5a44f221c903320c31e5fbe61f))
* **search:** expand shared search-core and fix local DuckDB recall, speed, and prior ordering ([#1285](https://github.com/powerset-co/powerpacks/issues/1285)) ([2d6e286](https://github.com/powerset-co/powerpacks/commit/2d6e2864e898521251b0afc744d8aa8a7ac77313))
* **search:** shared search core package; local role search gets cloud's uncapped title fetch ([#1282](https://github.com/powerset-co/powerpacks/issues/1282)) ([c3d5665](https://github.com/powerset-co/powerpacks/commit/c3d56659ae4b7e5ba52d06c22e964282052cff02))
* **search:** unified retrieval orchestrator (search-core 0.3.0) + local DuckDB fixes ([#1286](https://github.com/powerset-co/powerpacks/issues/1286)) ([df76175](https://github.com/powerset-co/powerpacks/commit/df76175290b27fe12ccf578962beb15d60849304))


### Bug Fixes

* **tasks:** stale Gmail sign-in block; a refresh with Messages unreadable no longer fails ([#1280](https://github.com/powerset-co/powerpacks/issues/1280)) ([903a28d](https://github.com/powerset-co/powerpacks/commit/903a28d466558767a9f29391b2e18400286e00a1))

## [3.70.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.69.2...powerpacks-v3.70.0) (2026-12-03)


### Features

* **accounts:** each Gmail mailbox reconnects and removes on Accounts ([#1274](https://github.com/powerset-co/powerpacks/issues/1274)) ([b09f357](https://github.com/powerset-co/powerpacks/commit/b09f357acbabe38d2e7d5c924333c66ba7b49b63))
* **logbook:** Logbook in the side nav, a list of saved logbooks that opens the reader ([#1275](https://github.com/powerset-co/powerpacks/issues/1275)) ([fe6bf7d](https://github.com/powerset-co/powerpacks/commit/fe6bf7d955628cf8701ec86ab34235061c595cd2))


### Bug Fixes

* **install:** setup checks sign-in, keys and a set, not cloud counts ([#1229](https://github.com/powerset-co/powerpacks/issues/1229)) ([f0a531b](https://github.com/powerset-co/powerpacks/commit/f0a531bcaa357afa11184958c4445a52b1a8bae9))

## [3.69.2](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.69.1...powerpacks-v3.69.2) (2026-11-26)


### Bug Fixes

* **chat:** a turn runs the model the picker shows, never an unlisted default ([#1270](https://github.com/powerset-co/powerpacks/issues/1270)) ([6571e75](https://github.com/powerset-co/powerpacks/commit/6571e75de4f32bb034ffc3e28e1524c3111fad08))

## [3.69.1](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.69.0...powerpacks-v3.69.1) (2026-11-24)


### Bug Fixes

* **people:** Delete reaches search at once; remote assist may delete named people ([#1266](https://github.com/powerset-co/powerpacks/issues/1266)) ([14cfe49](https://github.com/powerset-co/powerpacks/commit/14cfe49e26f62e8b44403576538f6eabf13f207a))


### Reverts

* **people:** family no longer gets warmth 4.0 ([#1267](https://github.com/powerset-co/powerpacks/issues/1267)) ([9e3a4bb](https://github.com/powerset-co/powerpacks/commit/9e3a4bbe222671e050f42bf3aac6ae0c124cc0c2))

## [3.69.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.68.2...powerpacks-v3.69.0) (2026-11-21)


### Features

* **search:** a set search's drawer loads the full profile on open; who-knows-them is fetched once ([#1265](https://github.com/powerset-co/powerpacks/issues/1265)) ([a6ea7a7](https://github.com/powerset-co/powerpacks/commit/a6ea7a776d5f238bad82cdd19354837e29fd4d6d))


### Bug Fixes

* **search:** gpt-6 models get their reasoning effort; one check decides it ([#1263](https://github.com/powerset-co/powerpacks/issues/1263)) ([f1d13a0](https://github.com/powerset-co/powerpacks/commit/f1d13a0cae08cbe7dc2183119b05c27b440038d8))

## [3.68.2](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.68.1...powerpacks-v3.68.2) (2026-11-21)


### Bug Fixes

* **search:** a query that names only a field ("people with semiconductor experience") gets a role ([#1256](https://github.com/powerset-co/powerpacks/issues/1256)) ([81b5cfb](https://github.com/powerset-co/powerpacks/commit/81b5cfb78ea85bd788b8b9920cb0630c9f8823ab))

## [3.68.1](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.68.0...powerpacks-v3.68.1) (2026-11-20)


### Bug Fixes

* **index:** the wait for the cloud index build survives a network error and a sleeping Mac ([#1254](https://github.com/powerset-co/powerpacks/issues/1254)) ([d0a82df](https://github.com/powerset-co/powerpacks/commit/d0a82df958aa4660e3fb975fa21ffe4c0b2b6a3e))

## [3.68.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.67.1...powerpacks-v3.68.0) (2026-11-20)


### Features

* **chat:** the chat reads and drafts in the Gmail archive through msgvault, and defaults to the user's own Codex model ([#1243](https://github.com/powerset-co/powerpacks/issues/1243)) ([f5b127d](https://github.com/powerset-co/powerpacks/commit/f5b127d16ed856b08bf4ac0c1bfdb172d70dd4f1))


### Bug Fixes

* **search:** a set search drops places the query did not mean ("York" for "New York") ([#1252](https://github.com/powerset-co/powerpacks/issues/1252)) ([bc2588d](https://github.com/powerset-co/powerpacks/commit/bc2588d0ff54ef35a4650286e927b3dd0e395ee0))
* **search:** Get mutuals also looks up a first-degree connection ([#1246](https://github.com/powerset-co/powerpacks/issues/1246)) ([7c08410](https://github.com/powerset-co/powerpacks/commit/7c08410332fa5b7b8160076c6b9a3efd43febfdb))

## [3.67.1](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.67.0...powerpacks-v3.67.1) (2026-11-20)


### Bug Fixes

* **search:** a finished Run Search drops its buttons and question, and the agent replies ([#1248](https://github.com/powerset-co/powerpacks/issues/1248)) ([cd92ba1](https://github.com/powerset-co/powerpacks/commit/cd92ba1f0ba706940c10778f5fef17931367c3fe))

## [3.67.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.66.0...powerpacks-v3.67.0) (2026-11-20)


### Features

* **gmail:** the first sync reads through several Google projects at once, and the console "Create client" stall is fixed ([#1244](https://github.com/powerset-co/powerpacks/issues/1244)) ([af1cf56](https://github.com/powerset-co/powerpacks/commit/af1cf56ab3145c9db275d974a660bfcb35f7927d))


### Bug Fixes

* **search:** deep search's compile and run commands take the run's --set-id ([#1249](https://github.com/powerset-co/powerpacks/issues/1249)) ([b214865](https://github.com/powerset-co/powerpacks/commit/b214865e5856107659ee22804df75c31cde1926a))

## [3.66.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.65.0...powerpacks-v3.66.0) (2026-11-19)


### Features

* **gmail:** the app ships the powerset-co msgvault fork: about 95 messages a minute, a count that moves every 100 ([#1232](https://github.com/powerset-co/powerpacks/issues/1232)) ([d0f7fa7](https://github.com/powerset-co/powerpacks/commit/d0f7fa79d0a91d234ae93b03b6320ca9029d86ed))
* **index:** the build stores each person's full profile; local search reads it and sync sends it ([#1237](https://github.com/powerset-co/powerpacks/issues/1237)) ([09af12b](https://github.com/powerset-co/powerpacks/commit/09af12bf3fcdc4d2f5becd86de36d1eeb9e957c6))
* **logbook:** update saved logbooks in the scheduled refresh ([#1238](https://github.com/powerset-co/powerpacks/issues/1238)) ([7fe41de](https://github.com/powerset-co/powerpacks/commit/7fe41deacefa7e6dabcf46f640dd8f354961e68b))
* **people:** the owner's family is the top warmth ([#1235](https://github.com/powerset-co/powerpacks/issues/1235)) ([75b3799](https://github.com/powerset-co/powerpacks/commit/75b379927cceab10b703cfb4e1c77dec5cba7282))
* **refresh:** a Powerset team refresh ends by uploading the network to the cloud ([#1236](https://github.com/powerset-co/powerpacks/issues/1236)) ([c8d0a9c](https://github.com/powerset-co/powerpacks/commit/c8d0a9c0ebc16df8df99ccabe76c7b9615befe49))
* **search:** Powerpacks expands every query itself; a set search calls resolve then execute ([#1241](https://github.com/powerset-co/powerpacks/issues/1241)) ([5c9935a](https://github.com/powerset-co/powerpacks/commit/5c9935a071a81e6d1b37b3651ec75df7f7d66dda))


### Bug Fixes

* **gmail:** the bundled msgvault fork is numbered above 0.22.0 so it replaces a running older one ([#1234](https://github.com/powerset-co/powerpacks/issues/1234)) ([54a70ec](https://github.com/powerset-co/powerpacks/commit/54a70ec2d1e93a385e8c40efa46bda931aed3703))
* **gmail:** the Google Cloud sign-in is done when the browser reaches gcloud's callback ([#1231](https://github.com/powerset-co/powerpacks/issues/1231)) ([ba1c664](https://github.com/powerset-co/powerpacks/commit/ba1c664819e4d111595cc501b121d780467b8704))
* **onboarding:** the ChatGPT screen is one line and one button ([#1230](https://github.com/powerset-co/powerpacks/issues/1230)) ([d2f9b06](https://github.com/powerset-co/powerpacks/commit/d2f9b06b2f14003f5689df388bbc3a4c41276ef7))
* **refresh:** the page server raises its open-file limit so a refresh from the Mac app does not run out ([#1239](https://github.com/powerset-co/powerpacks/issues/1239)) ([b561455](https://github.com/powerset-co/powerpacks/commit/b561455d4f7dd03e367952e8d05933830f4acd6d))
* **remote assist:** a teammate's agent starts the app's own workflows when asked ([#1245](https://github.com/powerset-co/powerpacks/issues/1245)) ([2c0d067](https://github.com/powerset-co/powerpacks/commit/2c0d06736e431a59f92ae5074c094670564994cf))
* **search:** a set search sends every company and school id; a long query no longer fails ([#1240](https://github.com/powerset-co/powerpacks/issues/1240)) ([a617578](https://github.com/powerset-co/powerpacks/commit/a6175787355e1df18d350f4cec7f56b26eb2fef9))


### Documentation

* **search:** the docs map and the filter README match the merged search flow ([#1242](https://github.com/powerset-co/powerpacks/issues/1242)) ([9f9f8ce](https://github.com/powerset-co/powerpacks/commit/9f9f8ce21bc0e577859c9a31182deb659c10af72))

## [3.65.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.64.1...powerpacks-v3.65.0) (2026-11-18)


### Features

* **search:** the Powerset API ranks a set search and the app downloads the results to files ([#1227](https://github.com/powerset-co/powerpacks/issues/1227)) ([37a1889](https://github.com/powerset-co/powerpacks/commit/37a188936554da90ed40ab1c5cbe90b9f3ada206))
* **search:** the results toolbar has a search box for a name, or a title or company the person matched on ([#1222](https://github.com/powerset-co/powerpacks/issues/1222)) ([92e67ca](https://github.com/powerset-co/powerpacks/commit/92e67ca32e9d5b47e41def2a9d8051eb497cbcf2))

## [3.64.1](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.64.0...powerpacks-v3.64.1) (2026-11-17)


### Bug Fixes

* **search:** a local search that names an industry as a skill asks for that industry's companies ([#1226](https://github.com/powerset-co/powerpacks/issues/1226)) ([c7be482](https://github.com/powerset-co/powerpacks/commit/c7be482df3f4216e47b529d8e9e22acbce2c66cc))
* **server:** a page that hangs up before its answer is not a failed request ([#1224](https://github.com/powerset-co/powerpacks/issues/1224)) ([cdd1c62](https://github.com/powerset-co/powerpacks/commit/cdd1c624e351cb63000496ffd6ae9535617507f9))

## [3.64.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.63.0...powerpacks-v3.64.0) (2026-11-17)


### Features

* **search:** a local industry search asks Luna which companies match the description ([#1220](https://github.com/powerset-co/powerpacks/issues/1220)) ([f443a4a](https://github.com/powerset-co/powerpacks/commit/f443a4ac137e86b3f1523a919ab395cb87efa908))


### Bug Fixes

* **agent:** AGENTS.md and every skill use the app's folder, ~/.powerpacks/app ([#1164](https://github.com/powerset-co/powerpacks/issues/1164)) ([33f4770](https://github.com/powerset-co/powerpacks/commit/33f4770169512bfa1ad3def216da542b3101e182))
* **search:** a local search over 500 matching companies no longer crashes when the cross-encoder is skipped ([#1223](https://github.com/powerset-co/powerpacks/issues/1223)) ([78d9ed9](https://github.com/powerset-co/powerpacks/commit/78d9ed94b230881bb6433868776bedd196c82390))
* **search:** the expander reports the model each extractor ran on ([#1217](https://github.com/powerset-co/powerpacks/issues/1217)) ([8e1286a](https://github.com/powerset-co/powerpacks/commit/8e1286a959fe9bc31dcdf9c8592c8dd85eee88de))

## [3.63.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.62.0...powerpacks-v3.63.0) (2026-11-17)


### Features

* **search:** Get mutuals in the search result drawer ([#1178](https://github.com/powerset-co/powerpacks/issues/1178)) ([2a32f0b](https://github.com/powerset-co/powerpacks/commit/2a32f0ba91419e721c6b35dd9392af8f1e92251e))


### Bug Fixes

* **gmail:** setup accepts the Google Cloud Terms, waits out slow Console loads, and finishes Gmail consent by itself ([#1203](https://github.com/powerset-co/powerpacks/issues/1203)) ([8b8a462](https://github.com/powerset-co/powerpacks/commit/8b8a462b13607e94840d2a16ee56da708ff45238))

## [3.62.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.61.1...powerpacks-v3.62.0) (2026-11-17)


### Features

* **indexing:** save Powerset Taste scores (people and companies) into the local index ([#1183](https://github.com/powerset-co/powerpacks/issues/1183)) ([2c09a1d](https://github.com/powerset-co/powerpacks/commit/2c09a1db834edbcbd882e36c4d3eb402a1c59790))
* **qa:** run the desktop QA scenarios headless in WebKit (--browser) ([#1120](https://github.com/powerset-co/powerpacks/issues/1120)) ([96c7ca7](https://github.com/powerset-co/powerpacks/commit/96c7ca7dbb50c368e25881991120ad98b7bbc8be))
* **search:** a cloud result shows the highest warmth any member has with the person; hover lists each member's ([#1213](https://github.com/powerset-co/powerpacks/issues/1213)) ([ef88048](https://github.com/powerset-co/powerpacks/commit/ef88048b135b03a17af2ac0d18cccb1a8ee5c0ca))
* **sync:** sync this install's network to the Powerset cloud through network-search-api ([#1202](https://github.com/powerset-co/powerpacks/issues/1202)) ([a89c29c](https://github.com/powerset-co/powerpacks/commit/a89c29caf6da7151d566fba019fa135c7f841da1))


### Bug Fixes

* **gmail:** the sync count gets its total from Gmail, so "N of M messages" and the time left show again ([#1214](https://github.com/powerset-co/powerpacks/issues/1214)) ([884c042](https://github.com/powerset-co/powerpacks/commit/884c04228d31a55d0b758ebf992379647f76ec42))
* **gmail:** the sync paces under Gmail's quota, so Gmail stops refusing it and ending the run ([#1215](https://github.com/powerset-co/powerpacks/issues/1215)) ([f48e459](https://github.com/powerset-co/powerpacks/commit/f48e4597e58598a0e2e36fd93914a50ea339dbee))
* **linkedin:** the mutuals guardrails hold: errors are not cached, a slow down ends the day, one budget per Mac ([#1179](https://github.com/powerset-co/powerpacks/issues/1179)) ([895b145](https://github.com/powerset-co/powerpacks/commit/895b145793a564c1412dbf58efa3d1d832a0eab0))
* **people:** the People row's photo link is the newest fetched profile's ([#1208](https://github.com/powerset-co/powerpacks/issues/1208)) ([8e37351](https://github.com/powerset-co/powerpacks/commit/8e373514adfb87b89c255a4a9f701b26d1174227))
* **setup:** a checklist row keeps its name when it finishes; its result sits beside it ([#1212](https://github.com/powerset-co/powerpacks/issues/1212)) ([687087a](https://github.com/powerset-co/powerpacks/commit/687087a9da0b6370d6ded1a25c00d2f001c591e9))
* **tasks:** See progress sits in the running run's row, not beside the schedule pickers ([#1211](https://github.com/powerset-co/powerpacks/issues/1211)) ([f2d78b5](https://github.com/powerset-co/powerpacks/commit/f2d78b511947605374952d409c213fdee337a8cd))


### Performance Improvements

* **companies:** the list takes each company's people count from the directory query ([#1207](https://github.com/powerset-co/powerpacks/issues/1207)) ([9eff94c](https://github.com/powerset-co/powerpacks/commit/9eff94cbf19a12b044e5e0367db56e5161de85b9))
* **sync-cloud:** fingerprint inside DuckDB; fix the CLI ([#1206](https://github.com/powerset-co/powerpacks/issues/1206)) ([9b7b206](https://github.com/powerset-co/powerpacks/commit/9b7b206bcbc43fe60d015cfd910b5eb0edb7e58a))

## [3.61.1](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.61.0...powerpacks-v3.61.1) (2026-11-14)


### Bug Fixes

* **linkedin:** connection pictures are fetched with a User-Agent, so they are saved ([#1196](https://github.com/powerset-co/powerpacks/issues/1196)) ([73984a9](https://github.com/powerset-co/powerpacks/commit/73984a97f737a70f8188c463bcced8e08293128e))
* **linkedin:** read connections from LinkedIn's paged API, writing each page as it lands ([#1197](https://github.com/powerset-co/powerpacks/issues/1197)) ([22a19f1](https://github.com/powerset-co/powerpacks/commit/22a19f12e5373c6ee84545a3b92f4457a0432d1c))
* **refresh:** LinkedIn counts as connected once its sign-in is saved; agents sync through the app ([#1201](https://github.com/powerset-co/powerpacks/issues/1201)) ([fd38026](https://github.com/powerset-co/powerpacks/commit/fd38026fb59955db775ab74326fc65ba91ac361d))
* **setup:** a refresh of some sources keeps the other chosen sources in the saved command ([#1198](https://github.com/powerset-co/powerpacks/issues/1198)) ([a5e9056](https://github.com/powerset-co/powerpacks/commit/a5e90561bb9f2403d99ed63a454482e27c1193d9))

## [3.61.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.60.0...powerpacks-v3.61.0) (2026-11-13)


### ⚠ BREAKING CHANGES

* **search:** the search scope is an argument, never the environment or .env ([#1188](https://github.com/powerset-co/powerpacks/issues/1188))

### Features

* **accounts:** each Gmail mailbox is a badge, with a rule between mailboxes ([#1177](https://github.com/powerset-co/powerpacks/issues/1177)) ([3d9a79c](https://github.com/powerset-co/powerpacks/commit/3d9a79c14a6e2a6c9e882d3f9d84d9c3a0be8046))
* **accounts:** Grow your network card while a linked message source has never been imported ([#1187](https://github.com/powerset-co/powerpacks/issues/1187)) ([7af9299](https://github.com/powerset-co/powerpacks/commit/7af929921454bdff2202cbe76b780469d9ce1d15))
* **search:** the search scope is an argument, never the environment or .env ([#1188](https://github.com/powerset-co/powerpacks/issues/1188)) ([ed51a4e](https://github.com/powerset-co/powerpacks/commit/ed51a4ef70c7594489e6c83a68f145490af5885b))


### Bug Fixes

* **accounts:** a mailbox added on Accounts shows without a reload ([#1176](https://github.com/powerset-co/powerpacks/issues/1176)) ([381cd3b](https://github.com/powerset-co/powerpacks/commit/381cd3bdf4708c55ef8fdb723e3820529e3f43af))
* **chat:** the access pill reads Ask First when Full access is off ([#1184](https://github.com/powerset-co/powerpacks/issues/1184)) ([6d1d8af](https://github.com/powerset-co/powerpacks/commit/6d1d8af225b562f35a7277ba670e65cbff7de1d6))
* **chat:** the search card's header stacks when the chat is narrow ([#1185](https://github.com/powerset-co/powerpacks/issues/1185)) ([bafb36f](https://github.com/powerset-co/powerpacks/commit/bafb36f5f09361825b56928f7f709ac271a93ddb))
* **linkedin:** a crashed connections tab keeps what it read and asks for the export ([#1195](https://github.com/powerset-co/powerpacks/issues/1195)) ([71bccea](https://github.com/powerset-co/powerpacks/commit/71bcceac27611d34433c6d3cbb7fc569d3fdb77a))
* **login:** a finished sign-in pulls the runtime keys into .env ([#1189](https://github.com/powerset-co/powerpacks/issues/1189)) ([c877037](https://github.com/powerset-co/powerpacks/commit/c877037f547e0b29fab4f5c166da9c57bfc85642))
* **login:** the sign-in itself pulls the runtime keys; Set up only reads them ([#1194](https://github.com/powerset-co/powerpacks/issues/1194)) ([05d576e](https://github.com/powerset-co/powerpacks/commit/05d576ec95cef0984ce7312838195f687d8e7455))
* **people:** a checked Hide LinkedIn-only people always hides them ([#1192](https://github.com/powerset-co/powerpacks/issues/1192)) ([154054a](https://github.com/powerset-co/powerpacks/commit/154054ac50d4e9ba7be69aa34c8415f78829ef92))
* **people:** an undecided LinkedIn-only person counts and lists as Keep, not Not assessed ([#1193](https://github.com/powerset-co/powerpacks/issues/1193)) ([e60fa1e](https://github.com/powerset-co/powerpacks/commit/e60fa1eb15828e34c40115185e0c82c0db673bd8))
* **search:** a failed or stopped refine shows as failed in the chat, with Retry ([#1182](https://github.com/powerset-co/powerpacks/issues/1182)) ([ffe7a6a](https://github.com/powerset-co/powerpacks/commit/ffe7a6a0cc220f8d8435b7c8f5420c759b665509))
* **search:** ask for a role keyword before running a search whose keywords were removed ([#1181](https://github.com/powerset-co/powerpacks/issues/1181)) ([6643d38](https://github.com/powerset-co/powerpacks/commit/6643d38c28842bca26313642e7f582eb8febbd99))
* **search:** prepare runs without --set-id; leftover local-index callers pass the index as an argument ([#1190](https://github.com/powerset-co/powerpacks/issues/1190)) ([7d717fe](https://github.com/powerset-co/powerpacks/commit/7d717fe0da0ad8f468ad3ed9ab5c69c3755bb746))
* **search:** the skill's backend check reads the chat's scope, not a leftover .env line ([#1186](https://github.com/powerset-co/powerpacks/issues/1186)) ([0cf4944](https://github.com/powerset-co/powerpacks/commit/0cf49444cf5490767804942ba75c11a9c6770fc5))
* **sets:** any failure listing sets keeps Local in the picker; no Delete on the personal set ([#1180](https://github.com/powerset-co/powerpacks/issues/1180)) ([4fcbac4](https://github.com/powerset-co/powerpacks/commit/4fcbac4971a78741076885842d5a2357cd00acff))
* **sets:** the Sets page picks a set with the chat's Search-in picker ([#1174](https://github.com/powerset-co/powerpacks/issues/1174)) ([f0f7b73](https://github.com/powerset-co/powerpacks/commit/f0f7b737723e133ddfed9b8c21ca791e0d9d77e1))


### Miscellaneous Chores

* release 3.61.0, not 4.0.0 ([30e3f59](https://github.com/powerset-co/powerpacks/commit/30e3f59fdfa75cbf022a53f9aa67fd0e8a2aa6f1))

## [3.60.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.59.0...powerpacks-v3.60.0) (2026-11-13)


### Features

* **sales-nav:** the pipeline calls Sales Navigator itself, cloud by set or through the user's own session ([#1165](https://github.com/powerset-co/powerpacks/issues/1165)) ([0895619](https://github.com/powerset-co/powerpacks/commit/08956191337f6e9da648f6ee0d8ad331c47f78b6))


### Bug Fixes

* **search:** the picker offers the local index when the sets cannot be listed ([#1173](https://github.com/powerset-co/powerpacks/issues/1173)) ([9494ff6](https://github.com/powerset-co/powerpacks/commit/9494ff611721809ab478afba35b18c9f1d1f80ca))
* **sets:** list sets through the Powerset API, and a failed set action says why ([#1168](https://github.com/powerset-co/powerpacks/issues/1168)) ([6d42a49](https://github.com/powerset-co/powerpacks/commit/6d42a499d07386604d0d861feb82932e7c24da7c))


### Documentation

* **agents:** route people asks by the query, examples in the table ([#1169](https://github.com/powerset-co/powerpacks/issues/1169)) ([f9bc745](https://github.com/powerset-co/powerpacks/commit/f9bc745c3e050145eb1ba296b3e6eaf2bf4f9464))
* **search:** the network first, Sales Navigator when it comes up short ([#1167](https://github.com/powerset-co/powerpacks/issues/1167)) ([e68896f](https://github.com/powerset-co/powerpacks/commit/e68896fcf9b99c81b93f831fc6e04816d64b8f7a))

## [3.59.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.58.1...powerpacks-v3.59.0) (2026-11-12)


### Features

* **linkedin:** mutual connections and Sales Navigator from the user's own session ([#1162](https://github.com/powerset-co/powerpacks/issues/1162)) ([f24395a](https://github.com/powerset-co/powerpacks/commit/f24395a2b97294e9d1d74a648ebb3b90a575f7be))
* **searches:** a refined row stacks the Rerank Insight over its traits, as the cloud app does ([#1161](https://github.com/powerset-co/powerpacks/issues/1161)) ([664bcaf](https://github.com/powerset-co/powerpacks/commit/664bcafa15714d2f42d469756b6a12fc8218f59d))


### Bug Fixes

* **searches:** a qualitative refine keeps the order and trait score; no score beside the Rerank Insight ([#1163](https://github.com/powerset-co/powerpacks/issues/1163)) ([7fdcada](https://github.com/powerset-co/powerpacks/commit/7fdcada801a41afbd192ca1e235f2be0d401c755))
* **searches:** the page shows a pond's people in their saved order, so a sort step sorts ([#1160](https://github.com/powerset-co/powerpacks/issues/1160)) ([7117b29](https://github.com/powerset-co/powerpacks/commit/7117b29469075761869760aee5bf476215e8d250))


### Performance Improvements

* **companies:** the directory answers in one narrow read at 50k companies, and a positions filter no longer probes the profile link ([#1158](https://github.com/powerset-co/powerpacks/issues/1158)) ([dd4e6b5](https://github.com/powerset-co/powerpacks/commit/dd4e6b5db4d87159d1db4bfbc12ab97fa6dc0fc4))

## [3.58.1](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.58.0...powerpacks-v3.58.1) (2026-11-11)


### Bug Fixes

* **searches:** a refine step is named by its label alone; the agent writes "people under 40", not the user's sentence ([#1156](https://github.com/powerset-co/powerpacks/issues/1156)) ([f5809ef](https://github.com/powerset-co/powerpacks/commit/f5809ef9208ad56236539bf630df94e22d916a3d))

## [3.58.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.57.0...powerpacks-v3.58.0) (2026-11-11)


### Features

* **app:** New Set and delete on the Sets page, through the Powerset API ([#1151](https://github.com/powerset-co/powerpacks/issues/1151)) ([18d4816](https://github.com/powerset-co/powerpacks/commit/18d4816afbf333aaaed3b0ceb7234512c6eddb1c))
* **app:** Sets page is back: the local index and your Powerset sets ([#1146](https://github.com/powerset-co/powerpacks/issues/1146)) ([6f39171](https://github.com/powerset-co/powerpacks/commit/6f3917104139fc0374ab0451bbbf8f2dc710b8ec))
* **search:** a hard refine criterion is SQL over the rows showing, the judge only for qualitative ones ([#1147](https://github.com/powerset-co/powerpacks/issues/1147)) ([a5cf413](https://github.com/powerset-co/powerpacks/commit/a5cf413913561c48aa0ed5f1f4fd99f35aa3a5b9))
* **search:** the refine SQL tables match the cloud's; refine.md carries the cloud's routing and examples ([#1150](https://github.com/powerset-co/powerpacks/issues/1150)) ([1380c39](https://github.com/powerset-co/powerpacks/commit/1380c3931876742f0f5e4c2a0e0feb4af3072a65))


### Bug Fixes

* **searches:** no score change arrows on a refined step, and no read of the step before ([#1155](https://github.com/powerset-co/powerpacks/issues/1155)) ([2de6c83](https://github.com/powerset-co/powerpacks/commit/2de6c83e3e558c8320dc9d9ee982eff6eb36a01d))
* **searches:** pond score and reasoning only on a refined step, traits on the original ([#1154](https://github.com/powerset-co/powerpacks/issues/1154)) ([7b77a06](https://github.com/powerset-co/powerpacks/commit/7b77a0687315ad8cddd65527521b3beeab996087))
* **search:** every refine step record carries sql, the client type and fixtures agree ([#1149](https://github.com/powerset-co/powerpacks/issues/1149)) ([f6b5b81](https://github.com/powerset-co/powerpacks/commit/f6b5b812269cd1d531392682835113bed19bea54))
* **sets:** the set selector and New Set sit on the subtitle row, the title row is the title alone ([#1152](https://github.com/powerset-co/powerpacks/issues/1152)) ([07b5cd3](https://github.com/powerset-co/powerpacks/commit/07b5cd34ebc2c05e2868b90904adc8b840bbf721))
* **ui:** Warmth stays on People, LinkedIn mark after the name, Companies list sorts ([#1153](https://github.com/powerset-co/powerpacks/issues/1153)) ([da0ee9e](https://github.com/powerset-co/powerpacks/commit/da0ee9ea0181d45863ceb5bda720cb00540239d9))

## [3.57.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.56.2...powerpacks-v3.57.0) (2026-11-11)


### Features

* **chat:** Run Search runs the search itself; card edits stay out of the chat ([#1129](https://github.com/powerset-co/powerpacks/issues/1129)) ([da03ec5](https://github.com/powerset-co/powerpacks/commit/da03ec5a42cc13c6ca5d1f5b4f5901c88df11e95))
* **companies:** Companies page in the app, local index or a Powerset set ([#1133](https://github.com/powerset-co/powerpacks/issues/1133)) ([88a8409](https://github.com/powerset-co/powerpacks/commit/88a8409328d2f5356538b2180d0c48f922800514))
* configurable gateway and OpenAI base URLs for local mocks ([#1128](https://github.com/powerset-co/powerpacks/issues/1128)) ([4c73588](https://github.com/powerset-co/powerpacks/commit/4c73588c32756e2f0c1ba8d801102c8382d2bfe4))
* **people:** default the People list to warmest first ([#1140](https://github.com/powerset-co/powerpacks/issues/1140)) ([c1a08e9](https://github.com/powerset-co/powerpacks/commit/c1a08e90f53e5f230a2c53eccf2ad41e98c411a7))
* **search:** refine a finished search in chat: step cards, tag trail, go back ([#1135](https://github.com/powerset-co/powerpacks/issues/1135)) ([eff6a03](https://github.com/powerset-co/powerpacks/commit/eff6a036232b4d8f626b0ffa536b12a6d633697d))
* **search:** refine steps on a quick search (pipeline + run record) ([#1132](https://github.com/powerset-co/powerpacks/issues/1132)) ([c304d73](https://github.com/powerset-co/powerpacks/commit/c304d73ff3c26911301896bb981546fc0abde476))
* **search:** roomier result rows; the search's filters fold under its title ([#1134](https://github.com/powerset-co/powerpacks/issues/1134)) ([0f8fb1e](https://github.com/powerset-co/powerpacks/commit/0f8fb1e4adef0733671bcb23cfe872d693b6757e))
* **search:** row sources at the name line's right end; feedback flag after the tag + and pin ([#1138](https://github.com/powerset-co/powerpacks/issues/1138)) ([7cb40fc](https://github.com/powerset-co/powerpacks/commit/7cb40fc8dda3e7763eb48da865b68aeae1db3a20))


### Bug Fixes

* **companies:** local list shows LinkedIn companies, most people first, then size ([#1139](https://github.com/powerset-co/powerpacks/issues/1139)) ([f2f09ee](https://github.com/powerset-co/powerpacks/commit/f2f09ee39020d09a9a98e9601ae6b93461b70b50))
* **relay:** poll the inbox and announce presence for every signed-in install ([#1142](https://github.com/powerset-co/powerpacks/issues/1142)) ([712ba96](https://github.com/powerset-co/powerpacks/commit/712ba96662bfbbb4a4a1e512873ece25e72db888))
* **search:** busy row sources wrap to a second line beside the chat instead of clipping ([#1141](https://github.com/powerset-co/powerpacks/issues/1141)) ([6299bee](https://github.com/powerset-co/powerpacks/commit/6299beed383e2d48b2d186bfad77df8bcededd87))
* **search:** deep search no longer dies resolving the hiring company's context ([#1144](https://github.com/powerset-co/powerpacks/issues/1144)) ([0abd257](https://github.com/powerset-co/powerpacks/commit/0abd257f5b4f40bcd9bfb9e8befa6475f2ce5c76))
* **search:** no company logos in result rows; a missing logo is an empty square ([#1130](https://github.com/powerset-co/powerpacks/issues/1130)) ([ba19030](https://github.com/powerset-co/powerpacks/commit/ba19030146a87a767de1ace88f85af0186efa7d0))
* **search:** Powerset-set people searches no longer fail on company logos ([#1136](https://github.com/powerset-co/powerpacks/issues/1136)) ([6d74cf3](https://github.com/powerset-co/powerpacks/commit/6d74cf3dc7a5e40c6eea8068b6ac4bf3bd93c70d))
* **tasks:** show run duration on hover, drop the repeated detail line ([#1126](https://github.com/powerset-co/powerpacks/issues/1126)) ([d8713e3](https://github.com/powerset-co/powerpacks/commit/d8713e3a62b3e9a8c9ae760a94ab62191da06e32))

## [3.56.2](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.56.1...powerpacks-v3.56.2) (2026-11-07)


### Performance Improvements

* **deep-context:** collect reads WhatsApp contacts and groups once per run ([#1118](https://github.com/powerset-co/powerpacks/issues/1118)) ([a90b01f](https://github.com/powerset-co/powerpacks/commit/a90b01fc126ed2473d9645c8906f206f19592d39))

## [3.56.1](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.56.0...powerpacks-v3.56.1) (2026-11-06)


### Bug Fixes

* **indexing:** keep expired company logo links; the gateway serves them ([#1117](https://github.com/powerset-co/powerpacks/issues/1117)) ([8165147](https://github.com/powerset-co/powerpacks/commit/81651470534bc705f2557f69db1961b6934de9f7))


### Performance Improvements

* **deep-context:** collect reads Gmail bodies only for the rows it keeps ([#1123](https://github.com/powerset-co/powerpacks/issues/1123)) ([0d209e2](https://github.com/powerset-co/powerpacks/commit/0d209e2ea76fae17f76f64828338dfdf24c19316))
* **deep-context:** collect reads people in 8 worker processes ([#1125](https://github.com/powerset-co/powerpacks/issues/1125)) ([70f612d](https://github.com/powerset-co/powerpacks/commit/70f612da8d26bdf87b75780433b941dd3144a7ce))

## [3.56.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.55.6...powerpacks-v3.56.0) (2026-11-06)


### Features

* **search:** screen pasted-JD candidates with Luna Decisions, drop TypeSafe ([#1110](https://github.com/powerset-co/powerpacks/issues/1110)) ([d9af7a9](https://github.com/powerset-co/powerpacks/commit/d9af7a9fb32b9b4eb437a4be9405f6009b9ea588))


### Bug Fixes

* **people:** the drawer timeline reads newest first ([#1122](https://github.com/powerset-co/powerpacks/issues/1122)) ([5240a74](https://github.com/powerset-co/powerpacks/commit/5240a74d532bb410024f6b98a8e82dbe33e8ae4e))

## [3.55.6](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.55.5...powerpacks-v3.55.6) (2026-11-06)


### Bug Fixes

* **indexing:** a company whose logo link expired is fetched live, past the gateway's year-old copy ([#1115](https://github.com/powerset-co/powerpacks/issues/1115)) ([2d618ea](https://github.com/powerset-co/powerpacks/commit/2d618ea4d680d065d53442981562e2d6aaa8d6bc))

## [3.55.5](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.55.4...powerpacks-v3.55.5) (2026-11-06)


### Bug Fixes

* **indexing:** a company logo link that has expired is no logo; its payload is bought again ([#1113](https://github.com/powerset-co/powerpacks/issues/1113)) ([7924631](https://github.com/powerset-co/powerpacks/commit/7924631710546be0bdbdef256de90763f858f41e))

## [3.55.4](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.55.3...powerpacks-v3.55.4) (2026-11-06)


### Bug Fixes

* **refresh:** skip index rebuilds for new message counts; stop re-buying gone companies ([#1111](https://github.com/powerset-co/powerpacks/issues/1111)) ([dcac3da](https://github.com/powerset-co/powerpacks/commit/dcac3da9526b50b421da480c34bd863c600c6edc))

## [3.55.3](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.55.2...powerpacks-v3.55.3) (2026-11-06)


### Bug Fixes

* **whatsapp:** keep known groups in the participants cache; ask only for new ones ([#1108](https://github.com/powerset-co/powerpacks/issues/1108)) ([d021dfe](https://github.com/powerset-co/powerpacks/commit/d021dfeafa8f939b9fca37ee5d292fe6c2f9341e))

## [3.55.2](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.55.1...powerpacks-v3.55.2) (2026-11-06)


### Bug Fixes

* **whatsapp:** a refresh is the incremental sync alone; depth only on first import ([#1106](https://github.com/powerset-co/powerpacks/issues/1106)) ([43b5164](https://github.com/powerset-co/powerpacks/commit/43b5164f2b1fad50f6ba508ae33c535590ff08d9))

## [3.55.1](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.55.0...powerpacks-v3.55.1) (2026-11-06)


### Bug Fixes

* **accounts, tasks:** original Accounts intro; one-line run summary; a stopped run keeps what stopped it ([#1104](https://github.com/powerset-co/powerpacks/issues/1104)) ([699f4fe](https://github.com/powerset-co/powerpacks/commit/699f4fe56bb990cc688b4297bb48de9f9ddc2e8b))
* **indexing:** company logos come back; failed lookups are not cached ([#1105](https://github.com/powerset-co/powerpacks/issues/1105)) ([9c00f0a](https://github.com/powerset-co/powerpacks/commit/9c00f0aa90c7287dff16075549cfb4d17853592e))
* **people:** drop unknown, Minor, How you met and Function; plain Relationship and warmth ([#1101](https://github.com/powerset-co/powerpacks/issues/1101)) ([28e1a03](https://github.com/powerset-co/powerpacks/commit/28e1a03ae40a37abc11f963e7864663edfd9c732))
* **web:** rename Reconnect Powerset to Switch Accounts ([#1097](https://github.com/powerset-co/powerpacks/issues/1097)) ([6a1e829](https://github.com/powerset-co/powerpacks/commit/6a1e8298abcbee9b4732ed1d356083389211b73d))
* **whatsapp:** uncap incremental sync; read a year of group messages into dossiers ([#1088](https://github.com/powerset-co/powerpacks/issues/1088)) ([64394ca](https://github.com/powerset-co/powerpacks/commit/64394cad875cf4814fec3c25ca6edf9b906b32e1))

## [3.55.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.54.0...powerpacks-v3.55.0) (2026-11-05)


### Features

* **deep-context:** read small WhatsApp groups into dossiers ([#1066](https://github.com/powerset-co/powerpacks/issues/1066)) ([e94762f](https://github.com/powerset-co/powerpacks/commit/e94762f33ae2dfedc3b0e3718d30a2428ca10271))


### Bug Fixes

* **enrich:** a Parallel 402 waits for the balance to reload instead of failing research ([#1102](https://github.com/powerset-co/powerpacks/issues/1102)) ([728d31f](https://github.com/powerset-co/powerpacks/commit/728d31f88ce8ec44bbd9638b3867b0e62fee1bd2))
* **refresh, accounts:** one stop notice for a refresh; restore the Accounts intro; How it works trims ([#1095](https://github.com/powerset-co/powerpacks/issues/1095)) ([9512414](https://github.com/powerset-co/powerpacks/commit/9512414330212f0d81852c64cf37762d70c41561))

## [3.54.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.53.2...powerpacks-v3.54.0) (2026-11-05)


### Features

* **memory:** remove the Memory section ([#1096](https://github.com/powerset-co/powerpacks/issues/1096)) ([c32da52](https://github.com/powerset-co/powerpacks/commit/c32da524fb587bdeb0c604cb0a43582cd975db8e))

## [3.53.2](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.53.1...powerpacks-v3.53.2) (2026-11-05)


### Bug Fixes

* **sidebar:** drop the refresh problem card; the Refresh page is where problems are fixed ([#1093](https://github.com/powerset-co/powerpacks/issues/1093)) ([0d61e5a](https://github.com/powerset-co/powerpacks/commit/0d61e5abc1231c1386e64e4a24d82e621dc0c92e))

## [3.53.1](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.53.0...powerpacks-v3.53.1) (2026-11-05)


### Bug Fixes

* **install:** a dead run reads as stopped, collect reports progress, and the import can be cancelled ([#1091](https://github.com/powerset-co/powerpacks/issues/1091)) ([7f8e2a8](https://github.com/powerset-co/powerpacks/commit/7f8e2a842015928d7ac0966d2a9b0a28170becd3))

## [3.53.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.52.2...powerpacks-v3.53.0) (2026-11-05)


### Features

* **accounts, tasks:** Accounts connects, Scheduled tasks syncs; weekly/monthly schedule picker ([#1084](https://github.com/powerset-co/powerpacks/issues/1084)) ([64b5d92](https://github.com/powerset-co/powerpacks/commit/64b5d9233bdcd44229c296eacb338057a75ea982))


### Bug Fixes

* **deep-context:** collect's Gmail count no longer walks the whole archive per person ([#1090](https://github.com/powerset-co/powerpacks/issues/1090)) ([9464a23](https://github.com/powerset-co/powerpacks/commit/9464a231d13cbc028894853836a9e925b85a287c))
* **refresh:** sync the healthy Gmail mailboxes and reconnect expired ones on the Refresh page ([#1083](https://github.com/powerset-co/powerpacks/issues/1083)) ([2bd7b50](https://github.com/powerset-co/powerpacks/commit/2bd7b5090ef4eb38106421845d93bf0a0a726f54))

## [3.52.2](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.52.1...powerpacks-v3.52.2) (2026-11-05)


### Bug Fixes

* **whatsapp:** a sync that reaches its cap moves on instead of failing ([#1086](https://github.com/powerset-co/powerpacks/issues/1086)) ([f06935d](https://github.com/powerset-co/powerpacks/commit/f06935d500c8c2bb39d54668fd7c21f558284585))

## [3.52.1](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.52.0...powerpacks-v3.52.1) (2026-11-04)


### Bug Fixes

* **accounts:** Gmail sign-in check asks Google about the token, not msgvault; reused across polls ([#1072](https://github.com/powerset-co/powerpacks/issues/1072)) ([96ca1ae](https://github.com/powerset-co/powerpacks/commit/96ca1ae4c46228e81d2eb561c0e0d5c3dc0814eb))
* **accounts:** WhatsApp switches to phone linking when the QR fails, frees the lock in 10 min, and holds other sign-ins ([#1081](https://github.com/powerset-co/powerpacks/issues/1081)) ([6c39b6b](https://github.com/powerset-co/powerpacks/commit/6c39b6be4f79fe1f5edc945ff4a8e0b0760ea1d3))
* **connect:** the Full Disk Access poll asks for iMessage alone ([#1080](https://github.com/powerset-co/powerpacks/issues/1080)) ([8e423e0](https://github.com/powerset-co/powerpacks/commit/8e423e08bb71b3995283160192884869cb2e35ed))
* **whatsapp:** pin wacli v0.15.2-fullsync for QR linking ([#1082](https://github.com/powerset-co/powerpacks/issues/1082)) ([9e08e23](https://github.com/powerset-co/powerpacks/commit/9e08e23966f6d5f2bda1c3df5119509d6ee4521c))

## [3.52.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.51.0...powerpacks-v3.52.0) (2026-11-04)


### Features

* **accounts:** Browser row under Account Profiles picks the Chrome profile ([#1060](https://github.com/powerset-co/powerpacks/issues/1060)) ([0b85b20](https://github.com/powerset-co/powerpacks/commit/0b85b20312967d02b4d28c35c1b758ad950bcc63))
* **chat:** match the search card to the cloud app's search screen; resizable side nav, results and drawers ([#1061](https://github.com/powerset-co/powerpacks/issues/1061)) ([bc0026f](https://github.com/powerset-co/powerpacks/commit/bc0026fcbe2e8ad2ecfccc947b47f5564e4b383e))
* **logos:** fill company logo_url for local and shared search ([#1067](https://github.com/powerset-co/powerpacks/issues/1067)) ([670f300](https://github.com/powerset-co/powerpacks/commit/670f300e4617d38da3dcac545e38d5cd8d297bdf))
* **onboarding:** pick a Chrome profile instead of signing in ([#1042](https://github.com/powerset-co/powerpacks/issues/1042)) ([5027695](https://github.com/powerset-co/powerpacks/commit/50276951336b206cd765226adb566fba7bf23704))
* **people:** paged People list on the server, faster first open, and a QA harness for the real app ([#1056](https://github.com/powerset-co/powerpacks/issues/1056)) ([c837471](https://github.com/powerset-co/powerpacks/commit/c837471351c6cfb4c6433f4969f228076c5ca143))
* **refresh:** native daily refresh replaces Codex scheduled tasks ([#1063](https://github.com/powerset-co/powerpacks/issues/1063)) ([dc6c8da](https://github.com/powerset-co/powerpacks/commit/dc6c8da55a1ec118ef4f301d6170e03ecc9912a4))
* **searches:** simpler fast-search results with company logos and real Show more ([#1062](https://github.com/powerset-co/powerpacks/issues/1062)) ([09503bb](https://github.com/powerset-co/powerpacks/commit/09503bb8635e80d938ac13220d0a9c193b896fe6))
* **whatsapp:** link by phone number when the QR won't scan ([#1057](https://github.com/powerset-co/powerpacks/issues/1057)) ([638ac7a](https://github.com/powerset-co/powerpacks/commit/638ac7a3d592450532d0c1a46896d973e2c7dfad))
* **worth:** yes unless a detector fires; no maybe ([#1001](https://github.com/powerset-co/powerpacks/issues/1001)) ([8de85d3](https://github.com/powerset-co/powerpacks/commit/8de85d389c6710e385e55653a2b4da22aed2418c))


### Bug Fixes

* **accounts:** Enrich's progress never shows the last run's "Search is ready" ([#1076](https://github.com/powerset-co/powerpacks/issues/1076)) ([38aa19f](https://github.com/powerset-co/powerpacks/commit/38aa19fa56f3269ae0c55b537b57d81f094584cd))
* **chat:** hide on the search card what the cloud app's filter preview hides ([#1069](https://github.com/powerset-co/powerpacks/issues/1069)) ([0db4054](https://github.com/powerset-co/powerpacks/commit/0db40544e3d510d8eaeed51365894da497909b5d))
* **chat:** hide the cloud personal network from the set picker when a local index exists ([#1073](https://github.com/powerset-co/powerpacks/issues/1073)) ([7cd9634](https://github.com/powerset-co/powerpacks/commit/7cd9634cef82132fb92c469fbf205bcfa4a05112))
* **chat:** keep the unsent message when leaving the chat page ([#1055](https://github.com/powerset-co/powerpacks/issues/1055)) ([9157d81](https://github.com/powerset-co/powerpacks/commit/9157d81c08123ffd046b73d406161ca7f10fcf30))
* **desktop:** stop the old install's Python before replacing its code ([#1053](https://github.com/powerset-co/powerpacks/issues/1053)) ([fa74342](https://github.com/powerset-co/powerpacks/commit/fa743427647d0ab659d2d0ae2ebb737f3d1fd692))
* **indexing:** read only the cache rows a run needs ([#1059](https://github.com/powerset-co/powerpacks/issues/1059)) ([6a9b244](https://github.com/powerset-co/powerpacks/commit/6a9b24406989b39e3429910ab3dc317e42551f12))
* **indexing:** search is ready before the shared caches are merged ([#1058](https://github.com/powerset-co/powerpacks/issues/1058)) ([d090226](https://github.com/powerset-co/powerpacks/commit/d09022697151ac5522f13c523e84ed280de9835b))
* **refresh:** sign every Gmail mailbox that needs it back in automatically ([#1065](https://github.com/powerset-co/powerpacks/issues/1065)) ([fda3915](https://github.com/powerset-co/powerpacks/commit/fda3915be2829c9788946dfff1829a8e1550fb08))
* **refresh:** use the app's styled select for the daily time ([#1068](https://github.com/powerset-co/powerpacks/issues/1068)) ([8f3dff0](https://github.com/powerset-co/powerpacks/commit/8f3dff047be6a891839e1144313545f854cb3792))
* **remote-assist:** the support agent can run msgvault ([#1064](https://github.com/powerset-co/powerpacks/issues/1064)) ([e968241](https://github.com/powerset-co/powerpacks/commit/e9682411fd656a9994dc3b78404f41c24df712b9))
* **search:** emit role ids only for founder and C-suite shortcuts, like cloud ([#1071](https://github.com/powerset-co/powerpacks/issues/1071)) ([240d0f6](https://github.com/powerset-co/powerpacks/commit/240d0f6f760e62afc8622490f1a8c5d86c475b72))
* **searches:** put the company logo next to the company name, not on the avatar ([#1070](https://github.com/powerset-co/powerpacks/issues/1070)) ([ba5aaec](https://github.com/powerset-co/powerpacks/commit/ba5aaec5af117ae1c314a13574200e4f27e0021e))
* **searches:** saved run's filter panel shows what the search preview shows ([#1077](https://github.com/powerset-co/powerpacks/issues/1077)) ([e4a61bc](https://github.com/powerset-co/powerpacks/commit/e4a61bc92779019418c56f3c932286bfdd3ca136))
* **search:** finish cloud role-id parity (founder+C-suite ids, C-suite pinning, adjacency, title clustering) ([#1075](https://github.com/powerset-co/powerpacks/issues/1075)) ([072066f](https://github.com/powerset-co/powerpacks/commit/072066f7bc35c6ac1c93daba84c12fd6df09945a))
* **search:** match cloud on hard company filters and years of experience ([#1074](https://github.com/powerset-co/powerpacks/issues/1074)) ([e207b17](https://github.com/powerset-co/powerpacks/commit/e207b17de3d95117a1f212551184f8d8e957ac4a))

## [3.51.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.50.0...powerpacks-v3.51.0) (2026-10-31)


### Features

* **accounts:** How Deep Context works, and Enrich imported data once a sync finishes ([#1044](https://github.com/powerset-co/powerpacks/issues/1044)) ([580fa3d](https://github.com/powerset-co/powerpacks/commit/580fa3dec0a026931b94f409b2e17ac52591b135))
* **connect:** show the WhatsApp code larger on a light card ([#1043](https://github.com/powerset-co/powerpacks/issues/1043)) ([9cec884](https://github.com/powerset-co/powerpacks/commit/9cec884b837ce36ff12b3025b5b21fd5e9bb9732))
* **indexing:** school parent mapping, query-time family expansion ([#1037](https://github.com/powerset-co/powerpacks/issues/1037)) ([5531f4c](https://github.com/powerset-co/powerpacks/commit/5531f4cc4bbb4554726b3f4da3b62a745d1d02b0))


### Bug Fixes

* **chat:** short search titles, and a long one no longer pushes the chat under the results ([#1041](https://github.com/powerset-co/powerpacks/issues/1041)) ([bdaa785](https://github.com/powerset-co/powerpacks/commit/bdaa7850f1bd3d6e937df683492f386bc88b5a4b))
* **desktop:** check for an update every 30 minutes, not every 12 hours ([#1039](https://github.com/powerset-co/powerpacks/issues/1039)) ([2fecd0e](https://github.com/powerset-co/powerpacks/commit/2fecd0ea015ca337747ab01acd6ef3491e7160a9))
* **indexing:** republish keeps every school name exactly as the mapping has it ([#1046](https://github.com/powerset-co/powerpacks/issues/1046)) ([b9a040e](https://github.com/powerset-co/powerpacks/commit/b9a040ed5e393b20f7f7c1e0b57f9ddf1fd261ab))
* **people:** AI, ML, VP and other acronyms keep their capitals in titles ([#1048](https://github.com/powerset-co/powerpacks/issues/1048)) ([0c3c914](https://github.com/powerset-co/powerpacks/commit/0c3c914bef7063d15a7cddfb1c4f946e91e32dd0))
* **permission:** the drag tile shows at once, without waiting on the sign-in check ([#1045](https://github.com/powerset-co/powerpacks/issues/1045)) ([f2b5cf6](https://github.com/powerset-co/powerpacks/commit/f2b5cf6d6f005b276c1632b9742909e19608d2ad))
* **search:** the local preview count applies the company the way the run does ([#1036](https://github.com/powerset-co/powerpacks/issues/1036)) ([56e8a66](https://github.com/powerset-co/powerpacks/commit/56e8a6656c381c191d965c2fd516826535dd4f61))

## [3.50.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.49.1...powerpacks-v3.50.0) (2026-10-30)


### Features

* **accounts:** connection guides and inline resync progress ([#1028](https://github.com/powerset-co/powerpacks/issues/1028)) ([6cacaf5](https://github.com/powerset-co/powerpacks/commit/6cacaf5f852c1ce21f9f05d2eb5916f4978c93cb))
* **chat:** a chat's search scope is pinned through Codex, not .env ([#1024](https://github.com/powerset-co/powerpacks/issues/1024)) ([19fbb7b](https://github.com/powerset-co/powerpacks/commit/19fbb7b6bde963a05d608c343293e2548eb2fbe0))
* **setup:** every status word in one status.json; deep-context progress reads it ([#1026](https://github.com/powerset-co/powerpacks/issues/1026)) ([ae5497f](https://github.com/powerset-co/powerpacks/commit/ae5497fe20fadc21913eb7ffd3650271bb9ccc61))


### Bug Fixes

* **accounts:** remove duplicate Powerset account row ([#1038](https://github.com/powerset-co/powerpacks/issues/1038)) ([0b01fd4](https://github.com/powerset-co/powerpacks/commit/0b01fd438dc90b6bd6a06056921c29d85044787f))
* **bootstrap:** a local-only install no longer records the retired connection step ([#1035](https://github.com/powerset-co/powerpacks/issues/1035)) ([4e87a53](https://github.com/powerset-co/powerpacks/commit/4e87a53d73fefce43bc47effb4913b07e9c4aa16))
* **searches:** skeleton rows while a search runs; results re-read when their pane opens ([#1031](https://github.com/powerset-co/powerpacks/issues/1031)) ([69d3947](https://github.com/powerset-co/powerpacks/commit/69d394750111967ee192b6bb554025154c62c16e))

## [3.49.1](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.49.0...powerpacks-v3.49.1) (2026-10-30)


### Bug Fixes

* **desktop:** wacli and the Google Cloud CLI download at launch, not inside the app ([#1029](https://github.com/powerset-co/powerpacks/issues/1029)) ([83e592d](https://github.com/powerset-co/powerpacks/commit/83e592d6bf94182b7334baeb501d65546b3a0d4f))

## [3.49.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.48.1...powerpacks-v3.49.0) (2026-10-30)


### Features

* **desktop:** msgvault, wacli and the Google Cloud CLI ship in the app ([#1025](https://github.com/powerset-co/powerpacks/issues/1025)) ([08415ec](https://github.com/powerset-co/powerpacks/commit/08415ecf31e92de45a56a93046d93fc99b2b0024))
* **people:** LinkedIn-only people show their profile and always upload ([#1015](https://github.com/powerset-co/powerpacks/issues/1015)) ([232aba8](https://github.com/powerset-co/powerpacks/commit/232aba84beecaec5cef082c05c945ceb4cdc6dab))
* **setup:** the LinkedIn setup is one file and Set up is a checklist that says what it is doing ([#1027](https://github.com/powerset-co/powerpacks/issues/1027)) ([abcfde1](https://github.com/powerset-co/powerpacks/commit/abcfde1e77f82a23b11cb379838a6ebc7b9a1b40))


### Bug Fixes

* **onboarding:** allow the setup_skip command in the app's capability ([#1021](https://github.com/powerset-co/powerpacks/issues/1021)) ([4cef9f7](https://github.com/powerset-co/powerpacks/commit/4cef9f76e61f073a4a07840436cbda9db80f78da))

## [3.48.1](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.48.0...powerpacks-v3.48.1) (2026-10-29)


### Bug Fixes

* **onboarding:** Skip for now works in a release build ([#1019](https://github.com/powerset-co/powerpacks/issues/1019)) ([ba0494f](https://github.com/powerset-co/powerpacks/commit/ba0494fa782bc325c8c57676b4a3307842bcd90d))

## [3.48.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.47.0...powerpacks-v3.48.0) (2026-10-29)


### Features

* **onboarding:** Skip for now, and Add sources in the nav ([#1016](https://github.com/powerset-co/powerpacks/issues/1016)) ([ec74118](https://github.com/powerset-co/powerpacks/commit/ec74118cef1f6dd225bdadefd5c65d4aa4b9d466))


### Bug Fixes

* **setup:** the LinkedIn run's Modal import shows on the index row ([#1018](https://github.com/powerset-co/powerpacks/issues/1018)) ([6cf1771](https://github.com/powerset-co/powerpacks/commit/6cf1771a9ba9576a11aa1a1e7f752f774252a5a7))

## [3.47.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.46.0...powerpacks-v3.47.0) (2026-10-29)


### Features

* include LinkedIn-only people in families ([#1007](https://github.com/powerset-co/powerpacks/issues/1007)) ([098f08e](https://github.com/powerset-co/powerpacks/commit/098f08ea393cbe5ffe9d3c9a9b581c17766f0139))
* **onboarding:** a create-account helper on the ChatGPT step ([#1005](https://github.com/powerset-co/powerpacks/issues/1005)) ([90ed8cb](https://github.com/powerset-co/powerpacks/commit/90ed8cb60cbad3b99df718b9429bd7eba5e22809))


### Bug Fixes

* **agent:** "show me my family" reads the People list, not a search ([#1008](https://github.com/powerset-co/powerpacks/issues/1008)) ([f73db53](https://github.com/powerset-co/powerpacks/commit/f73db53977b781d8186d9d9fd35e0f0a8e481fff))
* **onboarding:** nothing happens by itself; a stop always has Try again ([#1012](https://github.com/powerset-co/powerpacks/issues/1012)) ([64e60b4](https://github.com/powerset-co/powerpacks/commit/64e60b467dbb9cd8847357325efd144c1d46d201))
* **search:** resolve a school to every id its people are filed under ([#1009](https://github.com/powerset-co/powerpacks/issues/1009)) ([6ac8599](https://github.com/powerset-co/powerpacks/commit/6ac8599ac35db05fc2e74f4cd70e150d106b9258))
* **setup:** a run that selected LinkedIn alone never runs deep context ([#1013](https://github.com/powerset-co/powerpacks/issues/1013)) ([f062206](https://github.com/powerset-co/powerpacks/commit/f062206cea02f8d8cb5ddae6693e7e437120dc80))
* **setup:** no resume machinery; the pipeline names its two runs ([#1014](https://github.com/powerset-co/powerpacks/issues/1014)) ([bb92891](https://github.com/powerset-co/powerpacks/commit/bb92891cda1f779392eb96fba68f07f8d81b92e0))

## [3.46.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.45.4...powerpacks-v3.46.0) (2026-10-28)


### Features

* **agent:** lists are tables in the chat; the memory skill leaves routing ([#996](https://github.com/powerset-co/powerpacks/issues/996)) ([62aa680](https://github.com/powerset-co/powerpacks/commit/62aa6806f2d8af16831ac65bb7229734e8171dff))
* **agent:** model and effort pickers in the chat composer ([#981](https://github.com/powerset-co/powerpacks/issues/981)) ([23f496a](https://github.com/powerset-co/powerpacks/commit/23f496ac7298837a04d22afc3c7d4325dca42f4f))
* **desktop:** the app links its skills into ~/.agents/skills at every launch ([#1000](https://github.com/powerset-co/powerpacks/issues/1000)) ([4a22f05](https://github.com/powerset-co/powerpacks/commit/4a22f05d06e3a9d4a6b442ef742912c506b7c090))
* **gmail:** measured waits for the Google sign-in windows, not timers ([#997](https://github.com/powerset-co/powerpacks/issues/997)) ([6c9404a](https://github.com/powerset-co/powerpacks/commit/6c9404a0a733cdf063c035418ab367584d47b517))


### Bug Fixes

* **desktop:** outbound links open through the app's own opener ([#1002](https://github.com/powerset-co/powerpacks/issues/1002)) ([a9ae6a2](https://github.com/powerset-co/powerpacks/commit/a9ae6a29b579c93508e5517b6a217fd5d6470f06))
* **linkedin:** read the connections count in any language ([#1004](https://github.com/powerset-co/powerpacks/issues/1004)) ([d22d3fe](https://github.com/powerset-co/powerpacks/commit/d22d3fec51bfc3ec8d633b59c44c539a3a978dfb))
* **setup:** the error report goes out before the run exits; a stop shows its own words ([#1003](https://github.com/powerset-co/powerpacks/issues/1003)) ([e3b370f](https://github.com/powerset-co/powerpacks/commit/e3b370f1c15810f7daa30c094537f0abdbe9364c))

## [3.45.4](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.45.3...powerpacks-v3.45.4) (2026-10-28)


### Bug Fixes

* **gmail:** the Google sign-in window is the person's until it is done ([#991](https://github.com/powerset-co/powerpacks/issues/991)) ([2e12377](https://github.com/powerset-co/powerpacks/commit/2e123773701aa45f4d2f186c6c826ff3cbfd81a3))

## [3.45.3](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.45.2...powerpacks-v3.45.3) (2026-10-28)


### Bug Fixes

* **accounts:** msgvault says which mailboxes exist; its database is opened only for those ([#989](https://github.com/powerset-co/powerpacks/issues/989)) ([57fb5cc](https://github.com/powerset-co/powerpacks/commit/57fb5cc8c9d52c1d333758305e59a339a6714fe9))

## [3.45.2](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.45.1...powerpacks-v3.45.2) (2026-10-28)


### Bug Fixes

* **setup:** a run reads the sign-ins of its own sources only ([#987](https://github.com/powerset-co/powerpacks/issues/987)) ([dc0ba70](https://github.com/powerset-co/powerpacks/commit/dc0ba7013a8f707d633abb04929b584e574b3fe3))

## [3.45.1](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.45.0...powerpacks-v3.45.1) (2026-10-28)


### Bug Fixes

* **accounts:** a msgvault database with no accounts is no Gmail, not a stop ([#986](https://github.com/powerset-co/powerpacks/issues/986)) ([c04141d](https://github.com/powerset-co/powerpacks/commit/c04141dd7a092ec2a4df0cf71c3f9c13d8a39a25))
* **onboarding:** match preview questions to displayed primary roles ([#982](https://github.com/powerset-co/powerpacks/issues/982)) ([60f6216](https://github.com/powerset-co/powerpacks/commit/60f62166486c6bd67cb4787375d1bb26fb59766c))

## [3.45.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.44.1...powerpacks-v3.45.0) (2026-10-28)


### Features

* **desktop:** build the Mac app for Intel too ([#972](https://github.com/powerset-co/powerpacks/issues/972)) ([3029ea1](https://github.com/powerset-co/powerpacks/commit/3029ea1c56a60b43eee7396395392a26daa1943b))


### Bug Fixes

* **search:** read Postgres on the powerset_v2 layout; the picker's set wins over a stale env ([#973](https://github.com/powerset-co/powerpacks/issues/973)) ([bc00fbc](https://github.com/powerset-co/powerpacks/commit/bc00fbc29c78be7854328bfdf63fd7d214e1b66b))
* **setup:** every error reports itself, from one place ([#971](https://github.com/powerset-co/powerpacks/issues/971)) ([e14ae36](https://github.com/powerset-co/powerpacks/commit/e14ae36811f3f078a6b8613b201554a0496489ad))

## [3.44.1](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.44.0...powerpacks-v3.44.1) (2026-10-28)


### Bug Fixes

* **onboarding:** step bar is read-only in release builds ([#969](https://github.com/powerset-co/powerpacks/issues/969)) ([476cd52](https://github.com/powerset-co/powerpacks/commit/476cd52f74cfe5997f41b128e00552fd9519e848))

## [3.44.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.43.4...powerpacks-v3.44.0) (2026-10-28)


### Features

* **browser:** ship Powerpacks' own Chromium for the sign-in automations ([#968](https://github.com/powerset-co/powerpacks/issues/968)) ([dce3905](https://github.com/powerset-co/powerpacks/commit/dce3905dbb765613ccf6e973e28cc80496e7bd0a))
* **nav:** Accounts is a page in the side nav again ([#965](https://github.com/powerset-co/powerpacks/issues/965)) ([ce09c15](https://github.com/powerset-co/powerpacks/commit/ce09c156cdd352a75a4eb71e972774e08c5f3b63))


### Bug Fixes

* **accounts:** one heading on the Accounts page ([#967](https://github.com/powerset-co/powerpacks/issues/967)) ([1cff1dc](https://github.com/powerset-co/powerpacks/commit/1cff1dc0ce9132bea86bd1070dab7b980971de07))

## [3.43.4](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.43.3...powerpacks-v3.43.4) (2026-10-28)


### Bug Fixes

* **people:** drawer menus open above the drawer; a pencil opens the rename ([#963](https://github.com/powerset-co/powerpacks/issues/963)) ([70d6d99](https://github.com/powerset-co/powerpacks/commit/70d6d9932f99ac48b970145135796c7e7ef5f37a))

## [3.43.3](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.43.2...powerpacks-v3.43.3) (2026-10-27)


### Bug Fixes

* **onboarding:** on Import, Start searching now is the way on ([#960](https://github.com/powerset-co/powerpacks/issues/960)) ([778590b](https://github.com/powerset-co/powerpacks/commit/778590bf5e50f935f868235ef0d3104f3d3dc68c))

## [3.43.2](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.43.1...powerpacks-v3.43.2) (2026-10-27)


### Bug Fixes

* **desktop:** a launch with setup under way opens the step the run is on ([#957](https://github.com/powerset-co/powerpacks/issues/957)) ([f1fe4da](https://github.com/powerset-co/powerpacks/commit/f1fe4da303bd963396f0b769494cdcadec07e257))
* **enrich:** research signs in to the gateway with the login when no key is provisioned ([#959](https://github.com/powerset-co/powerpacks/issues/959)) ([b45a780](https://github.com/powerset-co/powerpacks/commit/b45a780b953827df3ca687ea8d63fca0ac596ebd))

## [3.43.1](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.43.0...powerpacks-v3.43.1) (2026-10-27)


### Bug Fixes

* **whatsapp:** wacli v0.15.1-fullsync, built with FTS5 ([#955](https://github.com/powerset-co/powerpacks/issues/955)) ([f997e06](https://github.com/powerset-co/powerpacks/commit/f997e068d198c73bbfed9ce4fc29b33f53565b1a))

## [3.43.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.42.0...powerpacks-v3.43.0) (2026-10-27)


### Features

* **gmail:** the sync's count on the Set up screen ([#953](https://github.com/powerset-co/powerpacks/issues/953)) ([3047032](https://github.com/powerset-co/powerpacks/commit/3047032c24be248b349035fb8cfda6cf97898219))
* **nav:** the Setup item turns while setup runs ([#950](https://github.com/powerset-co/powerpacks/issues/950)) ([b9a8635](https://github.com/powerset-co/powerpacks/commit/b9a8635fc10c40e7b2eb2190a3016d0d9ecff783))
* **onboarding:** Import, the step after Sources ([#952](https://github.com/powerset-co/powerpacks/issues/952)) ([4644aa9](https://github.com/powerset-co/powerpacks/commit/4644aa9eb23f633a1f108aa252d92d7064fe3d3c))
* **onboarding:** Start using Powerpacks now while a long setup builds ([#948](https://github.com/powerset-co/powerpacks/issues/948)) ([ab0b562](https://github.com/powerset-co/powerpacks/commit/ab0b562fe31ab141b81924e5019324984cee6001))


### Bug Fixes

* **onboarding:** a shimmer where the page picture will be; the live line is the record's sentence ([#954](https://github.com/powerset-co/powerpacks/issues/954)) ([9a21ca0](https://github.com/powerset-co/powerpacks/commit/9a21ca07af9f25662c96771c620fd90a0e4695a9))
* **onboarding:** the LinkedIn step's run is LinkedIn alone ([#951](https://github.com/powerset-co/powerpacks/issues/951)) ([eba2c9d](https://github.com/powerset-co/powerpacks/commit/eba2c9d05653963818f4192639e19c204ad94814))

## [3.42.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.41.2...powerpacks-v3.42.0) (2026-10-27)


### Features

* **index:** gzip API uploads and downloads ([#947](https://github.com/powerset-co/powerpacks/issues/947)) ([e10491d](https://github.com/powerset-co/powerpacks/commit/e10491d08a740621f15827c8db95c98030301dc3))


### Bug Fixes

* **web:** pin Node 22 and use jsdom's localStorage in tests ([#944](https://github.com/powerset-co/powerpacks/issues/944)) ([6ee6bd8](https://github.com/powerset-co/powerpacks/commit/6ee6bd886cc46bb3597468d25a4b5b54432068ac))

## [3.41.2](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.41.1...powerpacks-v3.41.2) (2026-10-27)


### Bug Fixes

* **nav:** Memory leaves the side nav ([#943](https://github.com/powerset-co/powerpacks/issues/943)) ([7172bd9](https://github.com/powerset-co/powerpacks/commit/7172bd9014fe44e7e60cd76e38bb8f5193b48c43))

## [3.41.1](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.41.0...powerpacks-v3.41.1) (2026-10-27)


### Bug Fixes

* **gmail:** no clicks in the person's window ([#941](https://github.com/powerset-co/powerpacks/issues/941)) ([f56890b](https://github.com/powerset-co/powerpacks/commit/f56890b13754f19f7f854ec8b3458c99c4c20649))
* **gmail:** the consent wait survives a page mid-navigation ([#939](https://github.com/powerset-co/powerpacks/issues/939)) ([01c1252](https://github.com/powerset-co/powerpacks/commit/01c1252cdee9708a771198b366bca42123aca65a))
* **onboarding:** the index stage shows its phase alone; no Open Powerpacks button ([#938](https://github.com/powerset-co/powerpacks/issues/938)) ([ff30382](https://github.com/powerset-co/powerpacks/commit/ff303822f9ecca182e63440541db57a030e3ba70))
* **onboarding:** WhatsApp keeps its guide while it connects ([#942](https://github.com/powerset-co/powerpacks/issues/942)) ([11f86b2](https://github.com/powerset-co/powerpacks/commit/11f86b2150a05479fee8cfbe972fe03ffd37996a))

## [3.41.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.40.0...powerpacks-v3.41.0) (2026-10-27)


### Features

* **connect:** a working row says what it is doing; Gmail setup shows Google Cloud as it works ([#928](https://github.com/powerset-co/powerpacks/issues/928)) ([e234df5](https://github.com/powerset-co/powerpacks/commit/e234df5d34a2cf5b81b0f28d07fb8ce3e083cc5f))
* **desktop:** a fresh launch opens the onboarding ([#936](https://github.com/powerset-co/powerpacks/issues/936)) ([42f380a](https://github.com/powerset-co/powerpacks/commit/42f380ad11b6d185195a37f4cba0fec8ffdbe955))
* **onboarding:** Start searching now beside Add more sources once search is ready ([#932](https://github.com/powerset-co/powerpacks/issues/932)) ([ec2e6c9](https://github.com/powerset-co/powerpacks/commit/ec2e6c9cff9663574ef65222c202f504431e156b))
* **onboarding:** the onboarding window, one screen per step ([#913](https://github.com/powerset-co/powerpacks/issues/913)) ([2355bd8](https://github.com/powerset-co/powerpacks/commit/2355bd84968f46ec50ac22133c58aea7d537a575))
* **search:** a new install searches its local index by default ([#927](https://github.com/powerset-co/powerpacks/issues/927)) ([ade8e55](https://github.com/powerset-co/powerpacks/commit/ade8e5538344db5280700178b31c3f8342f95ff5))
* **settings:** a provider's key can be typed in ([#925](https://github.com/powerset-co/powerpacks/issues/925)) ([725509b](https://github.com/powerset-co/powerpacks/commit/725509b9272c3905aab04d147d858c6a65a13fa1))


### Bug Fixes

* **connect:** the page picture's temp file keeps its .png name ([#930](https://github.com/powerset-co/powerpacks/issues/930)) ([d22dbc0](https://github.com/powerset-co/powerpacks/commit/d22dbc02a1691768590cdd10921795198d3f0157))
* **onboarding:** Sign out on the ChatGPT account row; invite code link gone ([#934](https://github.com/powerset-co/powerpacks/issues/934)) ([66074c7](https://github.com/powerset-co/powerpacks/commit/66074c701d892e94411d34990e356ca16a0a3c4f))
* **onboarding:** the ChatGPT step's card has no line under the account ([#929](https://github.com/powerset-co/powerpacks/issues/929)) ([7c9f105](https://github.com/powerset-co/powerpacks/commit/7c9f1053e8ca462e53f0935c566c5e39447bd65c))
* **onboarding:** the page server answers the ChatGPT step's path ([#937](https://github.com/powerset-co/powerpacks/issues/937)) ([039b087](https://github.com/powerset-co/powerpacks/commit/039b087ee6050f1efed9cf189e0ad1e0815e6a75))
* **onboarding:** the Sources button is Start ([#935](https://github.com/powerset-co/powerpacks/issues/935)) ([35c79ac](https://github.com/powerset-co/powerpacks/commit/35c79acfa33640d0f487b6546420747856c6a41c))
* **permission:** place Powerpacks beside System Settings natively, no Accessibility ([#931](https://github.com/powerset-co/powerpacks/issues/931)) ([c951adb](https://github.com/powerset-co/powerpacks/commit/c951adb66e780fff1aca940028d9b9c0b49bdc77))
* **permission:** System Settings comes to the front when the helper first shows ([#933](https://github.com/powerset-co/powerpacks/issues/933)) ([e8513fb](https://github.com/powerset-co/powerpacks/commit/e8513fb14c107af4764c91c14ea089977452dc13))

## [3.40.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.39.3...powerpacks-v3.40.0) (2026-10-27)


### Features

* **gateway:** the Powerset login stands in for a gateway key ([#923](https://github.com/powerset-co/powerpacks/issues/923)) ([19ef059](https://github.com/powerset-co/powerpacks/commit/19ef0596c37d97f1ecceb7bbb5e8f79df1b518d8))
* **index:** LinkedIn import and index build on Modal through the Powerset API ([#921](https://github.com/powerset-co/powerpacks/issues/921)) ([044c565](https://github.com/powerset-co/powerpacks/commit/044c5654f3a27be187285107404d5127cbf4e977))
* **people:** the human's name for a person (rename in the drawer and from chat) ([#924](https://github.com/powerset-co/powerpacks/issues/924)) ([031e6d7](https://github.com/powerset-co/powerpacks/commit/031e6d78a7a50e7772c516ae58051f0cfd698609))

## [3.39.3](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.39.2...powerpacks-v3.39.3) (2026-10-26)


### Bug Fixes

* **agent:** let both Codex runners write uv's cache; support runs get an hour ([#920](https://github.com/powerset-co/powerpacks/issues/920)) ([4fa153f](https://github.com/powerset-co/powerpacks/commit/4fa153ff714bba90e759dbee9246702d1e273480))


### Documentation

* **deep-context:** worth undo row + venv fallback when uv's cache is unwritable ([#918](https://github.com/powerset-co/powerpacks/issues/918)) ([2986b42](https://github.com/powerset-co/powerpacks/commit/2986b426e58a1e7352f236858bbf5cb00bb21d81))

## [3.39.2](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.39.1...powerpacks-v3.39.2) (2026-10-25)


### Bug Fixes

* **deps:** trust bundle after the emSign CA compromise ([#916](https://github.com/powerset-co/powerpacks/issues/916)) ([af5bb12](https://github.com/powerset-co/powerpacks/commit/af5bb1274710ea1379a97656283b5b832e1cc0ab))

## [3.39.1](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.39.0...powerpacks-v3.39.1) (2026-10-24)


### Documentation

* **deep-context:** acting on a set of people from chat, the tag vocabulary, what delete removes ([#914](https://github.com/powerset-co/powerpacks/issues/914)) ([f593b7f](https://github.com/powerset-co/powerpacks/commit/f593b7f12f97a33968bbe5dd828e5db52ac38273))

## [3.39.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.38.1...powerpacks-v3.39.0) (2026-10-23)


### Features

* **desktop:** closing the window keeps Powerpacks running ([#911](https://github.com/powerset-co/powerpacks/issues/911)) ([2067a03](https://github.com/powerset-co/powerpacks/commit/2067a034d2bd7afdf2a177965d61f482e2e8d9a3))

## [3.38.1](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.38.0...powerpacks-v3.38.1) (2026-10-23)


### Bug Fixes

* **people:** a delete removes the family's row from the families table ([#910](https://github.com/powerset-co/powerpacks/issues/910)) ([3261c01](https://github.com/powerset-co/powerpacks/commit/3261c01ac195cbeeb75bdbd4b3fd2d803e20b01a))


### Documentation

* **deep-context:** acting on a person from chat ([#906](https://github.com/powerset-co/powerpacks/issues/906)) ([6e3d6b5](https://github.com/powerset-co/powerpacks/commit/6e3d6b5ba626df1337868be35fab3c8f184e4ac5))

## [3.38.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.37.0...powerpacks-v3.38.0) (2026-10-23)


### Features

* **people:** a families table realize writes and the page reads ([#907](https://github.com/powerset-co/powerpacks/issues/907)) ([fa37866](https://github.com/powerset-co/powerpacks/commit/fa37866b8197d8b6d53444fb25cb43bc3d2deabc))

## [3.37.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.36.2...powerpacks-v3.37.0) (2026-10-23)


### Features

* **people:** keep/skip and relationship selectors beside their headings ([#903](https://github.com/powerset-co/powerpacks/issues/903)) ([2cecf70](https://github.com/powerset-co/powerpacks/commit/2cecf7077a934e02e6874443e0daf9c70825590e))


### Bug Fixes

* **desktop:** stop a Codex left by an earlier run ([#900](https://github.com/powerset-co/powerpacks/issues/900)) ([05eb968](https://github.com/powerset-co/powerpacks/commit/05eb9687fd9fe5447c9aeb17bb24a4d54d710913))
* **memory:** the status route stops scanning the store ([#899](https://github.com/powerset-co/powerpacks/issues/899)) ([e6626ff](https://github.com/powerset-co/powerpacks/commit/e6626ff3d99d876c8faf5caef52dd08b18f5820e))
* **people:** a decision writes one family, not the page ([#901](https://github.com/powerset-co/powerpacks/issues/901)) ([c98213d](https://github.com/powerset-co/powerpacks/commit/c98213d17fe2f8b68c97f27cd3e36cb98df71920))

## [3.36.2](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.36.1...powerpacks-v3.36.2) (2026-10-23)


### Bug Fixes

* **people:** a decision stays on the person and leaves the list where it is ([#902](https://github.com/powerset-co/powerpacks/issues/902)) ([71d493d](https://github.com/powerset-co/powerpacks/commit/71d493d54a7e81483841b11e2c7f54971f90f745))

## [3.36.1](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.36.0...powerpacks-v3.36.1) (2026-10-23)


### Bug Fixes

* **memory:** the skill answers who, not how many ([#897](https://github.com/powerset-co/powerpacks/issues/897)) ([9d2cc77](https://github.com/powerset-co/powerpacks/commit/9d2cc77b435b3fd4f7dbb82f1978e509ee150951))

## [3.36.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.35.2...powerpacks-v3.36.0) (2026-10-23)


### Features

* **memory:** intelligent discovery and layered search ([28b44e1](https://github.com/powerset-co/powerpacks/commit/28b44e148a4a43aa6f67564c16788313f26285cf))
* **memory:** intelligent discovery and layered search ([bbcb6a5](https://github.com/powerset-co/powerpacks/commit/bbcb6a50b638ab9808493375f689aa5057d514fb))

## [3.35.2](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.35.1...powerpacks-v3.35.2) (2026-10-23)


### Bug Fixes

* **memory:** 3x faster people search, Stop button, operator id at run time ([c2ec650](https://github.com/powerset-co/powerpacks/commit/c2ec650b74a3796f433c1e1090e14c5a87bd7e40))
* **memory:** 3x faster people search, Stop button, operator id at run time ([9cf22c4](https://github.com/powerset-co/powerpacks/commit/9cf22c41f268b60227fa3ff829ec2959dd0b91ac))

## [3.35.1](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.35.0...powerpacks-v3.35.1) (2026-10-22)


### Bug Fixes

* **worth:** Luna's family question names the owner and excludes other participants' relatives ([4720357](https://github.com/powerset-co/powerpacks/commit/472035738c0c4616c51cae70e42db31d4f50871c))
* **worth:** Luna's family question names the owner, excludes other participants' relatives ([a81d3a9](https://github.com/powerset-co/powerpacks/commit/a81d3a90e89434b082ebf2310cf267a60351e580))

## [3.35.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.34.0...powerpacks-v3.35.0) (2026-10-22)


### Features

* **memory:** build on Modal behind a flag; concurrent discovery ([e73fe58](https://github.com/powerset-co/powerpacks/commit/e73fe58a41c188cecaeafd159b9f89545ee90457))
* **memory:** build on Modal behind POWERPACKS_MEMORY_REMOTE and run discovery concurrently ([1aad9ff](https://github.com/powerset-co/powerpacks/commit/1aad9ffe75766c47a4d639abcb7924f399167d99))

## [3.34.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.33.0...powerpacks-v3.34.0) (2026-10-22)


### Features

* **memory:** local memory directory and the Memory page (beta) ([#884](https://github.com/powerset-co/powerpacks/issues/884)) ([138f5c1](https://github.com/powerset-co/powerpacks/commit/138f5c1a88a6b718e5ad00804c48302df057bf9e))


### Bug Fixes

* judge proposed profiles before attaching ([#882](https://github.com/powerset-co/powerpacks/issues/882)) ([999537d](https://github.com/powerset-co/powerpacks/commit/999537da7e97bb6a2809255b712052e92eb5c039))
* preserve Luna worth for sparse contacts ([#876](https://github.com/powerset-co/powerpacks/issues/876)) ([e248ced](https://github.com/powerset-co/powerpacks/commit/e248cedf32cde626fa88d6d3758b4a0e23ec3f9d))
* **server:** the progress page imports with the standard library alone ([#888](https://github.com/powerset-co/powerpacks/issues/888)) ([4b5fbec](https://github.com/powerset-co/powerpacks/commit/4b5fbec7f56defa739564ac4958c296695d73b80))

## [3.33.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.32.0...powerpacks-v3.33.0) (2026-10-20)


### Features

* **people:** the action bar asks before a delete, not a toast ([#875](https://github.com/powerset-co/powerpacks/issues/875)) ([31895bd](https://github.com/powerset-co/powerpacks/commit/31895bd067dff5d1e3238fa44284c36096db5367))


### Bug Fixes

* compare canonical names during deduplication ([#879](https://github.com/powerset-co/powerpacks/issues/879)) ([80de96f](https://github.com/powerset-co/powerpacks/commit/80de96f0ea8b94b892de56d7c928232f05a2bd26))
* credit owned LinkedIn URLs in identity judgments ([#880](https://github.com/powerset-co/powerpacks/issues/880)) ([3bb6c93](https://github.com/powerset-co/powerpacks/commit/3bb6c93cb563087850c61a1abc14aae5896fe4d2))
* improve search editing, local results and signal progress ([#872](https://github.com/powerset-co/powerpacks/issues/872)) ([97d5e6f](https://github.com/powerset-co/powerpacks/commit/97d5e6fa6dfd407faf9dc2f5d522c51bf26c3d02))
* **people:** delete hides the family instead of removing its rows ([#874](https://github.com/powerset-co/powerpacks/issues/874)) ([c46c862](https://github.com/powerset-co/powerpacks/commit/c46c8625edd1c5893d70121122feefa238525f72))
* preserve Gmail recipient attribution ([#878](https://github.com/powerset-co/powerpacks/issues/878)) ([34927ba](https://github.com/powerset-co/powerpacks/commit/34927baf29abd704a1993cd7167f86502e09ece7))
* preserve support session history for child agents ([#881](https://github.com/powerset-co/powerpacks/issues/881)) ([bd0d366](https://github.com/powerset-co/powerpacks/commit/bd0d366535e4c3b6475f03b052edd12b4e380275))

## [3.32.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.31.0...powerpacks-v3.32.0) (2026-10-19)


### Features

* consolidate accounts and API connections in settings ([#870](https://github.com/powerset-co/powerpacks/issues/870)) ([2cc1b6b](https://github.com/powerset-co/powerpacks/commit/2cc1b6b52e67e14b6a6e21eb8eeace687c3b7cdc))

## [3.31.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.30.0...powerpacks-v3.31.0) (2026-10-18)


### Features

* **remote-assist:** update to the latest release on request, write the real data folder, explain one named person ([#869](https://github.com/powerset-co/powerpacks/issues/869)) ([1732ce0](https://github.com/powerset-co/powerpacks/commit/1732ce00a6e491490ba453b1017de0b6686dd37d))
* **team:** the thread says their agent is working while a request has no answer ([#867](https://github.com/powerset-co/powerpacks/issues/867)) ([8f7cadc](https://github.com/powerset-co/powerpacks/commit/8f7cadcf5498e37ec19eabeee7cdb69b9840695b))

## [3.30.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.29.0...powerpacks-v3.30.0) (2026-10-18)


### Features

* **team:** the Team page is behind a Settings switch, off by default; rows show the email and tag you ([#864](https://github.com/powerset-co/powerpacks/issues/864)) ([06ba633](https://github.com/powerset-co/powerpacks/commit/06ba633e34ad76f753ac1cfa3599d94769c5a4d1))


### Bug Fixes

* bound raw-message signal refresh batches ([#865](https://github.com/powerset-co/powerpacks/issues/865)) ([f37897e](https://github.com/powerset-co/powerpacks/commit/f37897e49fae49c4cacd84f6ea1d91aabc284589))

## [3.29.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.28.1...powerpacks-v3.29.0) (2026-10-18)


### Features

* **desktop:** the dmg opens as drag-to-Applications ([#858](https://github.com/powerset-co/powerpacks/issues/858)) ([64398e6](https://github.com/powerset-co/powerpacks/commit/64398e60a28aaf1adfefdca3650748e117dddd4e))
* **people:** delete people from the local store (Delete, D then Enter) ([#850](https://github.com/powerset-co/powerpacks/issues/850)) ([5342440](https://github.com/powerset-co/powerpacks/commit/5342440cd996b1d079c5fe3d6d3078e84246c484))
* **team:** remote assist, a teammate's agent fixes their install from your Team page ([#861](https://github.com/powerset-co/powerpacks/issues/861)) ([56bde25](https://github.com/powerset-co/powerpacks/commit/56bde25ee9fcf9577800a3dbf925d0cf11ea1c44))


### Bug Fixes

* **desktop:** a light dmg background, so Finder's black labels read ([#860](https://github.com/powerset-co/powerpacks/issues/860)) ([a2e4edd](https://github.com/powerset-co/powerpacks/commit/a2e4edd5f9a1887af540a75515e46d0f42b5d79b))
* **desktop:** chats sort by their last message, not by a view ([#859](https://github.com/powerset-co/powerpacks/issues/859)) ([8bf8cb6](https://github.com/powerset-co/powerpacks/commit/8bf8cb615ec17c184a55ec7ea4d9e092e6f37139))
* **desktop:** the app's version under the account row ([#852](https://github.com/powerset-co/powerpacks/issues/852)) ([e98cf05](https://github.com/powerset-co/powerpacks/commit/e98cf05589a723fcd08d4eb43fc650f44f3f4f04))
* **desktop:** the version sits at the foot of the account menu ([#853](https://github.com/powerset-co/powerpacks/issues/853)) ([ab6a93a](https://github.com/powerset-co/powerpacks/commit/ab6a93a872975dd1d61d06fdbf27e2ca3b636466))
* **people:** the contact popover names each kind with its source pill and count ([#848](https://github.com/powerset-co/powerpacks/issues/848)) ([edf9a8a](https://github.com/powerset-co/powerpacks/commit/edf9a8af3f71ce4728ba9be936ee1960b606073e))
* **people:** the drawer keeps one Keep/Skip, labeled actions, facts first ([#854](https://github.com/powerset-co/powerpacks/issues/854)) ([d14ebef](https://github.com/powerset-co/powerpacks/commit/d14ebef24c044adefd38eae4bcdb21dbb763eb5c))
* **search:** consistent chips, one title, LinkedIn beside the name, no grey lines ([#855](https://github.com/powerset-co/powerpacks/issues/855)) ([78b4a76](https://github.com/powerset-co/powerpacks/commit/78b4a7630dc004b61ba913225b46c8dc36045c8d))
* **search:** the whole trait chip cycles current, all and past ([#851](https://github.com/powerset-co/powerpacks/issues/851)) ([17d8155](https://github.com/powerset-co/powerpacks/commit/17d81553b7e83a78868aa498742402f2d7bc9d4a))
* **web:** every generic catch in the page server logs its traceback ([#862](https://github.com/powerset-co/powerpacks/issues/862)) ([97e3508](https://github.com/powerset-co/powerpacks/commit/97e3508880667a260551f5844c699fb885235344))
* **web:** five type sizes, status only while it changes, no zero-count options ([#857](https://github.com/powerset-co/powerpacks/issues/857)) ([a91ffd8](https://github.com/powerset-co/powerpacks/commit/a91ffd8133a646783b3eff938eadbed115b08844))


### Documentation

* **design:** five type sizes, casing, one home per action, current People drawer ([#856](https://github.com/powerset-co/powerpacks/issues/856)) ([61195df](https://github.com/powerset-co/powerpacks/commit/61195df477b4a80a26e06fbdee55e6762891f96e))
* **remote-assist:** paid steps run when the request asks, the way the app runs them ([#863](https://github.com/powerset-co/powerpacks/issues/863)) ([ee8e51d](https://github.com/powerset-co/powerpacks/commit/ee8e51d8008f793519124fe5cfba86b7cbc6e39c))

## [3.28.1](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.28.0...powerpacks-v3.28.1) (2026-10-16)


### Bug Fixes

* **people:** the decision reads Keep or Skip ([#846](https://github.com/powerset-co/powerpacks/issues/846)) ([3d3a525](https://github.com/powerset-co/powerpacks/commit/3d3a5258ec80f0feb822f1510b0dd13d0fbb0b26))

## [3.28.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.27.0...powerpacks-v3.28.0) (2026-10-16)


### Features

* **desktop:** the app installs its own updates and restarts ([#828](https://github.com/powerset-co/powerpacks/issues/828)) ([94702ff](https://github.com/powerset-co/powerpacks/commit/94702ffad4f6eb5acf1eb5bb4be6945ec9295be9))
* **people:** worth yes/no in place of share; the upload behind a local switch ([#843](https://github.com/powerset-co/powerpacks/issues/843)) ([b3fc5dd](https://github.com/powerset-co/powerpacks/commit/b3fc5dd9b1cf40045faa67a6c99ec4a354360cd9))
* **search:** the chat card is the search form, with More filters and JSON edits ([#829](https://github.com/powerset-co/powerpacks/issues/829)) ([b51094e](https://github.com/powerset-co/powerpacks/commit/b51094e3aaa40c30f7342831b43d5aad0001c453))
* **search:** the pipeline applies the card's edits and logs them (--edits-json) ([#836](https://github.com/powerset-co/powerpacks/issues/836)) ([753ed50](https://github.com/powerset-co/powerpacks/commit/753ed50ca21b411ddf92faff1a9db518b8b4ba7c))
* **search:** traits and filters on the chat card, editable before Execute ([#824](https://github.com/powerset-co/powerpacks/issues/824)) ([9858b45](https://github.com/powerset-co/powerpacks/commit/9858b458003a822f9bb780627429efbada4dbde6))
* **worth:** Luna reads the family's raw messages, and warmth means how readily the owner could ask today ([#822](https://github.com/powerset-co/powerpacks/issues/822)) ([f076b8f](https://github.com/powerset-co/powerpacks/commit/f076b8f31c001357d2ed0776856457e3ae73ddab))


### Bug Fixes

* **accounts:** the Codex card shows the plan as a badge beside the account, with the Pro tiers named ([#839](https://github.com/powerset-co/powerpacks/issues/839)) ([2b57434](https://github.com/powerset-co/powerpacks/commit/2b5743409b1158b0c052a996d3cf1b0ca451b714))
* **desktop:** the in-app agent reads only the installed skills ([#831](https://github.com/powerset-co/powerpacks/issues/831)) ([a54ea98](https://github.com/powerset-co/powerpacks/commit/a54ea980a53a9df7beb047b1096aedd39413a888))
* **search:** a JD cleaner quote may join passages from different paragraphs ([#825](https://github.com/powerset-co/powerpacks/issues/825)) ([2790cdf](https://github.com/powerset-co/powerpacks/commit/2790cdf363097a488e99ca0c14d2235ab2b0fc1f))
* **search:** a plain search runs filter and rerank only, and shows its screened people at once ([#823](https://github.com/powerset-co/powerpacks/issues/823)) ([9a91bb3](https://github.com/powerset-co/powerpacks/commit/9a91bb364f26f9a63b2c6b92d9cd1facbf46bfa1))
* **search:** a quick run on a Powerset set records who in the set knows each person ([#841](https://github.com/powerset-co/powerpacks/issues/841)) ([6d5fa64](https://github.com/powerset-co/powerpacks/commit/6d5fa6434583f6e8b297ff02529f0ca3d40d9f44))
* **searches:** a plain run's row shows its trait scores like the cloud app, not a bare percent ([#837](https://github.com/powerset-co/powerpacks/issues/837)) ([7cddf2e](https://github.com/powerset-co/powerpacks/commit/7cddf2ef77e07ed5ca011d475fd20c9728316b77))
* **searches:** a quick run's header shows no hiring company and no team ([#833](https://github.com/powerset-co/powerpacks/issues/833)) ([34511a7](https://github.com/powerset-co/powerpacks/commit/34511a73462050fde539ec13ad198c0504e8d0ba))
* **searches:** one score per person, and a quick search shows its filters where the pond chain sat ([#830](https://github.com/powerset-co/powerpacks/issues/830)) ([f115262](https://github.com/powerset-co/powerpacks/commit/f115262c39537364ca963b023916d1d57c2c4eb5))
* **search:** local quick search knows Series E–I, filters by interactions with you, and drops investors instead of failing ([#834](https://github.com/powerset-co/powerpacks/issues/834)) ([98c6103](https://github.com/powerset-co/powerpacks/commit/98c6103ff53685f37bfda85dabececa2baa5e52b))
* **search:** model output that bricked a run is read, not refused ([#832](https://github.com/powerset-co/powerpacks/issues/832)) ([2524b60](https://github.com/powerset-co/powerpacks/commit/2524b605b53d6d81cc47f6770454a9a618b7e727))
* **search:** the agent says "Search prepared. Execute or modify?" and nothing else ([#827](https://github.com/powerset-co/powerpacks/issues/827)) ([db1ab7a](https://github.com/powerset-co/powerpacks/commit/db1ab7ac3d0e9f43c8de57efd4c6b3eba4896e91))
* **search:** the JD cleaner no longer checks its source quotes ([#826](https://github.com/powerset-co/powerpacks/issues/826)) ([718899d](https://github.com/powerset-co/powerpacks/commit/718899dbe6e1b0bda998202e88eaa3778dc92564))
* **web:** results rows, account cards, ranking placeholder and the app's one select ([#840](https://github.com/powerset-co/powerpacks/issues/840)) ([f455d70](https://github.com/powerset-co/powerpacks/commit/f455d70025ae96565a4ed7d4b3ef7104c6d45d33))
* **web:** show a search's role ids and tracks as words ([#844](https://github.com/powerset-co/powerpacks/issues/844)) ([070d4ea](https://github.com/powerset-co/powerpacks/commit/070d4ea1b634d746f132ff34f4be658c07b3c0b7))
* **web:** the nine ESLint errors [#840](https://github.com/powerset-co/powerpacks/issues/840) brought to main ([#842](https://github.com/powerset-co/powerpacks/issues/842)) ([83872ab](https://github.com/powerset-co/powerpacks/commit/83872abb945fc0d1bc4ac2683bdacc67aeb4359e))
* **worth:** ask every family every run; never save a refusal ([#845](https://github.com/powerset-co/powerpacks/issues/845)) ([3370485](https://github.com/powerset-co/powerpacks/commit/3370485bcbb0285d47a5c53b8fda7786e775a18e))


### Performance Improvements

* **web:** faster People, Accounts and saved-search loads; the search's prepare step as a chat card ([#820](https://github.com/powerset-co/powerpacks/issues/820)) ([7c9774a](https://github.com/powerset-co/powerpacks/commit/7c9774aaf0dc9aa6105201b02b62fd2d23854f5a))

## [3.27.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.26.0...powerpacks-v3.27.0) (2026-10-15)


### Features

* **app:** one sidebar; chat and results split the page ([#817](https://github.com/powerset-co/powerpacks/issues/817)) ([2908ec8](https://github.com/powerset-co/powerpacks/commit/2908ec81f63f44083bb49fda0b38a1ad0895762a))
* **app:** Setup leaves the side nav once setup is done; Settings offers Repair setup ([#819](https://github.com/powerset-co/powerpacks/issues/819)) ([40db95e](https://github.com/powerset-co/powerpacks/commit/40db95e47c3bae67c1159767a3771d4a6de2c963))
* **app:** the person drawer's icons say what they do on hover ([#812](https://github.com/powerset-co/powerpacks/issues/812)) ([36eedd7](https://github.com/powerset-co/powerpacks/commit/36eedd73b95b33fdbccb4aa11a9a6f085d4603f7))


### Bug Fixes

* **app:** an app with data of its own goes on to Connect instead of an import error ([#818](https://github.com/powerset-co/powerpacks/issues/818)) ([7504c1e](https://github.com/powerset-co/powerpacks/commit/7504c1e30135863a3cff08c7038366670f7ae6fd))
* **search:** results point only at the local viewer; the Powerset upload stays quiet ([#815](https://github.com/powerset-co/powerpacks/issues/815)) ([76560fa](https://github.com/powerset-co/powerpacks/commit/76560fa5ceb5dde6f31a5b344450f10c1619666f))
* **ui:** give search results and chat room ([#816](https://github.com/powerset-co/powerpacks/issues/816)) ([36515b2](https://github.com/powerset-co/powerpacks/commit/36515b27f9069a9fa8eb26866ec9e99c884d1bd7))

## [3.26.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.25.0...powerpacks-v3.26.0) (2026-10-14)


### Features

* **app:** chat folds each turn's commands into one line you can open ([#809](https://github.com/powerset-co/powerpacks/issues/809)) ([bd9c555](https://github.com/powerset-co/powerpacks/commit/bd9c55500ed44f4aaecb610040e969d433d24e19))
* **app:** the account row opens a menu: Settings, Send feedback, Reconnect ([#810](https://github.com/powerset-co/powerpacks/issues/810)) ([6fd4841](https://github.com/powerset-co/powerpacks/commit/6fd4841767f9415707d4eb3b9a74da13aaee4b04))

## [3.25.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.24.0...powerpacks-v3.25.0) (2026-10-14)


### Features

* **app:** when Powerpacks breaks, Codex looks into it, repairs what stops it, and reports ([#805](https://github.com/powerset-co/powerpacks/issues/805)) ([317f0f9](https://github.com/powerset-co/powerpacks/commit/317f0f981ae02e059b92c850c4a02e0483aa69b6))

## [3.24.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.23.0...powerpacks-v3.24.0) (2026-10-14)


### Features

* **app:** pick where chat searches: one of your Powerset sets, or the local index ([#802](https://github.com/powerset-co/powerpacks/issues/802)) ([5aed078](https://github.com/powerset-co/powerpacks/commit/5aed078d26a8ed5912c58930060e1a97e2053348))
* **app:** POWERSET wordmark; no chat suggestion cards; Settings out of the nav ([#799](https://github.com/powerset-co/powerpacks/issues/799)) ([43e821a](https://github.com/powerset-co/powerpacks/commit/43e821a20518102ee60f54afda091cd55592bf83))
* **app:** the search picker shows each set's people, largest first, and a pick shows at once ([#803](https://github.com/powerset-co/powerpacks/issues/803)) ([7269a20](https://github.com/powerset-co/powerpacks/commit/7269a202f88cb7e8bb201efebe141d88a61682ff))
* **search:** drop set contacts browsing; "my contacts" is a people search ([#800](https://github.com/powerset-co/powerpacks/issues/800)) ([dbd19b3](https://github.com/powerset-co/powerpacks/commit/dbd19b39f3be1e14c6fc0498eb1b024c1e41ea39))


### Bug Fixes

* **app:** the search picker is as wide as the pick, not the longest set ([#804](https://github.com/powerset-co/powerpacks/issues/804)) ([bcb3730](https://github.com/powerset-co/powerpacks/commit/bcb3730fce909eeb92502856b92cb835ad10cec2))

## [3.23.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.22.2...powerpacks-v3.23.0) (2026-10-14)


### Features

* **share:** recruiters are shared, even one who only reached out ([#796](https://github.com/powerset-co/powerpacks/issues/796)) ([bcfcd65](https://github.com/powerset-co/powerpacks/commit/bcfcd6576c53fd2c21afc39c86fde2673e8a07b7))
* **signals:** worth, labels and the share call on OpenAI's Luna Decisions ([#795](https://github.com/powerset-co/powerpacks/issues/795)) ([6060b38](https://github.com/powerset-co/powerpacks/commit/6060b38056fa363091ac80d14c186e497babb1f0))
* the Powerpacks Mac app, Settings with the Sets opt-in, and setup's Connect screen ([#798](https://github.com/powerset-co/powerpacks/issues/798)) ([30702ca](https://github.com/powerset-co/powerpacks/commit/30702cab1b9f62dd5e1ed73390a4fd3343d2ed66))
* **worth:** a merge asks nothing; a person is judged once per question version ([#797](https://github.com/powerset-co/powerpacks/issues/797)) ([ed904a5](https://github.com/powerset-co/powerpacks/commit/ed904a574069f5dd4ac3f0f5d6d89ff9713c14e7))


### Bug Fixes

* **searches:** the ask dialog shows the question under Question, not Answers ([#791](https://github.com/powerset-co/powerpacks/issues/791)) ([cc28021](https://github.com/powerset-co/powerpacks/commit/cc28021735d9a0639959e2c1fe3e525ae2611777))

## [3.22.2](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.22.1...powerpacks-v3.22.2) (2026-10-09)


### Bug Fixes

* **sets:** deleting a set withdraws its pending invites; long answer text is cut, not lost ([#784](https://github.com/powerset-co/powerpacks/issues/784)) ([8e52e39](https://github.com/powerset-co/powerpacks/commit/8e52e390bbda6a16cb42700e92612b24fb652026))

## [3.22.1](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.22.0...powerpacks-v3.22.1) (2026-10-09)


### Bug Fixes

* preserve Google login through navigation ([#785](https://github.com/powerset-co/powerpacks/issues/785)) ([2a5caf9](https://github.com/powerset-co/powerpacks/commit/2a5caf929bf7ca8d6b305bf7282e7d0f9a921555))

## [3.22.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.21.2...powerpacks-v3.22.0) (2026-10-09)


### Features

* **asks:** ask the set about pinned candidates ([#776](https://github.com/powerset-co/powerpacks/issues/776)) ([3688333](https://github.com/powerset-co/powerpacks/commit/36883334048973a150c9872fbfca3e74a9004ff1))
* **people:** the share button checks on its own after a share edit ([#782](https://github.com/powerset-co/powerpacks/issues/782)) ([0987d95](https://github.com/powerset-co/powerpacks/commit/0987d9548ea1c240805eebc64979ca53dd4c10cc))
* **share:** powerpacks_ namespaces for the shared network, apart from search ([#780](https://github.com/powerset-co/powerpacks/issues/780)) ([6268f5d](https://github.com/powerset-co/powerpacks/commit/6268f5d000bd3f3e482488b930d4b337625b1c1a))
* **share:** upload to an isolated share_v1 network ([#779](https://github.com/powerset-co/powerpacks/issues/779)) ([9999f5e](https://github.com/powerset-co/powerpacks/commit/9999f5e3eebbdb79f07560c79559afd69473133d))


### Bug Fixes

* **index:** the hash table is written in one bulk insert, not a row at a time ([#774](https://github.com/powerset-co/powerpacks/issues/774)) ([154aa1e](https://github.com/powerset-co/powerpacks/commit/154aa1e6d97a4e63b587d74c3fff32659c05b494))
* **install:** streamline onboarding and managed sign-in ([#764](https://github.com/powerset-co/powerpacks/issues/764)) ([d88ac16](https://github.com/powerset-co/powerpacks/commit/d88ac1641add586b36ac1c43379f6af8cde4ce74))
* **people:** preserve the view on refresh ([#783](https://github.com/powerset-co/powerpacks/issues/783)) ([1b3de85](https://github.com/powerset-co/powerpacks/commit/1b3de85464bfd48c4d11b4bef0cc96374bb48030))
* **people:** share edits refresh the share button; the dialog checks on open ([#781](https://github.com/powerset-co/powerpacks/issues/781)) ([5bef8ec](https://github.com/powerset-co/powerpacks/commit/5bef8eccb92552be6da151c8cf5b9a27e2d10761))
* **review:** keep previous decisions editable ([#772](https://github.com/powerset-co/powerpacks/issues/772)) ([78de367](https://github.com/powerset-co/powerpacks/commit/78de367f10ec85f2f112f953a55778fa5849ab71))
* **review:** re-research from a description, feedback and sign-in are back ([#771](https://github.com/powerset-co/powerpacks/issues/771)) ([293aa93](https://github.com/powerset-co/powerpacks/commit/293aa931fb386025eaffecd6662694b1a695e4d9))

## [3.21.2](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.21.1...powerpacks-v3.21.2) (2026-10-08)


### Bug Fixes

* end timeline line at the final event dot ([#768](https://github.com/powerset-co/powerpacks/issues/768)) ([f85a9a2](https://github.com/powerset-co/powerpacks/commit/f85a9a231b11c0b95460d774942a958d0c3cc61d))

## [3.21.1](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.21.0...powerpacks-v3.21.1) (2026-10-08)


### Bug Fixes

* proxy and batch LinkedIn avatar images ([#766](https://github.com/powerset-co/powerpacks/issues/766)) ([b922029](https://github.com/powerset-co/powerpacks/commit/b922029755dde556fdd2f69f77ed78f96c8592e2))

## [3.21.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.20.0...powerpacks-v3.21.0) (2026-10-08)


### Features

* **deep-context:** every family gets JEV's labels; settle keeps them ([#761](https://github.com/powerset-co/powerpacks/issues/761)) ([834f417](https://github.com/powerset-co/powerpacks/commit/834f41734c62e4f15c8442d4ecd0fcb7a7a8af2a))
* **people:** build and read logbooks inside People (port of [#626](https://github.com/powerset-co/powerpacks/issues/626)) ([#760](https://github.com/powerset-co/powerpacks/issues/760)) ([855e45a](https://github.com/powerset-co/powerpacks/commit/855e45a363951ecb9bde7447d09b994102d5020e))


### Bug Fixes

* correct v2 name matching and local persistence ([#750](https://github.com/powerset-co/powerpacks/issues/750)) ([55b2e53](https://github.com/powerset-co/powerpacks/commit/55b2e535e1a3041fde6d6fb7133f2a94c37466c7))
* **people:** the drawer timeline's line and dots sit inside the list; no 'Decided by AI' ([#757](https://github.com/powerset-co/powerpacks/issues/757)) ([e562893](https://github.com/powerset-co/powerpacks/commit/e5628938c4c19e39a1470dc31ac2fefef6b340b3))
* **share:** family and partners are not shared by default ([#762](https://github.com/powerset-co/powerpacks/issues/762)) ([af6c49c](https://github.com/powerset-co/powerpacks/commit/af6c49c74730e46ee431194596ad6681534e51b3))
* **worth:** keep the request version ([#763](https://github.com/powerset-co/powerpacks/issues/763)) ([18a7855](https://github.com/powerset-co/powerpacks/commit/18a7855dc260b132c482ab6927c8714e06977e35))

## [3.20.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.19.1...powerpacks-v3.20.0) (2026-10-08)


### Features

* **deep-context:** the server records the finished review; run and finish decide the share list ([#756](https://github.com/powerset-co/powerpacks/issues/756)) ([9435585](https://github.com/powerset-co/powerpacks/commit/943558557a013c22b817e5db769b998a8ce63315))
* **review:** a Synthetic badge beside a researched profile's name, with what it means on hover ([#751](https://github.com/powerset-co/powerpacks/issues/751)) ([0d96c64](https://github.com/powerset-co/powerpacks/commit/0d96c644a1b451bcb21e909bd005ec865caaacac))


### Bug Fixes

* **deep-context:** finish keeps the review up when the Modal build fails; realize points at finish ([#754](https://github.com/powerset-co/powerpacks/issues/754)) ([18a1ca6](https://github.com/powerset-co/powerpacks/commit/18a1ca69ae6f8f9d4e511c06fa10fc665de597b7))
* **deep-context:** the index is built on Modal again, under a checked operator id ([#752](https://github.com/powerset-co/powerpacks/issues/752)) ([a65f8d2](https://github.com/powerset-co/powerpacks/commit/a65f8d2e5275eec597bd255e6aca3ef883a2ee95))
* **review:** the Synthetic tooltip says the profile comes from web research ([#755](https://github.com/powerset-co/powerpacks/issues/755)) ([cb227fa](https://github.com/powerset-co/powerpacks/commit/cb227fae64d9e5d8160b8ca1a69a18c91c1cf1c0))


### Documentation

* **deep-context:** restore visible progress tasks ([#738](https://github.com/powerset-co/powerpacks/issues/738)) ([808b116](https://github.com/powerset-co/powerpacks/commit/808b1161c461a48c1f104e1804f52a1f35be3eb8))
* **deep-context:** the visible tasks are the advisor's, never the worker's ([#753](https://github.com/powerset-co/powerpacks/issues/753)) ([28b384f](https://github.com/powerset-co/powerpacks/commit/28b384f16693bff6b6a4f57eb0e92ca3bdf31a35))

## [3.19.1](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.19.0...powerpacks-v3.19.1) (2026-10-07)


### Bug Fixes

* **upload:** the check digest is over the store's rows, as the People page hashes them ([#747](https://github.com/powerset-co/powerpacks/issues/747)) ([b124cf1](https://github.com/powerset-co/powerpacks/commit/b124cf131c831c50868205fcc0957c1cc5d6b530))

## [3.19.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.18.1...powerpacks-v3.19.0) (2026-10-07)


### Features

* **deep-context:** the store upgrades schema 2 to 3 in place ([#745](https://github.com/powerset-co/powerpacks/issues/745)) ([3ca9010](https://github.com/powerset-co/powerpacks/commit/3ca9010094a12af1310447c8dd496f37b8665825))
* **install:** onboarding runs deep-context v2 on the one local page server ([#735](https://github.com/powerset-co/powerpacks/issues/735)) ([59c9954](https://github.com/powerset-co/powerpacks/commit/59c9954af4d72ab6beea4a100757af1068948786))
* **people:** mark a family whose LinkedIn was just fixed as updating, and hold its tags ([#743](https://github.com/powerset-co/powerpacks/issues/743)) ([c9fffaa](https://github.com/powerset-co/powerpacks/commit/c9fffaafdf384268798127e83e02cd79b3b40bb6))
* **share:** the share list, the People page, the upload and lookup on the v2 store ([#736](https://github.com/powerset-co/powerpacks/issues/736)) ([006f401](https://github.com/powerset-co/powerpacks/commit/006f401bd022222254e0e0aee9b7b7990dc6eccd))


### Bug Fixes

* **deep-context:** realize reads blank interaction counts through the people.csv contract ([#742](https://github.com/powerset-co/powerpacks/issues/742)) ([4826de5](https://github.com/powerset-co/powerpacks/commit/4826de5f91351b5c171aef722db45878b3417bb9))
* **deep-context:** the three defects Jake's 3.18 rerun reported ([#740](https://github.com/powerset-co/powerpacks/issues/740)) ([80fe544](https://github.com/powerset-co/powerpacks/commit/80fe5446ee8c4b4a29d2cf4d2dd9d43149e64657))
* **share:** a human's word survives merges; every member gets rows; labels, caches and lookup ([#744](https://github.com/powerset-co/powerpacks/issues/744)) ([557900e](https://github.com/powerset-co/powerpacks/commit/557900e89e0478c78bf31f55845c46074d1752f2))
* **upload:** key shared people by the cloud's uuid, not the store's parent id ([#741](https://github.com/powerset-co/powerpacks/issues/741)) ([b655c4e](https://github.com/powerset-co/powerpacks/commit/b655c4e9016453d1c65e07750f090d3d4f860b6a))

## [3.18.1](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.18.0...powerpacks-v3.18.1) (2026-10-07)


### Features

* renew Gmail consent and reuse scheduled chats ([#730](https://github.com/powerset-co/powerpacks/issues/730)) ([1a7b322](https://github.com/powerset-co/powerpacks/commit/1a7b322f8488354b23ce3e629d1ec24ec306c194))

## [3.18.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.17.2...powerpacks-v3.18.0) (2026-10-07)


### Features

* **deep-context-v2:** blocks 01-03, import load, collect, synthesize ([#725](https://github.com/powerset-co/powerpacks/issues/725)) ([607f612](https://github.com/powerset-co/powerpacks/commit/607f612bc9cc3ebbd4742b887697d71a44ba5640))
* **deep-context-v2:** blocks 05 dedupe and 06 worth ([#727](https://github.com/powerset-co/powerpacks/issues/727)) ([97b5287](https://github.com/powerset-co/powerpacks/commit/97b5287126a23e49855f4d5a8667adb15a2dbcc3))
* **deep-context-v2:** blocks 07 enrich, 08 review, 09 realize ([#729](https://github.com/powerset-co/powerpacks/issues/729)) ([92a6255](https://github.com/powerset-co/powerpacks/commit/92a625531b21b248d01a9a0c3bf4f36bcbadb4dd))
* **deep-context:** the skill runs the v2 pipeline end to end ([#731](https://github.com/powerset-co/powerpacks/issues/731)) ([21aafb7](https://github.com/powerset-co/powerpacks/commit/21aafb7fb15504c095f1a195bc76372bfa092a83))
* supervise onboarding with a persistent tmux worker ([#719](https://github.com/powerset-co/powerpacks/issues/719)) ([3991942](https://github.com/powerset-co/powerpacks/commit/39919428bb4de30f4eddf751f71a7c2611e490e4))


### Bug Fixes

* **deep-context-v2:** read every stored message once, count WhatsApp honestly ([#728](https://github.com/powerset-co/powerpacks/issues/728)) ([6d4d50c](https://github.com/powerset-co/powerpacks/commit/6d4d50cd6954144bb59af65cec4597a501be6aa0))
* reuse completed onboarding setup on reruns ([#721](https://github.com/powerset-co/powerpacks/issues/721)) ([c23fb3c](https://github.com/powerset-co/powerpacks/commit/c23fb3c15220946148479aa95b9760edc7c07943))
* stop dropping real people at service companies from Gmail ([#615](https://github.com/powerset-co/powerpacks/issues/615)) ([777dee5](https://github.com/powerset-co/powerpacks/commit/777dee54bb868863144321a0c27977b0321e0efc))

## [3.17.2](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.17.1...powerpacks-v3.17.2) (2026-10-06)


### Bug Fixes

* rekey Gmail contacts on their original parents ([#723](https://github.com/powerset-co/powerpacks/issues/723)) ([4d74cf6](https://github.com/powerset-co/powerpacks/commit/4d74cf682eb3b9d1e014311ad95b3f3853e060ad))

## [3.17.1](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.17.0...powerpacks-v3.17.1) (2026-10-06)


### Bug Fixes

* preserve synthetic research contact ownership ([#717](https://github.com/powerset-co/powerpacks/issues/717)) ([5ee3f68](https://github.com/powerset-co/powerpacks/commit/5ee3f68b7612d034c00cf1f42097355fd0ab624b))

## [3.17.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.16.4...powerpacks-v3.17.0) (2026-10-05)


### Features

* **install:** one script for every word on the status page ([#715](https://github.com/powerset-co/powerpacks/issues/715)) ([6504d1f](https://github.com/powerset-co/powerpacks/commit/6504d1f4e2a51e3ddb7c798c9b23d3e03d1d7ef6))

## [3.16.4](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.16.3...powerpacks-v3.16.4) (2026-10-05)


### Bug Fixes

* **index:** check positions under the index's own person id ([#713](https://github.com/powerset-co/powerpacks/issues/713)) ([13e4af6](https://github.com/powerset-co/powerpacks/commit/13e4af67dd2616861384ee82c49d18e157f1aeb8))

## [3.16.3](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.16.2...powerpacks-v3.16.3) (2026-10-05)


### Bug Fixes

* **whatsapp:** download history in the background from the scan ([#711](https://github.com/powerset-co/powerpacks/issues/711)) ([46976df](https://github.com/powerset-co/powerpacks/commit/46976dfc82aedcff248a1d28e3cc219b3a4eab86))

## [3.16.2](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.16.1...powerpacks-v3.16.2) (2026-10-05)


### Bug Fixes

* **install:** login and sync rows, WhatsApp link-only, one review count ([#709](https://github.com/powerset-co/powerpacks/issues/709)) ([fb91247](https://github.com/powerset-co/powerpacks/commit/fb91247b4a2a7cfb1f209ac48aa8641a082bf156))
* read complete saved context for person lookups ([#706](https://github.com/powerset-co/powerpacks/issues/706)) ([bf023d0](https://github.com/powerset-co/powerpacks/commit/bf023d049a75832123b525f13fe24bca9a092b35))
* show relationship context in person lookup choices ([#710](https://github.com/powerset-co/powerpacks/issues/710)) ([f144493](https://github.com/powerset-co/powerpacks/commit/f14449367a9b1a1933c4c00bf750d783f1398057))

## [3.16.1](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.16.0...powerpacks-v3.16.1) (2026-10-05)


### Bug Fixes

* integrate recovery with current lookup and review contracts ([ac12323](https://github.com/powerset-co/powerpacks/commit/ac123239d4965082809d58acda42e18536ca45fe))
* preserve Deep Context recovery and final Sol decisions ([3ac2f74](https://github.com/powerset-co/powerpacks/commit/3ac2f74da14390af5f0f73c835af95047ee79a12))
* run versioned healing before Deep Context processing ([0d1e887](https://github.com/powerset-co/powerpacks/commit/0d1e8874e6fbd645aa2c072aa72d54cabe5d102b))

## [3.16.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.15.1...powerpacks-v3.16.0) (2026-10-05)


### Features

* **install:** one approval up front; Gmail uses the Powerset login ([#704](https://github.com/powerset-co/powerpacks/issues/704)) ([2b1d9b8](https://github.com/powerset-co/powerpacks/commit/2b1d9b8c44efdd38742eea781618bd84eeca5240))

## [3.15.1](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.15.0...powerpacks-v3.15.1) (2026-10-05)


### Bug Fixes

* **gmail:** never adopt a teammate's Google project; keep its steps from the user ([#702](https://github.com/powerset-co/powerpacks/issues/702)) ([1e07f0d](https://github.com/powerset-co/powerpacks/commit/1e07f0d2e60c50b51b717deb52d0c426130e0376))

## [3.15.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.14.2...powerpacks-v3.15.0) (2026-10-05)


### Features

* **install:** build search first and offer the review after it ([#701](https://github.com/powerset-co/powerpacks/issues/701)) ([71acd7e](https://github.com/powerset-co/powerpacks/commit/71acd7e468e63b91610ade2479cdfac68e611b3a))
* **install:** save the account's operator id for Modal runs ([#699](https://github.com/powerset-co/powerpacks/issues/699)) ([96e77fc](https://github.com/powerset-co/powerpacks/commit/96e77fca4e794dd1932c8341a3c584281b97c80b))

## [3.14.2](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.14.1...powerpacks-v3.14.2) (2026-10-05)


### Bug Fixes

* **install:** ask for full access and stop chat and cloud sessions again ([#690](https://github.com/powerset-co/powerpacks/issues/690)) ([6e08184](https://github.com/powerset-co/powerpacks/commit/6e081842941b3da84ba3769b80ae3f092770c686))
* **install:** build the index past failed research and list what to fix ([#695](https://github.com/powerset-co/powerpacks/issues/695)) ([4301d69](https://github.com/powerset-co/powerpacks/commit/4301d69e95ebff040d579712da8b8945a91b8496))
* **install:** say what setup is waiting for under the status ([#692](https://github.com/powerset-co/powerpacks/issues/692)) ([a97a189](https://github.com/powerset-co/powerpacks/commit/a97a1897034b437c1c9b1e6294a891b1e76d1acb))
* **install:** serve the launcher from a stable branch each release moves ([#694](https://github.com/powerset-co/powerpacks/issues/694)) ([1f701b0](https://github.com/powerset-co/powerpacks/commit/1f701b07adb622749bdf16e001d78e054d408675))
* **linkedin:** a read is complete when it reaches LinkedIn's count ([#693](https://github.com/powerset-co/powerpacks/issues/693)) ([caa2d4b](https://github.com/powerset-co/powerpacks/commit/caa2d4bc38a9395ed8ba09f328e1e3daeac1810a))
* **linkedin:** ask for LinkedIn's data export when a read stalls ([#697](https://github.com/powerset-co/powerpacks/issues/697)) ([458aef4](https://github.com/powerset-co/powerpacks/commit/458aef49254f0aaaafd7dcade132d70330ddb8f3))
* **linkedin:** stop on a stalled read and record how far a full read got ([#696](https://github.com/powerset-co/powerpacks/issues/696)) ([0d5741c](https://github.com/powerset-co/powerpacks/commit/0d5741c5918782c2dcc1fe1d2c720248fe4a40b6))

## [3.14.1](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.14.0...powerpacks-v3.14.1) (2026-10-05)


### Bug Fixes

* **install:** build the index when research cannot run ([#689](https://github.com/powerset-co/powerpacks/issues/689)) ([592a114](https://github.com/powerset-co/powerpacks/commit/592a114944287a7d79e6fc3a93489e5f86b5b132))
* **install:** take the page port, retry research that never ran, run after save ([#687](https://github.com/powerset-co/powerpacks/issues/687)) ([1c07545](https://github.com/powerset-co/powerpacks/commit/1c0754523cf554d30e0fbdb83ec647a6de0735ae))

## [3.14.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.13.0...powerpacks-v3.14.0) (2026-10-04)


### Features

* guide Powerpacks setup and imports on one live page ([#674](https://github.com/powerset-co/powerpacks/issues/674)) ([600ed3d](https://github.com/powerset-co/powerpacks/commit/600ed3d1d3f17e7dd0dbe1e4f5a6c5cd0e42bd1b))
* run one resumable onboarding pipeline ([#676](https://github.com/powerset-co/powerpacks/issues/676)) ([67289f1](https://github.com/powerset-co/powerpacks/commit/67289f1f0368b6327ec8a55e05382873a1416023))


### Bug Fixes

* find parent dossiers from person names and identifiers ([#683](https://github.com/powerset-co/powerpacks/issues/683)) ([6694997](https://github.com/powerset-co/powerpacks/commit/66949970b23e9c59b49b42315c944d794b1c1423))

## [3.13.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.12.0...powerpacks-v3.13.0) (2026-10-02)


### Features

* **review:** count the people left above the LinkedIn card ([#665](https://github.com/powerset-co/powerpacks/issues/665)) ([5e78b8f](https://github.com/powerset-co/powerpacks/commit/5e78b8f44f6e5f54f714ab5803a6a522275c1dce))


### Bug Fixes

* **deep-context:** resend on the standard tier when Flex refuses ([#669](https://github.com/powerset-co/powerpacks/issues/669)) ([5a8577d](https://github.com/powerset-co/powerpacks/commit/5a8577d736222b17f8dbe778904716a873ccd502))
* **deep-context:** retry any provider error; open bare review on macOS ([#664](https://github.com/powerset-co/powerpacks/issues/664)) ([d2c5ec7](https://github.com/powerset-co/powerpacks/commit/d2c5ec74b86d9ccadb17f61f4c4d949192df50a4))
* **deep-context:** show one LinkedIn for a profile with two addresses ([#668](https://github.com/powerset-co/powerpacks/issues/668)) ([1100dab](https://github.com/powerset-co/powerpacks/commit/1100dab0f06b6a3a4fab907357aad0dce99f71ce))
* **review:** no unconfirmed photo; full summary sentence ([#672](https://github.com/powerset-co/powerpacks/issues/672)) ([c0797fb](https://github.com/powerset-co/powerpacks/commit/c0797fb1afee7f6f0dea7715a7b0d760f48a9c40))
* **review:** settle a re-research in the background, never ask again ([#670](https://github.com/powerset-co/powerpacks/issues/670)) ([f244339](https://github.com/powerset-co/powerpacks/commit/f244339c7ab589dabb753620e519c02fea81bf3f))
* **review:** stop Finish pressing itself in a loop during re-research ([#666](https://github.com/powerset-co/powerpacks/issues/666)) ([89530ce](https://github.com/powerset-co/powerpacks/commit/89530ce603b45844202180cf519dc158541517ec))

## [3.12.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.11.0...powerpacks-v3.12.0) (2026-10-02)


### Features

* **deep-context:** merge the same name, compare only names that can match ([#655](https://github.com/powerset-co/powerpacks/issues/655)) ([0537484](https://github.com/powerset-co/powerpacks/commit/0537484f09ac0d3fee77fbf3c5f7edd99537790f))

## [3.11.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.10.4...powerpacks-v3.11.0) (2026-10-02)


### Features

* **deep-context:** the agent runs enrichment; no worth stop, one review screen ([#660](https://github.com/powerset-co/powerpacks/issues/660)) ([4dc2ff5](https://github.com/powerset-co/powerpacks/commit/4dc2ff5e4b48edda8efc811aec002dc0b991229f))


### Bug Fixes

* **search:** gzip hosted search uploads ([#661](https://github.com/powerset-co/powerpacks/issues/661)) ([d51d872](https://github.com/powerset-co/powerpacks/commit/d51d872618eb93f17d5a68886a63475fa6a20343))

## [3.10.4](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.10.3...powerpacks-v3.10.4) (2026-10-01)


### Bug Fixes

* finish enrichment with partial provider results ([#658](https://github.com/powerset-co/powerpacks/issues/658)) ([2114ee0](https://github.com/powerset-co/powerpacks/commit/2114ee00d791f303743e1e865b6855d062428337))

## [3.10.3](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.10.2...powerpacks-v3.10.3) (2026-10-01)


### Bug Fixes

* continue enrichment after profile fetch failures ([#656](https://github.com/powerset-co/powerpacks/issues/656)) ([1b3a4b3](https://github.com/powerset-co/powerpacks/commit/1b3a4b33e1a532025b2140662801a6639b9b9ca0))

## [3.10.2](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.10.1...powerpacks-v3.10.2) (2026-10-01)


### Bug Fixes

* **deep-context:** ask JEV if two names can be one contact's ([#654](https://github.com/powerset-co/powerpacks/issues/654)) ([4220979](https://github.com/powerset-co/powerpacks/commit/42209795edd8b794bfdfc1ec408c091b05223ee4))
* separate incompatible names and recover original facts ([#652](https://github.com/powerset-co/powerpacks/issues/652)) ([063d2e2](https://github.com/powerset-co/powerpacks/commit/063d2e221112c72eb907a8a4e8397287fe599380))

## [3.10.1](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.10.0...powerpacks-v3.10.1) (2026-10-01)


### Bug Fixes

* **deep-context:** show every merged record's contact on review cards ([#651](https://github.com/powerset-co/powerpacks/issues/651)) ([67cae0e](https://github.com/powerset-co/powerpacks/commit/67cae0e6c4d8f2d8ef98c4e57f5356111e40667a))
* restore contact ownership before identity review ([#649](https://github.com/powerset-co/powerpacks/issues/649)) ([5294a0c](https://github.com/powerset-co/powerpacks/commit/5294a0c834f879faecffe17a92acb8fac1b4d4c8))

## [3.10.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.9.1...powerpacks-v3.10.0) (2026-10-01)


### Features

* **deep-context:** one review page at /, LinkedIn queue in memory ([#648](https://github.com/powerset-co/powerpacks/issues/648)) ([6002d8e](https://github.com/powerset-co/powerpacks/commit/6002d8e16602271ff374e62b0c3ec21168f394d9))


### Bug Fixes

* invalidate bootstrapped Harmonic profiles ([#646](https://github.com/powerset-co/powerpacks/issues/646)) ([f8308d6](https://github.com/powerset-co/powerpacks/commit/f8308d6143d980e4dab2d0e57f2d692fc374b04b))

## [3.9.1](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.9.0...powerpacks-v3.9.1) (2026-10-01)


### Bug Fixes

* align React review with identity enrichment ([#644](https://github.com/powerset-co/powerpacks/issues/644)) ([2db9d6d](https://github.com/powerset-co/powerpacks/commit/2db9d6dfa7788077884dcfef7766e79212d6472e))
* **deep-context:** bring the React review page level with the old page ([#645](https://github.com/powerset-co/powerpacks/issues/645)) ([adb93c1](https://github.com/powerset-co/powerpacks/commit/adb93c178b74608162a1611602d8c7ac1f23635e))
* **deep-context:** repair merges and resolve identity reviews ([#635](https://github.com/powerset-co/powerpacks/issues/635)) ([c7f057a](https://github.com/powerset-co/powerpacks/commit/c7f057a42bb820620aa54ed898cae663028c3ba6))

## [3.9.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.8.6...powerpacks-v3.9.0) (2026-10-01)


### Features

* **deep-context:** the review flow as a React page at /review ([#641](https://github.com/powerset-co/powerpacks/issues/641)) ([b688ada](https://github.com/powerset-co/powerpacks/commit/b688ada958efc2c8a9817981dd856045af7d160d))

## [3.8.6](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.8.5...powerpacks-v3.8.6) (2026-10-01)


### Bug Fixes

* **deep-context:** halve the review page load and status poll ([#639](https://github.com/powerset-co/powerpacks/issues/639)) ([4c3e0a6](https://github.com/powerset-co/powerpacks/commit/4c3e0a6426c782e053ef676cf9c51896f316823c))

## [3.8.5](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.8.4...powerpacks-v3.8.5) (2026-10-01)


### Bug Fixes

* **deep-context:** load one LinkedIn card per click, not the queue ([#637](https://github.com/powerset-co/powerpacks/issues/637)) ([cb8b7bd](https://github.com/powerset-co/powerpacks/commit/cb8b7bd020815d759dab21f05209326bf8e01e99))

## [3.8.4](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.8.3...powerpacks-v3.8.4) (2026-09-30)


### Bug Fixes

* **deep-context:** delete the directory page; a worth click answers in 0.4s ([#633](https://github.com/powerset-co/powerpacks/issues/633)) ([fd05614](https://github.com/powerset-co/powerpacks/commit/fd056149a7fd3288641bcc921dd061a25a172298))

## [3.8.3](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.8.2...powerpacks-v3.8.3) (2026-09-30)


### Bug Fixes

* **deep-context:** hydrate LinkedIn cards in seconds, not a minute ([#631](https://github.com/powerset-co/powerpacks/issues/631)) ([06539b8](https://github.com/powerset-co/powerpacks/commit/06539b8423b9668398be6385769c434c112cf532))

## [3.8.2](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.8.1...powerpacks-v3.8.2) (2026-09-30)


### Bug Fixes

* **deep-context:** stop the status poll from locking out Yes/No saves ([#629](https://github.com/powerset-co/powerpacks/issues/629)) ([b8b937c](https://github.com/powerset-co/powerpacks/commit/b8b937c9eecf206b36c25dc660d8c8f336b4d6c6))

## [3.8.1](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.8.0...powerpacks-v3.8.1) (2026-09-30)


### Bug Fixes

* drop the blanket ask-before-spend rule from AGENTS.md ([#627](https://github.com/powerset-co/powerpacks/issues/627)) ([855b418](https://github.com/powerset-co/powerpacks/commit/855b41879d19166ac9de823c4e26b06b77c241de))

## [3.8.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.7.1...powerpacks-v3.8.0) (2026-09-30)


### ⚠ BREAKING CHANGES

* remove apply-retargets and persist-review-identities; use deep-context realize. Seed and synthesis read SQLite and no longer accept --people-csv.

### Features

* **install:** one bootstrap command any agent can run for the user ([#621](https://github.com/powerset-co/powerpacks/issues/621)) ([271a992](https://github.com/powerset-co/powerpacks/commit/271a9921626bbdb5abc23c7eeeb71747d76207a1))


### Bug Fixes

* clarify completed Deep Context review handoff ([#613](https://github.com/powerset-co/powerpacks/issues/613)) ([e6e367c](https://github.com/powerset-co/powerpacks/commit/e6e367c039ef936b2b4ff2520dd7a34f967bfb1a))
* **codex:** install skills to ~/.agents/skills and clean the old folder ([#620](https://github.com/powerset-co/powerpacks/issues/620)) ([b7d93f2](https://github.com/powerset-co/powerpacks/commit/b7d93f2a08e6ac7c8deb1a2fd611c74d59c90abf))
* **install:** stop off-Mac surfaces and guide bypass permissions ([#619](https://github.com/powerset-co/powerpacks/issues/619)) ([1bde962](https://github.com/powerset-co/powerpacks/commit/1bde9621024fa22cfbb6f913daa2bb7b306093c8))
* keep Deep Context processing in SQLite ([#610](https://github.com/powerset-co/powerpacks/issues/610)) ([437dbe1](https://github.com/powerset-co/powerpacks/commit/437dbe1e99b29a618f53f6f3f1e9662b38b8c91a))
* keep review stages visible during navigation ([#617](https://github.com/powerset-co/powerpacks/issues/617)) ([93bef8a](https://github.com/powerset-co/powerpacks/commit/93bef8ac742368925cad8b5b6488e1aa9ffd2059))
* recover legacy seed data and remove redundant integrity scans ([#623](https://github.com/powerset-co/powerpacks/issues/623)) ([d6c5fb2](https://github.com/powerset-co/powerpacks/commit/d6c5fb26d01a22b763f370e02776e38f159e9174))
* **skills:** keep every skill installable by the Agent Skills standard ([#622](https://github.com/powerset-co/powerpacks/issues/622)) ([ebab68a](https://github.com/powerset-co/powerpacks/commit/ebab68aa22ecd6671ffac0eb606322ea18907503))
* smooth Deep Context review transitions ([#616](https://github.com/powerset-co/powerpacks/issues/616)) ([012c532](https://github.com/powerset-co/powerpacks/commit/012c532d51c30658377b5d689bff37e57f7f7fdd))


### Miscellaneous Chores

* release 3.8.0 as a minor, not a major ([#624](https://github.com/powerset-co/powerpacks/issues/624)) ([aa4fce4](https://github.com/powerset-co/powerpacks/commit/aa4fce4c916f48c1a569b98a8b0e8fdf03b8ee78))

## [3.7.1](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.7.0...powerpacks-v3.7.1) (2026-09-29)


### Bug Fixes

* **import-gmail:** add extra accounts as OAuth test users before consent ([#607](https://github.com/powerset-co/powerpacks/issues/607)) ([d71060e](https://github.com/powerset-co/powerpacks/commit/d71060e06d2d6b6159887792f802e18ea704648a))

## [3.7.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.6.2...powerpacks-v3.7.0) (2026-09-28)


### Features

* add Accounts and Scheduled tasks pages to the local UI ([2acbb7a](https://github.com/powerset-co/powerpacks/commit/2acbb7ad4d4328b2aca863549f88257f77c77bc9))
* add Accounts and Scheduled tasks pages to the local UI ([a865fa0](https://github.com/powerset-co/powerpacks/commit/a865fa09b68cb2f240ec3d59a62bc73627838c98))

## [3.6.2](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.6.1...powerpacks-v3.6.2) (2026-09-28)


### Bug Fixes

* **search:** give the domain judge a strict JSON schema ([5c139c0](https://github.com/powerset-co/powerpacks/commit/5c139c0f7abf930df65a03d338088b3ac6cc7cb5))

## [3.6.1](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.6.0...powerpacks-v3.6.1) (2026-09-28)


### Bug Fixes

* **search:** open a run on its latest pond; drop the pond caption ([47f379f](https://github.com/powerset-co/powerpacks/commit/47f379f0cc2daa45c094e595f26016aed0c34e7d))
* **search:** open a run on its latest pond; drop the pond caption ([8ff2003](https://github.com/powerset-co/powerpacks/commit/8ff20030eff61b46636d4ba5d494b38402c33412))

## [3.6.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.5.0...powerpacks-v3.6.0) (2026-09-28)


### Features

* **search:** filter a screened run's results by pond ([5db5b50](https://github.com/powerset-co/powerpacks/commit/5db5b50763a135285550e03e8c6c72a5c1ab04f5))
* **search:** filter a screened run's results by pond ([a0e02d9](https://github.com/powerset-co/powerpacks/commit/a0e02d9c06763dd2202b5089aa065df4528064f9))

## [3.5.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.4.7...powerpacks-v3.5.0) (2026-09-28)


### Features

* filter team similarity by JD department ([#599](https://github.com/powerset-co/powerpacks/issues/599)) ([0f021df](https://github.com/powerset-co/powerpacks/commit/0f021df29878bd3537430912cecdc25d43fcf15c))

## [3.4.7](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.4.6...powerpacks-v3.4.7) (2026-09-28)


### Bug Fixes

* **people:** drop the Reason column from the People table ([4d69480](https://github.com/powerset-co/powerpacks/commit/4d69480c6e736671006c07f9020ce658ab3fe0de))
* **people:** drop the Reason column from the People table ([8f9ea03](https://github.com/powerset-co/powerpacks/commit/8f9ea031a5ef4314898b7a0f4e6e13129c3040e2))

## [3.4.6](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.4.5...powerpacks-v3.4.6) (2026-09-28)


### Bug Fixes

* **skills:** install owns Gmail machine tools; drop stale onboarding text ([#596](https://github.com/powerset-co/powerpacks/issues/596)) ([58f6663](https://github.com/powerset-co/powerpacks/commit/58f66632ddfbf9114b9288f1d39f8582897bdc21))

## [3.4.5](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.4.4...powerpacks-v3.4.5) (2026-09-28)


### Bug Fixes

* **search:** bundle the viewer's catalog-writing imports ([9acde98](https://github.com/powerset-co/powerpacks/commit/9acde9879ea81708ae5431710202503b42a4a303))
* **search:** bundle the viewer's catalog-writing imports ([865d54e](https://github.com/powerset-co/powerpacks/commit/865d54eee46c92944aa061dcf4d1392012d22936))
* **search:** keep the results viewer importable on Python 3.10 ([7c69d21](https://github.com/powerset-co/powerpacks/commit/7c69d210aab129b92ccc11dd666ea2898b202a14))
* **search:** keep the results viewer importable on Python 3.10 ([b4c1944](https://github.com/powerset-co/powerpacks/commit/b4c19446dd6b771cb2e2ffe0a0f95e4ef38cf5ec))
* **search:** trim the result drawer and plain-word missing team data ([c8790d8](https://github.com/powerset-co/powerpacks/commit/c8790d884a4c1b6949e6124a627c4a1695c408b4))
* **search:** trim the result drawer and plain-word missing team data ([9381aaf](https://github.com/powerset-co/powerpacks/commit/9381aaf3c321d88c34fd1fa053d9007263ecc32f))

## [3.4.4](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.4.3...powerpacks-v3.4.4) (2026-09-28)


### Bug Fixes

* **deep-context:** carry LinkedIn profiles into merged people and the cloud ([#589](https://github.com/powerset-co/powerpacks/issues/589)) ([3db1e91](https://github.com/powerset-co/powerpacks/commit/3db1e91c88cf3c07bbfc506faa56f2a7db682790))

## [3.4.3](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.4.2...powerpacks-v3.4.3) (2026-09-28)


### Bug Fixes

* **upload:** count people new to the cloud as new after a failed run ([#587](https://github.com/powerset-co/powerpacks/issues/587)) ([aca1ba8](https://github.com/powerset-co/powerpacks/commit/aca1ba8b7607fbbbfd5e2b4d967df1bf025a86d6))

## [3.4.2](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.4.1...powerpacks-v3.4.2) (2026-09-28)


### Performance Improvements

* **upload:** batch Postgres writes and local reads for 8 GB laptops ([#585](https://github.com/powerset-co/powerpacks/issues/585)) ([a4e91f4](https://github.com/powerset-co/powerpacks/commit/a4e91f4608c02587efa1fbe360dcc718ab32c939))

## [3.4.1](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.4.0...powerpacks-v3.4.1) (2026-09-28)


### Bug Fixes

* **deep-context:** the share walk ends when the People page opens ([#583](https://github.com/powerset-co/powerpacks/issues/583)) ([baca198](https://github.com/powerset-co/powerpacks/commit/baca198c03d5ff88c81b677170d0b0e3d48deb50))

## [3.4.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.3.0...powerpacks-v3.4.0) (2026-09-28)


### Features

* **deep-context:** a share route with its own plan, asked at the end ([#581](https://github.com/powerset-co/powerpacks/issues/581)) ([f3799fd](https://github.com/powerset-co/powerpacks/commit/f3799fde526099117ae3a9f8a903bb9ef2eeba87))

## [3.3.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.2.0...powerpacks-v3.3.0) (2026-09-28)


### Features

* **powerset:** update-powerpacks installs the search and upload keys ([#579](https://github.com/powerset-co/powerpacks/issues/579)) ([4b895b7](https://github.com/powerset-co/powerpacks/commit/4b895b7d2983923d012277bc1a2c0fdabd4c0523))

## [3.2.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.1.0...powerpacks-v3.2.0) (2026-09-28)


### Features

* add independent team similarity to deep search ([#574](https://github.com/powerset-co/powerpacks/issues/574)) ([42d0ac3](https://github.com/powerset-co/powerpacks/commit/42d0ac30adb720fd19736dc37efcb2dc9afbe883))
* **deep-context:** one local server and one React app for People and Searches ([#575](https://github.com/powerset-co/powerpacks/issues/575)) ([89eb388](https://github.com/powerset-co/powerpacks/commit/89eb3885aa894ee60d878aa61eea27db0ec691f3))


### Bug Fixes

* default unjudged LinkedIn imports to worth yes ([#577](https://github.com/powerset-co/powerpacks/issues/577)) ([3e5bc3b](https://github.com/powerset-co/powerpacks/commit/3e5bc3ba55f287ec33ccc6365b71d2c9dfa4ae8f))

## [3.1.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v3.0.0...powerpacks-v3.1.0) (2026-09-26)


### ⚠ BREAKING CHANGES

* **deep-context:** bin/deep-context migrate-sqlite is gone; legacy installs run ensure-parents then seed.
* **deep-context:** bin/deep-context check no longer returns migrate-sqlite as a next command; legacy installs run ensure-parents then seed.

### Features

* **deep-context:** notable LinkedIn titles are worth yes ([#564](https://github.com/powerset-co/powerpacks/issues/564)) ([9c250f8](https://github.com/powerset-co/powerpacks/commit/9c250f822f86f8184e052595b2485a1d02e259ba))
* **deep-context:** seed legacy decisions onto cold parents ([#563](https://github.com/powerset-co/powerpacks/issues/563)) ([71c479f](https://github.com/powerset-co/powerpacks/commit/71c479f0227fcc871743cdf47ca1fca42686f8c5))
* Preserve and append deep context facts ([#573](https://github.com/powerset-co/powerpacks/issues/573)) ([cf99532](https://github.com/powerset-co/powerpacks/commit/cf995329d9c2cd6b1b91c956e46f764458b142a2))


### Bug Fixes

* **deep-context:** set aside the August store instead of crashing check ([#571](https://github.com/powerset-co/powerpacks/issues/571)) ([a192832](https://github.com/powerset-co/powerpacks/commit/a19283235c8748715f4433c564211ed4385710cf))


### Performance Improvements

* **deep-context:** keep store reads bounded on large installs ([#567](https://github.com/powerset-co/powerpacks/issues/567)) ([960d1c6](https://github.com/powerset-co/powerpacks/commit/960d1c6ae126d8f2881fbbdcfdab6d4780c611be))


### Documentation

* **deep-context:** note that the seed upgrade path ships in 3.1.0 ([#569](https://github.com/powerset-co/powerpacks/issues/569)) ([f453f65](https://github.com/powerset-co/powerpacks/commit/f453f654d0536e972336c6b2799dc7af0eb097ba))


### Code Refactoring

* **deep-context:** delete the whole-graph legacy migration ([#566](https://github.com/powerset-co/powerpacks/issues/566)) ([acc003a](https://github.com/powerset-co/powerpacks/commit/acc003a01e36e5f7b15cc617ffe32557423a3985))

## [3.0.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v2.14.0...powerpacks-v3.0.0) (2026-09-25)


### ⚠ BREAKING CHANGES

* **deep-context:** Deep Context state lives in .powerpacks/deep-context/deep-context.sqlite; the share stage's CSV outputs are tables; `cluster` drops the OpenAI model, effort, timeout, retry and confidence flags; the Messages import contract is v8 and re-imports.

### Features

* **search:** profile-only Jev capability judge, default for JD runs ([8c34766](https://github.com/powerset-co/powerpacks/commit/8c347665400f6f0434cbaecb164cf3174eb2c99e))
* **search:** profile-only Jev capability judge, default for JD runs ([f2a7c9a](https://github.com/powerset-co/powerpacks/commit/f2a7c9ad447fd3a186bf1ae4ca66a897c0235d33))
* **search:** skip the Luna filter on Jev JD runs ([78e5a63](https://github.com/powerset-co/powerpacks/commit/78e5a63e6acfdc31f0ec7425ce2b2395fa7dd998))


### Bug Fixes

* **ingestion:** keep the group-only rule in the import floor ([#562](https://github.com/powerset-co/powerpacks/issues/562)) ([badce40](https://github.com/powerset-co/powerpacks/commit/badce40baaf1966787a2fbf353cb28010b7e76ef))
* **search:** keep the 40 most recent positions in Jev requests ([e0ecbc3](https://github.com/powerset-co/powerpacks/commit/e0ecbc343ee9a7df604b96da0b2cc6fefae94c49))
* **search:** let a fresh hydrate win the rerank frontier ([8e18458](https://github.com/powerset-co/powerpacks/commit/8e18458cd32b3857bb22e67309814099027a50e7))
* **search:** never show the screen's own score in the viewer ([19cc697](https://github.com/powerset-co/powerpacks/commit/19cc697232fce38601d845d6cd7c01ca7c7b4114))
* **search:** trim Jev positions after normalization ([67f87ec](https://github.com/powerset-co/powerpacks/commit/67f87ec77f96fc28fd262fd4b3ff261317bdca8d))


### Documentation

* **search:** say the pin-stage Jev signals are kept as training data ([3404d17](https://github.com/powerset-co/powerpacks/commit/3404d17930b3346f6674f9f0d67b4cb85ff6dbf5))


### Code Refactoring

* **deep-context:** SQLite-backed pipeline and review UI ([#453](https://github.com/powerset-co/powerpacks/issues/453)) ([1dbae39](https://github.com/powerset-co/powerpacks/commit/1dbae39093e580626ee5434d105fd3dc7caf7b4d))

## [2.14.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v2.13.0...powerpacks-v2.14.0) (2026-09-25)


### Features

* **share:** label, share and upload the local network to Powerset ([#557](https://github.com/powerset-co/powerpacks/issues/557)) ([e38a584](https://github.com/powerset-co/powerpacks/commit/e38a5842f5cbbfae10172b6a706f51fc71cccb4d))

## [2.13.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v2.12.0...powerpacks-v2.13.0) (2026-09-25)


### Features

* **search:** add pin confidence and taste to judged candidates ([8546f77](https://github.com/powerset-co/powerpacks/commit/8546f7793ee49c79919e0eb25500ed6618588db9))
* **search:** add pin confidence and taste to judged candidates ([5e5ba31](https://github.com/powerset-co/powerpacks/commit/5e5ba31b83a1bf50533642efc720553d98213417))


### Bug Fixes

* **ingestion:** read existing LinkedIn discovery status ([29be0d3](https://github.com/powerset-co/powerpacks/commit/29be0d35be6f8db8b406e074c6ba5a304529ac83))
* **ingestion:** report a failed linkedin import manifest in status ([2b0267e](https://github.com/powerset-co/powerpacks/commit/2b0267e53c10ce7c47c4350f2877cc4c8caa85c2))
* **search:** place Taste and Suggested Pin under the overall reasoning ([122b588](https://github.com/powerset-co/powerpacks/commit/122b5882f104b8bf04f69d104547ba771a0fe698))
* **search:** round every row badge and control like the filters ([3bd5395](https://github.com/powerset-co/powerpacks/commit/3bd5395db4d9b01a2e8a715cc0c6b50e0e89de2c))
* **search:** stack Suggested Pin under the overall score ([a9779da](https://github.com/powerset-co/powerpacks/commit/a9779da44c45fccc767c8dda328e929919dc6cd2))


### Documentation

* **ingestion:** trim import-gmail and import-messages skill instructions ([9f95571](https://github.com/powerset-co/powerpacks/commit/9f95571d3b97d0f59125f4eaa1b06f2612376983))
* **search:** describe the Suggested Pin badge placement ([d5b2849](https://github.com/powerset-co/powerpacks/commit/d5b284921d0a6b6d8d5ee1cb73c3c28306a87b0e))

## [2.12.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v2.11.1...powerpacks-v2.12.0) (2026-09-21)


### Features

* **search:** share email account breakdowns in results ([#550](https://github.com/powerset-co/powerpacks/issues/550)) ([35fccc9](https://github.com/powerset-co/powerpacks/commit/35fccc913b43cb532e997f030bfd81575c7daed7))

## [2.11.1](https://github.com/powerset-co/powerpacks/compare/powerpacks-v2.11.0...powerpacks-v2.11.1) (2026-09-21)


### Bug Fixes

* **search:** always show selected operators as initials ([#548](https://github.com/powerset-co/powerpacks/issues/548)) ([eb6e0c7](https://github.com/powerset-co/powerpacks/commit/eb6e0c7472b029370cfe8f032f334a8e5b9f3423))

## [2.11.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v2.10.1...powerpacks-v2.11.0) (2026-09-21)


### Features

* **search:** show per-operator message counts ([#546](https://github.com/powerset-co/powerpacks/issues/546)) ([ab7532f](https://github.com/powerset-co/powerpacks/commit/ab7532f9f8b80f11c1e441512ecd04428b72c634))

## [2.10.1](https://github.com/powerset-co/powerpacks/compare/powerpacks-v2.10.0...powerpacks-v2.10.1) (2026-09-21)


### Bug Fixes

* **search:** compact multiple operator chips to initials ([#544](https://github.com/powerset-co/powerpacks/issues/544)) ([7bd36b2](https://github.com/powerset-co/powerpacks/commit/7bd36b2d9f9bd81a32b70eec55b35403dd8061f5))

## [2.10.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v2.9.0...powerpacks-v2.10.0) (2026-09-21)


### Features

* **search:** select operators with avatar chips ([#542](https://github.com/powerset-co/powerpacks/issues/542)) ([3f55a0e](https://github.com/powerset-co/powerpacks/commit/3f55a0e5b249e089dc7e2045c4ec44bb4fe8b77f))

## [2.9.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v2.8.0...powerpacks-v2.9.0) (2026-09-21)


### Features

* **search:** filter viewer results by operator ([#540](https://github.com/powerset-co/powerpacks/issues/540)) ([e2a68a2](https://github.com/powerset-co/powerpacks/commit/e2a68a24afd59cb1c3830622e1d1d10c830d6db0))

## [2.8.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v2.7.0...powerpacks-v2.8.0) (2026-09-21)


### Features

* **search:** integrate structured JDs and optimized scoring ([6ba7c7e](https://github.com/powerset-co/powerpacks/commit/6ba7c7e3fe330375c9b959c1463d7b48908f87d1))
* **search:** release structured JDs and optimized scoring ([6ba7c7e](https://github.com/powerset-co/powerpacks/commit/6ba7c7e3fe330375c9b959c1463d7b48908f87d1))


### Bug Fixes

* **search:** align structured JD and scoring integration ([ed8d126](https://github.com/powerset-co/powerpacks/commit/ed8d1263817ae74ead42fc17eac36cf27a8f53d5))
* **search:** ground judge explanations in evidence ([2e7ae58](https://github.com/powerset-co/powerpacks/commit/2e7ae58ed9d9c9011e9a963996c6e285c4bc43db))
* **search:** preserve the calibrated Jev rubric ([e427b72](https://github.com/powerset-co/powerpacks/commit/e427b72909093a50c5147942b8b2fa1486450c64))
* **search:** retain shared profile evidence import ([323aa4c](https://github.com/powerset-co/powerpacks/commit/323aa4ce809ee2f12f1d8c7b047e63a2a06cc658))

## [2.7.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v2.6.0...powerpacks-v2.7.0) (2026-09-21)


### Features

* **search:** hydrate network sources and enable hosted pins ([#536](https://github.com/powerset-co/powerpacks/issues/536)) ([796619e](https://github.com/powerset-co/powerpacks/commit/796619e670aac116127a37f8643cb71fce1c4dd5))

## [2.6.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v2.5.0...powerpacks-v2.6.0) (2026-09-20)


### Features

* **powerset:** fetch missing TypeSafe key during updates ([8fca0e5](https://github.com/powerset-co/powerpacks/commit/8fca0e5671f2dc5fedefd3abb053664f82f6c760))
* **powerset:** fetch missing TypeSafe key during updates ([d67a16e](https://github.com/powerset-co/powerpacks/commit/d67a16ece9b982c83bf0a534b1219e88e7c2351b))

## [2.5.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v2.4.0...powerpacks-v2.5.0) (2026-09-18)


### Features

* enable reviewer-scoped hosted feedback ([c0d2b0d](https://github.com/powerset-co/powerpacks/commit/c0d2b0d5fe82c4cd08819fa6dc2fe51fb2924792))
* enable reviewer-scoped hosted search feedback ([6d6fc27](https://github.com/powerset-co/powerpacks/commit/6d6fc27d286b019f078fd3056abdc6fe97817646))


### Bug Fixes

* version hosted assets by their content ([9c8f8b1](https://github.com/powerset-co/powerpacks/commit/9c8f8b1d94e56cc2fd315e5db95eb11dc8742b4b))

## [2.4.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v2.3.1...powerpacks-v2.4.0) (2026-09-18)


### Features

* host local search snapshots with a shared renderer ([7d8ab00](https://github.com/powerset-co/powerpacks/commit/7d8ab001bed65e37e8c30444d97820df3c645b68))
* package shared read-only search snapshots ([d414210](https://github.com/powerset-co/powerpacks/commit/d414210a78cbcc61877abc9eff69e3ea13997b8b))
* upload private search snapshots after ponds ([5ad00cd](https://github.com/powerset-co/powerpacks/commit/5ad00cd6aa35b0b5306fb6c80849148b426173eb))


### Bug Fixes

* keep filtered results hidden on mobile ([fb8b844](https://github.com/powerset-co/powerpacks/commit/fb8b844948a7b4f3c154b4025d428aed627b42e8))
* preserve result scores and CSV filtering ([735e912](https://github.com/powerset-co/powerpacks/commit/735e912dcddef78257c59a535d74442348430a0a))

## [2.3.1](https://github.com/powerset-co/powerpacks/compare/powerpacks-v2.3.0...powerpacks-v2.3.1) (2026-09-17)


### Bug Fixes

* **search:** preserve task state when resuming reviewed ponds ([#525](https://github.com/powerset-co/powerpacks/issues/525)) ([5bac531](https://github.com/powerset-co/powerpacks/commit/5bac531ca08adccaed441d1d2c4698404bc7f5f4))

## [2.3.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v2.2.0...powerpacks-v2.3.0) (2026-09-17)


### Features

* **search:** replace JD reranking with Terra v5 ([#523](https://github.com/powerset-co/powerpacks/issues/523)) ([2eb0541](https://github.com/powerset-co/powerpacks/commit/2eb054149e6c806252cd1260a2bcb46e3fa20545))

## [2.2.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v2.1.8...powerpacks-v2.2.0) (2026-09-16)


### Features

* **search:** add qualification and opportunity judges ([#522](https://github.com/powerset-co/powerpacks/issues/522)) ([71f54a0](https://github.com/powerset-co/powerpacks/commit/71f54a04089d61671f2b7eeef41bfd1a967d6b33))


### Bug Fixes

* **search:** preserve reviewed pond intent ([#519](https://github.com/powerset-co/powerpacks/issues/519)) ([beaff8c](https://github.com/powerset-co/powerpacks/commit/beaff8c7bdaecece1bfd4be5d17718ec827814d0))

## [2.1.8](https://github.com/powerset-co/powerpacks/compare/powerpacks-v2.1.7...powerpacks-v2.1.8) (2026-09-15)


### Bug Fixes

* preserve native Gemma qualification ratings ([#517](https://github.com/powerset-co/powerpacks/issues/517)) ([97f90c6](https://github.com/powerset-co/powerpacks/commit/97f90c6882379bf16b3cac48f63757052e34c0fb))

## [2.1.7](https://github.com/powerset-co/powerpacks/compare/powerpacks-v2.1.6...powerpacks-v2.1.7) (2026-09-15)


### Bug Fixes

* enable CE on Powerpacks update ([#515](https://github.com/powerset-co/powerpacks/issues/515)) ([ee29b5b](https://github.com/powerset-co/powerpacks/commit/ee29b5b19123cd5d2267b196ed58381ec0871e3c))

## [2.1.6](https://github.com/powerset-co/powerpacks/compare/powerpacks-v2.1.5...powerpacks-v2.1.6) (2026-09-15)


### Bug Fixes

* **search:** replace MoE with one CE-gated move-likelihood judge ([#513](https://github.com/powerset-co/powerpacks/issues/513)) ([36e970d](https://github.com/powerset-co/powerpacks/commit/36e970d6c8bfc00bf0207df14a517058df9c7daa))

## [2.1.5](https://github.com/powerset-co/powerpacks/compare/powerpacks-v2.1.4...powerpacks-v2.1.5) (2026-09-14)


### Bug Fixes

* match CE beta inputs to trained checkpoint ([#511](https://github.com/powerset-co/powerpacks/issues/511)) ([a92784d](https://github.com/powerset-co/powerpacks/commit/a92784d9af97522bfb51be55c02825c7b94df265))

## [2.1.4](https://github.com/powerset-co/powerpacks/compare/powerpacks-v2.1.3...powerpacks-v2.1.4) (2026-09-14)


### Bug Fixes

* **search:** restrict local title expansion to role phrases ([#508](https://github.com/powerset-co/powerpacks/issues/508)) ([7910ecd](https://github.com/powerset-co/powerpacks/commit/7910ecd4166a99961812a3968a0773b887d522e3))

## [2.1.3](https://github.com/powerset-co/powerpacks/compare/powerpacks-v2.1.2...powerpacks-v2.1.3) (2026-09-14)


### Bug Fixes

* **search:** persist custom result tags ([#479](https://github.com/powerset-co/powerpacks/issues/479)) ([a07f4ff](https://github.com/powerset-co/powerpacks/commit/a07f4ff8e66a573f61808fc5984e3b368b54fa39))

## [2.1.2](https://github.com/powerset-co/powerpacks/compare/powerpacks-v2.1.1...powerpacks-v2.1.2) (2026-09-14)


### Bug Fixes

* index CISO role IDs ([#439](https://github.com/powerset-co/powerpacks/issues/439)) ([acc2d98](https://github.com/powerset-co/powerpacks/commit/acc2d98600d4c8e9a8a4d99b15565629f4642324))


### Documentation

* put the agent conduct contract first ([#440](https://github.com/powerset-co/powerpacks/issues/440)) ([2a4a7e0](https://github.com/powerset-co/powerpacks/commit/2a4a7e002888bfce4d3a0aad3d58ebd59aca21df))

## [2.1.1](https://github.com/powerset-co/powerpacks/compare/powerpacks-v2.1.0...powerpacks-v2.1.1) (2026-09-14)


### Bug Fixes

* **search:** show cross-encoder scores on a five-point scale ([#502](https://github.com/powerset-co/powerpacks/issues/502)) ([ce89649](https://github.com/powerset-co/powerpacks/commit/ce896495b92f73933f88c460f17c408ea3655ebe))

## [2.1.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v2.0.4...powerpacks-v2.1.0) (2026-09-13)


### Features

* **search:** add opt-in parallel cross-encoder scoring ([#500](https://github.com/powerset-co/powerpacks/issues/500)) ([40989c1](https://github.com/powerset-co/powerpacks/commit/40989c19e396d63a48b1f45078c6242661025b1a))


### Bug Fixes

* **search:** tuck rating rubric behind info tooltip ([48bac12](https://github.com/powerset-co/powerpacks/commit/48bac12bf5fa7ad9ca76fee83b8da3a0a17c18f2))

## [2.0.4](https://github.com/powerset-co/powerpacks/compare/powerpacks-v2.0.3...powerpacks-v2.0.4) (2026-09-10)


### Bug Fixes

* **search:** use five-point recruiter ratings ([4f79495](https://github.com/powerset-co/powerpacks/commit/4f794954b6ea7820da724057214a419c5117a776))

## [2.0.3](https://github.com/powerset-co/powerpacks/compare/powerpacks-v2.0.2...powerpacks-v2.0.3) (2026-09-09)


### Bug Fixes

* **search:** generate pond queries directly from JDs ([#494](https://github.com/powerset-co/powerpacks/issues/494)) ([60dc186](https://github.com/powerset-co/powerpacks/commit/60dc1867ad0d7eb0707ecef62e1fccc1d293f18f))

## [2.0.2](https://github.com/powerset-co/powerpacks/compare/powerpacks-v2.0.1...powerpacks-v2.0.2) (2026-09-09)


### Bug Fixes

* **search:** preserve job posting locations ([e23e784](https://github.com/powerset-co/powerpacks/commit/e23e7845029169400366c4a95ce01b4549747c84))

## [2.0.1](https://github.com/powerset-co/powerpacks/compare/powerpacks-v2.0.0...powerpacks-v2.0.1) (2026-09-08)


### Bug Fixes

* Save taste scores in the background ([#489](https://github.com/powerset-co/powerpacks/issues/489)) ([f4242e8](https://github.com/powerset-co/powerpacks/commit/f4242e8ba2ed3b3df459aa51c3face0278fb9c7d))


### Miscellaneous Chores

* Correct the patch release metadata ([#490](https://github.com/powerset-co/powerpacks/issues/490)) ([050883e](https://github.com/powerset-co/powerpacks/commit/050883e2c4f1079f9b8ab5a6a10d35533d464925))

## [2.0.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v1.25.1...powerpacks-v2.0.0) (2026-09-08)


### ⚠ BREAKING CHANGES

* **search:** one deep engine with post-compile JD traits ([#480](https://github.com/powerset-co/powerpacks/issues/480))

### Features

* **search:** collect human scores for results ([#487](https://github.com/powerset-co/powerpacks/issues/487)) ([57504d2](https://github.com/powerset-co/powerpacks/commit/57504d260d7045866782017bb40acd12065d5034))
* **search:** one deep engine with post-compile JD traits ([#480](https://github.com/powerset-co/powerpacks/issues/480)) ([e63ff48](https://github.com/powerset-co/powerpacks/commit/e63ff488691f8bff845dcf15b9230e2a9a8e27a4))


### Bug Fixes

* **search:** ground JD judgments in original work evidence ([#485](https://github.com/powerset-co/powerpacks/issues/485)) ([6ffd594](https://github.com/powerset-co/powerpacks/commit/6ffd5940cd4640d3ec0120d848c7ccb95e43037f))
* **search:** preserve JD trait evidence ([#484](https://github.com/powerset-co/powerpacks/issues/484)) ([38f6ed9](https://github.com/powerset-co/powerpacks/commit/38f6ed98381d77a01454219080442ac690f97895))
* **search:** share JD qualification lessons ([#483](https://github.com/powerset-co/powerpacks/issues/483)) ([e559c49](https://github.com/powerset-co/powerpacks/commit/e559c49f737c480213a1ae6421bf4e9b52e00820))

## [1.25.1](https://github.com/powerset-co/powerpacks/compare/powerpacks-v1.25.0...powerpacks-v1.25.1) (2026-09-02)


### Bug Fixes

* avoid updater summary SIGPIPE ([8127131](https://github.com/powerset-co/powerpacks/commit/8127131239975a34fd87fe6de66c97f55923deef))
* **search:** refine marketing and sales ponds ([c4c705a](https://github.com/powerset-co/powerpacks/commit/c4c705a3b1caf38940bf828adfd26d381f3d6578))

## [1.25.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v1.24.0...powerpacks-v1.25.0) (2026-09-01)


### Features

* route LinkedIn enrichment through the gateway ([#474](https://github.com/powerset-co/powerpacks/issues/474)) ([d8a1640](https://github.com/powerset-co/powerpacks/commit/d8a164044c76ff30369d93f655b6202bc4666b37))
* **search:** capture user edits and ship them as feedback rows ([#471](https://github.com/powerset-co/powerpacks/issues/471)) ([950af24](https://github.com/powerset-co/powerpacks/commit/950af243ce058bb0ff8224d3db6b29f0fdac6a21))


### Bug Fixes

* **search:** expose pond production stages ([#476](https://github.com/powerset-co/powerpacks/issues/476)) ([220dd98](https://github.com/powerset-co/powerpacks/commit/220dd98b247eae211089c6c9d610e2bdb98c6ed6))
* **search:** expose the general pond prompt path ([#477](https://github.com/powerset-co/powerpacks/issues/477)) ([a6a7431](https://github.com/powerset-co/powerpacks/commit/a6a74314f4963f6ee77f72efb4dc18b714e6f9a6))

## [1.24.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v1.23.0...powerpacks-v1.24.0) (2026-08-31)


### Features

* route pond prompts by role family ([#472](https://github.com/powerset-co/powerpacks/issues/472)) ([f489e6c](https://github.com/powerset-co/powerpacks/commit/f489e6c1b0c29313f95c448b87f916a314dd5075))
* **search:** add company-fit expert panel ([396c5ed](https://github.com/powerset-co/powerpacks/commit/396c5ed605c360cdac7a0039afff35033687c3cb))
* **search:** add company-fit expert panel ([e38396b](https://github.com/powerset-co/powerpacks/commit/e38396bc4f40691dd650b63cddd8e51d0993ed65))
* **search:** add result labels and CSV export ([121ab85](https://github.com/powerset-co/powerpacks/commit/121ab85544ca0df57ddefb423d59fc3ce4fa8675))
* **search:** add result labels and CSV export ([cdaf922](https://github.com/powerset-co/powerpacks/commit/cdaf922ac47d0c1f11e6f6806b6d281bbf4e512a))


### Bug Fixes

* **search:** use canonical company fit evidence ([a47f448](https://github.com/powerset-co/powerpacks/commit/a47f448bacd0c4418bd39553ce0fd8ad904ebc38))
* **search:** use canonical company fit evidence ([1a19b9a](https://github.com/powerset-co/powerpacks/commit/1a19b9af7141d9ad29729692754abce4ccbc58c3))

## [1.23.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v1.22.0...powerpacks-v1.23.0) (2026-08-26)


### Features

* **search:** fit-annotate top 100; viewer shows every reranked row ([#462](https://github.com/powerset-co/powerpacks/issues/462)) ([4685c95](https://github.com/powerset-co/powerpacks/commit/4685c95029e4daa683ef4ee0508be224c64fe42a))

## [1.22.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v1.21.3...powerpacks-v1.22.0) (2026-08-26)


### Features

* **search:** group badges with hover why; feedback carries full search context ([#454](https://github.com/powerset-co/powerpacks/issues/454)) ([afedcf9](https://github.com/powerset-co/powerpacks/commit/afedcf9fc62f931e94fee5119f64507256b4a2d7))
* **search:** seed EA capability-equivalent adjacent-pond move ([#456](https://github.com/powerset-co/powerpacks/issues/456)) ([a622181](https://github.com/powerset-co/powerpacks/commit/a6221814dd213453e298bd939e0696ff13e3c09e))


### Bug Fixes

* **search:** neutral destination pull when destination facts are dark ([#461](https://github.com/powerset-co/powerpacks/issues/461)) ([9fd7ff7](https://github.com/powerset-co/powerpacks/commit/9fd7ff792dc9cefef81e44d8caa7fdc99b787122))


### Documentation

* add code shape and prose ground rules ([#457](https://github.com/powerset-co/powerpacks/issues/457)) ([aee51bc](https://github.com/powerset-co/powerpacks/commit/aee51bc8e7f5ca50ac5da8b891ba390c3ecd9c78))

## [1.21.3](https://github.com/powerset-co/powerpacks/compare/powerpacks-v1.21.2...powerpacks-v1.21.3) (2026-08-25)


### Bug Fixes

* **search:** failed JD fetch asks for a chat paste ([#451](https://github.com/powerset-co/powerpacks/issues/451)) ([60a2fee](https://github.com/powerset-co/powerpacks/commit/60a2fee890cd00e7b0a3fb995f480ef6854e856b))

## [1.21.2](https://github.com/powerset-co/powerpacks/compare/powerpacks-v1.21.1...powerpacks-v1.21.2) (2026-08-25)


### Bug Fixes

* **search:** relax next-move direction policy ([#449](https://github.com/powerset-co/powerpacks/issues/449)) ([906d657](https://github.com/powerset-co/powerpacks/commit/906d657a0e7dbe804d51449b726f6bdc3860b8a5))

## [1.21.1](https://github.com/powerset-co/powerpacks/compare/powerpacks-v1.21.0...powerpacks-v1.21.1) (2026-08-25)


### Bug Fixes

* **search:** post-1.21.0 harness and viewer batch ([#447](https://github.com/powerset-co/powerpacks/issues/447)) ([a21c07c](https://github.com/powerset-co/powerpacks/commit/a21c07ceba7c84350d5cf1d2babd89e89683efbf))

## [1.21.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v1.20.0...powerpacks-v1.21.0) (2026-08-25)


### Features

* **search:** result-driven search harness in deep mode ([#441](https://github.com/powerset-co/powerpacks/issues/441)) ([8a54cfd](https://github.com/powerset-co/powerpacks/commit/8a54cfd57e1706ec2a47824261aaed3cd98d5329))

## [1.20.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v1.19.0...powerpacks-v1.20.0) (2026-08-24)


### Features

* pull provisioned RapidAPI runtime key ([#444](https://github.com/powerset-co/powerpacks/issues/444)) ([d116a55](https://github.com/powerset-co/powerpacks/commit/d116a5595dae421a0c8ef09b499f9c96a03f0674))

## [1.19.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v1.18.0...powerpacks-v1.19.0) (2026-08-24)


### Features

* pull provisioned Parallel runtime key ([#442](https://github.com/powerset-co/powerpacks/issues/442)) ([64f4f8e](https://github.com/powerset-co/powerpacks/commit/64f4f8ec99a0ec1c9e5c0c9119a8b70df0ba91e0))

## [1.18.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v1.17.3...powerpacks-v1.18.0) (2026-08-05)


### Features

* **install:** vendored sha256-pinned uv bootstrap so setup survives a cold macOS ([#428](https://github.com/powerset-co/powerpacks/issues/428)) ([15480d3](https://github.com/powerset-co/powerpacks/commit/15480d333f5ddcd5d88fd56d4f2f7cc4d1862270))


### Bug Fixes

* **deep-context:** heal is uncapped by default — a silent cap left judge-skips unhealed ([#436](https://github.com/powerset-co/powerpacks/issues/436)) ([94bc20c](https://github.com/powerset-co/powerpacks/commit/94bc20c0c3a5e8573a19164ea377c9c050f11e43))

## [1.17.3](https://github.com/powerset-co/powerpacks/compare/powerpacks-v1.17.2...powerpacks-v1.17.3) (2026-08-05)


### Bug Fixes

* **deep-context:** stages complete independently — drop the people-before-linkedin ceremony guard ([#432](https://github.com/powerset-co/powerpacks/issues/432)) ([e07ff2e](https://github.com/powerset-co/powerpacks/commit/e07ff2eb92735def5a141d385633b5ec9b5570ef))

## [1.17.2](https://github.com/powerset-co/powerpacks/compare/powerpacks-v1.17.1...powerpacks-v1.17.2) (2026-08-05)


### Bug Fixes

* **deep-context:** settle reaches row-keyed ghost candidates — no-pub rows ([#430](https://github.com/powerset-co/powerpacks/issues/430)) ([e88fb7c](https://github.com/powerset-co/powerpacks/commit/e88fb7c137ea0fd9511367d41a308924a26cd1e1))

## [1.17.1](https://github.com/powerset-co/powerpacks/compare/powerpacks-v1.17.0...powerpacks-v1.17.1) (2026-08-05)


### Bug Fixes

* **deep-context:** review order — heal first, restart, URL only, no auto-open; fixture-store cleanup ([#427](https://github.com/powerset-co/powerpacks/issues/427)) ([05dc35d](https://github.com/powerset-co/powerpacks/commit/05dc35df609fcafaf6e6c62a5cc1f061dac68315))

## [1.17.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v1.16.0...powerpacks-v1.17.0) (2026-08-05)


### Features

* **deep-context:** self-healing review — one profile door, pre-serve heal, dead-link recovery, judge auto-apply ([#425](https://github.com/powerset-co/powerpacks/issues/425)) ([81b17e4](https://github.com/powerset-co/powerpacks/commit/81b17e42fd9261548e0dec09eba80ef839c64dcd))

## [1.16.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v1.15.3...powerpacks-v1.16.0) (2026-08-05)


### Features

* **deep-context:** review hardening — terminal No, legacy repair, restart verb, confidence badge ([#423](https://github.com/powerset-co/powerpacks/issues/423)) ([88ac199](https://github.com/powerset-co/powerpacks/commit/88ac19979ba8a925187d54be529e3959bb314099))

## [1.15.3](https://github.com/powerset-co/powerpacks/compare/powerpacks-v1.15.2...powerpacks-v1.15.3) (2026-08-05)


### Bug Fixes

* **deep-context:** re-research never cycles back; Skip why-note + card feedback menu ([#421](https://github.com/powerset-co/powerpacks/issues/421)) ([95716da](https://github.com/powerset-co/powerpacks/commit/95716da82f6d2331a96153736740f0cde270d213))

## [1.15.2](https://github.com/powerset-co/powerpacks/compare/powerpacks-v1.15.1...powerpacks-v1.15.2) (2026-08-04)


### Miscellaneous Chores

* cut 1.15.2 so the review skill-route doc ships to stable ([9129d95](https://github.com/powerset-co/powerpacks/commit/9129d95e736cbaedd1fb48417029f1e3684b0cff))

## [1.15.1](https://github.com/powerset-co/powerpacks/compare/powerpacks-v1.15.0...powerpacks-v1.15.1) (2026-08-04)


### Bug Fixes

* **deep-context:** ceremony-free stage advances and per-stage review verb ([#415](https://github.com/powerset-co/powerpacks/issues/415)) ([9822926](https://github.com/powerset-co/powerpacks/commit/9822926bc442b479d5cb297bc8e2a9562622957e))
* **deep-context:** delete the Finish ceremony page entirely ([#417](https://github.com/powerset-co/powerpacks/issues/417)) ([cc53ddc](https://github.com/powerset-co/powerpacks/commit/cc53ddc4a2a985245ec43ca4917178cc2abaefc9))

## [1.15.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v1.14.0...powerpacks-v1.15.0) (2026-08-04)


### Features

* **deep-context:** linear re-research review flow, stored-row identity policy, and card UX overhaul ([#413](https://github.com/powerset-co/powerpacks/issues/413)) ([acc0d32](https://github.com/powerset-co/powerpacks/commit/acc0d32543de5d981950833f4e0ae16f13ef5c2d))


### Bug Fixes

* **deep-context:** hydrate the proposed profile before judging a retarget ([#410](https://github.com/powerset-co/powerpacks/issues/410)) ([1cfe083](https://github.com/powerset-co/powerpacks/commit/1cfe083fe654c8ba437d2f964b8dae4f9b66deb2))
* **deep-context:** prefer the richer profile view when judging a retarget ([#412](https://github.com/powerset-co/powerpacks/issues/412)) ([75ee8d4](https://github.com/powerset-co/powerpacks/commit/75ee8d4a2943b144af0560711ada86316624bd47))

## [1.14.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v1.13.0...powerpacks-v1.14.0) (2026-08-03)


### Features

* **deep-context:** reconcile prefers cache but always retrieves missing profiles ([#408](https://github.com/powerset-co/powerpacks/issues/408)) ([0616bae](https://github.com/powerset-co/powerpacks/commit/0616bae3fa2d243cf03373e63e7ec132bb4ddc44))

## [1.13.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v1.12.0...powerpacks-v1.13.0) (2026-08-03)


### Features

* **deep-context:** professional content policy for dossiers — professional-content-v5 ([#398](https://github.com/powerset-co/powerpacks/issues/398)) ([6551ab9](https://github.com/powerset-co/powerpacks/commit/6551ab9dcc0d706b5d5ec2ce69fd056bdb4f3dfd))

## [1.12.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v1.11.0...powerpacks-v1.12.0) (2026-08-02)


### Features

* **deep-context:** directory shows only confirmed LinkedIns; confirmed names promote ([#403](https://github.com/powerset-co/powerpacks/issues/403)) ([dbc544d](https://github.com/powerset-co/powerpacks/commit/dbc544dc92c5a52f300ffa5579a7321cc3eac1f5))


### Bug Fixes

* **deep-context:** drop footer-junk phones from dossier identifiers ([#404](https://github.com/powerset-co/powerpacks/issues/404)) ([5af745d](https://github.com/powerset-co/powerpacks/commit/5af745d839b8946f07e290d09f89e5dfcb08fd68))
* **deep-context:** pane says Summary once — drop the dossier's duplicate label ([#401](https://github.com/powerset-co/powerpacks/issues/401)) ([a2a3cdc](https://github.com/powerset-co/powerpacks/commit/a2a3cdc7cffdfaba97e8fc30408e26c104fb1709))
* **ingestion:** name indexes count distinct person ids, not catalog rows ([#400](https://github.com/powerset-co/powerpacks/issues/400)) ([31d7221](https://github.com/powerset-co/powerpacks/commit/31d7221017f71b082e7aa6b0abade825bc850573))

## [1.11.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v1.10.0...powerpacks-v1.11.0) (2026-08-01)


### Features

* **deep-context:** visible feedback errors, one-click re-login, general-feedback menu ([#397](https://github.com/powerset-co/powerpacks/issues/397)) ([afc4499](https://github.com/powerset-co/powerpacks/commit/afc4499f49ce3bc9e8deb81a0a1fe2c7ca846a93))

## [1.10.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v1.9.0...powerpacks-v1.10.0) (2026-07-31)


### Features

* **search:** use Luna for filtering and reranking ([#382](https://github.com/powerset-co/powerpacks/issues/382)) ([8524a19](https://github.com/powerset-co/powerpacks/commit/8524a1966ab88c77a418ca7cc7de7932582af6cd))

## [1.9.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v1.8.1...powerpacks-v1.9.0) (2026-07-31)


### Features

* inline artifact attachments for $feedback (--artifact, gzip+base64) ([#390](https://github.com/powerset-co/powerpacks/issues/390)) ([efc2503](https://github.com/powerset-co/powerpacks/commit/efc25034705bf14284e1613e352d3d3937c7562c))


### Bug Fixes

* $feedback guidance for $deep-context sessions ([#393](https://github.com/powerset-co/powerpacks/issues/393)) ([3cb0462](https://github.com/powerset-co/powerpacks/commit/3cb0462c8e49cd0ff60cb0d817171202270f6e2a))

## [1.8.1](https://github.com/powerset-co/powerpacks/compare/powerpacks-v1.8.0...powerpacks-v1.8.1) (2026-07-31)


### Bug Fixes

* **deep-context:** two-step worth decide — form first, move on send/skip ([#389](https://github.com/powerset-co/powerpacks/issues/389)) ([195098f](https://github.com/powerset-co/powerpacks/commit/195098f12e0cf8c8d4d7a4d9875902ebd47e9d48))

## [1.8.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v1.7.0...powerpacks-v1.8.0) (2026-07-31)


### Features

* $feedback skill — session-inspecting feedback filed to the Powerset endpoint ([#388](https://github.com/powerset-co/powerpacks/issues/388)) ([7d4a80e](https://github.com/powerset-co/powerpacks/commit/7d4a80e73173ff91a8b57c03ca46499512dfecf2))
* **deep-context:** personal connections with network value are yes — professional-worth-v4 ([#386](https://github.com/powerset-co/powerpacks/issues/386)) ([b4fe861](https://github.com/powerset-co/powerpacks/commit/b4fe8616d4df1484d6c5728019b5435504a66dd4))


### Bug Fixes

* **powerset:** missing API config returns a failed payload, not an escaping exit ([#380](https://github.com/powerset-co/powerpacks/issues/380)) ([cc1f027](https://github.com/powerset-co/powerpacks/commit/cc1f0278e49c7d136982ed7cf0f4ac0907732d88))

## [1.7.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v1.6.0...powerpacks-v1.7.0) (2026-07-31)


### Features

* **deep-context:** Maybe tab in the directory — the undecided burn-down pile ([#384](https://github.com/powerset-co/powerpacks/issues/384)) ([d8188e6](https://github.com/powerset-co/powerpacks/commit/d8188e632bfeab7ab8ce269cdae7800245f447ab))
* **deep-context:** network worth is an evidence bar — professional-worth-v3 ([#381](https://github.com/powerset-co/powerpacks/issues/381)) ([52b3a51](https://github.com/powerset-co/powerpacks/commit/52b3a5156fb2afadd015f97cc6084a74c7ed7652))

## [1.6.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v1.5.0...powerpacks-v1.6.0) (2026-07-31)


### Features

* **deep-context:** directory decisions — guided retargets, feedback to prod, contact-identifier policy, synthesis v2 ([#375](https://github.com/powerset-co/powerpacks/issues/375)) ([11355c8](https://github.com/powerset-co/powerpacks/commit/11355c831626415545e01ec7e423ba4e4bc29d89))
* Reflect bench CLI — score / report / gate (Phase 0, PR C, 3/4) ([#373](https://github.com/powerset-co/powerpacks/issues/373)) ([67e014b](https://github.com/powerset-co/powerpacks/commit/67e014b33573de8a2a4e80fa4e35accbee4b34b6))
* Reflect bench scorers — GT survival funnel + NDCG (Phase 0, PR A, 2/4) ([#372](https://github.com/powerset-co/powerpacks/issues/372)) ([91c6c7b](https://github.com/powerset-co/powerpacks/commit/91c6c7bb29daead5b1d568f1c6156f223d004bc3))
* usage capture + deep-loop timing (Phase 0, PR B, 4/4) ([#374](https://github.com/powerset-co/powerpacks/issues/374)) ([03e3f3a](https://github.com/powerset-co/powerpacks/commit/03e3f3ad70ea6a242343ca994eb7a1dc5069677e))


### Documentation

* commit Reflect bench objective, acceptance contract, and Search v2 proposal ([#371](https://github.com/powerset-co/powerpacks/issues/371)) ([4edc6d0](https://github.com/powerset-co/powerpacks/commit/4edc6d0a92c35edb8b397ee25acf44bb7a8ef2bb))

## [1.5.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v1.4.0...powerpacks-v1.5.0) (2026-07-30)


### Features

* **deep-context:** always open review directory ([c06c9a5](https://github.com/powerset-co/powerpacks/commit/c06c9a54cdcfc686f67c84281799b9dc6223c73c))

## [1.4.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v1.3.1...powerpacks-v1.4.0) (2026-07-30)


### Features

* **deep-context:** `view` and `stop` commands — directory browse + review-session release ([#362](https://github.com/powerset-co/powerpacks/issues/362)) ([e6bd113](https://github.com/powerset-co/powerpacks/commit/e6bd1133580039baed9a741d54405d073e13a8c7))
* **deep-context:** in-process Parallel client + single-writer review sessions (SSE, session lock, in-memory progress) ([#360](https://github.com/powerset-co/powerpacks/issues/360)) ([f023724](https://github.com/powerset-co/powerpacks/commit/f023724fd5c68abc9b7d6bd81060f3c4412bd522))
* **deep-context:** one review door — `review` lands on the directory once the flow completes ([#363](https://github.com/powerset-co/powerpacks/issues/363)) ([cf9a84d](https://github.com/powerset-co/powerpacks/commit/cf9a84df5b1d2cf5912200243cb99ebf8f5b7241))

## [1.3.1](https://github.com/powerset-co/powerpacks/compare/powerpacks-v1.3.0...powerpacks-v1.3.1) (2026-07-28)


### Miscellaneous Chores

* cut 1.3.1 with the review-app node conversion ([302b789](https://github.com/powerset-co/powerpacks/commit/302b7891ed954b31623c1011a4064718070f4c30))

## [1.3.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v1.2.1...powerpacks-v1.3.0) (2026-07-27)


### Features

* **ingestion:** convert deep-context to the declared pipeline contract ([#351](https://github.com/powerset-co/powerpacks/issues/351)) ([b9ea71c](https://github.com/powerset-co/powerpacks/commit/b9ea71c2e1938b8eba2084618150c325429558a5))

## [1.2.1](https://github.com/powerset-co/powerpacks/compare/powerpacks-v1.2.0...powerpacks-v1.2.1) (2026-07-27)


### Bug Fixes

* **deep-context:** make canonical review state consistent ([#350](https://github.com/powerset-co/powerpacks/issues/350)) ([57932e3](https://github.com/powerset-co/powerpacks/commit/57932e373a634cd65ae494de7bcc32a4de958d61))
* **deep-context:** qualify synthesized identifiers ([#345](https://github.com/powerset-co/powerpacks/issues/345)) ([956c688](https://github.com/powerset-co/powerpacks/commit/956c6884d1c28f04a66b532f1869bf9b2106adea))

## [1.2.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v1.1.0...powerpacks-v1.2.0) (2026-07-27)


### ⚠ BREAKING CHANGES

* **ingestion:** `.powerpacks/network-import/discover/{gmail,messages}/contacts.csv` are no longer written, and the gmail discovery manifest no longer carries `contacts_csv`. `match_local_candidates.py --local-people` has no default and `--no-local-people` is removed.
* **ingestion:** `merged/people.csv` no longer carries the merge bookkeeping or `linkedin_verified*` columns, the merge no longer applies `overrides/*.csv` decisions, `index_contacts_pipeline`'s `--include-existing-artifacts` flag is gone, and the merge's side CSVs plus `merge_manifest.json` are no longer written.

### Features

* **discover/gmail:** rebuild contacts.csv when the output is empty or a full rerun is asked for ([#334](https://github.com/powerset-co/powerpacks/issues/334)) ([078819c](https://github.com/powerset-co/powerpacks/commit/078819c246928646533b4f5e330c4d678ff8f651))
* **enrich:** annotate enrichment failures instead of deleting rows, and cache only permanent failures ([#331](https://github.com/powerset-co/powerpacks/issues/331)) ([71bb20f](https://github.com/powerset-co/powerpacks/commit/71bb20f0bd13c69fd60b5a5a7d205cf31fb1a165))
* **ingestion:** a person with a LinkedIn key, an email, or a phone is a person ([#330](https://github.com/powerset-co/powerpacks/issues/330)) ([48852df](https://github.com/powerset-co/powerpacks/commit/48852dff8a2128469427c1e0d0d606def080f294))
* **ingestion:** declare pipeline inputs, outputs, and row shapes as a contract ([#340](https://github.com/powerset-co/powerpacks/issues/340)) ([b412fb5](https://github.com/powerset-co/powerpacks/commit/b412fb56a43b53e167d9836d56b49705319fd937))


### Bug Fixes

* **deep-context:** one owner per index key, a free identity tier, and reachable contact-only people ([#337](https://github.com/powerset-co/powerpacks/issues/337)) ([5dad52d](https://github.com/powerset-co/powerpacks/commit/5dad52d1bdb0b7b275c5d4334f52714f65d262a9))
* **ingestion:** merge unresolved contacts into people ([3a77d40](https://github.com/powerset-co/powerpacks/commit/3a77d407c7a6521b2f70c4cd242469d51e8f0d42))
* **ingestion:** merge unresolved contacts into people ([f5aae22](https://github.com/powerset-co/powerpacks/commit/f5aae22cd7e0fb3fb40229d364a93c11d85b9988))
* **ingestion:** one LinkedIn slug normalizer, and a merge key that re-derives it ([#329](https://github.com/powerset-co/powerpacks/issues/329)) ([7b6a7d2](https://github.com/powerset-co/powerpacks/commit/7b6a7d2be699142ee22950966cf7cbc3e46b8110))
* **install:** the release's own updater finishes the update ([#327](https://github.com/powerset-co/powerpacks/issues/327)) ([dbdb02f](https://github.com/powerset-co/powerpacks/commit/dbdb02f6c6b2484cc154cfb4d4398561fdef2737))
* **search:** make local search tests hermetic; records-dir profiles win over implicit CSV fallback ([#348](https://github.com/powerset-co/powerpacks/issues/348)) ([5c14780](https://github.com/powerset-co/powerpacks/commit/5c14780dd73a5fab9d73522f1aebfc0d80ca60f7))


### Miscellaneous Chores

* cap the next release at a minor bump ([05393e2](https://github.com/powerset-co/powerpacks/commit/05393e2bfd25367cd1f93fe6953f5ca2f5f0fb4c))


### Code Refactoring

* **ingestion:** rewrite the people merge as one primitive with one output ([#338](https://github.com/powerset-co/powerpacks/issues/338)) ([80d48aa](https://github.com/powerset-co/powerpacks/commit/80d48aab367bf5c7179b301f0f7b38fab32929cd))

## [1.1.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v1.0.0...powerpacks-v1.1.0) (2026-07-24)


### Features

* **install:** installs follow published releases, not the tip of main ([#324](https://github.com/powerset-co/powerpacks/issues/324)) ([c6d39bb](https://github.com/powerset-co/powerpacks/commit/c6d39bb672c7eed79bbb71ab2a141010d163c9dd))

## [1.0.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v0.18.0...powerpacks-v1.0.0) (2026-07-24)


### ⚠ BREAKING CHANGES

* **ingestion:** ingestion primitive paths and CLI contracts changed. The discover_contacts_pipeline and import_contacts_pipeline packages are now discover and imports; gmail's discover engine is extract_gmail and the WhatsApp binary client split out of the extractor; account selection is explicit CLI flags with no accounts.json fallback; ledger subcommands (approve, continue, status) are replaced by a single idempotent run plus an approve-spend flag; and the retired skills, console app, and legacy resolver are removed.
* **deep-context:** import_contacts_pipeline/gmail.py no longer accepts --resolve-legacy / --approve-parallel-spend; in-import Parallel resolution and RapidAPI hydration are permanently removed in favor of bin/deep-context migrate-legacy + the judged review loop.
* removes retired primitives (llm_review_contacts, prepare_research_queue, build_research_review_csv, review_research_web, estimate_gmail_sync, gmail_metadata_sync) and the before_split module.
* **deep-context:** the review app runs the mid-flow pipeline itself ([#258](https://github.com/powerset-co/powerpacks/issues/258))
* **deep-context:** replace the Codex bridge with review-status --wait ([#256](https://github.com/powerset-co/powerpacks/issues/256))
* **search:** packs/search/primitives/local_search_pipeline/ and packs/search/primitives/local_duckdb/ are removed; local runs use search_network_pipeline.py --backend local.
* **search:** packs/search/primitives/route_query/ is removed; the $search skill contract changed from classifier-dispatch to the recorded decision contract.
* **search:** $recruit and $search-profile are removed; use $search (a job URL / pasted JD / role brief routes to its deep mode automatically).

### Features

* **adapters:** auto-generated install stamp for stale-install detection ([#187](https://github.com/powerset-co/powerpacks/issues/187)) ([023cca2](https://github.com/powerset-co/powerpacks/commit/023cca252c71b5a9cdc3aeec9cda5f7497e9846d))
* **deep-context:** adaptive Gmail collection (1600 per vertical) ([#160](https://github.com/powerset-co/powerpacks/issues/160)) ([19a536e](https://github.com/powerset-co/powerpacks/commit/19a536ef031ddf84a8c46c27e331c3f8ea827e20))
* **deep-context:** adopt pre-sig merge verdicts by name so old files reuse for free ([#224](https://github.com/powerset-co/powerpacks/issues/224)) ([409a620](https://github.com/powerset-co/powerpacks/commit/409a6206763902ded537ea82f39a60552bec1208))
* **deep-context:** cache same-person verdicts so reruns only judge new pairs ([#223](https://github.com/powerset-co/powerpacks/issues/223)) ([52e5b01](https://github.com/powerset-co/powerpacks/commit/52e5b01400098c5bcf1262021e4ec6d0d333e3a2))
* **deep-context:** clearer, calmer merged-person review UI ([#156](https://github.com/powerset-co/powerpacks/issues/156)) ([475cb51](https://github.com/powerset-co/powerpacks/commit/475cb51dc1d9668539cc725ab20e0e66a6a15e97))
* **deep-context:** composite first/last-initial blocking key for same-person clustering ([#286](https://github.com/powerset-co/powerpacks/issues/286)) ([f6972ad](https://github.com/powerset-co/powerpacks/commit/f6972ad5f4a6620c9ff6ccd755687d36b380be06))
* **deep-context:** confident judge rejections stand without a human check ([#307](https://github.com/powerset-co/powerpacks/issues/307)) ([6c3b703](https://github.com/powerset-co/powerpacks/commit/6c3b703f39c4fc89cfef48e244c34275c9c72afd))
* **deep-context:** exclude ("X out") people from the network + live review-UI feedback ([#154](https://github.com/powerset-co/powerpacks/issues/154)) ([963795f](https://github.com/powerset-co/powerpacks/commit/963795fe635731927ed1da8a5ff20a24ee7b3e75))
* **deep-context:** human-readable plan copy + batch size 500 + review-UI polish ([#218](https://github.com/powerset-co/powerpacks/issues/218)) ([04c6bf7](https://github.com/powerset-co/powerpacks/commit/04c6bf7ea3941d28b698bc2f2e56377b6a544a4f))
* **deep-context:** judge-accepted found profiles stand without a human check ([#306](https://github.com/powerset-co/powerpacks/issues/306)) ([4b8c424](https://github.com/powerset-co/powerpacks/commit/4b8c424b8367a39c868e1c22107cd749b2606126))
* **deep-context:** live search across worth review views (table filter + maybe typeahead) ([#283](https://github.com/powerset-co/powerpacks/issues/283)) ([b843a87](https://github.com/powerset-co/powerpacks/commit/b843a87af67e4a756539b435d15a9115174f8b79))
* **deep-context:** LLM 2-sentence profile summaries in prefetch + card Summary precedence ([#233](https://github.com/powerset-co/powerpacks/issues/233)) ([3ac1707](https://github.com/powerset-co/powerpacks/commit/3ac17078362b83133bc7f97a3981bf8269c5d3f0))
* **deep-context:** lower the research confirm bar to 0.80 and share the predicate gate ([#308](https://github.com/powerset-co/powerpacks/issues/308)) ([58558dd](https://github.com/powerset-co/powerpacks/commit/58558ddbc401eba651e012ab72767f09505329e6))
* **deep-context:** merge same-person records linked by a message-only email ([#222](https://github.com/powerset-co/powerpacks/issues/222)) ([a4be3aa](https://github.com/powerset-co/powerpacks/commit/a4be3aac50e5aeb9c79f28364c7d902a4da005cd))
* **deep-context:** migrate legacy parallel resolutions into the reviewable retarget loop ([#316](https://github.com/powerset-co/powerpacks/issues/316)) ([3bc32b0](https://github.com/powerset-co/powerpacks/commit/3bc32b09192e99647576a30fb8a054b7033ea489))
* **deep-context:** name-match unlinked contacts to your LinkedIn connections ([#221](https://github.com/powerset-co/powerpacks/issues/221)) ([c5a50d9](https://github.com/powerset-co/powerpacks/commit/c5a50d9d931c7a36d4bf6250524e317cf11469ce))
* **deep-context:** profile-card review batch + Codex review-agent bridge ([#230](https://github.com/powerset-co/powerpacks/issues/230)) ([18dc651](https://github.com/powerset-co/powerpacks/commit/18dc651750a2decffee06dd26c9d692b6b90ccd1))
* **deep-context:** restart command + drop the prefetch nag from the review UI ([#249](https://github.com/powerset-co/powerpacks/issues/249)) ([7248b48](https://github.com/powerset-co/powerpacks/commit/7248b48a6cf7485a1876374e5f0069275bf94c31))
* **deep-context:** restart replays the FULL journey — clear human identity decisions too ([#251](https://github.com/powerset-co/powerpacks/issues/251)) ([a653f10](https://github.com/powerset-co/powerpacks/commit/a653f10f24d3dc85db1f4bb2cc524f31b3175f34))
* **deep-context:** retarget judge defaults to medium effort at 128 lanes ([#311](https://github.com/powerset-co/powerpacks/issues/311)) ([66fbeca](https://github.com/powerset-co/powerpacks/commit/66fbeca8371a1ee6e92d5c75dc9cb9f2a1de4f73))
* **deep-context:** review synthetic profiles in the UI + research plausibly-absent opt-in ([#189](https://github.com/powerset-co/powerpacks/issues/189)) ([dca613a](https://github.com/powerset-co/powerpacks/commit/dca613a50c7590a6803ea3ef92e7c7c789872863))
* **deep-context:** review UI overhaul + judged deep-research retargets ([#226](https://github.com/powerset-co/powerpacks/issues/226)) ([8ee87f0](https://github.com/powerset-co/powerpacks/commit/8ee87f0ae5a3505d8d0af65887f949d52a6b4168))
* **deep-context:** review-card layout fixes + expandable Add-People rows ([#217](https://github.com/powerset-co/powerpacks/issues/217)) ([b5c74aa](https://github.com/powerset-co/powerpacks/commit/b5c74aa6ec54be3e703060625a86095c3df22600))
* **deep-context:** review-only fast path for the skill ([#158](https://github.com/powerset-co/powerpacks/issues/158)) ([b6bf4df](https://github.com/powerset-co/powerpacks/commit/b6bf4dfc3d2cc48184825e99556427efdd966170))
* **deep-context:** shared identifiers decide merges in code, not model attention ([#313](https://github.com/powerset-co/powerpacks/issues/313)) ([2a27d40](https://github.com/powerset-co/powerpacks/commit/2a27d40e426b337e914954a1c2932fbbb6b08fe3))
* **deep-context:** spam-screen merge rule, Rejected tab, one-click merged-person review, re-review command ([#183](https://github.com/powerset-co/powerpacks/issues/183)) ([3dca6b8](https://github.com/powerset-co/powerpacks/commit/3dca6b8533fd0a707668e8de80a274b7a23de1fd))
* **deep-context:** synthetic profiles from deep research (no-LinkedIn people become searchable) ([#188](https://github.com/powerset-co/powerpacks/issues/188)) ([85af417](https://github.com/powerset-co/powerpacks/commit/85af417c83c745681abe43e842631613b7202b30))
* **deep-context:** the review app runs the mid-flow pipeline itself ([#258](https://github.com/powerset-co/powerpacks/issues/258)) ([78f721c](https://github.com/powerset-co/powerpacks/commit/78f721c96c44f35860fdbd994dd895b02396c734))
* **deep-context:** the staged flow only ever moves forward ([#309](https://github.com/powerset-co/powerpacks/issues/309)) ([e078c26](https://github.com/powerset-co/powerpacks/commit/e078c26ba332e28dbde35b296e674237810ccae6))
* **deep-context:** worth cards show the raw-message evidence with a stale callout ([#295](https://github.com/powerset-co/powerpacks/issues/295)) ([bb0fddb](https://github.com/powerset-co/powerpacks/commit/bb0fddb0c7b28062b8a931ad55feefb0a577a7f7))
* **deep-context:** worth_view.py — the entire worth stage in one file ([#272](https://github.com/powerset-co/powerpacks/issues/272)) ([403dd2f](https://github.com/powerset-co/powerpacks/commit/403dd2f281127948a16f8844e79630664eda96d2))
* **import-messages:** smart-default incremental WhatsApp sync + sync/full verbs ([#245](https://github.com/powerset-co/powerpacks/issues/245)) ([4f93906](https://github.com/powerset-co/powerpacks/commit/4f9390653ad186ff7510e905a0a420f94c98fdb0))
* **indexing:** parallelize processing stages ([ff50179](https://github.com/powerset-co/powerpacks/commit/ff501794875f8c8f43d922aae444b941d8ab489f))
* **indexing:** use Parquet embedding caches ([#201](https://github.com/powerset-co/powerpacks/issues/201)) ([1c83980](https://github.com/powerset-co/powerpacks/commit/1c83980e6dedf4ebaa184db9d095911178c5a9c7))
* **indexing:** use Parquet throughout local indexing ([06d6175](https://github.com/powerset-co/powerpacks/commit/06d6175b010b5319c4eae982a8c43384f2b8f54f))
* **ingestion:** $clean-slate — standalone skill for the full pipeclean ([#274](https://github.com/powerset-co/powerpacks/issues/274)) ([fa9672e](https://github.com/powerset-co/powerpacks/commit/fa9672e44206028b0148849124c82f1c2b1705f9))
* **ingestion:** $deep-setup — centralized post-import processing layer ([#206](https://github.com/powerset-co/powerpacks/issues/206)) ([df6a00c](https://github.com/powerset-co/powerpacks/commit/df6a00cabf1ec0cb733548a7c9da02f2e31bb29d))
* **ingestion:** bin/clean-slate — scrub derived state, preserve paid artifacts ([#270](https://github.com/powerset-co/powerpacks/issues/270)) ([703e778](https://github.com/powerset-co/powerpacks/commit/703e7787d650ef2e0cf30dd8133c0566259a098c))
* **ingestion:** context-informed network-worth triage (yes/maybe/no) + review filters ([#207](https://github.com/powerset-co/powerpacks/issues/207)) ([a7a4e60](https://github.com/powerset-co/powerpacks/commit/a7a4e605f5d98aa4d842684e0fe4bf557626fcb9))
* **ingestion:** deliver pinned wacli as a prebuilt download + refresh via $update-powerpacks ([#263](https://github.com/powerset-co/powerpacks/issues/263)) ([7ba9c40](https://github.com/powerset-co/powerpacks/commit/7ba9c40df04c1e57b9008fb558b2a8bac4a743cb))
* **ingestion:** detect pre-full-sync WhatsApp links and nudge a re-link ([#268](https://github.com/powerset-co/powerpacks/issues/268)) ([83f8df5](https://github.com/powerset-co/powerpacks/commit/83f8df5b1d0290b865108e08e861bd2647f00c6c))
* **ingestion:** imports focus on contact sync; candidates pool for deep-setup ([#205](https://github.com/powerset-co/powerpacks/issues/205)) ([b179208](https://github.com/powerset-co/powerpacks/commit/b1792089b8d9ebe36ebaaca00315f7c88c16dabb))
* **ingestion:** pin wacli to powerset-co full-sync fork + fix 0.13 QR ([#257](https://github.com/powerset-co/powerpacks/issues/257)) ([8745174](https://github.com/powerset-co/powerpacks/commit/87451746558a03c807885e222224c61dbd247415))
* **ingestion:** prompt to re-link pre-full-sync WhatsApp sessions ([#276](https://github.com/powerset-co/powerpacks/issues/276)) ([21a8b94](https://github.com/powerset-co/powerpacks/commit/21a8b945bd1da8e11635c27fa0b5a29bc1c9e911))
* **ingestion:** refresh pinned wacli when the pin bumps (version stamp) ([#260](https://github.com/powerset-co/powerpacks/issues/260)) ([60f0868](https://github.com/powerset-co/powerpacks/commit/60f0868558d18ad229146735d92e5383a662cdca))
* **ingestion:** unify Rejected/Exclude/worth-no into one concept + enrich-ask copy ([#209](https://github.com/powerset-co/powerpacks/issues/209)) ([a2d1cbf](https://github.com/powerset-co/powerpacks/commit/a2d1cbf4d26b6d1f0f55268c4ab9a3013d983047))
* **logbook:** add $logbook raw verbatim message archive skill ([#150](https://github.com/powerset-co/powerpacks/issues/150)) ([d4ae236](https://github.com/powerset-co/powerpacks/commit/d4ae236bab584074092ca9980935d16a6950698f))
* **powerset:** ShareOne-style one-URL install-powerpacks bootstrap skill ([#174](https://github.com/powerset-co/powerpacks/issues/174)) ([0b32f45](https://github.com/powerset-co/powerpacks/commit/0b32f455655578ebb1cfc7c299aafd5aa5c433b9))
* **search:** $recruit engine + consolidate search-* into $search (router, URL intake, routing eval) ([#153](https://github.com/powerset-co/powerpacks/issues/153)) ([ff89e59](https://github.com/powerset-co/powerpacks/commit/ff89e59030f27e52b173a0214fe48e2ddffa5d8f))
* **search:** agent-made decision contract replaces the route_query classifier ([#164](https://github.com/powerset-co/powerpacks/issues/164)) ([4bc3699](https://github.com/powerset-co/powerpacks/commit/4bc3699940d3b1798489e7f730427f6cc19e635d))
* **search:** geo-first JD sourcing — probes default to the JD's metro area ([#181](https://github.com/powerset-co/powerpacks/issues/181)) ([999f0d0](https://github.com/powerset-co/powerpacks/commit/999f0d07cb1f9cb5d3a975be53ab660d02677f85))
* **search:** plan critic at Review + opt-in micro-sort ordering pass ([#182](https://github.com/powerset-co/powerpacks/issues/182)) ([e585271](https://github.com/powerset-co/powerpacks/commit/e5852714b0cb82143d581cd63c4521f4fe3f146d))
* **search:** two-phase deep judging — triage filter by default, judge engine preference ([#168](https://github.com/powerset-co/powerpacks/issues/168)) ([045ef48](https://github.com/powerset-co/powerpacks/commit/045ef48fe94ac1185a6356395af1bb5cac6f633e))
* **setup:** ask about a Powerset account instead of silently defaulting ([#193](https://github.com/powerset-co/powerpacks/issues/193)) ([12f8e1d](https://github.com/powerset-co/powerpacks/commit/12f8e1d089ccd64407909d2f1bcedd445ada94cf))
* unify deep context review workflow ([e7f29ec](https://github.com/powerset-co/powerpacks/commit/e7f29ec0b27f6c131c2bccad0c0bed91311b9624))


### Bug Fixes

* **adapters:** drop restart/session guidance from installer output ([#176](https://github.com/powerset-co/powerpacks/issues/176)) ([c21b1f6](https://github.com/powerset-co/powerpacks/commit/c21b1f63759f788e337e06057c33f26895ab89b0))
* **adapters:** remove consolidated-away search skills on reinstall ([#173](https://github.com/powerset-co/powerpacks/issues/173)) ([1076dcf](https://github.com/powerset-co/powerpacks/commit/1076dcfe411753149894ea91231af0fb84882154))
* **adapters:** say what restart is actually for in installer output ([#175](https://github.com/powerset-co/powerpacks/issues/175)) ([8c1c2c8](https://github.com/powerset-co/powerpacks/commit/8c1c2c8df6ac19b80ff1a814fa4c08e814ab15e0))
* clarify Powerset setup endpoint ([#191](https://github.com/powerset-co/powerpacks/issues/191)) ([ef8289f](https://github.com/powerset-co/powerpacks/commit/ef8289f08ba5615bdc9c3c292b9a3e697f3f639f))
* **deep-context:** a reused enrichment receipt derives as completed ([#290](https://github.com/powerset-co/powerpacks/issues/290)) ([823cfd1](https://github.com/powerset-co/powerpacks/commit/823cfd175886233762e0e853395a62b15b884c2c))
* **deep-context:** always include iMessage groups; drop the scope prompt ([#243](https://github.com/powerset-co/powerpacks/issues/243)) ([1abddf8](https://github.com/powerset-co/powerpacks/commit/1abddf8bc9f0c5af7477123ad712884a2aec077f))
* **deep-context:** approve clicks survive the freshness observer ([#300](https://github.com/powerset-co/powerpacks/issues/300)) ([02cbddc](https://github.com/powerset-co/powerpacks/commit/02cbddc7b3c88f521098e58f8ae9719c3473627c))
* **deep-context:** card sections read Summary/Relationship; never show deep-research text ([#231](https://github.com/powerset-co/powerpacks/issues/231)) ([f532834](https://github.com/powerset-co/powerpacks/commit/f532834a17e66d43a6be323bed40dc4953481371))
* **deep-context:** close out realized retarget markers; surface stranded ones ([#252](https://github.com/powerset-co/powerpacks/issues/252)) ([6f7591d](https://github.com/powerset-co/powerpacks/commit/6f7591d79ba0a6acff632fa0e2ec478a30c003bf))
* **deep-context:** evict decided rows from status-filtered review tabs live ([#159](https://github.com/powerset-co/powerpacks/issues/159)) ([f566a7c](https://github.com/powerset-co/powerpacks/commit/f566a7cc51804593145a2a24608893207108af34))
* **deep-context:** explain sparse review cards ([22b1461](https://github.com/powerset-co/powerpacks/commit/22b14612d4958c8f19f0dd97e7336d8765b3215f))
* **deep-context:** ghost identities never reach the review queue ([#304](https://github.com/powerset-co/powerpacks/issues/304)) ([ff8d8b0](https://github.com/powerset-co/powerpacks/commit/ff8d8b0785f83f2c40347e3dbc794105c0c57928))
* **deep-context:** honor the clicked card when a pub has two parent owners ([#280](https://github.com/powerset-co/powerpacks/issues/280)) ([52aa310](https://github.com/powerset-co/powerpacks/commit/52aa31071b6001b014c92ed203cbf043c47803f1))
* **deep-context:** keep review stages live ([#220](https://github.com/powerset-co/powerpacks/issues/220)) ([87fd3c6](https://github.com/powerset-co/powerpacks/commit/87fd3c6913147a063d849838f279a726b1f0c913))
* **deep-context:** link-aware Summary fallback + strip meeting URLs from Contact ([#232](https://github.com/powerset-co/powerpacks/issues/232)) ([817aa8d](https://github.com/powerset-co/powerpacks/commit/817aa8d0b0c06bf7c3ff461ca5042ec2645ac3c9))
* **deep-context:** make synthesis the sole worth judge ([e0d6f91](https://github.com/powerset-co/powerpacks/commit/e0d6f91ff83c618915b44dadd1ddea2db7902990))
* **deep-context:** never rely on memory for approvals + register skill in Claude Code adapter ([#151](https://github.com/powerset-co/powerpacks/issues/151)) ([cbb63dd](https://github.com/powerset-co/powerpacks/commit/cbb63dd42485bc09e40aabbeb6d4037a80c62e8e))
* **deep-context:** one JSONL reader — splitlines() copies tore valid records ([#301](https://github.com/powerset-co/powerpacks/issues/301)) ([d1c1dce](https://github.com/powerset-co/powerpacks/commit/d1c1dceead279f570eac96e9c9a65b3ddaf2a63b))
* **deep-context:** one LinkedIn card per parent with selectable profile options ([#236](https://github.com/powerset-co/powerpacks/issues/236)) ([e84c9ef](https://github.com/powerset-co/powerpacks/commit/e84c9ef41f4622dd64e51c74991b09a441a975f0))
* **deep-context:** one worth-selection digest for review + enrichment ([#225](https://github.com/powerset-co/powerpacks/issues/225)) ([9f0aa0e](https://github.com/powerset-co/powerpacks/commit/9f0aa0ea4e82d68bd6625025b8ead056822b5989))
* **deep-context:** picking a profile option unions sibling contacts (no data loss) ([#240](https://github.com/powerset-co/powerpacks/issues/240)) ([67dd007](https://github.com/powerset-co/powerpacks/commit/67dd007e9a6114b4c86ade8e4dd172b75059e90d))
* **deep-context:** plain-text synthetic badge (drop the DNA emoji) ([#190](https://github.com/powerset-co/powerpacks/issues/190)) ([e7c0503](https://github.com/powerset-co/powerpacks/commit/e7c0503542afe62d80892d0db0eca4c949ae64ee))
* **deep-context:** quiet the focus ring on the worth search input ([#284](https://github.com/powerset-co/powerpacks/issues/284)) ([76158ae](https://github.com/powerset-co/powerpacks/commit/76158ae1b2914efd9c86308aba132ed8686b9f99))
* **deep-context:** re-key parent-scoped artifacts on merge so a merged person is one card ([#235](https://github.com/powerset-co/powerpacks/issues/235)) ([beaecd9](https://github.com/powerset-co/powerpacks/commit/beaecd915c2ed0253aca896c653cb4816f7463bb))
* **deep-context:** rejudge rebuilds raw bundles from current stores first ([#285](https://github.com/powerset-co/powerpacks/issues/285)) ([7650cd1](https://github.com/powerset-co/powerpacks/commit/7650cd122590a9e82c8987d2e9761cec9d2f4597))
* **deep-context:** restart is cleanup-only; user re-enters via bare $deep-context ([#262](https://github.com/powerset-co/powerpacks/issues/262)) ([201a15c](https://github.com/powerset-co/powerpacks/commit/201a15cb4a90682a73d33cde67a83003a4a248a9))
* **deep-context:** restart no longer wipes judged machine proposals ([#310](https://github.com/powerset-co/powerpacks/issues/310)) ([f88fe60](https://github.com/powerset-co/powerpacks/commit/f88fe60e74d94a5557dde2537047b6a20d06d20a))
* **deep-context:** restore clipped decision buttons on LinkedIn queue cards ([#241](https://github.com/powerset-co/powerpacks/issues/241)) ([a96b290](https://github.com/powerset-co/powerpacks/commit/a96b290007e2047d0b389ddfb569549ee3055e43))
* **deep-context:** restore scroll on tall LinkedIn queue cards ([#229](https://github.com/powerset-co/powerpacks/issues/229)) ([2bcfa52](https://github.com/powerset-co/powerpacks/commit/2bcfa5245d94ca06c8bc60b1c0e28417b826cd61))
* **deep-context:** restore the $deep-context restart route (small reset) ([#278](https://github.com/powerset-co/powerpacks/issues/278)) ([75ad509](https://github.com/powerset-co/powerpacks/commit/75ad50952bf368a2e66449133ae6c5158df9c9b8))
* **deep-context:** retarget judging is cached, concurrent, and heartbeats progress ([#288](https://github.com/powerset-co/powerpacks/issues/288)) ([3f7f30a](https://github.com/powerset-co/powerpacks/commit/3f7f30ad8b28a07e40e8cbfae9aa204a79b95ac4))
* **deep-context:** review restarts a stale running server instead of reusing it ([#246](https://github.com/powerset-co/powerpacks/issues/246)) ([9b99aa5](https://github.com/powerset-co/powerpacks/commit/9b99aa597b69fca50896e8b6ed1d833643c324ae))
* **deep-context:** route $deep-context clean to bin/clean-slate ([#273](https://github.com/powerset-co/powerpacks/issues/273)) ([7f34af5](https://github.com/powerset-co/powerpacks/commit/7f34af57f91af1ad857bd9ad2935772c403cbd3f))
* **deep-context:** route $deep-context restart to the human-reset primitive ([#261](https://github.com/powerset-co/powerpacks/issues/261)) ([52e0b42](https://github.com/powerset-co/powerpacks/commit/52e0b424cfcd48f134e727df0c54565c462ef5a1))
* **deep-context:** simplify LinkedIn correction review ([#219](https://github.com/powerset-co/powerpacks/issues/219)) ([b3a064a](https://github.com/powerset-co/powerpacks/commit/b3a064ae5c9b5746c718042bf58642b1e410de81))
* **deep-context:** simplify sparse context copy ([e039a8b](https://github.com/powerset-co/powerpacks/commit/e039a8b4fe2507816a219ad68dbd9440400ab200))
* **deep-context:** stage-complete clicks survive the freshness observer ([#291](https://github.com/powerset-co/powerpacks/issues/291)) ([2d7209b](https://github.com/powerset-co/powerpacks/commit/2d7209bcf19f74faa31ec3e8e9819754c834e8b1))
* **deep-context:** stale-message age renders with one decimal, never floored ([#296](https://github.com/powerset-co/powerpacks/issues/296)) ([fc7929e](https://github.com/powerset-co/powerpacks/commit/fc7929e75054070ec4a187b64f87286bc1188492))
* **deep-context:** stop confirming/announcing iMessage group inclusion ([#266](https://github.com/powerset-co/powerpacks/issues/266)) ([e9d4787](https://github.com/powerset-co/powerpacks/commit/e9d4787bc6f57d98e07d22eb19b431637d1d8997))
* **deep-context:** surface limbo maybes + re-judge them with verified-profile evidence ([#228](https://github.com/powerset-co/powerpacks/issues/228)) ([0f8dbfe](https://github.com/powerset-co/powerpacks/commit/0f8dbfed74ab1d6fb2f2c153807c5b057d9b723c))
* **deep-context:** the mailbox owner never reaches the worth review ([#305](https://github.com/powerset-co/powerpacks/issues/305)) ([31ab562](https://github.com/powerset-co/powerpacks/commit/31ab5625573aaf5824df07527ddc3e2757bed05f))
* **deep-context:** the server owns every stranded enrichment state ([#281](https://github.com/powerset-co/powerpacks/issues/281)) ([4ada9a8](https://github.com/powerset-co/powerpacks/commit/4ada9a8ae88b4d63cc2cac6348b9bf31ea3b6f3d))
* **deep-context:** the state token includes the pipeline-job bit ([#292](https://github.com/powerset-co/powerpacks/issues/292)) ([d1fad0b](https://github.com/powerset-co/powerpacks/commit/d1fad0b7b32aba0e82803b8ea9fd79a029f953c6))
* **deep-context:** unify synthetic card UI + guard summaries against empty profiles ([#234](https://github.com/powerset-co/powerpacks/issues/234)) ([acd63ad](https://github.com/powerset-co/powerpacks/commit/acd63ad4e8c74807ec24c9b632ddc8c7145bc509))
* **deep-context:** unstick the $0 all-reused enrichment continuation ([#267](https://github.com/powerset-co/powerpacks/issues/267)) ([f89345c](https://github.com/powerset-co/powerpacks/commit/f89345c6e06c1f56814d9c99e76efed7698d87eb))
* **deep-context:** verify completion against a fresh rebuild; retry failed bridge wakes ([#250](https://github.com/powerset-co/powerpacks/issues/250)) ([3d9e9f9](https://github.com/powerset-co/powerpacks/commit/3d9e9f99acac9903d9a2313fd4fbb1f7fe2e1881))
* **deep-context:** wire profile prefetch task ([#242](https://github.com/powerset-co/powerpacks/issues/242)) ([19cef1a](https://github.com/powerset-co/powerpacks/commit/19cef1a43570ad6c5e49ec88f9f3b2b6880e5d5f))
* **deep-context:** worth clicks patch worth_row; remove source chips ([#277](https://github.com/powerset-co/powerpacks/issues/277)) ([3900f9f](https://github.com/powerset-co/powerpacks/commit/3900f9fea0cdb0949e0c8386e11cfaf264279a4e))
* **deep-context:** worth clicks target the card's parent slug, not first-key-hit ([#297](https://github.com/powerset-co/powerpacks/issues/297)) ([93bf984](https://github.com/powerset-co/powerpacks/commit/93bf984342e68571daea3fc1eeebd98147b231da))
* **deep-context:** worth decisions write the row that attaches to the clicked parent ([#299](https://github.com/powerset-co/powerpacks/issues/299)) ([6e8d74c](https://github.com/powerset-co/powerpacks/commit/6e8d74c7d50b2453b80d8986fc6d78b994367844))
* **deep-context:** worth section is a pure view over facts verdicts ([#271](https://github.com/powerset-co/powerpacks/issues/271)) ([15711ed](https://github.com/powerset-co/powerpacks/commit/15711edba23629f8271f2cc7a3947c0a7b414516))
* **deep-context:** worth table search prefetches all rows on focus ([#298](https://github.com/powerset-co/powerpacks/issues/298)) ([7597091](https://github.com/powerset-co/powerpacks/commit/75970913363f63e993cf60e27c57705ddcf76f89))
* fail fast on expired Gmail authorization ([b6afb8d](https://github.com/powerset-co/powerpacks/commit/b6afb8de01f98fc10413f8fb25973f8832c609b6))
* **indexing:** fan-in no-op cache must fingerprint override files ([#172](https://github.com/powerset-co/powerpacks/issues/172)) ([0919b76](https://github.com/powerset-co/powerpacks/commit/0919b76ebe1c57dd6665a714bdcb8a7b4a534241))
* **indexing:** parallelize company cache reads ([#197](https://github.com/powerset-co/powerpacks/issues/197)) ([aabcf06](https://github.com/powerset-co/powerpacks/commit/aabcf06416d99a03bce930c57dd0e673b5a46358))
* **ingestion:** $setup runs the updater for the current harness, not always Codex ([#185](https://github.com/powerset-co/powerpacks/issues/185)) ([56828ed](https://github.com/powerset-co/powerpacks/commit/56828ed82fef9280c9e8c049cb153cf9cb03dbde))
* **ingestion:** LinkedIn connections are ground truth — machine no never drops them ([#212](https://github.com/powerset-co/powerpacks/issues/212)) ([01fdb83](https://github.com/powerset-co/powerpacks/commit/01fdb8329f56e8a49ee6b228863726c60ce9067d))
* **ingestion:** matched contacts fold their pre-match candidate identity ([#303](https://github.com/powerset-co/powerpacks/issues/303)) ([dd9f567](https://github.com/powerset-co/powerpacks/commit/dd9f567a90b5226ec7c7776e561249763b2b8ef9))
* **ingestion:** matched contacts keep one durable id across import runs ([#302](https://github.com/powerset-co/powerpacks/issues/302)) ([fc00a98](https://github.com/powerset-co/powerpacks/commit/fc00a98172d72c7d310a88743c020187c490e4fe))
* **ingestion:** one reset skill — all reset wording routes to $clean-slate ([#275](https://github.com/powerset-co/powerpacks/issues/275)) ([68ff994](https://github.com/powerset-co/powerpacks/commit/68ff994baef4f9091b1221300b2bfec61fa9d8df))
* **ingestion:** raise WhatsApp first-backfill cap to 3h + document duration ([#265](https://github.com/powerset-co/powerpacks/issues/265)) ([f11bc04](https://github.com/powerset-co/powerpacks/commit/f11bc0402942d2d50ce011763570174dece795de))
* **ingestion:** report wacli version + action in $update-powerpacks status ([#264](https://github.com/powerset-co/powerpacks/issues/264)) ([2786694](https://github.com/powerset-co/powerpacks/commit/2786694f57c92c0a76fbddb572093d845ec67c91))
* **ingestion:** retain WhatsApp DM contacts seen in groups ([f16cf6d](https://github.com/powerset-co/powerpacks/commit/f16cf6d6aa5bc039b3bb35947062013e9c7ced05))
* **ingestion:** review-UI live tab counts + rejected row state (post-209 polish) ([#210](https://github.com/powerset-co/powerpacks/issues/210)) ([7d7be6c](https://github.com/powerset-co/powerpacks/commit/7d7be6c55432ac144c4a27899c63f03e516a17cd))
* **powerset:** make updates deterministic ([#213](https://github.com/powerset-co/powerpacks/issues/213)) ([ba99954](https://github.com/powerset-co/powerpacks/commit/ba999542c6ec24eb528317f64664cbd335368a13))
* **powerset:** remove updater restart prompt ([#214](https://github.com/powerset-co/powerpacks/issues/214)) ([8eabd90](https://github.com/powerset-co/powerpacks/commit/8eabd90a935d8c841b548eca6d65aed533db00cc))
* **powerset:** update-powerpacks prints what actually changed ([#282](https://github.com/powerset-co/powerpacks/issues/282)) ([b96b276](https://github.com/powerset-co/powerpacks/commit/b96b276273567f18ca5f4c6a1fee5672925f92fd))
* **search:** Ashby JD fetch via posting API + narrow-pool preview nudge + skill polish ([#166](https://github.com/powerset-co/powerpacks/issues/166)) ([8c83f1c](https://github.com/powerset-co/powerpacks/commit/8c83f1c644c0bc303fc90b286f4b20e090c95347))
* **search:** CLI agent judges never bulk-filter — hard guard, no fallback ([#170](https://github.com/powerset-co/powerpacks/issues/170)) ([019c4cc](https://github.com/powerset-co/powerpacks/commit/019c4cca2ea39d732443b3e14f0ba7492aac6780))
* **search:** default the deep-mode judge to the gpt API and record judge identity ([#244](https://github.com/powerset-co/powerpacks/issues/244)) ([b9cb11a](https://github.com/powerset-co/powerpacks/commit/b9cb11aa2ec17515a220684bda284d25fc56f4e7))
* **search:** enforce location and repair anchor expansion ([#194](https://github.com/powerset-co/powerpacks/issues/194)) ([8761103](https://github.com/powerset-co/powerpacks/commit/8761103730feaddccb0c7a45f630b0a9b35fe9d4))
* **search:** explicit deterministic runtime cap for micro-sort (--max-batches) ([#184](https://github.com/powerset-co/powerpacks/issues/184)) ([2666f17](https://github.com/powerset-co/powerpacks/commit/2666f170e1e588eadcd217660fe6b909d0370d36))
* **search:** judge rubric enforcement rules + 0.55 sendable cut presentation ([#171](https://github.com/powerset-co/powerpacks/issues/171)) ([dea1e81](https://github.com/powerset-co/powerpacks/commit/dea1e81039c8c490b402153fd99a135950efc23a))
* **search:** make deep search recruiter-driven and plan-first ([#192](https://github.com/powerset-co/powerpacks/issues/192)) ([615e3bd](https://github.com/powerset-co/powerpacks/commit/615e3bd5fc20df5c8ab3b7aa7839f3a55212adac))
* **search:** make inferred-age filters visible end to end ([#227](https://github.com/powerset-co/powerpacks/issues/227)) ([978db22](https://github.com/powerset-co/powerpacks/commit/978db225a3b961b2357bd48cbd3f283140b37d04))
* **search:** retry errored judge verdicts; never cache a failure as a rejection ([#167](https://github.com/powerset-co/powerpacks/issues/167)) ([aff9b48](https://github.com/powerset-co/powerpacks/commit/aff9b48fdaf741687aed4c5f96bf1fcef8876815))
* **setup:** set realistic Modal indexing expectations ([#196](https://github.com/powerset-co/powerpacks/issues/196)) ([43a81e5](https://github.com/powerset-co/powerpacks/commit/43a81e5778919e1439dcf5d8c702eba60ff628f5))
* use wacli backfill for logbook deepen ([64c4826](https://github.com/powerset-co/powerpacks/commit/64c482691990eb2255a042c383e440fbd5b13efd))


### Performance Improvements

* **deep-context:** instant worth-card advance + no double CSV parse per click ([#247](https://github.com/powerset-co/powerpacks/issues/247)) ([bbc3554](https://github.com/powerset-co/powerpacks/commit/bbc35545900546c14aa8a20e112c42b922e062fc))


### Documentation

* **deep-context:** auto-approve reconcile under $25; cleaner cost prompt ([#239](https://github.com/powerset-co/powerpacks/issues/239)) ([51eaf07](https://github.com/powerset-co/powerpacks/commit/51eaf07fd448ea68082e66fa0559aa821724b28e))
* **deep-context:** auto-approve synthesis under $25; cleaner cost prompt ([#238](https://github.com/powerset-co/powerpacks/issues/238)) ([b1b8e58](https://github.com/powerset-co/powerpacks/commit/b1b8e5884f331398dc40f5dd4c6b5d9f42b7a9d5))
* **deep-context:** plan synthetic profiles via deep research ([#147](https://github.com/powerset-co/powerpacks/issues/147)) ([284fb98](https://github.com/powerset-co/powerpacks/commit/284fb98c442cdf35f3af398daeb0d1341e47fe6f))
* document $deep-setup and the import-&gt;process split across all guides ([#208](https://github.com/powerset-co/powerpacks/issues/208)) ([8c818e4](https://github.com/powerset-co/powerpacks/commit/8c818e40bba6822249d0d19168aa28e99007a83d))
* explain search, context, messaging, and indexing pipelines ([#195](https://github.com/powerset-co/powerpacks/issues/195)) ([a78d9f6](https://github.com/powerset-co/powerpacks/commit/a78d9f62bce18933b6860dc71b36f198233086b8))
* **ingestion:** drop stale Go-toolchain consent gate from import-messages guardrails ([#269](https://github.com/powerset-co/powerpacks/issues/269)) ([ae386f9](https://github.com/powerset-co/powerpacks/commit/ae386f926f5a791a20d6f121f9a105fa3c5fa066))
* install URL is now powerset.dev/powerpacks ([#178](https://github.com/powerset-co/powerpacks/issues/178)) ([e96762c](https://github.com/powerset-co/powerpacks/commit/e96762c779b80b4272307ae31722c45053c6d4e9))
* README install leads with the one-sentence install-powerpacks flow ([#177](https://github.com/powerset-co/powerpacks/issues/177)) ([6a05816](https://github.com/powerset-co/powerpacks/commit/6a0581618f36cf1a4d124f510fbadb65794be6a9))
* README search row describes the actual engine, not the search-highlight era ([#186](https://github.com/powerset-co/powerpacks/issues/186)) ([224cfbe](https://github.com/powerset-co/powerpacks/commit/224cfbe0244810700c8edbffbcc6550ea18a8379))
* require anonymizing contact PII in committed/shared dev artifacts ([#287](https://github.com/powerset-co/powerpacks/issues/287)) ([cc7192b](https://github.com/powerset-co/powerpacks/commit/cc7192bb33af124152d98fe74943664af8accf40))
* **search:** rename the "GATE 1" checkpoint to "Review" in the task list ([#180](https://github.com/powerset-co/powerpacks/issues/180)) ([64d4230](https://github.com/powerset-co/powerpacks/commit/64d4230e17f47ca713f5fde0cbfe35595bdd109a))
* **search:** retire slice-planning guidance ([#200](https://github.com/powerset-co/powerpacks/issues/200)) ([761c4c3](https://github.com/powerset-co/powerpacks/commit/761c4c39c9526fe531da0f4be07c14a34d5f56f0))
* simplify deep-context approval flow ([#198](https://github.com/powerset-co/powerpacks/issues/198)) ([3edb4a9](https://github.com/powerset-co/powerpacks/commit/3edb4a995cd89f9d4092316451a0829e15fb229e))


### Code Refactoring

* **deep-context:** replace the Codex bridge with review-status --wait ([#256](https://github.com/powerset-co/powerpacks/issues/256)) ([8892d17](https://github.com/powerset-co/powerpacks/commit/8892d175a3513a3391607cdf7d6a2d464cfea5ff))
* delete the retired research-review flow and the before_split fossil ([#315](https://github.com/powerset-co/powerpacks/issues/315)) ([fbad4a0](https://github.com/powerset-co/powerpacks/commit/fbad4a024afcc9b1e58349a32ecd23db6830bca4))
* **ingestion:** restructure the ingestion pipeline into stage-mirrored primitives ([#318](https://github.com/powerset-co/powerpacks/issues/318)) ([cb7a6ee](https://github.com/powerset-co/powerpacks/commit/cb7a6eeb528363631e97372e072cdcc87005c509))
* **search:** one orchestrator — fold local pipeline behind --backend, deep-on-local ([#165](https://github.com/powerset-co/powerpacks/issues/165)) ([53bc9e7](https://github.com/powerset-co/powerpacks/commit/53bc9e72b4749b8c4edb7ab22eb02e2b6abc96e2))
* **search:** single $search door — fold $recruit into deep mode (+ thin-JD guard, v2 scope) ([#163](https://github.com/powerset-co/powerpacks/issues/163)) ([98142ac](https://github.com/powerset-co/powerpacks/commit/98142ac0ad9ffa11ef2e833391683be7777325fe))

## [0.18.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v0.17.0...powerpacks-v0.18.0) (2026-06-25)


### Features

* **deep-context:** deep-research recovery also covers user-marked detaches ([aac16ff](https://github.com/powerset-co/powerpacks/commit/aac16ffd1e086cb899b183e6c40dab96b6db7da3))
* **deep-context:** exclude the mailbox owner's aliases from the network ([b43006e](https://github.com/powerset-co/powerpacks/commit/b43006e14b32a262d8a640ad0331d1be4e6d9922))
* **deep-context:** fold all clustered members into the parent (no needs_review limbo) ([612d04b](https://github.com/powerset-co/powerpacks/commit/612d04b2d1b5c993301250d6b560fc01c3dc2310))
* **deep-context:** keep-biased LinkedIn self-heal + parent-grouped review UI ([8f90ed4](https://github.com/powerset-co/powerpacks/commit/8f90ed40ee327537bcc07bf22f2362e1edb2a10e))
* **deep-context:** pass thread participants + detect owner aliases ([1f64505](https://github.com/powerset-co/powerpacks/commit/1f64505d9a50492c7c6acd70c825ddfdac835f7f))
* **deep-context:** recover contacts from the LinkedIn they shared themselves ([8c26492](https://github.com/powerset-co/powerpacks/commit/8c26492273d8d5904d489b73afaf1301d19a4fc1))
* **deep-context:** review UI defaults to Needs-review; rename Conflicts → Merged ([57c887d](https://github.com/powerset-co/powerpacks/commit/57c887db462d99ece9e80e6560008cf62a519f3c))
* **deep-context:** show LinkedIn avatars in review UI + collapse Merged rows first ([#145](https://github.com/powerset-co/powerpacks/issues/145)) ([304b2ed](https://github.com/powerset-co/powerpacks/commit/304b2edc7d75f51ad13f6e39d737e16b36068cdf))
* **deep-context:** treat LinkedIn Connections as ground-truth confirms ([2ab5373](https://github.com/powerset-co/powerpacks/commit/2ab5373764b4209e8e6cb311d3d782f32bcdaa61))
* **deep-context:** trim review tabs to Merged / Needs review / All ([893b4b1](https://github.com/powerset-co/powerpacks/commit/893b4b101fabeca775095a3c9a0679e361ecb5a7))


### Bug Fixes

* **deep-context:** don't let a self-reported retarget override a confirmed link ([30ed04e](https://github.com/powerset-co/powerpacks/commit/30ed04e52070609a50d0258841a4d9e026f3ec8d))
* **deep-context:** feed the judge the full LinkedIn work history (no cap) ([9eaab1e](https://github.com/powerset-co/powerpacks/commit/9eaab1e5a11c8470f40f32d269af9fe584ea81c9))
* **deep-context:** linear-time message collection + --force keeps the full checklist ([#146](https://github.com/powerset-co/powerpacks/issues/146)) ([31e78b1](https://github.com/powerset-co/powerpacks/commit/31e78b126a9fa80dc2097ccc69f5fe02e2539de6))
* **deep-context:** make `run`/`dry --help` safe (was running the pipeline) ([#149](https://github.com/powerset-co/powerpacks/issues/149)) ([746ea14](https://github.com/powerset-co/powerpacks/commit/746ea144d3f74fb354379aacd4efc94c7df14933))
* **deep-context:** match US WhatsApp numbers whose JID keeps the +1 ([#148](https://github.com/powerset-co/powerpacks/issues/148)) ([78cb2de](https://github.com/powerset-co/powerpacks/commit/78cb2deff401ebdeeb181d0e72597a80e1c56c8d))
* **deep-context:** propagate --force from `run` to synthesize ([1a60619](https://github.com/powerset-co/powerpacks/commit/1a606193f35ebb4fd542bc72e382748e0d86a599))
* **deep-context:** review UI shows the rich child dossier, not the parent stub ([55d4940](https://github.com/powerset-co/powerpacks/commit/55d49405145a4142c46530a3de39281335105a13))
* **network-import:** union resolved gmail emails onto the canonical row ([#144](https://github.com/powerset-co/powerpacks/issues/144)) ([57e5425](https://github.com/powerset-co/powerpacks/commit/57e5425a5b229be33be544bb8ddc5b797d549cdb))

## [0.17.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v0.16.0...powerpacks-v0.17.0) (2026-06-23)


### Features

* **deep-context:** cluster --dry-run (count pairs + cost) so the merge step has a real estimate ([#138](https://github.com/powerset-co/powerpacks/issues/138)) ([67afd0c](https://github.com/powerset-co/powerpacks/commit/67afd0c19ec3fbbf1403255f7b5b3a3cba7939d9))
* **deep-context:** owner profile as step 0 + Phase 4 (realize via fan-in + Modal index) ([#141](https://github.com/powerset-co/powerpacks/issues/141)) ([b22e68c](https://github.com/powerset-co/powerpacks/commit/b22e68c4cefde530bc215fa2dd8b0981900ee484))
* **deep-context:** scope deep research to parents with no kept link + stream live progress ([#139](https://github.com/powerset-co/powerpacks/issues/139)) ([091a3f6](https://github.com/powerset-co/powerpacks/commit/091a3f69ff025fb0d5105eedb11e53596984b0cf))


### Bug Fixes

* scrub real names/bio from test fixtures + skill examples ([#140](https://github.com/powerset-co/powerpacks/issues/140)) ([f447c0e](https://github.com/powerset-co/powerpacks/commit/f447c0e3011b174088127d04b2d40e5dd7f15683))


### Performance Improvements

* **deep-context:** default judge concurrency 16 -&gt; 64 (latency-bound, not CPU-bound) ([#142](https://github.com/powerset-co/powerpacks/issues/142)) ([9cfd8f8](https://github.com/powerset-co/powerpacks/commit/9cfd8f864b058ad5ca7d647093c2e5957060269a))


### Documentation

* **deep-context:** plain-language checklist (Dossiers-&gt;Context) + de-jargon step titles ([#136](https://github.com/powerset-co/powerpacks/issues/136)) ([8c6c108](https://github.com/powerset-co/powerpacks/commit/8c6c108a0f3212ffcb305494d8c6b25f4d958252))

## [0.16.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v0.15.0...powerpacks-v0.16.0) (2026-06-23)


### Features

* contact consolidation + single summary + review gate for deep-context self-heal ([#132](https://github.com/powerset-co/powerpacks/issues/132)) ([a3a41e7](https://github.com/powerset-co/powerpacks/commit/a3a41e79160e2f6f3a304259b316d24267f6c791))
* one editable decisions file — fold review items into the override, retire review-queue ([#133](https://github.com/powerset-co/powerpacks/issues/133)) ([c879402](https://github.com/powerset-co/powerpacks/commit/c87940211aa0e910d84d3a42fcc7d3092b61c2a1))


### Bug Fixes

* add oss community basics ([#122](https://github.com/powerset-co/powerpacks/issues/122)) ([4623517](https://github.com/powerset-co/powerpacks/commit/4623517913d8d2a91e52ba7b9e4882207c9081a1))
* **deep-context:** run echo points at summary.md + decisions table (not retired review-queue) ([#134](https://github.com/powerset-co/powerpacks/issues/134)) ([91ba97d](https://github.com/powerset-co/powerpacks/commit/91ba97deca50dd41882c28bae521a8a81fad4e94))
* require explicit hosted config ([305dbd4](https://github.com/powerset-co/powerpacks/commit/305dbd415655ec25944f9f615758da97d13cc3b9))
* scrub internal release references ([#121](https://github.com/powerset-co/powerpacks/issues/121)) ([7736e2b](https://github.com/powerset-co/powerpacks/commit/7736e2b2f9e5fa5238395997452521e2ed79a183))


### Documentation

* **deep-context:** phase-tag the checklist + fix stale P3.3 'backed up' line ([#129](https://github.com/powerset-co/powerpacks/issues/129)) ([96b212a](https://github.com/powerset-co/powerpacks/commit/96b212a239fcf693354a88b3d2641110049ccdff))

## [0.15.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v0.14.0...powerpacks-v0.15.0) (2026-06-23)


### Features

* deep-context Phase 3 — LinkedIn self-heal (verify/detach/retarget, durable override) ([#126](https://github.com/powerset-co/powerpacks/issues/126)) ([e50b104](https://github.com/powerset-co/powerpacks/commit/e50b10421de448d2380e394e63bee5460645fa9e))

## [0.14.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v0.13.0...powerpacks-v0.14.0) (2026-06-22)


### Features

* always promote unmerged people to canonical parents ([007ab62](https://github.com/powerset-co/powerpacks/commit/007ab625d625b16956170cec21d52ea32772a3b2))


### Bug Fixes

* register $deep-context skill in the Codex installer ([f797632](https://github.com/powerset-co/powerpacks/commit/f7976325a3bb08a1f029629c331d6a7b8e5cd0aa))

## [0.13.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v0.12.0...powerpacks-v0.13.0) (2026-06-22)


### Features

* complete canonical parent layer + idempotent dedup ([2b49128](https://github.com/powerset-co/powerpacks/commit/2b49128b01dffa6c45118c977a08008db184fac6))

## [0.12.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v0.11.0...powerpacks-v0.12.0) (2026-06-22)


### Features

* add $deep-context skill — per-person dossiers + LLM-judge merge ([0d410b5](https://github.com/powerset-co/powerpacks/commit/0d410b538e1a97cffc07ed0a685a35a6cb9142bd))

## [0.11.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v0.10.0...powerpacks-v0.11.0) (2026-06-21)


### Features

* run the A/B resolution as the next step of $enrich-email-markers ([0ea9162](https://github.com/powerset-co/powerpacks/commit/0ea91628e162ac32a44e11634fb0806c39a59731))
* run the A/B resolution as the next step of $enrich-email-markers ([dfb4d91](https://github.com/powerset-co/powerpacks/commit/dfb4d9129ca6c05637d69c771b09dd496ab03096))
* split $setup into per-source ingestion skills ([25b84d9](https://github.com/powerset-co/powerpacks/commit/25b84d95a41b6a0911cb0eb5c7920720dd20b0e4))

## [0.10.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v0.9.0...powerpacks-v0.10.0) (2026-06-20)


### Features

* **console:** settings page + per-source Gmail status ([b3984d4](https://github.com/powerset-co/powerpacks/commit/b3984d4f8722ddd1d3394b5cde6ac1cc7aaee2ae))

## [0.9.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v0.8.0...powerpacks-v0.9.0) (2026-06-19)


### Features

* add compare_resolution_ab primitive for A/B resolution diffs ([#96](https://github.com/powerset-co/powerpacks/issues/96)) ([0be8aab](https://github.com/powerset-co/powerpacks/commit/0be8aabf504d3bb223d101acb7eaacecf40d764e))
* add validate_search_index primitive and use it in $setup Step 8 ([#95](https://github.com/powerset-co/powerpacks/issues/95)) ([aea86e2](https://github.com/powerset-co/powerpacks/commit/aea86e2d8b81b745d9d6b1dbaeb1d560ab0983ac))
* console System page — self-update, secrets readiness, daemon reboot ([#85](https://github.com/powerset-co/powerpacks/issues/85)) ([6af94d9](https://github.com/powerset-co/powerpacks/commit/6af94d98d16a8eaf55ce16f8daec5441a61c493e))
* default infer_linkedin_markers to deterministic top-500 by volume ([#99](https://github.com/powerset-co/powerpacks/issues/99)) ([c2da2af](https://github.com/powerset-co/powerpacks/commit/c2da2af3a6ff63872a03a93c30d26856cebb4179))
* near-duplicate email filtering (Jaccard shingles) ([#107](https://github.com/powerset-co/powerpacks/issues/107)) ([b9fcb4b](https://github.com/powerset-co/powerpacks/commit/b9fcb4b1d7e25fdf2ca965d2c37d2f069dcb1d84))
* promote $setup to the unified LinkedIn+Gmail multi-source flow ([#97](https://github.com/powerset-co/powerpacks/issues/97)) ([4992e9b](https://github.com/powerset-co/powerpacks/commit/4992e9ba88a4a60993420e0cf6631b2e7f684bbc))
* remove the setup page; land on search (/) and gate the update nudge ([#89](https://github.com/powerset-co/powerpacks/issues/89)) ([0eea0b0](https://github.com/powerset-co/powerpacks/commit/0eea0b08f845e36d15b17c0fd5a57b230ecbabe8))
* rewrite $setup as a deterministic, rerunnable checklist ([#94](https://github.com/powerset-co/powerpacks/issues/94)) ([31dc5ee](https://github.com/powerset-co/powerpacks/commit/31dc5ee90d0c0ab7fe1ed4ee6de007d1aa391ccb))
* **setup:** local-only Messages (iMessage/WhatsApp) ingestion in $setup ([8dbcfa8](https://github.com/powerset-co/powerpacks/commit/8dbcfa85d3c7f8bd4d2f88e1aeb84fbf17cc3a48))
* signal-scored email selection (deterministic, no LLM) ([#104](https://github.com/powerset-co/powerpacks/issues/104)) ([dabf956](https://github.com/powerset-co/powerpacks/commit/dabf95661a07b2a33721c5921ceb962a358d59d5))
* simplify marker schema (employers list, drop is_person/relationship) ([77bb7cb](https://github.com/powerset-co/powerpacks/commit/77bb7cb686544e3fa42a3e58c0e59a7c1a52efaf))
* simplify marker schema (employers list, drop is_person/relationship) ([b583a12](https://github.com/powerset-co/powerpacks/commit/b583a1289ba92a9b1260a19b5ef8ff516d1b769c))
* smart email-context sampler (thread-dedup + sent-preferred, default 20) ([#103](https://github.com/powerset-co/powerpacks/issues/103)) ([7fe359d](https://github.com/powerset-co/powerpacks/commit/7fe359d132bdd951c9d73adf4acb9d5e67d065b6))
* tell the marker LLM who the mailbox owner is (from msgvault) ([b0842d7](https://github.com/powerset-co/powerpacks/commit/b0842d71394ca825e54c2e78b24641f7f806664d))
* tell the marker LLM who the mailbox owner is (from msgvault) ([3ea01b8](https://github.com/powerset-co/powerpacks/commit/3ea01b8cadc2d37e87f412a9c57b6895630f0a68))


### Bug Fixes

* bin/launch opens the onboarding wizard for new operators ([#90](https://github.com/powerset-co/powerpacks/issues/90)) ([ec53fb2](https://github.com/powerset-co/powerpacks/commit/ec53fb2bd1aacc616fe76916da2a5aa6fd05d4b3))
* count real CSV records in people_csv_rows (not lines) ([#98](https://github.com/powerset-co/powerpacks/issues/98)) ([5a51043](https://github.com/powerset-co/powerpacks/commit/5a5104367dc1b2f55e2939a75aaafd33939b1c0b))
* drop duplicate canonical_name marker category ([813e30c](https://github.com/powerset-co/powerpacks/commit/813e30ca552812115b6b4097d65ff6632347c1ff))
* drop duplicate canonical_name marker column ([e3cae93](https://github.com/powerset-co/powerpacks/commit/e3cae937f57d4f38f8da4ba0c8e658e842da2ebd))
* gate marker step on phase-1 success + schema guardrail ([04a4eb8](https://github.com/powerset-co/powerpacks/commit/04a4eb871bc728c31aaf1ea435214fd110ecd9b3))
* gate marker step on phase-1 success + schema guardrail in skill ([6a52941](https://github.com/powerset-co/powerpacks/commit/6a5294119f029f5a71644671601aa48a6e77847a))
* hardcode $enrich-email-markers concurrency to 12 ([7565c17](https://github.com/powerset-co/powerpacks/commit/7565c1771971f9449ab782a2a362b3658b7075c5))
* hydrate local search index when modal pipeline is a noop ([#87](https://github.com/powerset-co/powerpacks/issues/87)) ([b03f18d](https://github.com/powerset-co/powerpacks/commit/b03f18d77c87fda1e606d815c3a45b3bf4faf322))
* index-direct email lookup + safe default concurrency for $enrich-email-markers ([#108](https://github.com/powerset-co/powerpacks/issues/108)) ([bdce4bf](https://github.com/powerset-co/powerpacks/commit/bdce4bf07fef36c746e55156a490108481eb53aa))
* onboarding 'Next — try a search' becomes a primary CTA once indexing completes ([#91](https://github.com/powerset-co/powerpacks/issues/91)) ([ae07cd6](https://github.com/powerset-co/powerpacks/commit/ae07cd690dd482422250731ffcc0f88ad42f6e2b))
* per-source status loading (sources tab + LinkedIn source status) ([#88](https://github.com/powerset-co/powerpacks/issues/88)) ([20e4ad3](https://github.com/powerset-co/powerpacks/commit/20e4ad3757b307608e301112c66edc260b6a474f))
* route all CSV reads through a central CsvIO to lift the 128KB field limit ([#106](https://github.com/powerset-co/powerpacks/issues/106)) ([09a309e](https://github.com/powerset-co/powerpacks/commit/09a309e39e2ce9f21c7f11dc5e3a83d43c88faf2))
* **setup:** bound msgvault re-auth and add an explicit sync-window prompt ([#105](https://github.com/powerset-co/powerpacks/issues/105)) ([f21bf79](https://github.com/powerset-co/powerpacks/commit/f21bf799134f4bb740a71c82f9d8baf323b5eed0))
* trim System page to update + daemon; pin sidebar so only content scrolls ([#92](https://github.com/powerset-co/powerpacks/issues/92)) ([16376c1](https://github.com/powerset-co/powerpacks/commit/16376c10f703d4168e1f2ab52c6db18256de3e73))


### Performance Improvements

* **indexing:** pace RapidAPI company fetches at 300 rpm ([ac6990d](https://github.com/powerset-co/powerpacks/commit/ac6990d5f459ec42d31db9d5dd375651bd96ada5))
* stream msgvault contact aggregation (O(messages) -&gt; O(contacts) memory) ([#100](https://github.com/powerset-co/powerpacks/issues/100)) ([b1b3e21](https://github.com/powerset-co/powerpacks/commit/b1b3e21bfce9abe903d9902e3a1be8aa0061f243))
* windowed-streamed email-context fetch (2.5x faster, -40% RSS) ([626701b](https://github.com/powerset-co/powerpacks/commit/626701b3af272fbd0faf60043fb298901241e34f))
* windowed-streamed email-context fetch + hardcode marker concurrency ([8ed8274](https://github.com/powerset-co/powerpacks/commit/8ed827434c272d622e3701f58c05114a7ff6a215))


### Documentation

* **setup:** forbid raw msgvault sync; recover by syncing less, not more ([#101](https://github.com/powerset-co/powerpacks/issues/101)) ([bb41c8a](https://github.com/powerset-co/powerpacks/commit/bb41c8a56cd2c706b3e5262e9290294e3a2b8136))

## [0.8.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v0.7.0...powerpacks-v0.8.0) (2026-06-17)


### Features

* add email-context + LinkedIn marker enrichment primitives ([#82](https://github.com/powerset-co/powerpacks/issues/82)) ([1ac0951](https://github.com/powerset-co/powerpacks/commit/1ac0951853f8a215628088e82a3606e08151468f))
* auto-open markers.csv via --open flag ([#84](https://github.com/powerset-co/powerpacks/issues/84)) ([ae18e6a](https://github.com/powerset-co/powerpacks/commit/ae18e6a41db1d6840aa3beaaa5fc442dce8d42db))
* seed Gmail Process status on click + add no-spend stub mode ([2f61315](https://github.com/powerset-co/powerpacks/commit/2f61315ba8a75cad6b1e23f8c7b06971009cdc98))
* seed Gmail Process status on click + no-spend stub mode ([971b834](https://github.com/powerset-co/powerpacks/commit/971b834388c325f9b83a78e8037d50717459ea59))


### Bug Fixes

* keep Gmail process on canonical people csv ([390d49b](https://github.com/powerset-co/powerpacks/commit/390d49b4ae92682f1768ed9cc55768dc9887f0f0))
* remove Gmail Process stub flag (keep seed + 3-stage progress) ([e814ca2](https://github.com/powerset-co/powerpacks/commit/e814ca2329f04eca00193fd24c2740838218e0f1))
* remove Gmail Process stub flag (kept seed + 3-stage progress) ([03bb5f1](https://github.com/powerset-co/powerpacks/commit/03bb5f1a68f9a7adfdb75ef3c056e172875128c8))
* remove legacy GCP bootstrap provisioning ([f115be6](https://github.com/powerset-co/powerpacks/commit/f115be67cd3dd72bfe71e7f5b793c267b3fc387f))

## [0.7.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v0.6.0...powerpacks-v0.7.0) (2026-06-16)


### Features

* button copy 'Process Contacts' with count on its own line (LinkedIn + Gmail) ([ba33487](https://github.com/powerset-co/powerpacks/commit/ba334870bc0b6f3e4d14b6425a0fa9a976e7643c))
* drop email step from /onboarding, move full wizard to /onboarding-v2 ([6ef5434](https://github.com/powerset-co/powerpacks/commit/6ef5434b14c7cf15a476ba3e0bfa889c181d82bc))
* drop email step from /onboarding, move full wizard to /onboarding-v2 ([f2d9f16](https://github.com/powerset-co/powerpacks/commit/f2d9f16b749cf5c141533b2882dd098fc63e54b9))
* incremental Parallel.ai cost estimate under Gmail Process button ([3102b97](https://github.com/powerset-co/powerpacks/commit/3102b97e574cddf91f8b524854910f05fd8493ed))
* show incremental Parallel.ai cost estimate under Gmail Process button ([11b87dc](https://github.com/powerset-co/powerpacks/commit/11b87dcd7efdd16e1a9358e1fdf21245c39dd48f))
* single "Process" button for Gmail (local enrich -&gt; Modal index) ([f482423](https://github.com/powerset-co/powerpacks/commit/f48242394ec8b1e099d0fcaea2d4538462286733))
* single Process button for Gmail (local enrich → Modal index) ([ebff403](https://github.com/powerset-co/powerpacks/commit/ebff403ac59984d8a60a6bee39b4dcf9f8f35c85))


### Bug Fixes

* don't treat stale (killed) Modal runs as in-progress ([318ea30](https://github.com/powerset-co/powerpacks/commit/318ea30ccf75f05804f3d49f98bbdb59f2ebaa11))
* don't treat stale (killed) Modal runs as in-progress ([ba40f44](https://github.com/powerset-co/powerpacks/commit/ba40f44a8ad2bc19af684f2ebd5ac5eafe0704a1))

## [0.6.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v0.5.0...powerpacks-v0.6.0) (2026-06-16)


### Features

* collapse BYO keys behind a chevron; open Codex via codex:// deeplink ([22d1ef5](https://github.com/powerset-co/powerpacks/commit/22d1ef5bb8fe4d858e86a53d3057813516bbaacf))
* double-line stepper (label stacked under each circle) ([4dab26c](https://github.com/powerset-co/powerpacks/commit/4dab26c8ed682d8c3722349eef046ec28ccdaa1b))
* GCP-free Modal setup — pull runtime keys from Powerset API ([2710c51](https://github.com/powerset-co/powerpacks/commit/2710c517b73ac1c9d3c2bf7cc1b0f5b975b19538))
* Gmail sync date-window + per-vertical source pages ([#67](https://github.com/powerset-co/powerpacks/issues/67)) ([a3f4176](https://github.com/powerset-co/powerpacks/commit/a3f4176641c1e793c2d3d151420e1dd53f585ce1))
* Gmail vault setup UI + onboarding consolidation + bin/launch ([#71](https://github.com/powerset-co/powerpacks/issues/71)) ([f6f4041](https://github.com/powerset-co/powerpacks/commit/f6f4041fb8094018e74ed166386c45facf380ddc))
* hydrate uncached companies via RapidAPI by id and slug during indexing ([e28eb75](https://github.com/powerset-co/powerpacks/commit/e28eb75cf1e4ee1a2126e24aaae2c06720ea4ef6))
* make deep-dive a standard step + fix limit-200 default in search-profile ([#70](https://github.com/powerset-co/powerpacks/issues/70)) ([e5c764f](https://github.com/powerset-co/powerpacks/commit/e5c764f5bd8ad3b3de14866b56831e0a4e457413))
* onboarding-v3 pulls runtime keys after Powerset login with progress ([8d523ff](https://github.com/powerset-co/powerpacks/commit/8d523ff540a8e7c231043644ddc113274a51b36a))
* onboarding-v3 wizard — Powerset login / BYO keys / first search ([b84e100](https://github.com/powerset-co/powerpacks/commit/b84e100b4605b6068b4b0fe8aeeb72991ab50f16))
* onboarding-v3 wizard (Powerset login / BYO keys / first search) ([59b5bfb](https://github.com/powerset-co/powerpacks/commit/59b5bfb07daef0fc481ed8d1b259045d5183afdb))
* per-vertical source pages with link-only + load-time auto-discover ([#68](https://github.com/powerset-co/powerpacks/issues/68)) ([b494869](https://github.com/powerset-co/powerpacks/commit/b494869207d6543c01474042f07141aa533c62fd))
* prefill Codex deeplink + mark import step complete in stepper ([837a726](https://github.com/powerset-co/powerpacks/commit/837a7267d79789cd425bc634eae7e455334bdbce))
* pull_runtime_keys — fetch Modal token + OpenAI key from API, no GCP ([fc4c92e](https://github.com/powerset-co/powerpacks/commit/fc4c92e68e5e96548cbe4c6992d78fcc6a926d36))
* quorum-based JD candidate scoring with bar-raiser verdict ladder ([#64](https://github.com/powerset-co/powerpacks/issues/64)) ([5e84662](https://github.com/powerset-co/powerpacks/commit/5e846620eb2ed29873b872fbdfde8bb0323718f6))
* reuse company classification by LinkedIn slug + skip unresolved companies ([093d69c](https://github.com/powerset-co/powerpacks/commit/093d69c9a283a541aa45ae2b2c5ee5e99e44b5be))
* reuse company classification by LinkedIn slug and skip unresolved companies ([ef7b66c](https://github.com/powerset-co/powerpacks/commit/ef7b66c114cc81484b454e0528a6d9490a64c431))
* route env pull to pull_runtime_keys; drop gcloud from doctor ([d43257a](https://github.com/powerset-co/powerpacks/commit/d43257adbef2a72c70305c52cac55efd8904b983))
* single "Process" button on LinkedIn source page runs Modal enrich+index ([b8eedea](https://github.com/powerset-co/powerpacks/commit/b8eedea8f9b0adb5542f39c2ea76c9f1d6ccaad0))
* single Codex launch button on first-search step ([24e1c60](https://github.com/powerset-co/powerpacks/commit/24e1c6027fe6306e5edd40127bd76634f22ef63b))


### Bug Fixes

* make local Gmail vault setup and per-account authorize/sync work end-to-end ([58bb39c](https://github.com/powerset-co/powerpacks/commit/58bb39c75fdd5a6d06aa723b9480ccffdf624d24))
* make msgvault setup survive a reserved project id and Google's automation block ([95db21b](https://github.com/powerset-co/powerpacks/commit/95db21b0a3d1419344cf8a5b3d182c4b02acd3b1))
* only PAID-hydrate corpus-missing companies; add RapidAPI key override ([ef03579](https://github.com/powerset-co/powerpacks/commit/ef03579334ab8fa5547b86d9cedc46e8ec8f128c))
* raise duckdb memory_limit to 12GB for full-network index builds ([fb0fdcb](https://github.com/powerset-co/powerpacks/commit/fb0fdcb9243aa8d63cb20edfb8e7a36234d62987))
* refresh shared caches before duckdb build so enrichment persists on failure ([ced6f0d](https://github.com/powerset-co/powerpacks/commit/ced6f0daeda410372be5aa6e989eb33604a14a9a))
* **search:** scope source/interaction provenance to in-set operators ([#73](https://github.com/powerset-co/powerpacks/issues/73)) ([2b87ec0](https://github.com/powerset-co/powerpacks/commit/2b87ec0e7a135a6c95d7f5d2cc49e0684a3dfe6b))


### Documentation

* strip gcloud narrative from powerset SKILL (lean Modal flow) ([3ba3112](https://github.com/powerset-co/powerpacks/commit/3ba3112ae57542d81cafc483cd30aefe6f1f156e))

## [0.5.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v0.4.0...powerpacks-v0.5.0) (2026-06-13)


### Features

* add schema validator primitive for agent-authored artifacts ([4367e32](https://github.com/powerset-co/powerpacks/commit/4367e3272aade9534ea6a74e2485fae5aa84de3e))
* batch role enrichment calls 100 titles per request (prod parity) ([5a07440](https://github.com/powerset-co/powerpacks/commit/5a07440da87cd46f895e1e4f9b796691ac491fdd))
* cache preload command and tuned sandbox OpenAI settings ([7dcc6f7](https://github.com/powerset-co/powerpacks/commit/7dcc6f7f37b47c8493be689f709fd389eb3cafc6))
* carry interaction counts end-to-end and add tier-0 identifier matching ([ada2b76](https://github.com/powerset-co/powerpacks/commit/ada2b766aacb0249d850c787b97a45f9a499fa4c))
* carry interaction counts end-to-end and add tier-0 identifier matching ([6bdba06](https://github.com/powerset-co/powerpacks/commit/6bdba0684f938f8ff66dd3bc790506c9e14cd4dd))
* clearer file-attached state and standalone count/estimate on onboarding-v3 ([e0ddf2a](https://github.com/powerset-co/powerpacks/commit/e0ddf2acea12c66e0481716edacc693813af2f97))
* clearer file-attached state and standalone count/estimate on onboarding-v3 ([ab1d722](https://github.com/powerset-co/powerpacks/commit/ab1d722986b286422f7b05485504816014a4179b))
* configurable OpenAI service tier, standard tier for Modal onboarding ([52a9f6d](https://github.com/powerset-co/powerpacks/commit/52a9f6d1ef190e19947e1b258bc6baa424a8c896))
* enforce JD seniority bands at retrieval in profile search ([d788ea1](https://github.com/powerset-co/powerpacks/commit/d788ea158299e6ff0ca59b1c016fe89c1f9c7ad7))
* infer seniority bands from the role title when a JD states no level ([0ad67c1](https://github.com/powerset-co/powerpacks/commit/0ad67c132f96080772e33630b72de4b6815a2cfe))
* LinkedIn connections.csv to searchable index on Modal (onboarding v3) ([bf1a679](https://github.com/powerset-co/powerpacks/commit/bf1a6793e688c27f6bf8437d24b80f3b778c8be1))
* LinkedIn connections.csv to searchable index pipeline on Modal ([82a0bda](https://github.com/powerset-co/powerpacks/commit/82a0bdae537a0a55323739ba2b2a24f4860be0bb))
* make Modal cloud indexing work out of the box from env pull ([#54](https://github.com/powerset-co/powerpacks/issues/54)) ([305657a](https://github.com/powerset-co/powerpacks/commit/305657abb4283ec30a6f48f3407f20ef7a902143))
* onboarding-v3 console page for LinkedIn csv to cloud index ([2d3159b](https://github.com/powerset-co/powerpacks/commit/2d3159bcfdb0bf7f8e73faac61b926684a6414b8))
* persist setup job driver logs under .powerpacks ([2b26781](https://github.com/powerset-co/powerpacks/commit/2b26781079f700605b2618bd44c85db505f5f472))
* persist setup job driver logs under .powerpacks/runs/job-logs ([a32af20](https://github.com/powerset-co/powerpacks/commit/a32af201d83872529bf5cedc2a9951add654426c))
* stream paid enrichment results instead of gathering waves ([8e7838a](https://github.com/powerset-co/powerpacks/commit/8e7838a29a99a95cb6c7c45fad7785bbf78cb552))
* timestamp each line in setup job driver logs ([4acc82d](https://github.com/powerset-co/powerpacks/commit/4acc82d5a68bd51ccdec1c4cf5e16722aa7212ab))
* timestamp each line in setup job driver logs ([f847f20](https://github.com/powerset-co/powerpacks/commit/f847f20615ab92988ca66c5f2c4c5b1f1ffa650c))


### Bug Fixes

* build local_person_profiles in modal indexing so /contacts populates ([9cdc49b](https://github.com/powerset-co/powerpacks/commit/9cdc49b85d0b145335a44f768c62a5e6148d005a))
* build local_person_profiles in modal indexing so /contacts populates ([a8454d3](https://github.com/powerset-co/powerpacks/commit/a8454d377011bbeea27173ba218e63f7e00a1ff8))
* generate probe_summaries deterministically and share its reader contract ([1d54faa](https://github.com/powerset-co/powerpacks/commit/1d54faa601037d628fbb5e28fab16f838623944d))
* honor trait temporals at the local prepare boundary ([635ce3e](https://github.com/powerset-co/powerpacks/commit/635ce3e257254ca18bb1ff59266177f1cde93dd0))
* make search-profile plan preview a hard stop with re-confirmation ([507659b](https://github.com/powerset-co/powerpacks/commit/507659b20137d71435d26dbc8b30b9104e7c1ed2))
* matching never expands the user's approved contact set ([166e791](https://github.com/powerset-co/powerpacks/commit/166e791fda349a7bf977146f73a55a8a28208ae7))
* messages import diff tolerates an empty materialize result ([346882c](https://github.com/powerset-co/powerpacks/commit/346882c43a76bbe31869cccc8b3de7007e73bb59))
* messages import diff tolerates an empty materialize result ([bd7b5e5](https://github.com/powerset-co/powerpacks/commit/bd7b5e5ba72f9fe9c817304f2244e2f0be8a0456))
* messages import refreshes people.csv when approved contacts' counts change ([abf11a2](https://github.com/powerset-co/powerpacks/commit/abf11a2a7184406f1c0e473cb887bc0bdf7e3428))
* messages import self-invalidates when people.csv predates interaction columns ([76cdb1c](https://github.com/powerset-co/powerpacks/commit/76cdb1ce4ba0c6d2703cffcfbe2766586d9cadef))
* surface empty seniority bands in previews and ban YOE-derived bands everywhere ([d79275a](https://github.com/powerset-co/powerpacks/commit/d79275ae427875449d108610ded5925705599333))


### Performance Improvements

* parallel cache classification and skip estimate pass for internal runs ([bf204de](https://github.com/powerset-co/powerpacks/commit/bf204debd0cbcf53ab6cec39e46c7aecb6d77fce))


### Documentation

* record interaction-counts implementation and verification results ([3abd212](https://github.com/powerset-co/powerpacks/commit/3abd212f70c4bde06cb17efd093e6fcfe261d660))
* record matching approval-gate rule and verification ([4e6067f](https://github.com/powerset-co/powerpacks/commit/4e6067f6db5a3f47f42f8b5c63cf6f9301b984c9))

## [0.4.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v0.3.1...powerpacks-v0.4.0) (2026-06-12)


### Features

* add agentic SQL search vertical over local DuckDB ([9fb23d2](https://github.com/powerset-co/powerpacks/commit/9fb23d2b76700d43aedadb5db78a3c1b1bb1f532))
* add agentic SQL search vertical over local DuckDB ([76c95ea](https://github.com/powerset-co/powerpacks/commit/76c95eaa52d0a3316b43db648d187e26cf69b6a5))
* add contacts, profiles, company directory, and local search to console ([091722d](https://github.com/powerset-co/powerpacks/commit/091722dc762f53dbbab55742e73f28057e3a507b))
* add cross-trait trigger to the agentic SQL fan-out gate ([a6cb0a2](https://github.com/powerset-co/powerpacks/commit/a6cb0a2ef4c80f728787127927e78d4386f8064e))
* add hiring seniority and recruitability defaults to search skills ([364a84d](https://github.com/powerset-co/powerpacks/commit/364a84d98f50dea70be894425b2b6aa221333c5f))
* add launchd daemon mode to the console run script ([d299848](https://github.com/powerset-co/powerpacks/commit/d299848b0498fa3f49106998cc963a3234bfb1d9))
* add Modal indexing PoC and stream pipeline memory hot paths ([#51](https://github.com/powerset-co/powerpacks/issues/51)) ([80ccc85](https://github.com/powerset-co/powerpacks/commit/80ccc858337749c1e7def5930166c94357ec95d0))
* add person-lookup fast path, zero-result SQL fallback, and pool-size preview gate ([58206d2](https://github.com/powerset-co/powerpacks/commit/58206d27c1310ab0aba504e8f17f40af97cf2fe8))
* backfill company HQ locations from rapidapi cache in indexing pipeline ([377ded4](https://github.com/powerset-co/powerpacks/commit/377ded4811896bae548bd5abdbe059239a9790ee))
* fan agentic SQL candidates into the shared rerank pipeline ([a9c61a9](https://github.com/powerset-co/powerpacks/commit/a9c61a9b6a1ef7e5765a12526a02846030df8e28))
* gate agentic SQL fan-out behind a crisp relational-query rubric ([38179ab](https://github.com/powerset-co/powerpacks/commit/38179ab6c26bdef9175b33eae92aea08e1f84f32))
* grade skill evals with an LLM judge instead of keyword matching ([6534502](https://github.com/powerset-co/powerpacks/commit/6534502107547a5b238b0e5cd9022fbc60add34d))


### Bug Fixes

* cap company semantic lookup top_k at 1000 per subquery ([571425e](https://github.com/powerset-co/powerpacks/commit/571425ee91ddabc02bfe03fb0a651d6cb1316430))
* configure local backend mode before prepare/run payload transforms ([1080d39](https://github.com/powerset-co/powerpacks/commit/1080d39a0d95bcde8b3ff208585ae439dd9c75db))
* cut resolve_companies latency from minutes to seconds on large pools ([4127c36](https://github.com/powerset-co/powerpacks/commit/4127c368686129151047463d53691bd2c5bcceae))
* fork per-call DuckDB cursors instead of sharing one connection across threads ([aa9fedb](https://github.com/powerset-co/powerpacks/commit/aa9fedbb59b468c3a673f5611784b0713f6908ae))
* local prefilter fails with 'missing table' under chunked company fan-out ([d1b2339](https://github.com/powerset-co/powerpacks/commit/d1b23394d7b7aeeeffe2f074afdf7136827638d8))
* local prepare/run built filters in remote mode, zeroing pools under a foreign set id ([8b45ec5](https://github.com/powerset-co/powerpacks/commit/8b45ec5032e679e0009a06aad4892cccd742e5f6))
* strip set/operator scope keys from local payloads outright ([f91e09b](https://github.com/powerset-co/powerpacks/commit/f91e09b800f3d1fd1aa703f4951e5d9983e901f7))

## [0.3.1](https://github.com/powerset-co/powerpacks/compare/powerpacks-v0.3.0...powerpacks-v0.3.1) (2026-06-11)


### Bug Fixes

* align extraction value spaces with canonical index taxonomies ([b4f474b](https://github.com/powerset-co/powerpacks/commit/b4f474b67cf47a069be5a135215d359a70650c82))
* align local extraction with index taxonomies and deployed prod retrieval semantics ([dd310bc](https://github.com/powerset-co/powerpacks/commit/dd310bc01b0790441d4a45af6b0559d6dbac4b77))
* keep local parity execution fully local ([b4ccb00](https://github.com/powerset-co/powerpacks/commit/b4ccb003ade598a5ac673320f1ca6dc390c3b7f6))
* reserve hard role_ids filters for query-named shortcut roles ([25264f0](https://github.com/powerset-co/powerpacks/commit/25264f03507c2be47ee775f67a94686a954d92f0))

## [0.3.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v0.2.0...powerpacks-v0.3.0) (2026-06-10)


### Features

* add repo-local pipeline reuse, incremental DuckDB indexing, and LinkedIn onboarding v2 ([#30](https://github.com/powerset-co/powerpacks/issues/30)) ([eae042d](https://github.com/powerset-co/powerpacks/commit/eae042d8c81efe68828e93585b1fdec95157b16f))
* derive metro areas from prod city-to-metro mapping ([419a63a](https://github.com/powerset-co/powerpacks/commit/419a63a217e4e3948b11af91aad6da332be1f81b))
* find similar people from a LinkedIn URL ([#45](https://github.com/powerset-co/powerpacks/issues/45)) ([07cbca2](https://github.com/powerset-co/powerpacks/commit/07cbca2150c8bab3a658d46bb61edb625a9dc755))
* join company enrichment onto people positions in step_people ([56e5e74](https://github.com/powerset-co/powerpacks/commit/56e5e74eca10bae018a2623ef9045123a508aa6a))
* local LLM rerank, alias-union merge, and msgvault RFC822 dedupe ([#43](https://github.com/powerset-co/powerpacks/issues/43)) ([a834f81](https://github.com/powerset-co/powerpacks/commit/a834f81470a5ba9b9b3ff842b0d8514cea5b835a))
* local pipeline prod parity — contract-driven schemas, record completeness, search parity ([e03987d](https://github.com/powerset-co/powerpacks/commit/e03987d541147f694510ec4477e7eae0f467e659))
* Messages onboarding v2, accounts.json writeback, spend estimate fix ([a2d892e](https://github.com/powerset-co/powerpacks/commit/a2d892e00755218128dfaa8e8346b75fb2359a07))
* mirror prod local search execution pools ([#37](https://github.com/powerset-co/powerpacks/issues/37)) ([dbac404](https://github.com/powerset-co/powerpacks/commit/dbac4047f0417f784833ec73573a34808a18ed4a))
* search-profile skill — recruiter profiles, budgeted searches, automated seniority-gated evaluation ([#39](https://github.com/powerset-co/powerpacks/issues/39)) ([ce38c63](https://github.com/powerset-co/powerpacks/commit/ce38c638377786ea33fb32c04bea966a33584493))
* split JD search and improve search reranking ([#36](https://github.com/powerset-co/powerpacks/issues/36)) ([0ae2fd4](https://github.com/powerset-co/powerpacks/commit/0ae2fd49defbfc9eca5791ed6a346e771d0dfcc8))
* widen namespace contracts and make them the single schema source ([497a5ce](https://github.com/powerset-co/powerpacks/commit/497a5ced8cd3f5477e06ce89110f6333e9d714b0))


### Bug Fixes

* align msgvault Gmail interaction counting ([#35](https://github.com/powerset-co/powerpacks/issues/35)) ([85434cc](https://github.com/powerset-co/powerpacks/commit/85434ccf53acd7128a7b4e389b4f6adecdcdc83d))
* complete education, summaries, and profile record builders ([d683ba7](https://github.com/powerset-co/powerpacks/commit/d683ba746f9ea38ff7d335e73ea738189848fe69))
* disambiguate Powerset-network vs local routing in search-network skill ([716bfbb](https://github.com/powerset-co/powerpacks/commit/716bfbbc9305b840ff6fd3c806369ba47912306b))
* local search parity with prod retrieval semantics ([f594118](https://github.com/powerset-co/powerpacks/commit/f5941189b70b600717618613d0c8f4ac75a56d4b))
* make Gmail discovery recount idempotent ([#38](https://github.com/powerset-co/powerpacks/issues/38)) ([17942bf](https://github.com/powerset-co/powerpacks/commit/17942bffb9fcb6bd3745c5d9274d9694ee7c63e2))
* persist RapidAPI company context onto records on all paths ([465ada6](https://github.com/powerset-co/powerpacks/commit/465ada6f4aa04555935916fdd6f7f9e742192c8f))
* show one compact seniority-target line in search previews ([633a330](https://github.com/powerset-co/powerpacks/commit/633a330c763f254107f08971b1ed7c5d7dad8466))
* stop echoing seniority policy in search-profile plan previews ([f8cc4fa](https://github.com/powerset-co/powerpacks/commit/f8cc4fa8d3ac6cb33cd53d80c863675fb7ff6516))


### Documentation

* add data pipeline simplicity guardrail to AGENTS.md ([#40](https://github.com/powerset-co/powerpacks/issues/40)) ([d3f0f0c](https://github.com/powerset-co/powerpacks/commit/d3f0f0c5b0382d56b05f7b3f9f35b9ab7e0f5f07))
* make PR tooling guidance conditional on Vorflux availability ([#42](https://github.com/powerset-co/powerpacks/issues/42)) ([781cb25](https://github.com/powerset-co/powerpacks/commit/781cb2573a41371bbb3d459c4a8a710571ef131f))
* track search-quality known issues from Jun 3-9 feedback ([c91c27f](https://github.com/powerset-co/powerpacks/commit/c91c27f5a9bae09594fe38c13675bb4754f37169))

## [0.2.0](https://github.com/powerset-co/powerpacks/compare/powerpacks-v0.1.0...powerpacks-v0.2.0) (2026-06-08)

### Linking / local source setup

- Gmail/msgvault: local email/contact metadata import path
- LinkedIn: Connections CSV upload/import path
- Messages/WhatsApp: iMessage + WhatsApp local contact metadata import paths

### Discovery / import

- Gmail: `gmail_network_import.py msgvault` imports msgvault email metadata into local network artifacts.
- LinkedIn: `linkedin_network_import.py` converts Connections CSV into the shared people schema.
- Messages/WhatsApp: messages primitives produce contact artifacts that can be merged into the local network.

### Enrichment / identity resolution

- RapidAPI LinkedIn: hydrates LinkedIn-identified rows with profile data, work history, education, location, headline, summary, profile photo, skills, and social counts when returned.
- Cache-first profile enrichment: local RapidAPI cache hits complete without provider calls; cache misses are approval-gated.
- Gmail LinkedIn resolution: queues unresolved email/name/company candidates; Parallel-based resolution is spend-gated.
- OpenAI: role enrichment, company sector/entity classification, age inference, and embeddings. The indexing artifacts are local, but full processing can make OpenAI calls.

### Merge / indexing / materialization

- Merges source people into `.powerpacks/network-import/merged/people.csv` with merge confidence, source channels, and review flags.
- Builds `network_contacts.csv`, `network_contact_sources.csv`, and `network_companies.csv` for local attribution/navigation.
- Flattens people into position-level records.
- Enriches/dedupes roles with role IDs, seniority, track, doc2query, dense text.
- Classifies companies into entity/sector/semantic text.
- Builds people, companies, summaries, education, schools, and location records.
- Embeds roles, companies, and summaries with `text-embedding-3-small`.
- Materializes `.powerpacks/search-index/local-search.duckdb` for local search.

## Sources / providers

- Local files: LinkedIn Connections CSV, msgvault Gmail export, iMessage metadata, WhatsApp metadata, merged Powerpacks CSVs.
- RapidAPI: LinkedIn profile enrichment; optional Twitter/X follower crawl and LinkedIn validation.
- Parallel.ai: optional paid LinkedIn resolution / deep research for review queues.
- OpenAI: role/company/age/embedding processing.
- DuckDB: local search backend; no Supabase/Postgres/TurboPuffer upload for local indexes.

## Local Search functional now

- People retrieval: role/title semantic + BM25 search, role IDs/tracks, seniority, company constraints, current/past scope, tenure/date windows, location, years of experience, education prefilters, inferred age, and social metric filters when those counts exist.
- People records / hydration: identity, LinkedIn URL, profile/headline/summary/photo/location, work history, company context, education, contact/source metadata, and conditional X/Twitter, LinkedIn, and Instagram handles/counts from provider/import payloads.
- Company / semantic search: exact/alias company resolution, semantic company queries over name/description/sector/entity/doc2query text, company-domain adjacency, company-to-people handoff, and geography when present.
