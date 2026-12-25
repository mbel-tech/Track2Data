# Review decisions (15 Nov 2026) — implementation plan

Spec: Martina's answers of 15 Nov 2026 to the ten open questions from the 12 Nov 2026 review
of commit 71af030 (recorded verbatim under "Decisions" below). No other spec document exists;
the decisions below are binding.

## Decisions (binding)

- Thresholds: keep the defaults (jump = mean + 10 SD; activity = 0.1 x session mean speed);
  add a sensitivity note to the export.
- Zero rows for zones an animal never enters: an option, default on.
- Visit gaps (Z-3/Z-5/Z-9): bridge a gap when the animal is in the same zone on both sides.
- GL-15, GL-13, GL-4, IL-11 edge cases: show Martina each case one by one first (investigate,
  change nothing).
- Split api.py and ProjectStore: yes, now, on its own branch.
- Move the `app` and `ui` packages under `track2data`: yes.
- CI matrix: Windows, macOS, oldest supported Python, Python 3.14.
- Release pinning: a lock file per release, loose library ranges in pyproject.
- Cache pickle and session.json video-path confinement: NOT answered — out of scope here.

## Global Constraints

- Work in the worktree `C:\Users\marti\OneDrive\Documenti\Track2Data\.claude\worktrees\3d-movement-integration-3a34e9`.
  Tasks 1-5 on branch `fatina-del-codice/review-decisions`; Tasks 6-8 on branch
  `fatina-del-codice/refactor-modules` (created by the controller from the end of Task 5).
- Python: always `py -3.14`, never `python`. GUI tests need `QT_QPA_PLATFORM=offscreen`.
  Ad-hoc scripts need `PYTHONPATH` set to the worktree. Use the Bash tool (Git Bash).
- Never use bare `git stash`. Never commit to main. Do not push (the controller pushes).
- Test-first. One commit per task (or a few tightly related commits). Commit messages end with
  `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- Every user-visible or number-changing change gets a CHANGELOG.md entry under the unreleased
  section, and every behaviour decision gets an entry in docs/dev/DECISIONS.md (next free D-number;
  D-054 is the latest used at plan time). Metric changes update docs/METRICS_SPEC.md too.
- Gates before committing: `py -3.14 -m ruff check .`, `py -3.14 -m mypy` (as configured in
  pyproject), and the focused tests; run the full suite
  (`QT_QPA_PLATFORM=offscreen py -3.14 -m pytest -q -p no:cacheprovider`, ~15 min) once at the end
  of the task. R-parity tests (`-m r_parity`) must still pass when a metric changes; if a golden
  file legitimately changes, say so explicitly in the report rather than silently regenerating.
- Strings with `\n` inside: do not write them through Bash heredocs (they get mangled); use the
  Edit/Write tools.

---

## Task 1: Investigate the GL-15, GL-13, GL-4 and IL-11 edge cases (read-only)

Goal: produce a short, plain-language walkthrough Martina can decide from. Change NO code and make
NO commits.

For each of GL-15, GL-13, GL-4 and IL-11 (find them in track2data/metrics/ and docs/METRICS_SPEC.md):
1. State what the metric measures in one sentence.
2. Find the boundary cases where its result is undefined, misleading or inconsistent with the spec:
   for example one animal or fewer than the required number of animals present, zero or
   one tracked frame, all-NaN input, zero speed, degenerate or zero-area geometry, ties, empty bins,
   identity-free (pooled) sessions. Check what the code actually does for each by reading it and,
   where cheap, running a tiny synthetic example with `py -3.14` (scripts in the scratchpad, not the
   repo).
3. For each case found: the input, what the code returns today (exact value/behaviour), why that
   is a problem (or why it is fine), and 2-3 concrete options (e.g. NaN plus an `issues` note,
   0, warning, raise) with a recommended one.

Write the walkthrough to the report file. Keep it concise: at most ~6 cases per metric, ranked by
how likely they are in real fish/broiler tracking data.

## Task 2: Sensitivity note in the export README

Keep both defaults unchanged. In the export README written by track2data/exporters/readme.py,
add a short section stating: which jump-detection rule and activity threshold were used for this
run (the effective values: the rule `mean + 10 SD` or whatever the config actually holds, and the
activity multiplier with its resulting per-session threshold where available), that both are
relative to each session's own data so results depend on them, and how to check sensitivity
(point to the existing sensitivity sweep feature — find it in the code/docs, added in commit
f621df1 "add sensitivity sweep" — with the exact CLI/GUI entry point). Values must come from the
run's actual config, not hard-coded text. Tests: README contains the section with the configured
values; a non-default config shows its own values. CHANGELOG entry; DECISIONS entry recording
"defaults kept, note added".

## Task 3: Optional zero rows for zones an animal never enters (default on)

Z-1 (TimeInZone), Z-2 (AreaCorrectedOccupancy) and Z-8 (ZonePreferenceIndex) in
track2data/metrics/zone.py currently output rows only for (zone, animal) pairs that occur in the
zone arrays, so an unvisited zone is missing and downstream means are biased upward.

- Add a metric config option `include_unvisited_zones` (bool, default True), following however the
  existing zone metric cfg options (e.g. `min_visit_frames`) are declared, validated and exposed
  (config model, GUI if per-metric options are surfaced there, CLI/config file docs).
- When on: emit a row for every (zone, animal) pair where the zone is a known zone for the session
  (the session's defined zones of the relevant level — find where zone names/polygons/areas live;
  Z-2 and Z-8 already use `roi_areas`) and the animal is one of the session's animals. Unvisited
  rows: `time_s = 0`, `time_pct = 0` (NaN if the animal has zero tracked frames, matching `_share`),
  Z-2 and Z-8 values computed the same way from a zero count (so 0, or NaN where the denominator
  is 0). Pooled (identity-free) sessions get one row per zone for the pooled pseudo-animal.
- When off: today's behaviour exactly.
- Row order must be deterministic (same sort as today).
- Number-changing: CHANGELOG (say that row counts change and means over animals drop), DECISIONS,
  METRICS_SPEC Z-1/Z-2/Z-8 rows. Check exporters/schema and any test asserting row counts;
  check R-parity goldens.

## Task 4: Bridge tracking gaps inside a zone visit (Z-3, Z-5, Z-9)

Today a frame where the animal is untracked (position NaN) in the middle of a stay inside one zone
splits it into two visits for Z-3 (ZoneVisitCount), Z-5 (Z5EntryExitEvents) and Z-9
(ZoneDwellTimeDistribution); Z-6 inherits Z-5's events.

- Rule: a run of UNTRACKED frames (position NaN — not tracked frames that are simply outside every
  zone) whose last tracked frame before and first tracked frame after are in the same zone is
  treated as inside that zone for visit splitting: no exit/enter pair is produced across it. Gaps
  at the start/end of the session, or with different zones (or "no zone") on either side, are left
  as today. Bridging applies regardless of gap length.
- Decide and document how bridged frames count toward durations (Z-5 exit time, Z-9 dwell):
  ruling for the implementer — the visit's duration spans the gap (exit time is the real exit
  after the gap), because the animal is assumed to have stayed; do NOT change Z-1 time-in-zone,
  which still counts tracked frames only. Record this in DECISIONS and METRICS_SPEC.
- Separator rows of a timeline-expanded session (tracking-interval boundaries, see
  PreprocessedSession `separator_mask`) must NOT be bridged: they mark time that was never recorded.
- Implementation must distinguish NaN-position frames from "tracked but in no zone" frames; find
  how zone arrays encode untracked frames (`_EMPTY_ZONE_VALUE`) and use the positions/`counted_rows`
  to tell them apart. One shared helper used by all three metrics (Z-4 transitions is out of scope
  and must not change).
- Interaction with debouncing (`min_visit_frames` / `min_dwell_frames` / derived bout criterion):
  bridge first, then debounce.
- Number-changing: CHANGELOG, DECISIONS, METRICS_SPEC Z-3/Z-5/Z-9 (and the Z-6 note). Tests with
  a synthetic session: gap inside one zone (1 visit), gap between two zones (2 visits), gap to
  "no zone", gap at start/end, separator row not bridged, debounce after bridging.

## Task 5: CI matrix and per-release lock file

CI (.github/workflows/ci.yml `test` job): oldest supported Python is 3.11 (`requires-python >=3.11`).
New matrix: Linux runs 3.11, 3.12 and 3.14 (Linux stays as the PR runner); Windows and macOS each
run 3.11 and 3.14 on pushes to main (PRs stay Linux-only as today). Update the explanatory comment
(billing note) accordingly. Check that the `all-tests-passed`-style aggregate job and any branch
protection notes in the file still work with the new names. Verify all dependencies have 3.14
wheels on all three OSes as far as can be checked from pyproject (PySide6 etc.); if one clearly does
not, mark that cell `continue-on-error` with a comment rather than dropping it. Run `actionlint` if
available (`pip install actionlint-py` into py -3.14 is fine).

Lock file per release: keep loose ranges in pyproject. Add a release step that produces a fully
pinned lock of the resolved environment for each release and ships it as a release asset and in the
repo (e.g. `requirements/lock/track2data-<version>.txt`, generated with `pip-compile` or
`uv pip compile` with hashes from pyproject + the dev/extra groups the app bundle uses). Add a small
script `scripts/make_lock.py` (or a documented command) to produce it locally, document it in the
release guide (docs; find the release guide added in commit 87c6770) and in README "Reproducing
published results" (install with `pip install -r <lock>`). Generate the lock for the current version
0.3.0 if the tool is available offline; if network/tools are unavailable, commit the script and docs
and say so. CHANGELOG + DECISIONS entries.

---

## Task 6: Split api.py (branch `fatina-del-codice/refactor-modules`)

track2data/api.py (~3300 lines) does several jobs. Split it into a package of focused modules
(e.g. by responsibility: project/session discovery, single-session run, batch run and
cancellation, export orchestration, provenance/hashing — derive the real seams from the code)
while keeping `track2data.api` as the public import path with every currently public name
re-exported (check usages in app/, ui/, cli.py, tests/, docs/, examples/ and PyInstaller hidden
imports in packaging/). Pure move refactor: no behaviour change, no renames of public names.
Monkeypatch targets in tests (`monkeypatch.setattr(api, "...")`) must keep working — if a test
patches a name that moves, the code must look it up where the test patches it, or the test is
updated to patch the new location (prefer the latter, list every changed test). Full suite must
pass unchanged otherwise. Update docs/ENGINE_DESIGN.md / TECHNICAL_SPEC.md module maps. DECISIONS
entry. No CHANGELOG entry needed beyond a one-line "internal" note.

## Task 7: Split ProjectStore

ui/store/project_store.py `ProjectStore` (QObject) — split along its real responsibilities (e.g.
persistence/IO, session list management, calibration/zones state, signals facade) into focused
collaborators, keeping `ProjectStore` as the facade with the same public methods, properties and
signals so UI screens and tests are untouched (or minimally touched, listed). No behaviour change.
Same rules as Task 6.

## Task 8: Move `app` and `ui` under `track2data`

Move the top-level `app/` and `ui/` packages to `track2data/app/` and `track2data/ui/`
(`git mv` to preserve history). Update every import, the entry points in pyproject
(`[project.scripts]`/gui-scripts), packaging/ PyInstaller spec and hidden imports,
packaging/smoke_test.py, `--self-check`, coverage config and the CI coverage floors
(`--include='app/*,ui/*'` → new paths), ruff/mypy config paths, tests (tests/test_ui etc. imports),
docs and the run-track2data skill references if in the repo. Decide on and document whether thin
compatibility shims `app`/`ui` are kept: ruling — do NOT keep shims (they would re-create the
generic top-level names this move removes). Verify `py -3.14 -m track2data` / the GUI entry point
still starts (offscreen `--self-check`). CHANGELOG entry (entry-point / import path change),
DECISIONS entry.

## Edge-case rulings (Tasks 9–14)

Martina's rulings on the 21 cases in `.superpowers/sdd/2026-11-15-review-decisions/task-1-report.md`
(15 Nov 2026). Tasks 9–14 run on `fatina-del-codice/review-decisions` after Task 5 and before the
refactor branch is cut. Each task: tests first (TDD), focused tests + ruff + mypy before commit,
CHANGELOG, DECISIONS and METRICS_SPEC entries, R-parity tests must still pass (if a parity
reference changes because of a ruling, update the reference and say so in DECISIONS).

## Task 9: Shared metric notes and `n_frames_used`

Report cases: all. Every group/individual metric touched by Tasks 10–13 reports its edge-case
notes in the existing `issues` column (short, stable, semicolon-joined text, no duplicates) and
gains an `n_frames_used` column (frames that actually entered the computation). Build one small
shared helper for note text/joining so Tasks 10–13 use it. Document both in METRICS_SPEC and the
export README column glossary.

## Task 10: GL-4 convex hull area

Cases 4.1–4.5.
- Per frame use only the visible animals; skip the frame if fewer than 3 are visible.
- Collinear frames (zero-area hull) count as area 0; add a note when they are ≥ 5 % of used frames.
- Too few usable frames/animals overall: value NaN plus a note.
- Add a `*_cm2` column when the session is calibrated (px² → cm² via the calibration scale).
- `n_frames_used` per Task 9.

## Task 11: GL-13 k-nearest-neighbour distances

Cases 13.1–13.5.
- Use only frames with at least `k_max + 1` visible animals; the same frame set for every k.
- Too few animals/frames: NaN plus a note.
- Allow the radius parameter in cm when calibrated (converted to px internally; refuse cm when
  uncalibrated with a clear config error).
- Zero distances (coincident animals) keep their value; add a note when they are frequent
  (threshold documented, e.g. ≥ 5 % of pairs).
- Config validation refuses `k_max < 1`.
- `n_frames_used` per Task 9.

## Task 12: GL-15 group elongation and orientation

Cases 15.1–15.5.
- Collinear/degenerate frames: aggregate with the median; drop frames whose spread is below a
  documented spread floor and note how many were dropped.
- Keep the minimum of 3 animals; document in METRICS_SPEC/README that values are not comparable
  across group sizes and are unreliable below 6 animals.
- Add an axis-consistency column (mean resultant length of the doubled orientation angles);
  orientation is NaN when axis consistency < 0.1.
- Document the angle convention (reference axis, direction, range, image y-down).
- No usable frames: NaN plus a note giving the number of usable frames.
- `n_frames_used` per Task 9.

## Task 13: IL-11 circular statistics of heading

Cases 11.1–11.6.
- New IL-11 minimum-speed setting (headings from frames below it are excluded); report the frames used.
- Turn-bias sign: confirm with a real clip whether positive = left or right in the exported
  convention, then flip the sign or fix the docs. If no real clip is available in the repo/test
  data, verify with a synthetic trajectory, document exactly what was checked, and flag the open
  real-clip check to Martina in the task report (do not guess).
- Mean heading is NaN when Rayleigh p > 0.05 or concentration (R̄) < 0.1.
- Rayleigh p uses the exact/large-n-correct formula (Zar's approximation with the correction
  terms), not the bare exp(−Z).
- Turns use the previous valid heading within 0.5 s; turns of exactly 0 and 180° are ignored;
  report `n_turns`.
- Rayleigh: document the test, add an `n_headings` column, require ≥ 10 headings (else NaN + note).

## Task 14: Shared-variance correlation warning

Add to the export README (and METRICS_SPEC) a section warning that some measures are
intrinsically not independent of one another (shared variance) and must not be treated as
independent evidence or entered together naively in multivariate models. List the known groups
from the code (e.g. distance/speed/active time; GL-4 hull area vs GL-13 NN distances vs GL-15
elongation; zone time vs zone entries vs latency; IL-11 concentration vs turn bias). Only list
pairs justified by how the metrics are computed. Test that the README contains the section.
