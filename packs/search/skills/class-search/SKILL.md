---
name: class-search
description: "Find recent graduates or seniors of a school's class years (e.g. Stanford 2024-2026), rank them against a hiring brief, and hand out a fixed number a day without repeats."
---

# Class search

> Created: 2026-12-04

Use this when the ask is people from a school's graduating classes, not the user's network:
"Stanford grads from 2024 to 2026 for an infra role", "MIT class of 2027 who could be security
engineers", "send me 20 a day". A company or role alone is `$search`; "outside my network" by
company or title is `$sales-nav-search`.

```bash
CS="uv run --project . python packs/search/primitives/class_search/class_search.py"
```

Each candidate list lives in `.powerpacks/class-search/<list>/`. Name it school, years and brief,
for example `stanford-2024-2026-infra-security`.

## Steps

1. **Write the brief.** `.powerpacks/class-search/<list>/brief.md`: the first line is the query,
   then one `- ` line per expected trait. Write traits that exclude as well as include. A brief
   from client feedback on a liked and a passed candidate names what the liked one had and what
   the passed one lacked, without naming either person:

   ```
   Software infrastructure or security engineers for an early-stage startup, open to a new role now
   - Software infrastructure: cloud or platform, distributed systems, backend infra, databases, SRE or DevOps, serving platforms. Chips, FPGA, embedded, GPU kernels, quant trading code and ML research do not count.
   - Security engineering: application or offensive security, CTF results, security teams or research
   - Agency: built, founded or led their own projects; contest wins alone do not count
   ```

2. **Collect** from the school's People tab, by graduation year, in the user's LinkedIn session:

   ```bash
   $CS collect --list <list> --school-id <id> --year 2024 --year 2025 --year 2026 --function 8 --function 24
   ```

   The school id is the number in its LinkedIn page's people URL, or `linkedin_session.py
   sales-nav companies "<school>"`. LinkedIn shows about 1,000 people per filter set, so slice
   a big class by job function (8 Engineering, 24 Research, 4 Business Development, 7
   Education, 18 Operations) or by `--geo`. Every page is one request from the daily LinkedIn
   budget; a run reads what the budget allows and the next run continues. Tell the user how
   many people and how many unfinished slices, then continue tomorrow if slices remain.

3. **Profiles:** `$CS profiles --list <list>` reads each person's full profile through RapidAPI
   and the shared profile cache. A failed lookup is retried on the next run.

4. **Rank:** `$CS rank --list <list>` scores everyone against the brief (LLM rerank) and adds the
   Talent Index scores Powerset already saved. It never starts Talent Index scoring; unscored
   people show a blank score.

5. **Hand out:** `$CS day --list <list> --size 20` writes
   `exports/<date>_<list>_day<N>.csv` with the next 20 best people not handed out before.
   Attach that file. To skip people the user already sent elsewhere, add their URLs as a day
   in `sent.json` before the next `day`.

Report counts from the command output only: collected, profiled, ranked, how many fit 0.5 or
more, and the day file.
