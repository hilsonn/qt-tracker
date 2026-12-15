# Weekly run instructions

The work is split in two:

- **GitHub Actions** (`.github/workflows/sec-update.yml`, Sundays): pulls SEC filings, rebuilds the database and charts, commits. Runs with the laptop off.
- **Claude scheduled task** (Mondays, needs the laptop on and the Claude desktop app open): the steps below, in the local folder. This run cannot push (no GitHub credentials there), so it commits locally and Hillson runs `git pull --rebase && git push` when convenient.

To keep the two jobs from conflicting, they touch different files: Actions commits only `quantum_tracker.db` and `out/`; the Claude run commits only `roadmaps/`, `data/manual/` and docs. The Claude run may rebuild the database locally to check its work, but runs `git checkout -- quantum_tracker.db out` before committing.

1. `pip install matplotlib`, then `python update.py` with `SEC_USER_AGENT` set (GitHub Actions reads it from the repo secret of the same name; the Claude run gets it from its task prompt). Read the JSON summary it prints.
2. For any company whose `changes` show a new quarter, or any company with filer_type `foreign` (Xanadu), search for that quarter's press release and add what XBRL lacks to a new `data/manual/<today>.json`: Xanadu's revenue, operating income, net income, operating cash flow, capex, cash, R&D; plus bookings, backlog, RPO and capex wherever the company reports them outside XBRL. Every fact needs `source_ref` (the URL) and `filed`.
3. Record any new or changed revenue guidance in the same file's `guidance` list, with its issue date.
4. Add a `market` snapshot for each of the seven tickers (price, market cap, basis, source URL). For QNT, use market cap across all share classes.
5. Roadmaps: for each `roadmaps/*.json`, search for news since its `as_of` date.
   - A milestone that happened: `status: achieved`, set `achieved_on`, append to `history`.
   - A target that moved: change `target` and append `{"recorded": today, "target": new, "status": ...}` to `history`. Never delete history.
   - A planned milestone past its target with no news: leave it planned; it shows in `roadmap_notices`.
   - A new milestone announced: add it with a new unique `id`.
   - Check each item `update.py` lists as unverified against the company's own page or press release; set `verified: true`, or fix it.
   - Update `as_of`.
6. Run `python update.py` again; it must exit 0 (no roadmap errors). Then `python plot.py roadmap`, `python plot.py qubits`, `python plot.py runway`.
7. `git checkout -- quantum_tracker.db out`, then commit `roadmaps/` and `data/manual/` with a message summarizing what changed. Do not push.
8. Send the owner a short message: new quarters, guidance changes, roadmap changes (achieved, slipped, new), runway under 3 years, share count up more than 20% year over year. Say "no material changes" if none.

Use only numbers from company filings, company press releases, or the cited data sites. Never fill a gap from memory.
