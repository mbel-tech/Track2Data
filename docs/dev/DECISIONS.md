# Track2Data — Implementation Decisions

This file records every non-obvious implementation decision made during
development. New decisions are appended in the phase they were made.
Each entry states what was decided, why, and the alternative considered.

---

## Phase 1 — App Shell

### D-001 · `ui/` and `app/` placed at repository root

**Decision:** Both `app/` (entry point + shell) and `ui/` (wizard pages)
live at the repository root, not inside the `track2data/` engine package.

**Rationale:** `TECHNICAL_SPEC.md §4` explicitly states:
> "`ui/` lives outside `track2data/` deliberately so that the engine
> remains a clean, UI-free `pip install track2data` library."

Placing PySide6 code inside `track2data/` would make a bare
`pip install track2data` drag in PySide6, violating the clean
engine-vs-GUI separation and the `[ui]` extra model.

**Alternative considered:** Put `app/` and `ui/` inside `track2data/`
as `track2data/app/` and `track2data/ui/`. Rejected because it embeds
PySide6 in the engine package.

---

### D-002 · Separate top-level `core/` and `models/` directories NOT created

**Decision:** The proposed structure listed `core/__init__.py` and
`models/__init__.py` at the top level. These directories are **not**
created.

**Rationale:** `track2data/core/models.py` already contains fully
implemented Pydantic v2 models (`ProjectManifest`, `Session`,
`PreprocessConfig`, `MetricSelection`, etc.) with 200+ passing tests.
Creating shadow top-level `core/` and `models/` directories would
fragment the canonical data model and break all existing tests.

The engine package (`track2data/`) is the single source of truth for
all data models.

---

### D-003 · No `qasync` in Phase 1 (or any v1.0 phase)

**Decision:** `qasync` is not used anywhere in v1.0.

**Rationale:** `TECHNICAL_SPEC.md §3.3` defers `qasync` to v1.1.
`ROADMAP.md` lists it explicitly in "Out of MVP". QThreadPool
(I/O-bound tasks) + ProcessPoolExecutor (CPU-bound preprocessing and
metrics) cover all async needs for v1.0 without the added complexity
of async/await bridging in Qt.

---

### D-004 · `ProjectStore` implemented in `app/state.py` for Phase 1 — CLOSED

**Decision:** `ProjectStore` (QObject with signals) lives in
`app/state.py` for Phase 1.

**Rationale:** The user's Phase 1 structure specifies `app/state.py`.
The spec (`UI_DESIGN.md §4`) describes `ProjectStore` as a
`ui/store/project_store.py` component, but that split is a Phase 3
(M3) detail. For Phase 1, placing it in `app/state.py` keeps things
simple and matches the proposed layout.

**Future:** Will be refactored to `ui/store/project_store.py` +
`ui/store/task_runner.py` in Phase 3 when the full signal surface is
wired to actual engine calls.

**Closed (issue #27, M3):** `ProjectStore` now lives in
`ui/store/project_store.py`, moved as its own isolated commit once
`ui/store/task_runner.py` existed for it to own and forward signals
from — deliberately *not* bundled with the new `tasks`/`run_results`
wiring, so a regression is trivially `git bisect`-able to "the move"
vs. "the wiring". `app/state.py` keeps a deprecated re-export
(`from ui.store.project_store import ProjectStore`) rather than being
deleted outright, since `app/main_window.py` and pre-existing tests
still import from the old path; verified as a genuine re-export (not
a duplicate class) by an identity check
(`test_app_state_is_a_genuine_reexport_not_a_duplicate`). All
pre-existing `ProjectStore` tests in `test_app_smoke.py` pass
unmodified — the proof the move itself preserved behavior.

---

### D-005 · 10 placeholder screens, 7 sidebar stages

**Decision:** The `QStackedWidget` holds 10 placeholder pages (matching
the 10 screen files); the `WizardSidebar` shows 7 stages (matching PRD
§14). Sidebar clicks jump to each stage's first page; Back/Next toolbar
buttons navigate linearly through all 10 pages.

**Mapping (stage → first page index):**

| Stage | Label | First page |
|---|---|---|
| 0 | Project | 0 |
| 1 | Sessions | 1 |
| 2 | Calibration | 2 |
| 3 | Zones | 3 |
| 4 | Metadata | 4 |
| 5 | Preprocessing & Metrics | 5 |
| 6 | Preview & Export | 8 |

Sub-screens 6 (Metrics), 7 (Processing), and 9 (Export) are reached
via the Next button from their parent stage screens.

---

### D-006 · Screen files flat in `ui/` (not in `ui/pages/`)

**Decision:** All screen widgets live directly in `ui/*.py`, not in a
`ui/pages/` subdirectory.

**Rationale:** The Phase 1 target structure specifies flat `ui/*.py`.
`TECHNICAL_SPEC §4` and `ROADMAP M3` mention `ui/pages/` but that
subdirectory is a Phase 3 refinement. The flat layout is specified
explicitly in the Phase 1 instruction and is preserved.

---

### D-007 · GUI launched via `track2data-gui` console script

**Decision:** The desktop GUI is launched as `track2data-gui` (a
`pyproject.toml` console script pointing to `app.main:main`). The
existing `track2data` script remains the headless CLI.

**Rationale:** Keeps the CLI and GUI entry points cleanly separated.
Users who install only `track2data` (engine only) get the CLI. Users
who install `track2data[ui]` additionally get `track2data-gui`.

---

### D-008 · `PySide6>=6.6` added as `[ui]` optional dependency

**Decision:** PySide6 is declared under `[project.optional-dependencies]
ui = ["PySide6>=6.6"]`. Engine tests do not require PySide6; UI smoke
tests guard with `pytest.importorskip("PySide6")`.

**Rationale:** TECHNICAL_SPEC §10.1: "the engine is importable without
PySide6 so headless / notebook users have a small install."

---

### D-009 · `pytest-qt` added to `[dev]` extras

**Decision:** `pytest-qt>=4.0` added to the `dev` optional dependency
group so UI tests can create `QApplication` instances safely.

**Rationale:** pytest-qt handles `QApplication` lifecycle and headless
display configuration, preventing test suite crashes on CI without a
display server.

---

## Phase 2 — Metadata + remaining metrics (M2)

### D-010 · Metadata join excludes `individual_id` and `session_id` — SUPERSEDED by D-025

**Decision:** `Engine._metadata_fields_for()` never merges a
metadata-sourced `individual_id` or `session_id` value into
`build_fish_by_frame()` or metric result frames, even when the user's
`MappingRule` maps a column (e.g. `fish_id`) to canonical
`individual_id`.

**Rationale:** `metadata.join.match()` matches at the **session**
level only (`match(session_ids: list[str], df, rule)` — no per-individual
key). So `JoinResult.matched[session_id]` is a single dict of field
values broadcast to *every* row of that session. If `individual_id`
were included, every row would get the *same* constant value,
silently overwriting the real per-row fish index
(`0..n_animals-1`, assigned in `build_fish_by_frame()` from
trajectory shape) that every downstream metric and export depends on.
That's not a missing feature — it's active data corruption disguised
as a metadata attribute. Excluding `session_id` too is defensive: it
should already equal the session being merged into given how `match()`
works, but there's no reason to let a mapped column silently override
an identifier this central.

**Alternative considered:** Support genuine per-individual metadata
(e.g. real per-fish IDs from ear-tag records) by extending `match()`
to accept `(session_id, individual_id)` composite keys. Rejected for
now — no current call site needs it, and `CANONICAL` already reserves
`individual_id` for this future use per `ENGINE_DESIGN.md §8.1`
("individual_id where applicable"). Revisit if per-individual metadata
becomes a real requirement; until then, the exclusion is the safe
default.

### D-011 · Metadata join is loaded once per `Engine` instance and cached

**Decision:** `Engine._metadata_join` is a `functools.cached_property`,
not recomputed per session.

**Rationale:** `run_all()` constructs one `Engine` and calls
`run_session()` once per manifest session; the same metadata file,
mapping, and join result apply to all of them. Recomputing per call
would re-read and re-parse the metadata file for every session for no
benefit. The cache is invalidated only by constructing a new `Engine`
(manifests are otherwise treated as immutable within an Engine's
lifetime, matching how `self._manifest` itself is never mutated
in-place elsewhere in this class).

### D-012 · `identity_free.py` deleted; `idtrackerai_v4` entry point removed

**Decision:** `track2data/metrics/identity_free.py` (a 4-line stub —
docstring plus `from __future__ import annotations`, no code) is
deleted, along with its lazy-import line in
`metrics/__init__.py::_load_builtins()`. Separately, the
`idtrackerai_v4` entry in `[project.entry-points."track2data.readers"]`
is removed from `pyproject.toml`; the `IDTrackerAiV4Reader` class
itself is untouched (see the second addendum: it is no longer registered).

**Rationale (metrics):** GL-7 ("NN-Matched Speed" — identity-free speed
via greedy nearest-neighbour assignment) was already fully implemented,
tested, and registered as `NNMatchedSpeed` in `metrics/group.py`. The
stub file was never filled in; nothing pointed to it. Moving the
already-working GL-7 implementation into `identity_free.py` for the
sake of the filename matching the metric's category would be pure
churn — re-wiring imports and registration order for zero functional
change — for a class that works correctly where it already lives.
Deleting dead placeholder code is safer than shuffling working code to
satisfy a naming expectation nothing else depends on.

**Rationale (idtrackerai_v4):** `IDTrackerAiV4Reader.detect()` is
hardcoded to return `False` unconditionally ("disabled until
implemented" per its own comment), so `detect_reader()` can never
select it — the `NotImplementedError` in `read()` is unreachable in
normal operation. Advertising it as a *live* entry point (as opposed
to the built-in registration every reader already gets in
`readers/__init__.py`, entry points or not) misleads anything that
enumerates `track2data.readers` externally into thinking it's a
working reader.

**Alternative considered:** Implement real v4 support instead of just
hiding the gap. Rejected for now: there is no idtracker.ai v4 sample
data anywhere in this repo to validate against (the 70-session
`Checked sessions GOT/` corpus is v6.0.13) — implementing format
support with no real fixture to test against would be speculation, not
engineering. Revisit if v4 sample data becomes available; re-add the
entry-point line at that point, not before.

**Addendum (offline prep):** a conservative `looks_like_v4()` heuristic now makes
`read_session`/`probe_session` raise `V4_NOT_SUPPORTED` rather than `NO_READER`;
`detect()` still returns False and no entry point is added. The inspector script and
`docs/IDTRACKERAI_V4_SAMPLES.md` exist so real samples can be gathered.

**Second addendum (pp3 and #101 reconciled):** the class is not registered as a
built-in any more. Its `detect()` is always False, so registering it could never
select it, and a registered class whose only behaviour is to raise is worse than an
absent one. The module keeps the class (a test pins `detect() is False`) and
`looks_like_v4`, which `read_session` and `probe_session` use to raise
`V4_NOT_SUPPORTED`.

### D-013 · `core/parallel.py` and `cache/store.py` stay unwired for now — CLOSED

**Decision:** `Engine.run_all()` continues to loop over sessions
sequentially rather than calling `core/parallel.map_sessions()`.
`cache/store.CacheStore` continues to be reachable only via
`track2data cache clear`, not from anywhere in the actual
import → preprocess → metrics → export pipeline. Both modules are
fully implemented and tested; neither is being deleted or considered
dead code — they're deferred because what they'd plug into isn't
ready for them yet, not because parallel execution or caching are bad
ideas.

**Rationale (parallel):** `run_all()` currently calls
`run_session(sess, out_dir, ...)` for *every* session with the *same*
`out_dir` — each session's output files silently overwrite the
previous session's (tracked as #2, "run_all silently overwrites output
when a manifest has 2+ sessions"; #19 covers the proper fix, giving
each session its own output subdirectory). Wiring in
`ProcessPoolExecutor`-based parallelism on top of a loop that already
destroys all but the last session's output the moment it goes multi-
session would be worse than useless — N workers would race to
overwrite the same files instead of one process doing it sequentially
and predictably. The output-collision bug is a correctness prerequisite
for parallelism to mean anything, not a detail to patch as a side
effect of this decision; #19 needs its own fix and its own tests.
Once that lands, `map_sessions()` should map over session *folder
paths* (cheap to pickle, re-imported fresh inside each worker) rather
than already-imported `Session` objects (which carry large in-memory
NumPy trajectory arrays) — worth re-litigating at that point, along
with the Windows `spawn`-vs-`fork` re-import cost this codebase hasn't
measured yet.

**Rationale (cache):** `CacheStore.put()`/`.get()` operate on a single
flat `pd.DataFrame`, keyed by `(reader_name, folder_hash,
config_hash)`. `PreprocessedSession` — the thing worth caching, per the
PRD's "iterative re-analysis using cached intermediates" use case — is
not a DataFrame: it's a dataclass carrying `xy`, a `KinematicsArrays`
(three more arrays), optional `main_zone`/`sec_zone` arrays, and a
`PreprocessReport`. Wiring `CacheStore` into `Engine.preprocess()`
needs a real serialization contract between that shape and something
Parquet-representable (or extending `CacheStore` to cache pickled
dataclasses directly, sidestepping Parquet) — an API design question,
not a missing function call. Deferred until that's designed
deliberately, with its own tests, rather than improvised here.


**Closed (critical-issues audit):** the cache is wired in by D-019 and parallel runs by D-020.

---

## Phase 3 — GUI wiring (M3)

### D-014 · `Engine.run()` accepts `n_workers` but only implements `n_workers=1` — CLOSED

**Decision:** `Engine.run(out_dir, exporters=None, *, progress=None,
n_workers=1)` accepts an `n_workers` parameter (per issue #19's
design) but only the sequential path is implemented. Passing
`n_workers > 1` logs a warning and runs sequentially anyway rather
than raising or silently ignoring the request.

**Rationale:** D-013 named the per-session `out_dir` collision as the
prerequisite blocker for reconsidering `core/parallel.map_sessions`.
`Engine.run()` (this decision's own change) fixes exactly that
prerequisite — each session now writes to `out_dir/<session_id>/`. But
actually wiring `ProcessPoolExecutor` correctly still needs: a
`ProgressCallback` that's picklable across the process boundary (a
bound method or closure capturing Qt objects is not), `map_sessions`
mapping over session *folder paths* rather than already-imported
`Session` objects per D-013's own note, and real testing of Windows
`spawn` semantics against this specific pipeline. That's substantially
more risk than the rest of this change combined. Accepting the
parameter now (rather than adding it later, which would be a breaking
signature change for `TaskRunner` and anything else that calls
`Engine.run()`) costs nothing; implementing parallel execution behind
it is deferred to its own properly-tested change.

**Alternative considered:** Omit `n_workers` entirely until parallel
execution is actually implemented. Rejected — issue #19 specifies it
as part of `Engine.run()`'s signature, and `ui/store/task_runner.py`
(issue #20) is being built immediately after this and will call
`Engine.run()`; adding the parameter now avoids a second signature
change once parallel execution does land.


**Closed (critical-issues audit):** `n_workers > 1` now runs in a spawn process pool; see D-020.

---

## Phase 4 — Critical-issues audit

### D-015 · Body-length normalisation is computed in pixel space

**Decision:** `*_bl` metric columns are `value_px / body_length_px[k]`
and no longer depend on `px_per_cm`. `PreprocessedSession.body_length_px`
is set by body-length calibration; `body_length_in_px()` falls back to
`body_length_cm * px_per_cm` for sessions that only carry physical units.
`body_length_cm` keeps its legacy behaviour (pixel values in bodylength
mode) so existing consumers do not change.

**Rationale:** Body Length mode is the recommended mode and leaves
`px_per_cm` unset, so nesting `_bl` under `px_per_cm is not None` made
every `_bl` column NaN. The old tests built sessions with both values,
a combination no calibration path produces, and hid the defect.

**Alternative considered:** Rename `body_length_cm` to pixels outright.
Rejected for now — it touches exporters and the public `Session` contract;
revisit in a separate change.

---

### D-016 · Zone metrics on identity-free sessions: pool occupancy, gate sequences

**Decision:** Z-1, Z-2 and Z-8 set `pools_when_identity_free`; for an
identity-free session `Engine.compute_metrics` runs them on
`metrics.zone.pooled_view()` (all slots stacked into one track) and drops
`individual_id`. Z-3, Z-4, Z-5, Z-6, Z-7 and Z-9 become
`requires_identity = True` and are skipped by the existing gate.

**Rationale:** On such a session the row index is a detection slot, so
anything built from visits, events or sequences per slot is an artefact
of slot swaps. ROADMAP had planned to pool Z-3, Z-5 and Z-9 too, but
visit counts, events and dwell times are sequence-based, not occupancy,
so pooling them would still publish artefacts. Pure occupancy is exact
under pooling.

**Alternative considered:** Pool every zone metric (the earlier ROADMAP
plan). Rejected for the reason above.

---

### D-017 · Parameter screens auto-commit; no Apply buttons

**Decision:** `ui/widgets/autocommit.py::AutoCommit` debounces widget
changes (200 ms) into the screen's commit method. Screens expose
`flush()`; `MainWindow._go_to_page` and `_action_validate` call it on the
outgoing screen. Screens populate from the store when built and suppress
triggers while populating. Commits use `model_copy` on the current config
and are skipped when nothing changed.

**Rationale:** An unclicked Apply button silently dropped edits. A
dirty-bar ("Apply / Discard") was the alternative, but every setting here
is cheap and reversible, so saving continuously is simpler and safer.

**Alternative considered:** Warn on leave with Apply/Discard. Rejected as
more friction for no safety gain.

---

### D-018 · Cheap session probe via `SessionReader.probe()`

**Decision:** `SessionReader.probe(folder)` (default: `read()`) returns the
facts the GUI shows. The unified idtracker.ai reader overrides it to skip
bbox tables, matching results, inconsistent frames, fragments and the
log. `ProjectStore` probes through `readers.probe_session` on import and on
project open.

**Rationale:** The trajectory payload is still read: `has_stable_identities`
falls back to NaN coverage, so identity status needs it, and the pickled
`.npy` payload cannot be memory-mapped. Skipping the other artefacts is the
safe saving; a payload-free probe would need format-specific work and a
different identity heuristic.

**Not done:** probes still share the single-thread `TaskRunner` pool with
pipeline runs.

---

### D-019 · Preprocessed sessions are cached as pickled dataclasses (closes D-013's cache half)

**Decision:** `CacheStore` gets `get_object`/`put_object` (atomic pickle,
`.pkl`). `Engine` caches the whole `PreprocessedSession` after
preprocess + calibration + zones, keyed by reader name, a folder
fingerprint (relative path, size, mtime of every file) and a hash of the
preprocess, calibration and zone configs plus a schema number and app
version. It is opt-in via `Engine(cache_dir=...)`; the GUI passes
`<project>/.t2d_cache`. A cache hit skips import, preprocessing,
calibration and zone assignment.

**Rationale:** D-013 left a choice of Parquet or a pickled dataclass; the
dataclass holds ragged arrays, zone object arrays and a nested pydantic
`Session`, which Parquet would force into an invented schema. The folder
is fingerprinted rather than hashed because reading gigabytes to decide
whether to read them defeats the point.

**Trade-offs:** mtime/size can miss an edit that preserves both (rare);
bump `Engine._CACHE_SCHEMA` when `PreprocessedSession` changes. Metrics
and exports are still recomputed on every run. Pickles are only loaded from
the project's own cache directory.

**Alternative considered:** Parquet per array. Rejected for the schema
cost above.

---

### D-020 · Parallel session runs and in-session cancellation (closes D-013/D-014's parallel half)

**Decision:** `Engine.run(n_workers=N>1)` uses a `ProcessPoolExecutor` with
the `spawn` context on every OS. Workers receive only the manifest JSON, a
session index, the output directory, exporter names and the cache path;
they rebuild an `Engine`, send `ProgressEvent`s through a `multiprocessing`
queue and read a shared cancel `Event`. The calling process drains the
queue and invokes the caller's `progress` callback, so Qt closures never
cross the process boundary. A worker that is cancelled returns `None`
(custom exceptions do not reliably unpickle). Results come back in manifest
order. Default stays `n_workers=1`.

Cancellation is a separate `cancel_check: Callable[[], None]` argument, not
extra progress events: existing tests and the GUI bar rely on progress being
sparse and stage-boundary only. The engine calls it between sessions,
preprocessing steps and metrics; in a parallel run the parent polls it and
sets the workers' flag. `TaskRunner.submit_with_progress(fn, cancel_check=True)`
passes the task's token.

**Trade-offs:** start-up per worker is roughly 0.6 s (imports), so small
sessions get slower; the benefit is for sessions taking many seconds each.
Not yet benchmarked on the real corpus. Memory is per-worker. A step inside
one numpy/shapely call still cannot be interrupted. `Engine` now holds the
run's `cancel_check` on the instance for the duration of `run()`, so one
Engine must not run two `run()` calls concurrently.

**Alternative considered:** Threads. Rejected: the metrics and shapely loops
hold the GIL.

---

### D-021 · Stage status is computed from the manifest; only required pages gate Next

**Decision:** `ui/store/stage_status.py::compute_stage_statuses` derives a
status per page from the manifest (and whether results exist). `MainWindow`
recomputes it on every store change, paints the sidebar and enables Next
only if `next_blocker()` is None. Required pages are Project, Sessions and
Metrics (when empty); a `blocked` page (invalid calibration) always blocks.
Sidebar clicks stay ungated.

**Rationale:** Zones, metadata and export targets are optional, and result
pages are produced by running; gating them would trap users. Keeping the
rules in a Qt-free function makes them unit-testable.

**Alternative considered:** Gate sidebar clicks too. Rejected: users need
to jump back to fix a problem shown by a badge.

---

### D-022 · Trajectory viewer is drawn with Qt graphics items, not pyqtgraph

**Decision:** `ui/widgets/trajectory_view.py` renders trails, markers, zones
and the heatmap with `QGraphicsView`, the same stack as the zone canvas.
No plotting dependency is added.

**Rationale:** The audit proposed pyqtgraph. The viewer needs paths over an
image with a scrubber, which graphics items already do, and a new
dependency would also need PyInstaller hidden-import work on three
platforms. Trails are strided to at most 1500 points each.

**Trade-off:** no built-in axes, ROI tools or GPU acceleration. If time
series plots (e.g. speed vs time with a live filter preview) are added
later, pyqtgraph can be reconsidered for those alone.

---

## Phase 5 — Open items after the critical-issues audit

### D-023 · Task lanes: probes get their own pool and their own signals

**Decision:** `TaskRunner` owns one single-thread pool per lane (`run`, `probe`).
Probe-lane tasks emit `probeFinished/probeFailed/probeCancelled` and none of the
generic `task*` signals. `cancel_all(lane=...)` can target one lane; the Cancel
button, Processing and Export screens pass `lane="run"`. A task whose token is
already cancelled never starts. `shutdown()` waits on both pools against one
deadline.

**Rationale:** Extends D-003. A separate pool alone was not enough: the main
window listens to the generic signals to enable Cancel and to show a modal
failure dialog, so a probe finishing during a run would have disabled Cancel
mid-run. Using different signals fixes that without touching the main window.

**Trade-offs:** probes still do not poll their token while running (a probe is a
single reader call), so cancelling only stops probes that have not started yet.
Run and probe lanes can read the same session files concurrently; both are
read-only and only the run lane writes the cache.

**Addendum (scan lane):** a third lane, `scan`, carries the read-only scan that precedes
adding sessions (D-027). It reports progress on `scanProgress`, ends on `scanFinished`,
`scanFailed` or `scanCancelled`, and never touches the generic or probe signals, so a failed
or cancelled scan is shown inline by the confirm dialog rather than as the pipeline-failure
modal, and a long scan neither waits for a run nor delays a probe. `ProjectStore.scan_folders`
submits it with a cancel check and drops its result if the project changes meanwhile.

---

### D-024 · Timepoint binning by slicing, with whole-session config resolution

**Decision:** Binning is done in the engine, not in metrics. `metrics/binning.py`
cuts the session into windows of true video time (`bin_index = floor(time_s /
bin_length)`, empty bins skipped, partial last bin keeps its real end) and
`Engine.compute_metrics` runs each metric on a sliced copy of the
`PreprocessedSession`, then stacks the results with `bin_index`, `bin_start_s`,
`bin_end_s`. `Metric.resolve_for_windows(session, cfg)` lets a metric resolve
data-derived config (IL-4/IL-7 threshold, bout criterion for IL-7 and Z-3/4/5)
on the whole session once; `Metric.window_safe = False` (IL-5, IL-9) keeps a
metric whole-session with NaN bin columns; diagnostics are never binned.

**Rationale:** The alternative, giving every metric a time range, touches 40
metrics. Slicing works because metrics only read per-frame arrays plus fps and
calibration. Without whole-session resolution a data-driven threshold would
differ per window and per-bin values would not be comparable (a one-bin run
would also not equal the unbinned run; a test pins that).

**Names:** the columns are `bin_*`, not `timepoint`, because `timepoint` is a
canonical metadata field (metadata/schema.py) and the two must coexist.

**Trade-offs:** diff-based metrics lose one step per bin edge; Z-6 is a latency
from bin start; `timepoint_minutes` became a float so tests and short sessions
can use sub-minute bins. Binning multiplies metric time by the number of bins
only for the slicing overhead, not for the computation itself.

---

### D-025 · Per-animal metadata (supersedes D-010)

**Decision:** When the mapping gives `individual_id`, the join becomes
per-animal. `metadata/join.py` groups a session's rows by normalised animal key
(`1`, `1.0` and `" 1 "` are the same animal); a repeated animal is a conflict
(the first row is kept), several animals per session are not. Fields constant
across the session's rows are session-level (`JoinResult.matched`, applied to
every frame); everything else is per-animal (`matched_individuals`, applied only
to frames with an `individual_id` column, NaN for an animal without a row).
Keys are matched to animals per loaded session (`resolve_animal`): by the
validator's identity label (case-insensitive) or, with no labels or with
`MappingRule.individual_match="index"`, by 0-based position.
`MappingRule.extra_columns` carries further columns by name; a metadata column
never overwrites a column the frame already has, and names the engine writes
itself are refused at mapping time. Identity-free sessions get no per-animal
values (a row index there is a detection slot).

**Rationale:** D-010 rejected this only because no call site needed it; the
Metadata screen now does, and per-animal covariates (weight, sex) were the main
thing users had to join by hand. The hazard D-010 named (an `individual_id` from
metadata overwriting the real index) is avoided because the metadata key is
never written to `individual_id`; it only selects which animal's values to use.

**Trade-offs:** With default labels `1..N` and a CSV counting from 0, "label"
mode matches the wrong animals silently, so the screen names the mode and the
guide says when to use each. A column constant across a session is treated as
session-level, so for an animal without a row it is still set from the session.
Unmatched animals and keys are logged once per session, not per frame.

---

## Phase 6 — Importing output from other trackers

The design is in `docs/tracker-formats/`; these are the decisions the first tier built.

### D-026 · The reader a session was added with is saved, replayed, and never silently replaced

**Decision:** `SessionRef` records `reader` (a registered reader's `name`),
`reader_options` (what the user gave it), `reader_chosen_by` (`detected` or `user`)
and `reader_confidence`. `Engine.import_ref` replays exactly that reader with those
options; an entry that records none (every project saved before this) is detected as
before. A saved reader that is not registered here fails with `READER_NOT_AVAILABLE`
and is **never** replaced by auto-detection. The preprocessed-session cache (D-019)
is keyed by the saved reader and its options, and a session probe (D-018) uses them.
The session id comes from the manifest entry, not from the reader.

**Rationale:** Another reader can turn the same files into different numbers, so
"fall back to whichever reader detects it" would change a project's results with no
warning, on the machine that happens to lack a plug-in. The user confirmed the
software once; the project should not ask a heuristic again. Reader `name`s are
therefore manifest API and are frozen once released.

**Alternative considered:** Detect on every use (the previous behaviour). Rejected:
it is slower on a folder of folders, and it cannot work for formats that need options
the files do not record.

**Trade-offs:** The manifest stays `schema_version=1` (the fields are additive), but
`project_hash()` changes once for every project. A project opened where a plug-in is
missing cannot run that session until the plug-in is installed or the session is
removed and added again.

---

### D-027 · Scanning is read-only, bounded, and never unpickles

**Decision:** `track2data scan`, `Engine.scan` and the confirm dialog look at a folder
with one `os.scandir` walk into an immutable `ScanIndex`; each reader's `discover`
is a pure function of that index. The only code that opens a file is `Peeker`, and it
reads headers only (head bytes, CSV header rows, a `.npy` header through
`np.lib.format`); it never unpickles and never writes. Folders a reader has claimed
are not looked into again, and the walk stops at a budget (100,000 entries, 30 s,
4 levels by default) with `truncated=True` rather than raising. Files that exist
only in the cloud (OneDrive placeholders) are never opened, because opening one
downloads it.

**Rationale:** The user points at a folder and expects an answer in a second, from
folders that may hold gigabytes, sit on a sync client, or have been sent by someone
else (SECURITY.md). Detection must therefore be cheap, side-effect free and safe
by construction rather than by care.

**Trade-offs:** A reader cannot decide from file *contents* beyond a header. A tree
nested deeper than four levels needs `--max-depth` (the CLI says so when it finds
nothing).

---

### D-028 · What the files do not record is asked for as an option, not read from a sidecar

**Decision:** Most trackers record neither the frame rate nor the frame size
(DeepLabCut, SLEAP, Anipose, AnimalTA, Ctrax). A reader declares them as
`ReaderParameter`s; the confirm dialog or `--option NAME=VALUE` supplies them; they
are saved on the session and passed to `read(..., options=...)`. A required option
that is missing is `READER_OPTION_MISSING` and **never** a default. Nothing is
written into the input folder (FR-IMP-5). Where a file or a neighbouring file does
record a value, the dialog is pre-filled and says where it came from.

**Rationale:** A made-up frame rate silently scales every speed, acceleration and
path-length metric. A sidecar file in the input folder would modify data the user
considers read-only and would not travel with the project.

**Alternative considered:** Default to 30 fps with a warning. Rejected for the reason
above.

---

### D-029 · Amends D-012: text readers may ship unverified, binary containers need a real sample

**Decision:** D-012 refuses to implement a format "with no real fixture". For
importers of other trackers, a reader for a **text or CSV** layout that is documented
in enough detail may ship before a real sample is found, provided it declares
`verification = "synthetic_only"`: the confirm dialog shows an "unverified" badge,
`list-readers` says so, the export's provenance records it, and a pre-flight warning
repeats it. A reader for a **binary container** (HDF5, MAT, NPZ, SQLite) needs a real
sample, because its layout cannot be guessed from documentation. A reader is
`real_sample` only when a pinned real file is part of its test suite.

**Rationale:** A wrong CSV parser fails loudly on the first row; a wrong HDF5
dataset path or axis order can produce plausible, wrong numbers. The label puts the
residual risk in front of the person who can check it against their own tracker.

---

### D-030 · D-5 says "not assessed" for a tracker that reports no identification quality

**Decision:** The identity-stability diagnostic (D-5) used to treat a missing
`fraction_identified` as 0.0, so every session from a tracker that does not report one
read "weak". A reader that never supplies it (`provides_identification_quality =
False`) now gets `not_assessed`. Separately, the pre-flight note about body-length
calibration is driven by whether the session actually carries a body length, not by
the reader's declared flag.

**Rationale:** "Weak" is a claim about the tracking; for these trackers nothing was
measured. Driving the note from the data keeps it right for an idtracker.ai session
whose trajectory lacks the key.

---

### D-031 · Accepted for the tiers not yet built (pose, native units, fragments, 3-D)

**Status:** accepted; not implemented. The reasoning is in
`docs/tracker-formats/2026-10-07-tracker-import-design.md` §4.6-4.9.

**Decision:** *Pose.* One keypoint (the user's choice; default the best-covered)
drives the metrics; the full skeleton is kept on the session, stored only, and no
metric consumes it. The animal's position is never the mean of the visible
keypoints, which jitters whenever the visible set changes. *Units.* A source with no
pixel frame (Anipose, ToxTrac RealSpace without its pixel twin) gets a native-unit
mode; a scale a tool applied (TRex `cm_per_pixel`, ToxTrac RealSpace) only rebuilds
true pixels and is never presented as a physical unit without the user's confirmation,
and a factor of exactly 1.0 or a default arena counts as uncalibrated. *Fragments.*
A tracker whose identities are track fragments (Ctrax) keeps every fragment as its own
slot and is flagged identity-free; keeping only the N longest is an opt-in. *3-D.*
Metrics use a chosen 2-D plane (default x, y); z is kept.

**Rationale:** These are the places where a reader could report plausible but wrong
physical quantities. Recording them before the readers exist keeps each reader's
review about the format, not about re-deciding the policy.

---

### D-032 · One row-to-frame timeline; zone events and latency follow it

**Decision:** Which video frame a stored trajectory row is comes from one place,
`PreprocessedSession.timeline()` (built on `core/timeline.py`): the per-frame table,
time bins and the zone events all use it, and a window cut from a session carries its
rows' original frames. Z-5 reports the original `frame` and `t_s = frame / fps`, as the
per-frame table does. Z-6 keeps its meaning, time since the start of tracked observation,
but says where that is (`origin_frame`) and counts time omitted between tracking intervals
as elapsed time. Each unbroken stretch of video is read on its own: no exit is invented
where observation stops, the first observed frame in a zone after a gap is an enter flagged
`after_gap`, and Z-9 drops a visit that began in a gap. Malformed or non-reconciling
intervals fall back to the row position with a logged warning, and an array that already
spans the whole timeline is not expanded twice.

**Rationale:** Two clocks for one observation made event logs disagree with the trajectory
by the tracking start (40 s in the reported case) and by every omitted span. Redefining
latency as absolute video time would have silently changed a published meaning, so the
origin is explicit instead. Z-4 and Z-7 still count a transition between the last zone of
one interval and the first of the next; that is a known limit, not yet addressed.

---

### D-033 · The quality grid separates choice from failure and counts crossings by frame

**Decision:** D-5 keeps its `identity_stability_status` values and adds
`identity_free_reason` (`declared`, `low_identification`, `unknown`, `not_applicable`) and
`identified_fraction`; the user's Identity-free tick counts as `declared`. The Preview grid
leaves `declared` and `not_applicable` unjudged and flags the others. D-8 keeps
`crossing_frame_fraction` (a share of fragment duration, which falls as the group grows)
and adds `crossing_unique_frame_fraction` (frames with a crossing over tracked frames); the
grid uses the new one with the limits that were already written for a share of frames.

**Rationale:** `identity_free` meant both "tracked without identities on purpose" and
"identification failed", so a 10 % identification session read Good. Adding fields rather
than changing existing values keeps every consumer of the old columns working.

---

### D-034 · No usable data is NaN, not zero (IL-1, IL-7)

**Decision:** IL-1 reports NaN when an animal has no valid pair of consecutive positions,
and IL-7 reports NaN count and durations when it has no usable speed. Valid data with no
movement or no qualifying bout stays 0, and the mean duration with zero observed bouts keeps
its historical 0.

**Rationale:** An empty sum is 0.0, which reads as "did not move" for an animal that was
never tracked; if tracking failures differ by condition, that biases group comparisons.

---

### D-035 · Gaps between tracking intervals: real time, a separator, optional bridging

**Decision:** A session stored as tracking intervals is put on real elapsed time before any
temporal step. Each unobserved stretch becomes either rows (bridged: one per missing frame,
a straight line between the animal's last and next observed positions) or a single all-NaN
separator row, so no step reads two intervals as adjacent frames. Bridging is off by default
(`GapFillCfg.across_tracking_intervals`), limited to `max_cross_interval_gap_s` (30 s) counted in
real missing frames, requires stable identities (and no identity-free override) and an observed
anchor on both sides per animal, never extrapolates, and is refused outright when the rebuilt arrays
would exceed 50 million cells. The tracker's own `Session` stays compact; the processed session
carries `frame_index`, `tracked_mask`, `separator_mask` and row-aligned raw positions and
identification probabilities. Inserted rows are `was_interpolated`, `in_tracking_interval = false`,
and have NaN confidence; separators are never exported. Distance, speed, activity and zone time
include estimated frames, which D-11 counts and Z-5 flags (`estimated`).

**Rationale:** The compact array made the move between two stationary stretches look like
~1,060 px/s, and every derivative (smoothing, speed, acceleration) inherited it. Rebuilding only the
gaps the user chose keeps memory bounded, keeps an estimate visibly an estimate, and leaves a
contiguous session byte-for-byte on its old path.

---

### D-036 · Camera view is a project setting; depth is IL-15, measured against the main zones

**Status:** accepted; implemented. Design: `docs/3d-movement/2026-10-08-side-view-depth-design.md`
(sub-project C of `docs/3d-movement/2026-10-08-3d-roadmap.md`). The unmerged
`feat/native-units` branch also numbered a decision D-032, which `main` has since used for
something else, so that branch needs renumbering when it lands. It does not change D-031: 3-D
data still reduces to a chosen plane.

**Decision:** *Setting.* `ProjectManifest.scene.camera_view` is `unknown` (default), `top` or
`side`, declared once on the Calibration screen. It is top-level, not inside `ZoneSet` (the Zones
screen replaces that object on Clear/Load/Import) nor `CalibrationConfig` (hashed into the
preprocessing cache key, which a view never changes). *Gate.* A metric names the views it is
meaningful for in `Metric.valid_camera_views` (a set; `None` = any). A metric the view rules out
is greyed, skipped with a reason that reaches the run README, and never silently computed on the
wrong axis. *Existing metrics are deliberately not gated:* IL-3 and IL-14 assume a top-down view,
but gating them would change what existing projects get. (Superseded by D-045: IL-3 and IL-14 are now
gated to top-down and unset views.) *IL-15, not Z-10.* Exports bucket
metrics by ID prefix and the UI by level, so an individual-level metric must be IL-xx; Z-10 is
re-reserved for auto depth bands. *Depth.* 0 = water surface, 1 = tank floor. The water column is
the vertical span of every main-level "+" zone pooled (not per animal like IL-3), and when there
is none the values are empty with a stated reason, never the video frame. Frames outside the
column are dropped and counted, never clipped. *Zones canvas.* The blank Zones canvas is the size
of the video frame, and the first zone saved records it (`source_*_px`); a zone set that already
holds zones is never stamped.

**Rationale:** Without a declared view, "depth" on a top-down recording would be computed from a
meaningless y axis and look plausible. Clipping would manufacture "at the surface" and "at the
floor" occupancy out of reflections and tracker noise. The canvas fix is here because depth is
only right if the zones are in the video's own pixels, which they were not for any tracker but
idtracker.ai.

**Unverified:** that an idtracker.ai session's `background.png` has the video's pixel size. The
Zones canvas for an idtracker.ai session is sized from that image, while the frame size the zone
set now records comes from the session. IL-3, IL-14, IL-15 and every zone metric already rested on
the two agreeing. The only idtracker.ai sessions in the repository are synthetic (`tests/conftest.py`
writes a placeholder PNG), so this could not be checked; check it on a real session before relying
on it, and if they differ, the recorded size would hide the discrepancy.

---

### D-037 · Project mode (2D or 3D) is a project setting, locked once sessions exist, and 3-D does not compute yet

Superseded in part by D-041 (a 3-D project computes fused pairs; the mode setting and its lock stand).

**Status:** accepted; implemented. Design: `docs/3d-movement/2026-10-09-mode-switch-design.md`
(sub-project E of `docs/3d-movement/2026-10-08-3d-roadmap.md`). It does not change D-031 or D-036.

**Decision:** *Setting.* `ProjectManifest.mode` holds `dimension` (`2d` default, or `3d`), `layout`
(`single_video_two_panels` or `two_videos`; set if and only if the dimension is 3-D) and `id_map`.
It is separate from `scene`: `scene.camera_view` stays what one camera sees, and D gives each view
its own through `Engine.camera_view_for(session)`. Manifests without a `mode` key load as 2-D. *Lock.*
The mode cannot change while the project has any session ("Remove all sessions to change the
mode"); removing them unlocks it, because panel splits and ID maps built on a mode would otherwise
go stale. *No 3-D compute.* Until fusion (D) and 3-D metrics (B) exist, a 3-D project can be set up,
have sessions added and be saved, but nothing computes: Processing, Preview and Export are blocked
with "3-D fusion is not available yet". The gate is `Engine.require_computable()` and it covers
every compute entry point, including `compute_metrics` and the `sensitivity` command, not only
the screens, so the CLI and API cannot produce 2-D numbers for a 3-D project. *id_map.* Reserved
for sub-project G (ID correspondence between views); E never reads or writes it. (G replaced it by
`view_pairs` and `mode.pairing`; see D-038.) *Order.* E, then F
(panel split) and G in either order, then D, then B.

**Rationale:** Fusion, ID correspondence and 3-D metrics all need to know the dimension and the
recording layout first, and need it fixed before sessions exist. Running the 2-D pipeline on a
3-D project would give plausible but wrong results, so refusing at the engine is safer than
hiding buttons.

### D-038 · ID correspondence between views: G owns the pair record, pairing is by regex, and the Views page never blocks

Superseded in part by D-041 (3-D projects now compute fused pairs, so "3-D cannot compute anyway" no longer holds; pairs still never block Next).

**Status:** accepted; implemented. Design: `docs/3d-movement/2026-10-09-id-correspondence-design.md`
(sub-project G of `docs/3d-movement/2026-10-08-3d-roadmap.md`). Replaces the reserved `id_map` of D-037.

**Decision:** *Ownership.* G owns the pair record and the fish mapping: `ProjectManifest.view_pairs`
holds `ViewPair(top_session_id, side_session_id, same_ids, fish_map, auto)` and `SessionRef.view_role`
is `top`, `side` or unset. `mode.id_map` is removed (a manifest that still contains it loads, the key
is ignored) and replaced by `view_pairs` plus `mode.pairing` (`PairingPatterns`, a top and a side
regex, both empty by default). *Pairing.* Two regexes, searched in the session id, each with a `key`
group; sessions with an equal key pair up. An empty `key` means no match, and a key shared by several
sessions on one side is ambiguous and not paired. A session belongs to at most one pair. *Same IDs.*
A per-pair tick says fish with the same label are the same fish; otherwise the user matches by hand.
`fish_map` is the single authority (what D reads); `same_ids` only says the map was derived from equal
labels. While it is set the map is re-derived when new labels arrive; the tick is disabled until both
sessions' labels are known; any hand edit of the map clears it.
*Identity-free.* A session without stable identities cannot be matched; the pair is flagged "cannot
match fish: this session has no stable identities" (matching by geometry is not done). *auto.*
Applying the pattern again keeps the pairs it made earlier (`auto=True`) that it still produces, with
their matching, removes the ones it no longer produces, and never touches hand-made ones. A user change
to a pair (ticking or unticking Same IDs, editing the map) makes it hand-made (`auto=False`). *Navigation.* Views is page 10, belongs to the Sessions sidebar row, shows only in 3-D
and is reached by Next and Back between Sessions and Calibration; `PAGE_NAMES` keeps its ten entries.
*Gate.* Pairs never block Next (3-D cannot compute anyway); the Views status is never `blocked`.
*Status.* The Views status (`stage_status`) is manifest-only (roles, pairs, identity-free flags, a
non-empty map means matched) and drives the Sessions row: in 3-D that row shows the worse of the
Sessions and Views statuses. The page validates fish maps strictly (duplicate, unknown labels, counts)
against the sessions' labels.

**Rationale:** A fish mapping hangs off a pair of sessions, and one project-wide dictionary cannot
describe many pairs, so the pair record and its UI belong with the mapping. Regex pairing scales to
many trials, and the manual path covers names that follow no rule. Keeping hand-made pairs out of
re-pairing means a correction is never silently undone. Fusion (D) will be the stage that requires
complete pairs.

### D-039 · Panel split: a session may carry a panel, applied on read, in panel-relative coordinates

**Status:** accepted; implemented. Design: `docs/3d-movement/2026-10-09-panel-split-design.md`
(sub-project F of `docs/3d-movement/2026-10-08-3d-roadmap.md`). It extends D-038: a panel change clears `fish_map` and `same_ids` of the pair that holds the
session.

**Decision:** *Model.* `SessionRef.panel` is a `PanelRect(x, y, width, height)` (`x, y >= 0`,
`width, height > 0`) or unset; manifests without it load unchanged. Panels exist only for a 3-D project
with the layout `single_video_two_panels` (otherwise `ValueError`, "Panels apply to the 'One video, two
panels' layout only"). *Applied on read.* `apply_panel` (`track2data/views/panels.py`, no Qt) runs as the
last step of reading a session in the engine and the store's probe, so previews, runs and the CLI see
the panel version. Coordinates are panel-relative (panel top-left is (0, 0), the video size becomes the
panel size). Positions outside the panel become NaN; an animal is kept when at least 50% of its valid
positions are inside (`MIN_COVERAGE`), and the editor flags animals under 90% (`LOW_COVERAGE`). An
animal with no valid position has coverage 0 and is left out. A session without stable identities has
no 50% rule: positions outside become NaN and slots with none left are dropped. A panel that is
larger than or outside the video raises `ValueError` (video size 0 means unknown, no check). *Identity.*
The same folder with a different panel is a different session, and the panel is part of the
preprocessing cache key (added only when set, so existing keys stay valid). *Split.*
`split_session_into_panels` replaces a whole-frame session with `<id>__top` and `<id>__side` (a numeric
suffix on collision) with `view_role` set, and adds a `ViewPair` with `auto=False`, which a regex
re-pairing (D-038) never removes. `set_session_panel` sets or clears one panel (two tracker runs on one
video). Changing or clearing a panel clears `fish_map` and `same_ids` of the pair that holds the
session; the pair stays. *UI.* The Panels section lives in `ui/widgets/panels_section.py` and is shown
on the Views page for that layout only; the editor is `ui/dialogs/panel_dialog.py`. *Not in this cycle.*
Zones remain one set per project; per-view pixel-to-centimetre calibration (needed by fusion and 3-D
metrics), cropped video export, automatic panel detection, more than two panels and rotated panels.

**Rationale:** One idea, a panel on a session, covers both a single tracker run on the whole frame and
two runs limited to one panel each. Cutting on read keeps the tracker output untouched and gives the
later stages (fusion D, 3-D metrics B) two ordinary sessions with their own video size plus
`view_pairs`. Panel-relative coordinates let zones and depth (IL-15) work inside one panel.

### D-040 · Fusion of top and side views: two cameras at right angles, computed on demand, depth beside the top-view session

Superseded in part by D-041 (a 3-D project now runs its fused pairs and `Engine.require_computable()` gates on the run plan; the fusion itself stands, and since D-041 a frame jump in the fused rows gets a NaN separator row).

**Status:** accepted; implemented. Design: `docs/3d-movement/2026-10-09-fusion-design.md`
(sub-project D of `docs/3d-movement/2026-10-08-3d-roadmap.md`). It extends D-038 (the pair record
gains the fusion settings) and D-039 (the fused session is built from the two panel sessions) and
does not change D-037: 3-D projects still cannot compute, `Engine.require_computable()` is unchanged.

**Decision:** *Model.* `ViewPair.fusion` is `FusionSettings(frame_offset=0, horizontal_axis="x"|"y",
flip=False, surface_row >= 0, floor_row > surface_row, tank_height_cm > 0)` or unset; manifests
without it load unchanged and it is part of `project_hash`. `PreprocessedSession.depth` is an optional
`(n_frames, n_animals)` array. *Geometry.* The side view's horizontal axis follows one top-view axis;
the cameras are assumed to be at right angles, with no calibration or triangulation. Depth is
`(y_side - surface_row) / (floor_row - surface_row)`, 0 = surface, 1 = floor (the IL-15 convention);
positions outside [0, 1] become NaN and are counted, never clipped. The side scale is
`(floor_row - surface_row) / tank_height_cm` pixels per cm. *Alignment.* `fuse` (`track2data/fusion/`,
no Qt) aligns on video frame numbers (side frame = top frame + `frame_offset`); frame rates that
differ by more than 0.1% raise `FusionError`; the layout "One video, two panels" forces offset 0.
Only the fish in the pair's `fish_map` are fused. Untracked and separator rows are left out, and the
fused session carries no separator rows, so a consumer must read `frame_index`. The result
(`FusedSession`) is the top-view session over the shared frames with `depth` set. *Agreement.* With a
calibrated top view, both views are converted to cm and the side horizontal position is compared with
the chosen top-view axis, median difference removed per fish; the RMS is reported (overall RMS pools
the fish with at least 3 jointly valid samples) and a warning is set above 10% of the top-view range
along the axis. An uncalibrated top view skips the check ("top view not calibrated") and still gets a
depth. `suggest_offset` scans lags within +-5 s around 0 only, skips lags with fewer than 30 jointly
valid samples and returns a lag only if its RMS is at least 20% below the lag-0 RMS; `fuse` does not
fill `FusionReport.suggested_offset`, the dialog's "Suggest offset" button calls it on demand.
*Engine.* `fuse_pair`, `fuse_all` (results and error messages per pair) and `suggest_offset`; fusion
is not cached on disk, its inputs (the two preprocessed sessions) are. *Store and UI.*
`ProjectStore.update_fusion` (3-D only, the pair must exist) keeps the settings when the fish map changes;
a change of the side session's panel shifts the two water rows by the panel's y offset (cleared if they
become invalid). The Views page gains a Fusion section (`ui/widgets/fusion_section.py`) with a status
line and "Set up fusion…", which opens `ui/dialogs/fusion_dialog.py` (side-view backdrop with two
draggable lines, `ui/widgets/water_column_view.py`, typed fields, a live summary). The Views stage
status warns "Fusion setup needed for ..." while a pair has no settings and still never blocks.
*Not in this cycle.* 3-D metrics and lifting the compute block (B), camera calibration and
triangulation, cameras not at right angles, fusion across different frame rates, automatic detection
of the water column, a z axis in the exports, several offsets for one pair.

**Rationale:** Right-angle cameras need no calibration, so the fusion can ship before the 3-D metrics.
Putting the depth beside an ordinary top-view session means the 2-D metrics run on the fused session
and B only has to read one more array. Caveats: dropped stretches leave `frame_index` gaps without
separator rows (distance-type metrics bridge them), and IL-15 on a fused session would use the
top-view y, so B must read `psess.depth`. Counting out-of-column positions instead of
clipping them keeps a wrong water column visible. Computing on demand from cached inputs avoids a
second cache whose key would have to track every setting of both sessions.

---

### D-041 · A 3-D project runs fused pairs: one run unit per pair, nothing else computes

**Status:** accepted; implemented. Design: `docs/3d-movement/2026-10-10-3d-run-design.md`
(sub-project B1 of `docs/3d-movement/2026-10-08-3d-roadmap.md`). It supersedes the "No 3-D compute"
part of D-037 and extends D-040; the mode setting and its lock stand.

**Decision:** *Run units.* `Engine.run_units()` returns a `RunPlan` (`track2data/core/runplan.py`):
2-D, one `RunUnit` per session; 3-D, one per pair that has fusion settings and fuses without a
`FusionError` (id `<top>+<side>`, output folder `out_dir/<id>/`). Every other session is a
`SkippedSession` with a reason: "not in a fusable pair", "pair t+s: no fusion settings for this
pair", or the `FusionError` text prefixed "pair t+s: ". *Gate.* `Engine.require_computable()`
returns the checked plan and raises when a 3-D plan has no unit ("no pair is ready to fuse: ..."
with at most three reasons, or `MODE_3D_BLOCK_REASON` = "Pair and fuse a top and a side session
first" when there is no session or pair at all). In a 3-D project `compute_metrics` accepts a fused
session only ("3-D projects compute fused sessions only"), `run_session` is 2-D only, and
`sensitivity` refuses (`SENSITIVITY_3D_REFUSAL`). `validate()` stays blocking-only; notes about
unfusable pairs come from `Engine.validation_issues()`. *Running.* A pair unit takes its
`PreprocessedSession` from `fuse_pair`; everything after is the 2-D code. A serial run reuses the
plan's fusion; a parallel worker receives the unit index and the manifest (no arrays) and fuses its
own pair, so serial and parallel runs write identical files. Fused sessions are not cached. Where
the fused frames jump, `fuse` inserts one NaN separator row on every per-row array (the 2-D
convention of `preprocess/timeline_expand.py`), so no metric that diffs rows bridges a gap.
*Metadata.* A unit carries the TOP session's metadata (`Engine._metadata_key` looks the unit id up
among the manifest's pairs, never splitting it on `+`); per-animal metadata matches by label, or by
the top session's index through `PreprocessedSession.source_animal_index`. *Pre-flight.* In 3-D the
consistency report reads the top session of each pair with fusion settings, and session calibration
checks both sessions of such pairs; skipped sessions are not checked.
*IL-15.* Reads `psess.depth`: mean, median and SD (ddof 1) of the depth fraction, `mean_depth_cm` =
mean x tank height, `frac_outside_extent` from `depth_outside_mask` (the per-frame flags of side
positions outside the column, sliced with the depth so a time bin counts its own; the per-animal
`depth_outside` counts are its sum over the whole session and feed the run records),
`depth_extent_source` = "fusion". `Metric.uses_depth` (IL-15 only) makes it available for a session
with depth whatever the camera view; a fused session is top-view for every other metric
(`camera_view_for_psess`, and the manifest-level helper `manifest_view`). *Exports.* Per-frame
tables gain `depth_fraction` and `depth_cm` only for fused sessions (one helper, so formats agree);
`sessions.csv` gains the 18 `FusionRunInfo` fields (the provenance of a pair, including
`side_trajectory_sha256`) for pair units; the unit README has a "3-D fusion" section and
`manifest.json` has `run_metadata.fusion`; skipped sessions go to `skipped.csv` and a "Skipped
sessions" section of `PROJECT_SUMMARY.md`, written only when something was skipped. `depth_outside_mask`
was added beside `depth_outside`. *UI.* `ProjectStore.run_plan` (`RunPlanWatcher`) builds the plan on
the store's worker pool and drops stale results; Processing, Export and Preview read it; stage status
blocks only when no pair has fusion settings (a cheap manifest check). *Limits.* Zones are one set
applied to the top view; no 3-D speed, path length or neighbour distance (B2); all fused data of a
plan is recomputed on every run; `csv_wide` has no per-frame table.

**Rationale:** The fusion already yields an ordinary top-view session with a depth, so the 2-D
pipeline runs on it unchanged and only IL-15 and the exporters had to learn the depth. Running pairs,
and nothing else, keeps D-037's rule that a 3-D project never produces plausible-but-wrong 2-D
numbers. Skipping a bad pair with its reason, instead of aborting, lets a long batch finish; refusing
only when nothing can run keeps the failure clean. Passing the unit index to workers avoids pickling
large arrays and keeps results independent of the worker count.

### D-042 · 3-D metrics need the top view's cm scale and never estimate it

**Status:** accepted; implemented. Design: `docs/3d-movement/2026-10-10-3d-metrics-design.md`
(sub-project B2 of `docs/3d-movement/2026-10-08-3d-roadmap.md`). It extends D-041 (a fused session is
what runs) and amends D-031 for the fused case only.

**Decision:** *Metrics.* IL-16 (3-D distance travelled), IL-17 (3-D speed) and GL-16 (3-D
nearest-neighbour distance), beside IL-1, IL-2 and GL-1, which are unchanged. Positions are
`(x_px, y_px) / px_per_cm` and `depth * depth_height_cm` (`metrics/geometry3d.py`); a step, frame or
speed needs all three coordinates finite, otherwise the value is NaN (never 0) and the count of
valid steps or skipped frames says how much was used. IL-17's horizontal speed is the pipeline's
own `kinematics.speed_px_s`, and its vertical speed uses `compute_kinematics` with the project's
`KinematicsCfg`, which the Engine hands over through `cfg["kinematics"]` for metrics with the class
flag `uses_kinematics_cfg`. *The cm-scale rule.* The class flag `requires_depth_scale` makes a metric
available only for a fused session with a top-view cm scale. One function
(`availability.depth_scale_reason`) answers for every caller, in the order 2-D ("needs a fused 3-D
session"), calibration mode `bodylength` ("needs a cm scale for the top view (use scalar or session
calibration)"), run-time unit without `px_per_cm` ("needs a cm scale for the top view"). The
manifest-level answer is optimistic (it cannot know a unit's scale); the run skips per unit and
records the reason in the README. *No estimate.* The fusion could suggest a scale (it compares the two
views' horizontal positions in cm), but that comparison already assumes the top view's scale, and a
scale taken from it would add an error that no output would show. Without a scale the metric is
unavailable and a number is never produced. Body length in cm is `body_length_px / px_per_cm`, NaN
when unknown. *Guarantees.* IL-16 is at least IL-1 only over the steps where depth is finite;
IL-17 is at least IL-2's cm/s only over frames where the vertical speed is finite (the estimator
may give none, for example the last frame of the forward difference); GL-16 is at least GL-1 only
per frame where both are valid. *Presets.* A preset leaves greyed-out rows unticked, so *All metrics*
never selects a metric the project cannot run (this covers every greyed-out row, so with all sessions identity-free *Standard locomotor* ticks nothing). *Outputs.* GL-16's skip count is `n_skipped_frames_3d` so that it cannot collide with GL-1's in the merged group tables. `codebook.csv` lists the whole registry, so 2-D runs gain its three metrics' rows; every other 2-D output is unchanged.

**Rationale:** An error hidden in a derived scale is worse than a refusal that says what to set.
Reusing the one availability function and the existing skip list keeps the Metrics screen, `validate`,
the CLI and the README in agreement. Stating the inequalities as conditional keeps the documentation
true for gappy tracks. *Limits.* Depth comes from a side camera at right angles (no refraction or
parallax correction); a wrong tank height scales every vertical distance; no vertical speed metric,
3-D inter-individual distance or cohesion.

---

### D-043 · Native 3-D files: a 2-D project whose sessions come from native readers, units converted on reading, z absolute

**Status:** accepted; implemented. Design: `docs/3d-movement/2026-10-10-native-3d-files-design.md`
(sub-project A of `docs/3d-movement/2026-10-08-3d-roadmap.md`). It amends D-031 a second time (D-042
was the first): D-031 said "metrics use a chosen 2-D plane (default x, y); z is kept". For a
native 3-D file the 2-D metrics use the horizontal plane (the two axes that are not vertical), z is
kept as an absolute coordinate in the project unit, and the 3-D metrics of D-042 run on it.

**Decision:** *Readers.* `anipose` and `deeplabcut_3d` (`readers/anipose.py`,
`readers/deeplabcut_3d.py`, shared `readers/native3d.py`), `verification = "synthetic_only"`; the
set of ids is `NATIVE_3D_READERS`. One animal per file. Options: `fps` and `unit` are required and
never defaulted (Anipose proposes `mm` with source `tool-default`; DeepLabCut 3-D proposes
nothing); `target_unit` (default `cm`), `keypoint`, `likelihood_cutoff` (Anipose only), `vertical_axis`
(default `z`), `flip`, `keep_skeleton`. Missing is NaN in x, y and z together (Anipose) and a row
where x, y and z are all exactly 0 (DeepLabCut 3-D), so a real 0 coordinate is kept. *A native
3-D project is a `dimension "2d"` project whose sessions come from native readers.* A new
dimension value would have meant about thirty-five dimension-keyed sites (run units, stage flow,
Views and Fusion steps) for nothing; "3d" keeps meaning "top and side views to fuse". The cost is
cosmetic (the mode banner and Project screen say 2-D). *Units.* Converted when reading, exactly (integer
ratios), to the project unit; the first add sets the calibration (`session`, label = target
unit, confirmed, `length_unit = 1.0`); only the add entry points (`Engine.set_up_native_import`,
used by `track2data add` and the GUI's add) do so. Import, validate and run are read-only on the
manifest: they check, and a native session in any other calibration mode raises
`NATIVE_3D_NEEDS_SESSION_CALIBRATION` (validate reports the same text, plus
`NATIVE_3D_UNIT_NOT_CONFIRMED` and the unit-versus-label message). `Engine.import_sessions` only
checks. *No mixing:* `NATIVE_3D_MIXED` (native with pixel sessions, or native in a fused 3-D project)
and `NATIVE_3D_UNIT_MISMATCH` (two target units); `fuse()` refuses native sessions. *z.*
`Session.raw_z` and `PreprocessedSession.z`, row-aligned with `xy`, not smoothed, interpolated
or permuted by identity fixes; `has_pixel_frame False`, `coordinate_unit`, `video.width_px = height_px = 0`
(zones and background disabled; the data-extent arena fallback of IL-3 and IL-14 is kept but not reachable, because those metrics are not offered).
`geometry3d.positions_cm` and IL-17 take Z from `z` when present, otherwise `depth * depth_height_cm`.
*IL-15* needs the water column (`CalibrationConfig.water_column`: `surface_z`, `floor_z`, finite, different,
either order): `depth = (z - surface_z) / (floor_z - surface_z)`, `depth_height_cm = |floor_z - surface_z|`,
values outside [0, 1] and non-finite z become NaN and are counted, never clipped; without it the
reason is "needs the water column (surface and floor z) on the Calibration page". *Outputs.* z is not
exported in the per-frame table (only through the metrics); with a water column the table carries the
depth columns; the run README has a "Native 3-D source" section. Pixel-frame outputs are unchanged
byte for byte: `water_column` is left out of the serialised manifest while None, so `project_hash`, the
cache key and `manifest.json` do not change, and the provenance `native_3d` key exists only for a native
session (golden values computed from fc5b2fc). IL-15's `depth_extent_source` is `water_column` there.
*The water column* is entered on the file's own axis; `apply_water_column` negates both values for a
session read with `flip`. *Not offered in a native project* (`availability.unavailable_reason`): IL-3,
IL-9, IL-10, IL-14 (pixel-sized defaults would silently change with `target_unit`) and every group metric
(one animal per file). *Recognition.* The `dlc_3d` entry of `readers/recognise.py` was narrowed: it names a
multi-animal DeepLabCut 3-D table (an extra `individuals` header row) or one without full x, y, z triples,
and never a table the reader takes.

**Rationale:** A wrong unit silently scales every speed, so the unit is a required option and the
calibration is set once, by the add, and only checked afterwards; a run that rewrote the project
would change its hash and its results behind the user's back. Converting on reading keeps one
unit in the whole pipeline and lets the existing "session" calibration (`length_unit = 1.0`)
carry it with no new path. Keeping z absolute (not a fraction) means the 3-D metrics need no tank
height; the water column is an explicit entry because estimating the surface from the data would hide
an error. Missing-as-all-zero keeps a real zero coordinate that a per-axis rule would erase.
*Limits.* One animal per file (so no group metric, GL-16 included, is offered); no mixing with
pixel sessions; the board unit must be confirmed by the user; no refraction correction; the water
column is entered, not estimated; no z column in the per-frame table; formats are read from synthetic
files only.

### D-044 · The 3-D review fixes: water column bounds z, depth flags, GL-16 keeps complete-case, right-handed plane

**Status:** accepted; implemented (PRs #147, #150, #152, #155-#161). It amends D-043 and D-041 in the
places named below; everything else in them stands.

**Decision:** *Native z is preprocessed like x and y* (`preprocess/z_axis.py`): bridged across tracking
intervals, gap-filled with the xy settings, smoothed with the xy window, and re-filled where xy was
jump-replaced. D-043's "z not smoothed, interpolated" is replaced; unsmoothed z had inflated the vertical
part of IL-16 and no setting could reduce it. *The water column bounds z* for IL-15, IL-16, IL-17 and
GL-16 (`geometry3d.vertical_cm`): a sample outside is NaN and the step touching it is dropped, never
clipped. This amends D-043's reading that z is absolute so outside frames keep their speed. The exported
`z_cm` stays the file's own coordinate, and the run README counts the samples left out. *z is exported:*
`z_cm` in the per-frame table (D-043 said it was not), and the wide CSV also writes the per-frame table when
it has vertical columns. *Fused depth provenance is flagged, not blanked:* `depth_interpolated` and
`depth_jump_replaced` come from the side view's own flags and are True only where the depth is a number;
the depth values are unchanged. IL-15's `frac_outside_extent` uses the side view's samples as denominator
(`depth_side_valid`). *GL-16 keeps its complete-case policy and discloses it:* GL-1 also skips frames with
a missing animal, so the earlier idea of matching GL-1's per-frame policy rested on a wrong premise; the
difference is only the extra frames lost to missing depth, reported as `frac_frames_used_3d`, with a warning
above a 5 % shortfall. *Geometry:* an upside-down side view is valid (`surface_row` and `floor_row` need only
differ); native sessions of one project must share a `vertical_axis` (`NATIVE_3D_AXIS_MISMATCH`); the
horizontal plane of a native file is right-handed (`z -> (x, y)`, `x -> (y, z)`, `y -> (z, x)`), which
mirrors IL-11's heading and turn-bias sign for `vertical_axis` x or y.

**Not changed, on purpose:** `VideoInfo.n_frames` stays the row count (the reader contract pins it, and the
Sessions screen is the only consumer); the water column stays in the preprocess cache key, because the cached
object already includes `apply_calibration_and_zones`. *Limits:* `flip` reverses the vertical axis only, which
also mirrors the view from above; one origin for the water column cannot be checked from the files; no
refraction or parallax correction.


### D-045 · IL-3 and IL-14 are plan-view metrics: gated to top-down and unset camera views

**Status:** accepted; implemented. It supersedes the sentence in D-036 that left IL-3 and IL-14 ungated.

**Decision:** `CentreDistance` (IL-3) and `WallDistanceThigmotaxis` (IL-14) declare
`valid_camera_views = {"top", "unknown"}`. On a project whose camera view is declared `side` they are greyed
on the Metrics screen, skipped with the view reason (which reaches the run README), and left out of the
presets. `unknown` stays in the set, so a project that never declared a view, which is every project created
before the setting existed, keeps both metrics with the same values. A fused session counts as top-view
whatever the project says (`Engine.camera_view_for_psess`), so fused and native 3-D sessions are unchanged;
a native project keeps its own pixel-frame reason for these metrics, which is checked first.

**Why:** the arena centre and the wall distance are defined on the plan view; on a side view the image's
vertical axis is depth, so the numbers were computed but meant nothing. D-036 held them back only to avoid
changing existing projects, and the `unknown` member of the set removes that cost.

**Not changed:** no metric value, exported file or `project_hash` for a project with an unset or top-down
view.


### D-046 · "Already in the project" is one rule, and a split folder is offered again as a whole-frame session

**Status:** accepted; implemented.

**Decision:** `core/session_identity.same_session_part(candidate, existing)` is the single test for whether
the project already holds a session. Same resolved folder, `existing.reader` empty or equal to the
candidate's, equal session-scope options (an arena), and equal `panel`. It is deliberately not symmetric: only
a legacy existing entry without a reader is a wildcard. `ProjectStore._is_duplicate` and the import dialog's
`ConfirmDraft` both call it. Before, the dialog compared folder and reader only, so a folder whose whole-frame
session had been split into `__top` and `__side` panels was reported "already in the project" on rescan and
could not be re-added, while the store would have accepted it.

**Why:** two copies of the rule had drifted. A panel is another part of the video, so it is another session.

### D-047 · Frame rate and size can be read from a chosen video, never silently

**Status:** accepted; implemented.

**Decision:** `readers/video_meta.probe_video(path)` returns `VideoProbe(fps, width_px, height_px, n_frames)` or None (never raises; None for missing `av`, an unopenable file, or non-positive fps/size). The import dialog's "Read from video…" button, enabled only when the reader has an `fps`, `width_px` or `height_px` option, calls `ConfirmDraft.prefill_from_video`, which sets those options with source "video" and never overwrites a "user"-sourced value. An unreadable video shows a warning and changes nothing.

**Why:** DeepLabCut and SLEAP files carry neither value, and asking people to type them invites the silent-fps errors fixed for the v5 reader. The probe is explicit and user-triggered, so nothing is guessed.

### D-048 · A reader the scan did not recognise can be tried again, with only its extension loosened

**Status:** accepted; implemented.

**Decision:** `ScanResult` keeps the walk (`index`, dropped by `release_index()` when the confirm dialog closes, never stored on a manifest). `SessionReader.discover_lenient(index, peek)` (default: nothing) reports files `discover` refused; `scan.lenient_scan(result, name)` returns them as one LOW-confidence group, and `ConfirmDraft.offer_reader(name)` makes it the first group, so `select_reader` can then name it. Only DeepLabCut (`.txt`, `.dat`, no extension) and SLEAP (`.analysis`, `.hdf`, `.dat`, no extension) implement it, and each still requires the full header or layout.

**Why:** a forced reader on files it cannot read only moves the error. Loosening the name and not the content means a wrong guess still fails with the reader's own coded error instead of producing a session of guesses.

### D-049 · The `movement` adapter is a function, not an exporter, and identity probability is never `confidence`

**Status:** accepted; implemented.

**Decision:** `interop/movement.to_movement_dataset(psess)` builds an `xarray.Dataset` from a `PreprocessedSession`; it is not registered as an exporter because an exporter payload carries metric results and no position array. `time` comes from `psess.timeline()` over `fps`, not `arange`, so tracking gaps survive. The tracker's identity probability is `identity_confidence`. `length_unit` in the attrs is the unit of `position` (`px`, or the native file's unit), and `px_per_cm` is NaN when not calibrated. `xarray` is an optional extra imported inside the function (`XARRAY_MISSING`).

**Why:** `movement` filters on `confidence` as pose certainty; putting identity certainty there would invite a filter on the wrong quantity.

### D-050 · G-H5: DeepLabCut `.h5` is decoded with h5py and a restricted unpickler, not PyTables

**Status:** accepted for the synthetic layout; **not yet checked against the real EPM file** (see Evidence).

**Decision:** option (a). DeepLabCut writes `df.to_hdf(path, key="df_with_missing", format="table")`. h5py reads the `table` compound dataset (`index` and one or more `values_block_N` arrays), and the column labels, which pandas stores as protocol-0 pickles in the group's `non_index_axes` and each dataset's `values_block_N_kind` attribute, are decoded by an unpickler that denies every global and caps each attribute's size. PyTables (`tables`) is not imported and not a dependency of the shipped reader. The scan never unpickles: it only sees that a top-level group holds a `table` dataset whose plain-text `pandas_type` attribute is `frame_table`.

**Evidence:** a table-format file written by pandas 2.x with PyTables 3.x under key `df_with_missing`, with three-level `(scorer, bodyparts, coords)` columns, was opened with plain h5py. The group's `pandas_type` is `b'frame_table'`; `table` is a `(R,)` compound of `index` (int64) and `values_block_0` (float64, `(C,)`); `non_index_axes` unpickles to `[(1, [(scorer, bodypart, coord), ...])]` and `values_block_0_kind` to the same list of tuples. Both pickles are protocol 0 and contain only lists, tuples, strings and integers, so an unpickler that refuses every global decodes them.

**Limit of the evidence:** the real sample (`DLC_single-mouse_EPM.predictions.h5`, 18485 x 24) could not be downloaded here (the host is not on this environment's network allowlist, HTTP 403), so its 18485 frames and 8 bodyparts are not re-verified. Until a run with the fixture passes, the reader is `synthetic_only`, and the real-sample tests skip when the file is absent. If the real file needs a global in its label pickle, the unpickler refuses it with `DLCH5_LABELS_REFUSED` instead of widening the allowlist silently; option (b) (an optional `hdf` extra with `tables`, behind the pickle-consent gate) is then the fallback.

### D-051 · The metadata sheet is stored only once chosen, so existing project hashes do not move

**Status:** accepted; implemented.

**Decision:** `MetadataSource.sheet` (default None, the first sheet) is left out of the serialised manifest while it is None, by a wrap `model_serializer`. The screen stores a sheet name only for a workbook with more than one sheet. `loader.load(path, sheet)`, `list_sheets` and `preview` share one sheet check, and `.xls` is refused outright.

**Why:** `project_hash` is a dump of the whole manifest, so a plain `sheet: null` field would change the hash (and the cache and run identity built on it) of every project that already has a metadata file.

### D-052 · IL-18, GL-18 and GL-19 reuse the 3-D helpers; GL-19 defaults to the nearest-neighbour source

**Status:** accepted; implemented.

**Decision:** IL-18 takes the vertical component of the 3-D velocity (`session.z_speed` for native files, otherwise `geometry3d.vertical_speed`), so it follows the session's kinematics estimator exactly as IL-17 does. GL-18 averages the distance over all animal pairs per frame using the same frame filter as GL-16 (a frame with any missing animal is skipped and counted); a single-animal session is NaN. GL-19 is the reciprocal of the mean 3-D distance, with `cohesion_source` of `nnd` (default, matching GL-6) or `iid`. GL-16, GL-18 and GL-19 share `_mean_body_length_cm` and `_frame_distances_3d`.

**Why:** one frame rule and one body-length rule keep the three group metrics comparable, and the NND default keeps GL-19 the direct 3-D analogue of GL-6.

### D-053 · Several animals in one Anipose file: a column prefix per animal, named by the user

**Status:** accepted (the user chose option (a)); implemented. Synthetic files only, like the rest of the reader.

**Decision:** the Anipose reader takes an `animals` option, a comma-separated list of column prefixes (`fishA,fishB`). A keypoint column belongs to the longest listed prefix it starts with (`<prefix>_<keypoint>_x|y|z`); the list order is the slot order and the labels are stored as `identities_labels`. Every animal must have the same keypoints and every keypoint column must belong to a listed animal, else `ANIPOSE_ANIMAL_COLUMNS`. The option left empty reads one animal, exactly as before. Group metrics are offered for a native project when every native session lists two or more animals (`manifest_native_several_animals`); for a run, the preprocessed session's animal count decides. Identity-switch correction reports the permutation it applied (`PPStepResult.permutation`) and the pipeline applies it to the native z, so z stays with its animal.

**Why:** the prefixes are not guessed because a single-animal file with `left_ear` and `right_ear` has the same shape as two animals with one keypoint each; guessing would turn a one-animal file into two. A project with one single-animal native file keeps the group metrics off, since a group metric on a one-animal session has nothing to compare.


### D-054 · Review fixes of 12 Nov 2026: what counts as a failed session, and a few rules behind the fixes

**Status:** accepted; implemented on `fatina-del-codice/software-appraisal-review-1734de` by an automated run, awaiting the maintainer's review.

**Decision:**
- *Exporters.* An unknown exporter name stops the run before any session runs (`UnknownExporterError`, `EXPORTER_UNKNOWN`). An exporter that raises does not stop the others; the session is then **failed** (`SessionRunResult.error`, `failed_exporters`), because its export is incomplete, but it keeps its summary row in `sessions.csv` and the files that were written.
- *Metrics and calibration.* A selected metric that raises, or a body-length calibration that cannot be applied, leaves the session **partially successful**: `error` stays empty, and the problem is listed in `SessionRunResult.issues`, a new last column `issues` of `sessions.csv`, a "Sessions with problems" section of `PROJECT_SUMMARY.md`, the session README and the Processing page. The calibration failure is stored as a `calibration_failed` step on the preprocessed session so it survives the preprocessing cache.
- *Session ids.* Two ids that name one folder on Windows (equal after NFC, trailing dots/spaces stripped and casefold), or the pooled folder name `all_sessions`, are refused by the manifest validator; `Engine.validate` repeats the check for a manifest built with `model_copy`, and `uniquify` compares by the same key. An existing project with such ids no longer opens until renamed by hand.
- *Zone shares.* Z-1 `time_pct`, Z-2 and Z-8 divide by the frames in which the animal is tracked, as METRICS_SPEC Z-1 says; no earlier decision recorded the all-frames denominator the code used.
- *Metadata dates.* A date column is parsed only when every value is ISO (YYYY-MM-DD); anything else keeps its text. Day-first or month-first is never guessed.

**Why:** the review found that each of these let a run look complete when it was not, or gave a number that disagreed with the spec. Failed versus partial follows whether the output on disk is incomplete (exporter) or complete except for named parts (metric, calibration).


### D-055 · Jump-detection and activity-threshold defaults kept; each export README states them

**Status:** accepted (the owner's decision after the 15 Nov 2026 review); implemented.

**Decision:** the defaults stay as they are: jump detection flags a step longer than mean + 10 SD of that animal's own frame-to-frame steps in the session (`preprocess.jump`, `sd_mult = 10`), and IL-4 and IL-7 call a frame active when its speed is above 0.1 times the mean speed of all animals in the session (`threshold_multiplier = 0.1`). Instead of a new default, every session README gets a "Threshold sensitivity" section. It states the rule each setting held in this run, read from the run's manifest (the method, `sd_mult` or percentile settings and replacement for jump detection; a fixed `threshold_px_s` or the multiplier, the registered default when unset, for IL-4 and IL-7), and IL-4's resulting threshold per session from its `threshold_px_s` column (IL-7 writes no such column). It says that the rules relative to the session's own data make the results depend on the setting, and how to check: change the setting on the Preprocessing screen or with the metric's ⚙ button and run again. It names `track2data sensitivity` and says plainly that the sweep varies only the smoothing window and `max_gap_frames`, not these thresholds, and does not run on 3-D projects. A payload whose manifest has no preprocessing settings and that computed neither IL-4 nor IL-7 gets no section.

**Why:** both cut-offs are relative to each session's own data, so a different default would only move the dependence, not remove it; the honest fix is to make the value visible next to the numbers it shaped. The sweep is pointed to with its real scope rather than as a check of these two thresholds, which it is not.


### D-056 · Edge cases of GL-4, GL-13, GL-15 and IL-11: notes in a `note` column, shared thresholds, sign left unchanged

**Status:** accepted; implemented. One open item: the IL-11 turn-bias sign has not been checked against a real clip (`docs/dev/IL11_SIGN_CHECK.md`).

**Decision:**
- **Channel.** There is no separate issues output for metrics, so a metric's notes go in a `note` column (already an identifier column, and the one the D-* diagnostics use). Every affected metric also reports `n_frames_used`. A note is empty when nothing needs saying.
- **Constants** live in `track2data/metrics/notes.py`: at least 5 usable frames, a note at 5% of frames, a line-like frame when `sqrt(λ2/λ1) < 0.01`, a reliable group size of 6, at least 10 headings, a mean heading only when Rayleigh p ≤ 0.05 and `r` ≥ 0.1, a 0.5 s turn window, an axis consistency of at least 0.1. The 5% note threshold for zero distances in GL-13 is our own choice, copied from the collinear-frame rule in GL-4.
- **GL-4:** visible animals only; fewer than 3 skip the frame; collinear counts as area 0; cm² columns when calibrated. **GL-13:** one frame set (≥ `k_max + 1` visible) for every k; `radius_cm`; `k_max` < 1 refused in project validation (`Engine._metric_setting_issues`, which checks every numeric override against the parameter's minimum). **GL-15:** median added, line-like frames dropped, group of at least 3, `axis_consistency`, orientation NaN below 0.1. **IL-11:** `min_speed_px_s` setting, NaN below 10 headings, turns against the previous valid heading within 0.5 s (0° and 180° ignored), `n_turns`, `n_headings`.
- **Rayleigh p** uses the closed form `exp(-4R²/((1+2n)+sqrt((1+2n)²-4R²)))` with `R = n·r`, clamped to [0, 1]. The earlier series from Zar left [0, 1] at large n.
- **IL-11 sign:** unchanged. The heading is `atan2(vy, vx)` in image coordinates (y down), so an increasing heading is clockwise on screen. The older docs said positive means left; that is only true with y up. No real clip was available, so a test pins the present behaviour and the docs state the convention.
- **Correlated metrics:** `track2data/metrics/correlated.py` lists the groups (size, shape, neighbour distance, order, speed, movement amount, turning, arena position, time in a zone, zone entries). `validation_issues` adds a note, and the metrics screen shows one, when two or more of a group are selected. It never blocks.

**Why:** these measures returned a number from too few frames or from degenerate geometry with no sign of it. A note next to the number, with the count of frames behind it, lets a user judge it. Changing a sign without a real clip would risk making a correct result wrong.

**Alternative considered:** a new issues file per run. Rejected for now because the `note` column reaches every export without a second schema.
