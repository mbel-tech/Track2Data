# Changelog

All notable changes to Track2Data are documented in this file.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/)
and this project adheres to [Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added

- **Export README: "Threshold sensitivity" section.** Each session README states the jump-detection rule this run used (for example "mean + 10 SD of that animal's own frame-to-frame steps") and the activity threshold of IL-4 and IL-7 (the multiplier, or a fixed `threshold_px_s`), with IL-4's resulting threshold for the session, all read from the run's own settings. It says that these rules are relative to each session's own data, so results depend on them, and how to check: change the setting and run again; `track2data sensitivity` sweeps smoothing and gap filling, not these thresholds. The defaults are unchanged and no exported number changes (decision D-055).

### Changed

- **Edge cases of GL-4, GL-13, GL-15 and IL-11 (decision D-056).** These metrics now say how much data a value rests on and refuse to report one from too little. Each gets `n_frames_used` (IL-11 also `n_headings` and `n_turns`) and a `note` column. GL-4, GL-13 and GL-15 return NaN with a note below 5 usable frames; GL-4 uses the visible animals, counts collinear frames as area 0 (note at 5% or more) and adds median and cm² columns; GL-13 averages every k over the same frames (at least `k_max + 1` visible), adds a cm distance column, `frac_zero_distance`, `radius_px_used` and a `radius_cm` setting, and a `k_max` below 1 is refused when the project is validated; GL-15 adds the median, drops frames whose animals lie on a line, needs 3 animals (a note says values are unreliable below 6) and adds `axis_consistency`, with the orientation NaN below 0.1. IL-11 gains a `min_speed_px_s` setting, is NaN below 10 headings, blanks `mean_heading_rad` unless Rayleigh p ≤ 0.05 and `r` ≥ 0.1, uses an exact, stable Rayleigh p (the old series could leave [0, 1] at large n), and compares each turn with the previous valid heading within 0.5 s, ignoring 0° and 180°. **Values change** for these four metrics; see *Reanalysing After a Metric Fix*. The turn-bias sign is unchanged and still to be checked against a real clip (`docs/dev/IL11_SIGN_CHECK.md`).
- **Warning for metrics that are not independent.** The metrics screen and `track2data validate` now note when you select two or more metrics that share variance by construction (for example GL-2, GL-4, GL-6 and GL-10, or IL-1, IL-2 and IL-4), and the docs list the groups. It never blocks a run.
- **Icons on buttons and menu actions.** Buttons and menu items now carry [Material Symbols](https://fonts.google.com/icons) icons (Rounded, weight 500, Apache-2.0; 47 static SVGs and the licence bundled in `app/resources/icons/material`). Icons take the button's text colour in both themes, greyed when disabled. The Next button keeps its arrow after the text; Run pipeline and play/pause use filled glyphs. Per-row Info, Configure, Reset and Play are icon-only with a tooltip and accessible name. The ad-hoc text glyphs (`←`, `→`, `⟶`, `▶`, `⏸`, `▴`, `▾`, `ⓘ`, `⚙`, `↺`, `◐`, `☀`, `◀`, `■`) are gone from buttons and menu actions.

### Fixed

- **Identity-switch correction relabels every per-animal array.** When the (opt-in) identity-switch correction swapped two animals, only their positions (and a native 3-D z) followed; the jump-replaced mask, the raw positions behind `was_interpolated` and the tracker's identity probabilities stayed on the old labels, so from the switch onward they described the other animal (in the per-frame table, the quality threshold and the diagnostics). They are now relabelled the same way. Sessions without a corrected switch are unchanged.
- **Z-1 `time_pct`, Z-2 and Z-8 are shares of the time an animal was tracked.** The share of time in a zone was divided by every frame of the session, so frames where the animal had no position counted as "not in any zone" and lowered it. As `docs/METRICS_SPEC.md` Z-1 specifies, untracked frames now leave the denominator too; Z-2 (area-corrected occupancy) and Z-8 (Jacobs' preference index) use the same share. An animal never tracked gets NaN. `time_s` is unchanged. **Changes exported numbers** for any session with missing positions.
- **GL-5 centroid speed no longer counts a tracking dropout as movement.** The group centroid is the mean of the animals present in each frame, so when one animal dropped out or came back the centroid jumped and that jump was counted as speed. A speed step is now taken only between consecutive frames with the same animals present. **Changes exported numbers** for sessions with missing animals.
- **Unexpected errors in the desktop app are shown.** An exception raised inside a button or menu action was printed to a console the windowed app does not have, so nothing happened on screen. It is now logged and shown in an error dialog with the details.
- **A session's recorded input hash is no longer overwritten on every project open.** Re-reading a session replaced the SHA-256 the project had recorded for its trajectory file with the hash of whatever was on disk, so a changed input went unnoticed. The hash is now filled only when empty; when the file has changed, the recorded hash is kept and a warning names the session.
- **Two sessions can no longer share an output folder.** A project whose session ids collide on Windows (same name in another case, or with trailing dots or spaces) or use the reserved name `all_sessions` is now refused when loaded, and blocked from running if built in code. Adding a second folder of the same name (`x/trial1`, `y/Trial1`) gives it a unique id (`Trial1__2`) instead of a duplicate, and `uniquify` compares names the way Windows does. A parallel run hands each worker its session by position rather than by looking the id up again.
- **IL-5 tortuosity is no longer below 1 for a track with a gap.** The path length skipped a missing stretch while the straight-line distance spanned it, so a gappy track could read below 1. A missing frame between an animal's first and last positions now gives NaN (missing frames before the first or after the last are ignored, as before). A track that ends where it started is capped at 1e6, as `docs/METRICS_SPEC.md` specifies, instead of reaching about 1e9. **Changes exported numbers** for animals with interior gaps or near-zero displacement.
- **DeepLabCut files with a wide header are read whole.** The CSV reader (and the `.h5` reader's check for a CSV twin) looked only at the first 64 KB, so a multi-animal file whose header ran past that was not recognised (or, depending on where the cut fell, lost the last animals). It now reads whole header lines up to the shared 8 MB header cap, as the Anipose and DeepLabCut 3-D readers do, and a header past the cap stops with `HEADER_TOO_LONG` instead of "not a prediction table".
- **`sessions.csv` reports identity-free sessions the way the metric gate treats them.** Its `is_identity_free` column read only the manifest's cached flag, which a CLI run never fills, so a session the tracker declared identity-free (and whose per-individual metrics were skipped) was listed as `False`. It now uses the same resolution as the gate: the user's override, else the session file's own declaration. The cross-session consistency check uses it too.
- **A failed body-length calibration is recorded.** When body-length calibration cannot be applied the session is still exported uncalibrated, but the failure is now logged with its exception, added to the session's preprocessing steps in the README, and listed in the `issues` column of `sessions.csv`, the "Sessions with problems" section of `PROJECT_SUMMARY.md` and the Processing page.
- **Cancelling a 3-D run while a pair is being read** stops the run instead of being reported as a fusion error for that pair.
- **Metadata join by pattern: a pattern that selects no column no longer matches every session to the first row.** A join pattern whose named groups name no metadata column, or that has no named groups, now matches nothing (the sessions are listed as unmatched). A named group that did not take part in the match is ignored instead of compared with the text "None".
- **Metadata dates are no longer guessed.** A date column (`trial_date`, `date`, `exp_date`) is parsed only when every value is an ISO date (YYYY-MM-DD, optionally with a time); otherwise it keeps the text as written. Before, `15/03/2024` became blank and `05/03/2024` was read month-first as 3 May. Whitespace is stripped from text cells only, so a column of TRUE/FALSE or a column mixing text and numbers no longer crashes the load or loses its numbers.
- **Metadata mapping no longer creates two columns of one name.** A column renamed (by an alias such as `condition`, or by a mapping rule) onto a canonical name the file already has is now left alone, with a warning, and the existing column is used.
- **idtracker.ai log: a long WARNING line no longer hangs the import.** The pattern that picks warnings out of `idtrackerai.log` backtracked catastrophically on a WARNING line padded with spaces and no `file.py:N` source (about a minute at 2 KB). It now runs in linear time; the warnings found are the same.
- **trx `.mat` files: a track whose `id` is 0 keeps the label 0.** It was relabelled with its position in the file.
- **A run no longer reports success when an exporter fails.** An unknown exporter name now stops the run before any session is processed (`track2data run -e <typo>` exits with an error naming the available exporters, and an unknown name in the project's export settings blocks the run). An exporter that raises no longer passes silently: the other exporters still write, then the session is marked failed with the exporter and its error in `SessionRunResult.error`/`failed_exporters`, the `error` column of `sessions.csv` (which keeps the session's other facts) and the "Sessions that failed" list of `PROJECT_SUMMARY.md`. `Engine.export()` and `run_session()` raise `UnknownExporterError` or `ExporterFailedError` instead of returning a short list.
- **A metric that fails is named in the export.** A selected metric that raised while computing was only logged. It is now listed with its error under "Metrics that failed" in the session README, in a new "Sessions with problems" section of `PROJECT_SUMMARY.md`, in the new last column `issues` of `sessions.csv`, in `SessionRunResult.failed_metrics`, and on the Processing page ("Done, 1 metric(s) failed"). The session's other metrics are exported as before. `Engine.compute_metrics()` takes an optional `failures` dict to collect them.
- **Calibration page: choosing Custom no longer saves 1 px per unit.** The pixels-per-unit box now starts as "not set", so the project stays blocked with "Enter a positive pixels-per-cm value" until a value is typed or measured. Opening another project also resets the pixels-per-unit box, the unit and the "I confirm" box from that project's settings, instead of keeping the previous project's values where they could be saved into the new one.
- **The packaged app ships every built-in exporter.** The CSV, Excel, Feather and README exporters were loaded by name in a loop that PyInstaller cannot follow, so a frozen build could start without them and export nothing. They are now imported statically, a test fails if a built-in exporter module is not, and the release smoke test runs the binary with `--self-check`, which exports a small payload through every built-in exporter.

## [0.4.0] — 2026-12-09

This is the release archived on Zenodo as 0.4.0. A GitHub release tagged `v1` (9 December 2026) was made by mistake from the same code before this version number was set; it is not a 1.0 release.

### Added

- **Several animals in one Anipose file.** List the animals' column prefixes in the new **Animal column prefixes** option (`--option animals=fishA,fishB`) and the file's `fishA_<keypoint>_x|y|z` and `fishB_...` columns become two animals of one session, in that order. Group metrics are then offered for the project when every native file holds several animals. Identity-switch correction now relabels a native file's vertical coordinate together with x and y. Files without the option read exactly as before (decision D-053).
- **Three more 3-D metrics.** IL-18 *Vertical Speed* (mean, median and maximum of |dz/dt| in cm/s, plus body lengths per second), GL-18 *3-D Inter-Individual Distance* (mean over all pairs, the 3-D counterpart of GL-2) and GL-19 *3-D Group Cohesion* (reciprocal of the 3-D nearest-neighbour or inter-individual distance, chosen by `cohesion_source`). They need a fused or native 3-D session and a depth scale, skip frames with a missing animal as GL-16 does, and are greyed out otherwise. The registry now holds 57 metrics (decision D-052).
- **Warning before a run when most animal slots are empty.** A multi-animal session in which at least half the (frame, animal) slots have no position, typically a Ctrax file with one slot per track fragment, now raises an advisory in `track2data validate`, the log and the run README, saying that group metrics skip any frame with a missing animal and pointing to the `top_n` option.
- **Metadata: Excel workbooks with several sheets.** The metadata screen loads `.xlsx` files (it only took CSV before) and, when the workbook has more than one sheet, shows a **Sheet** menu; the choice is saved with the project. Projects without a chosen sheet are unchanged, including their project hash. The old `.xls` format is refused with a message that says to save as `.xlsx` or CSV.
- **DeepLabCut `.h5` prediction files** are read (`deeplabcut_h5`). The numbers and the pickled column labels are decoded without PyTables, and the labels by an unpickler that refuses every global, so a crafted file cannot run code. A `.csv` and `.h5` pair of the same name is one session. The reader is marked synthetic-only until the real sample has been read in a run; the multi-animal `*_el.h5` tracklet files are refused with a remediation.
- **`movement` / xarray adapter.** `track2data.interop.movement.to_movement_dataset(psess)` returns a preprocessed session as an `xarray.Dataset` in the `movement` layout (`position` over time, individuals, keypoints, space), with true video time across tracking gaps, a `z` coordinate for native 3-D sessions, and the tracker's identity probability as a separate `identity_confidence` variable. Needs the new optional `xarray` extra.
- **Import: "Choose software…" when nothing was recognised.** The empty-state dialog lists the readers that can try again with looser rules, and `track2data add --reader NAME` does the same on its own. DeepLabCut accepts a prediction table saved as `.txt` or `.dat`, and SLEAP an analysis file without an `.h5` extension. The header must still match, a candidate still goes through the reader's own `read`, and it is offered at low confidence.
- **Import: "Read from video…"** fills the frame rate and frame size for readers that need them (DeepLabCut, SLEAP) from a video you choose (needs the optional `av` package). It never overwrites a value you typed, and an unreadable video changes nothing.
- **Zones: the video's first frame is the backdrop** when a session has no background image (and no panel). It is used only when the decoded frame is exactly the declared video size, so zones are never drawn in the wrong pixel space; `extract_frame_rgb` returns the frame with its decoded size.

### Changed

- **IL-3 and IL-14 are skipped on a declared side view.** The arena centre and the wall distance are plan-view quantities, so a project whose camera view is **Side view** now greys them out and skips them (decision D-045). A project that never set a view, or set Top-down, is unchanged, as are fused and native 3-D sessions.

### Fixed

- **A project hashes the same on Windows and elsewhere.** The project hash wrote folder paths with the platform's separators, so a project folder hashed differently on Windows (and two golden-hash tests failed there on every push to `main`). It now writes them with forward slashes. Hashes on Linux and macOS are unchanged; on Windows a project is re-hashed once, which refreshes its preprocessing cache.
- **idtracker.ai v5 sessions with no recorded frame rate can be given one.** The legacy v5 reader now takes an `fps` option (`--option fps=25`, or the Frame rate field on import), used only after `video_object.npy` and the session json have been tried. Without any of the three it still stops with `VIDEO_FPS_MISSING` rather than assuming 1 fps; the message now says how to supply it.
- **Rescanning a folder that was split into panels** offers the whole-frame session again instead of reporting it "already in the project". The import dialog and the project store now share one duplicate rule (decision D-046); a true duplicate is still left out.
- **idtracker.ai pickle reader could run code.** The allowlist for `list_of_blobs.pickle` admitted every class in any module whose name starts with `numpy`, including helpers that execute code. It is now an exact list of the array-reconstruction functions numpy pickles use.
- **Z-5 no longer invents an exit at a tracking-interval gap.** A stay in a zone that continued across two tracking intervals was reported as enter, exit, enter, with the exit on the separator row between them. Entry/exit counts, Z-6 and Z-9 were inflated for sessions tracked in separate intervals.
- **Cache key includes the identity-free override.** Changing a session's identity-free setting now invalidates its cached preprocessing instead of serving the old gap-bridging.
- **Binned exports.** The long table keeps `bin_index`, `bin_start_s` and `bin_end_s` as identifiers rather than melting them into measurements, and merging a binned metric after a whole-session one no longer drops its bin boundaries.
- **idtracker.ai v5 reader** raises `VIDEO_FPS_MISSING` when the frame rate is in neither `video_object.npy` nor the session json, instead of assuming 1 fps. A real 1 fps recording is no longer mistaken for "missing".
- **DeepLabCut multi-animal files with positional names** (`ind1`, `ind2`, ...) are declared identity-free, as SLEAP files already were, so per-individual metrics are skipped for them.
- **Calibration page** offers inches and keeps whatever unit label the project has instead of rewriting it to the first choice on Apply.
- **`track2data run --workers N`** now exists; the Processing page's headless command used it before the option did, and adds `--cache-dir` when a cache is in use.
- **Export page** asks before overwriting after each export, not only when the folder is first chosen; the default folder moves on to a fresh timestamp.
- **Metadata join** matches numeric session or key columns (trial numbers) against folder names.
- **Panels:** a panel that no animal is in is refused with a message instead of producing a session of zero animals.
- **Zones CSV** keeps each ROI's `+`/`-` sign, same-named polygons and the source resolution through save and load (older four-column files still load); `flip_orientation` keeps them too.
- **Removing a session** drops its located-video override, so a later session with the same name does not inherit it.

## [0.3.0] — 2026-10-13

This version was set in the code but never tagged or released.

### Added

- **Metric documentation for the 3-D fixes.** IL-15, IL-16 and IL-17 (METRICS_SPEC and the in-app text) now say that a native file's z is cleaned like x and y and bounded by the water column, and that IL-15 on a fused session counts the side view's own samples; `docs/dev/DECISIONS.md` gains D-044 recording the decisions of the 3-D review.
- **Wiki: 3-D known issues and what to diff after the 3-D fixes.** *Known issues* gains a 3-D section (one camera pair and no optics correction, flagged fused depth, GL-1 vs GL-16 frames, the shared native water column, `flip`), and *Reanalysing after a metric fix* lists the 3-D numbers that changed since v0.1.0.
- **User guide: the 3-D data path after the review fixes.** The guide describes the Fusion dialog's upside-down box and helper line, the depth provenance flags, `z_cm`, the water column's effect on IL-16/IL-17, the README count of samples outside it, and GL-16's `frac_frames_used_3d`; the PDF is rebuilt. The guide has no screenshot of the Fusion dialog or the native Calibration page, so none changed.
- **Clearer wording where the 3-D settings are made.** The Fusion dialog says under the shared horizontal axis and flip that they are used only to check that the two views agree and do not change the fused positions (the two never moved the fused data, but sat beside the surface and floor rows as if they did). The Calibration page's water-column help says one surface and floor apply to every session, so the files must share a vertical axis and an origin (the origin cannot be checked from the files), and that samples outside the column are left out of the vertical-position metrics and of the 3-D path length and speed. The run `README.md` of a native 3-D session with a water column gains a row, **Samples outside the water column**, with the count (0 when nothing is outside), so the exclusion is visible next to the numbers it affects.
- **Fusion accepts an upside-down side view.** `FusionSettings` required the water surface to be the smaller image row, so a side camera mounted upside down (or seen through a mirror) could not be set up, while the native water column accepted either order. Either order is now valid and only equal rows are refused; the depth counts from the surface row as entered, and the side view's horizontal scale no longer changes sign for an inverted pair. The Fusion dialog keeps its two lines upright and gains a **The side view is upside down** box that swaps which line is the surface and relabels the lines, the rows and the dialog's check message accordingly. Existing projects are unchanged.
- **GL-16 reports how many frames it used.** A new column `frac_frames_used_3d` is the share of the real frames the 3-D nearest-neighbour distance could use (all animals with X, Y and a depth). GL-1 and GL-16 both skip a frame when an animal is missing, but only GL-16 needs a depth, so missing depth leaves it on fewer, cleaner frames than GL-1 and biases it upward; a warning is logged when it uses more than 5 % fewer frames than GL-1, and the metric documentation says the two are not like-for-like. The policy and existing numbers are unchanged.
- **Fused 3-D projects: the depth says which values were reconstructed.** A fused session's `was_interpolated` and `jump_replaced` describe the top view only, so a depth that rests on a side-view position the pipeline gap-filled or replaced was exported as if measured. The fused session now carries the side view's own flags, `depth_interpolated` and `depth_jump_replaced`, and the per-frame table (long CSV, feather, Excel) writes them beside `depth_fraction` and `depth_cm`. A flag is True only where the depth is a number; it is False where the depth is missing, on separator rows, and (like the depth) cleared by the ID-quality threshold. The depth values themselves are unchanged. Time windows slice the flags with the depth.
- **Native 3-D files: the vertical coordinate is exported.** The per-frame table (`master_fish_by_frame` in the long CSV, feather and Excel exports) gains `z_cm`, the session's vertical coordinate in the project's length unit, whenever a native 3-D file is imported, with or without a water column; it is the same preprocessed value IL-16/IL-17 use, so IL-16 can be reproduced from `x_cm`, `y_cm` and `z_cm`. It is the file's own coordinate (source sign and origin), not a depth; `depth_fraction` and `depth_cm` still need the water column. NaN where the position is NaN, and masked by the ID-quality threshold like the other position columns. A metadata column named `z_cm` is ignored with a warning, as for `depth_cm`. 2-D and fused exports are unchanged. **The wide CSV export** also writes `master_fish_by_frame.csv` (byte-identical to the long export's) when the per-frame table has `z_cm` or `depth_*`, so a wide-format 3-D run no longer loses its vertical data; a 2-D wide export still writes only `trial_summary_wide.csv`. IL-15 on a native file with no water column now reports `depth_extent_source = none:no_water_column` instead of `none:not_derived`.
- **Native 3-D files: Anipose and DeepLabCut 3-D.** Two new readers (`anipose` for `pose-3d` CSV, `deeplabcut_3d` for the triangulated tables; both built from the published layouts and tested on synthetic files only, so labelled *synthetic only*) give sessions with an absolute z in the project's length unit. `fps` and `unit` (mm, cm, m, in) are required options and never guessed (Anipose proposes `mm`, DeepLabCut 3-D proposes nothing); `target_unit` (default `cm`), `keypoint`, `likelihood_cutoff` (Anipose only), `vertical_axis` (`x`, `y`, `z`; default `z`), `flip` and `keep_skeleton` are optional. Units are converted when the file is read. IL-16 and IL-17 run on them with no water column; the 2-D metrics measure on the horizontal plane. **IL-15** runs once you give the **water column** (Surface z and Floor z on the Calibration screen); positions outside it have no depth and are counted in `frac_outside_extent`, never clipped. A native 3-D project is a 2-D project (leave Analysis type on 2D) with no Views or Fusion step; adding the first file sets Session calibration, the unit label and its confirmation, and later files must use the same target unit (`NATIVE_3D_UNIT_MISMATCH`); native and pixel sessions cannot share a project (`NATIVE_3D_MIXED`); other calibration modes are blocked (`NATIVE_3D_NEEDS_SESSION_CALIBRATION`). Not offered for native files (greyed out with a reason): every group metric, GL-16 included (a file holds one animal), and IL-3, IL-9, IL-10 and IL-14 (pixel-sized defaults that would change with the project unit). The water column is entered on the file's own vertical axis; each session's flip is applied for you. Limits: one animal per file, no z column in the per-frame table, no zones or background image, no refraction correction, a multi-animal DeepLabCut 3-D table (or one without full x, y, z triples) is still named by the scan as one it cannot read yet. The run `README.md` gains a **Native 3-D source** section. See the user guide and decision D-043.
- **3-D metrics (fused 3-D projects).** Three new metrics next to the 2-D ones, which are unchanged: **IL-16 3-D Distance Travelled** (`path_length_3d_cm`, `path_length_3d_bl`, `n_valid_steps`), **IL-17 3-D Speed** (`mean_speed_3d_cm_s`, `median_speed_3d_cm_s`, `max_speed_3d_cm_s`, `mean_speed_3d_bl_s`) and **GL-16 3-D Nearest-Neighbour Distance** (`mean_nnd_3d_cm`, `median_nnd_3d_cm`, `mean_nnd_3d_bl`, `n_skipped_frames_3d`). Positions are in cm: x and y from the top view divided by its scale, depth fraction times the tank height from the fusion settings. IL-16 and IL-17 need identities, GL-16 does not; all three compute per time bin like their 2-D counterparts. They need the top view's cm scale (scalar or session calibration): in a 2-D project they are greyed out ("needs a fused 3-D session"), under body-length calibration they are greyed out ("needs a cm scale for the top view (use scalar or session calibration)"), and a unit whose top view has no scale is skipped at run time ("needs a cm scale for the top view"), with the reason in the run README. Track2Data does not estimate the scale from the fusion. IL-17 uses the project's kinematics estimator for the vertical speed, and its horizontal part is IL-2's speed. A step, frame or speed needs a valid x, y and depth, otherwise the value is NaN, never 0. Not included: vertical speed as its own metric, 3-D inter-individual distance and cohesion. The Metrics screen presets (for example *All metrics*) no longer tick any row that is greyed out for the project (also, for instance, identity-needing metrics when every session is identity-free). `codebook.csv` lists the whole registry, so it gains rows for the three metrics in 2-D runs too; no other 2-D output changes. `track2data list-metrics` shows "fused 3-D + cm scale" for them.
- **Run a 3-D project.** A 3-D project now runs: every top/side pair with fusion settings that fuses without error becomes one run unit (id `<top>+<side>`, output folder `<run>/<top>+<side>/`), and each unit goes through the usual pipeline as a fused session. Sessions in no fusable pair, and pairs that fail to fuse, are left out with their reason: the Processing screen lists them, the run writes them to `skipped.csv` and to a "Skipped sessions" section of `PROJECT_SUMMARY.md` (both only when something was skipped), and `track2data run` prints them. A 3-D project with no fusable pair refuses to run ("no pair is ready to fuse: ..." or "Pair and fuse a top and a side session first"); one bad pair among good ones does not stop the run. Vertical position (IL-15) reads the fused depth, with `depth_extent_source` = `fusion`, and is available for a fused session whatever the project's camera view is; `frac_outside_extent` counts the side positions that fell outside the water column. Where the fused frames jump (a frame one of the views lacks), the fused track keeps a break, as a 2-D session tracked in separate intervals does, so path length and every other metric that steps from frame to frame never bridges the gap. A unit carries the TOP session's metadata (session-level columns such as `group_id`, `treatment` or `sex`), and per-animal metadata matches the fused fish by the top session's label or index. The per-frame tables (CSV long, Feather, Excel) gain `depth_fraction` and `depth_cm` for fused sessions; `sessions.csv`, each unit's README ("3-D fusion") and `manifest.json` (`run_metadata.fusion`) record how the pair was fused, including the SHA-256 of the side trajectory file. `PROJECT_SUMMARY.md` counts "Units processed (fused pairs)", and the pooled `all_sessions/manifest.json` records each unit's fusion. `track2data validate` and Validate check only the sessions that run: the consistency report reads the top session of each pair with fusion settings, and session calibration checks both sessions of such pairs. Serial and parallel runs give identical files. Processing, Preview and Export are blocked only while no pair has fusion settings; Processing shows what will run and what is skipped, and Preview shows the top-view tracks of a fused unit. `track2data validate` lists unfusable pairs as notes. 2-D projects are unchanged. Still missing: 3-D speed, path length and neighbour distance (sub-project B2); zones are one set applied to the top view; `sensitivity` refuses 3-D projects. New `Engine.run_units`, `RunPlan`, `RunUnit` and `Engine.validation_issues`.
- **Fusion of top and side views (3-D projects).** The Views page gains a **Fusion** section for the selected pair with a status line and **Set up fusion…**. The dialog shows the side view with two draggable lines for the water surface and the tank floor, fields for both rows, the tank height (default 20 cm), the shared horizontal axis (top-view x or y) with Flip, and the frame offset (hidden and fixed at 0 for "One video, two panels"), a live summary (shared frames, fused fish, positions outside the water column, agreement) and **Suggest offset**, which scans ±5 s around 0 (about 3 s on a 1-hour, 5-fish recording; needs a calibrated top view, otherwise it is disabled with a hint). The fusion keeps the fish matched in the pair on the frames both views have and adds a depth (0 = surface, 1 = floor; positions outside the column become empty and are counted). The cameras are assumed to be at right angles; the two views' horizontal positions are compared in cm and a warning shows when they disagree by more than 10% of the top-view range (needs a calibrated top view). Frame rates must match. New `FusionSettings` on each pair (`ViewPair.fusion`), `PreprocessedSession.depth`, `Engine.fuse_pair`, `fuse_all` and `suggest_offset`. The Views status warns "Fusion setup needed for …" and never blocks. A fused pair is what a 3-D run is made of (see "Run a 3-D project" above).
- **Note on provenance hashes:** `project_hash` now includes each session's (empty) `panel` field, so the provenance hash of an existing project changes once after this update. Results are not affected.
- **Panels: one video, two views (3-D projects, "One video, two panels" layout).** A session can now have a *panel*, the rectangle of the video it covers (`SessionRef.panel`; projects without it load unchanged). Reading a session with a panel keeps the animals that have at least 50% of their positions inside it, sets positions outside to NaN and reports coordinates relative to the panel (its top-left is (0, 0), the video size becomes the panel size), so previews, runs and the CLI all see the panel. The same folder with a different panel is a different session, and the panel is part of the preprocessing cache key. The Views page gains a **Panels** section (that layout only) with **Split into panels…** (one tracker run on the whole frame becomes `<id>__top` and `<id>__side` plus a hand-made pair), **Set panel…** (two tracker runs on one video, each limited to one panel) and **Clear panel**. The panel editor has the presets Left | Right and Top | Bottom with a split slider, exact x, y, width and height fields, a preview over the tracker's background image (or the first video frame, or the tracks), and a per-fish table that flags fish under 90% inside as *low* and under 50% as *left out*. Changing or clearing a panel resets the fish map of the pair that holds the session. The zones backdrop, calibration and preview show the cropped panel. Zones are still one set per project, and per-view pixel-scale calibration is not part of this change.
- **ID correspondence between views (3-D projects).** A new **Views** page (page 10, under the Sessions row of the sidebar, reached by Next/Back between Sessions and Calibration; 3-D projects only) records which session is the top view and which the side view, pairs them by two session-name patterns with a `key` group (with an ⓘ help and a live "catches N sessions" line) or by hand, and maps each top-view fish to a side-view fish: by a "Same IDs" tick, or in a table with two highlighted track plots. The project file gains `SessionRef.view_role`, `view_pairs` and `mode.pairing`; `mode.id_map` is gone (projects that contain it still load). The fish map is what counts: a pair is matched when its map is not empty. **Pair by pattern** keeps the pairs it made earlier that the patterns still produce, with their matching, removes the ones they no longer produce, and skips pairs you made or changed by hand (ticking Same IDs or changing a fish makes a pair yours). In 3-D projects the Sessions row of the sidebar shows the worse of the Sessions and Views statuses, with the Views message in its tooltip. It never blocks Next.
- **Session calibration works beyond idtracker.ai.** The Calibration screen describes the mode per tracker, with an ⓘ note linking to each tracker's documentation, and disables it when no session can supply a scale. DeepLabCut, SLEAP and Ctrax raw files take an optional **Scale (pixels per cm)** import option.
- **`trx.mat` reader (Ctrax / FlyTracker / JAABA).** Built from the documented layout, unverified against a real sample. `pxpermm` becomes the session scale.
- **Average or median of several idtracker.ai length calibrations.** The average (idtracker.ai's own `length_unit`) stays the default.
- **Wiki and guide:** the user guide, Before You Record, Glossary, Compatibility, Known Issues and Formats pages describe the per-tracker scale and the readers that exist today.
- **`all_sessions/` output folder.** A run with two or more successful sessions now also writes `all_sessions/` at the
  run root: `metrics_long.csv`, `trial_activity_summary.csv`, `group_dynamics_summary.csv` and
  `master_fish_by_frame.csv` with every session's rows stacked (`session_id` identifies the source), plus a pooled
  `manifest.json` and `README.md`. A single-session run is unchanged. The example analysis scripts and wiki recipes skip this folder when they search a
  run for `metrics_long.csv`, so they do not count rows twice.
- **A project can now be marked 2D or 3D.** The Project screen has an "Analysis type" choice. 3D asks how the
  recording was made: one video with the top and side views in two panels, or two separate videos. The choice is saved
  in the project file (`mode`; older projects load as 2D) and is locked once the project has a session: remove all
  sessions to change it. A 3-D project runs its fused pairs (see "Run a 3-D project" above); until a pair has fusion
  settings, Processing, Preview and Export are blocked with "Pair and fuse a top and a side session first", and the
  `sensitivity` command refuses 3-D projects. Calibration, Zones and Metrics show a banner saying they apply to the
  top-view tracks of each fused pair. 2D projects behave exactly as before. The project fingerprint (`project_hash`, printed in the
  run README and log) of existing projects changes once, because the new `mode` setting is part of it.

### Changed

- **Sessions screen: a session tracked in separate intervals shows its real length.** The Frames column and the detail panel read "400 of 600" (rows tracked of video frames up to the end of the last interval), and the minutes in the detail panel and the summary line use the real elapsed time rather than the row count, which understated a file with gaps (a file with frames 0-199 and 400-599 showed 13 s instead of 20 s). Sessions without gaps look as before; the reader contract (`video.n_frames` is the row count) is unchanged.
- **Calibration screen: native 3-D sessions are no longer described as having a pixel scale.** The per-session readiness list said "calibrated (1 px per unit)" and the note under Session calibration asked for a "Scale (pixels per cm)" import option that native readers do not have. A project with only native 3-D files now shows "<id> — in cm (converted when read)" (with the project unit) and a note that native files are already in physical units. Mixed lists and idtracker.ai projects keep their text.
- **Clearer native 3-D wording on the command line.** `track2data validate` and `run` name the project setting (`calibration.water_column`) instead of the Calibration page when IL-15 waits for the water column; the Metrics screen and the run `README.md` keep their text. `track2data list-metrics` ends with a line saying that availability also depends on the project (3-D data, cm scale, pixel frame, number of animals) and pointing to `validate`, and, above that line, lists what a native 3-D project rules out (IL-3, IL-9, IL-10, IL-14, IL-15 until the water column is given, and every group metric) with the same reasons as the Metrics screen. `track2data add --yes` prints a `check:` line for every required option the reader proposed rather than you gave (for example `unit=mm` for Anipose). `docs/METRICS_SPEC.md` gains an Availability note on IL-3, IL-9, IL-10, IL-14 and the group metrics for native 3-D projects.

### Fixed

- **Native 3-D readers: clearer refusals and scan warnings.** A hand-edited Anipose file with a duplicate keypoint column (for example two `a_x` columns) used to be read from the first of them; it is now refused with `ANIPOSE_DUPLICATE_COLUMN` (DeepLabCut 3-D already refused such files), and the scan lists "duplicate column <name>: the file will be refused when read" on the file's session. A file whose header is longer than 8 MB is still not detected, but reading it directly now raises `HEADER_TOO_LONG` instead of "not an Anipose / DeepLabCut 3-D table". `NATIVE_3D_MIXED` calls a folder that no native reader recognised "not a native 3-D file (no native reader recognised it)" instead of "pixel-tracked". No metric value changes.

- **IL-17 3-D speed: bin-edge values now match the whole-session estimate.** The vertical speed was estimated inside each time bin, so the first and last frames of a bin used the estimator's edge behaviour instead of the whole-session value (IL-2's speed is computed once and sliced). It is now computed once on the whole session's Z with the project's kinematics settings and cut into the bins with the session. Only IL-17 values in binned runs change (at the bin edges); unbinned IL-17 and every other metric are unchanged.
- **GL-1 and GL-16 no longer count the gap marker between tracking intervals as a skipped frame.** A session tracked in separate intervals keeps one NaN separator row at each unfilled gap; it is not a frame, but `n_skipped_frames` (GL-1) and `n_skipped_frames_3d` (GL-16) counted it as one skipped frame per gap (and, for one animal, counted it among the frames). They now count only real frames: frames with at least one animal missing (GL-1) or missing X, Y or Z (GL-16), and for a one-animal session the number of real frames. **Only sessions with at least one unfilled gap are affected** (each count falls by the number of gaps); a session without tracking intervals, or whose gaps were all filled, is unchanged, and no mean or median changes.
- **GL-16 `mean_nnd_3d_bl` now follows GL-1's body-length rule.** GL-1 divides by the mean of the animals' body lengths (animals with no length are ignored) and gives NaN unless that mean is positive. GL-16 used to drop every animal whose own length was zero, negative or infinite before averaging. It now averages the raw lengths like GL-1: a zero length counts in the mean (lengths 10, 0, 20 px give a ratio from a mean of 10, not 15), a negative length counts and the ratio is valid when the mean is still positive, and an infinite length gives a ratio of 0.0, as in GL-1 (also when no other length is finite). **Only a session with a zero, negative or infinite body length for some animal changes**; positive and missing (NaN) lengths give exactly the same values as before.
- **Native 3-D files read with `vertical_axis = y` no longer have a mirrored horizontal plane.** The two axes that are not vertical were taken in file order, which for `y` gives `(x, z)`, the mirror image of the right-handed `(z, x)`. Distances, speeds and every magnitude were unaffected, but any signed quantity was reflected: **IL-11's `mean_heading_rad` (θ became π/2 − θ) and the sign of `left_right_turn_bias`** for such files. The plane is now taken in cyclic order after the vertical axis (`z`: x, y; `x`: y, z; `y`: z, x), so it is right-handed seen from above whichever axis is vertical. `vertical_axis = z` (the default) and `x` are unchanged; **only files read with `y` change**, and only those two signed values. `flip` still reverses the vertical axis alone, which also mirrors the view from above; that is a documented limit, not changed here.
- **Native 3-D projects refuse files on different vertical axes.** The project has one water column, entered on "the file's own vertical axis", but `vertical_axis` was only recorded in provenance, so two files read with different axes shared a surface and floor that meant different things for each. The import rule that already refuses mixed units now also refuses a file whose `vertical_axis` differs from the project's (`NATIVE_3D_AXIS_MISMATCH`, naming both axes and the fix), whether it comes in with the same batch, was already in the project, or is a session just read. A missing option counts as `z`, the default; `flip` may still differ because it is compensated per session. The rule runs whenever a session is read, as the unit rule does, so an existing project whose files already disagree is refused with the same message until they are re-added on one axis. The origin of the axis cannot be checked from the files, so the water column still assumes one shared origin.
- **Native 3-D files: the water column now bounds every 3-D metric.** It already excluded out-of-column samples from IL-15's depth statistics, but IL-16, IL-17 and GL-16 read the raw z, so a mis-triangulated or out-of-tank sample (a reflection, a fish out of the water) stayed in the path length and speed. One helper, `vertical_cm`, now gives the vertical coordinate to all of them: a sample outside the water column is NaN there, so a step or frame that needs it is dropped (nothing is clipped). The exported `z_cm` column stays the file's own coordinate. **IL-16, IL-17 and GL-16 change for native 3-D projects that set a water column and have samples outside it**; without a column, or with every sample inside, they are unchanged. The Calibration page says so.
- **IL-15 on fused 3-D projects: `frac_outside_extent` no longer grows with top-view gaps.** The share was counted over samples that also had a depth, which needs the top view as well, so a fish the top view lost for half the video reported twice the true share of side-view samples outside the water column (0.20 against 0.10 in the review's probe), and the warning blamed the fusion settings. The fused session now records where the side view had a position (`depth_side_valid`) and the share is over those samples. A side sample with a y but no x now gives a depth (x is only used for the view-agreement check). Native 3-D files are unchanged.
- **Native 3-D files: the vertical axis is now preprocessed like the horizontal plane.** `z` was laid out and then left raw, so a smoothed x/y was combined with an unsmoothed z in IL-16 and IL-17 and no setting could reduce the vertical share of the 3-D path. It now goes through the same steps and settings as x/y: blanked where a jump was replaced, bridged across tracking intervals, gap-filled (same `max_gap_frames`, same limits) and smoothed (same method, window and polyorder). On a synthetic helix with 2 mm noise (true 3-D path 251.5 cm, true vertical path 15.96 cm) the vertical contribution to IL-16 was 129.14 cm at every smoothing setting; it is now 60.09 cm at window 5 (default) and 16.49 cm at window 41, and IL-16 is 275.78 cm and 252.06 cm (was 307.66 and 294.20). **Native 3-D IL-16 and `max_speed_3d_cm_s` will be lower than before on noisy files**; the sensitivity sweep now varies the vertical half too. Cached preprocessing is rebuilt once (cache schema 7); `project_hash` is unchanged.
- **idtracker.ai bare exports.** A CSV bundle written without a time column (idtracker.ai omits it when the frame rate is unknown) no longer crashes with a bare `ValueError`: the column count decides whether a leading time column is present, for `trajectories.csv` and `id_probabilities.csv` alike. `id_probabilities` that do not match the trajectories (frames or animals) are now refused with `IDT_SHAPE_MISMATCH` instead of passing silently. The idtracker.ai reader gains optional `fps`, `width_px` and `height_px` options for exports that record no video size or frame rate; they fill gaps only, behind the trajectory file and `session.json`. A folder whose only trajectory format is a pickle and has no consent now fails with `IDT_PICKLE_REFUSED` (was `IDT_FORMAT_AMBIGUOUS`). `track2data add --option fps=... --option width_px=... --option height_px=...` now works for idtracker.ai (the reader's detection carried no options, so the CLI and the confirm dialog rejected them). New `track2data add --allow-pickle` records consent for pickled trajectories on the project. `track2data validate` now also opens each session and reports what a run would fail on (missing video size or frame rate, pickle without consent), even when no metric is selected. A bare export that lacks the frame rate and the video size now gets one error naming every missing field (also from `validate`), and `scan` explains a loose idtracker.ai export outside a `trajectories/` folder. The run README gains a **Units** note (why `*_cm` columns are empty under body-length calibration), lists the reader options the user supplied, and lists identity slots that are more than 90% missing; `IDT_VERSION_UNKNOWN` is information for 4.x files. The README also gains a **Columns with no values** section that lists every metric column that is entirely NaN with the reason (for example the fragment diagnostics D-7 to D-9, D-13 and D-14 need `list_of_fragments.json`, which a bare export lacks). A pickle refused for lack of consent now also says that pickled files usually record no video size, so the size options can be given in the same step.
- **The test run no longer crashes at exit, and runs about three times faster.** After every test had passed, the Qt
  tests intermittently ended with "QObject: shared QObject was deleted directly" and a segfault (exit 139), which
  failed CI on a green run. The cause was in the application, not the tests: PySide keeps a `lambda` or
  `functools.partial` slot in a table the garbage collector cannot see, so a slot that captured `self` and was
  connected to a signal of one of the screen's own widgets made the screen (and, through the main window, the whole
  window, its store and its screens) uncollectable. Those objects were then destroyed at interpreter shutdown, after the
  QApplication. Every such slot (about thirty, across the main window, the screens and the dialogs), a `QAction` handler, two stored callbacks (`AutoCommit`, the save guard) and the
  task runner's cleanup callback now hold their owner weakly (`ui/widgets/weak_slot.py`). Leaked UI objects after
  the UI tests fell from 1056 to the one `ThemeManager` singleton plus background-task plumbing. In the app itself
  this also means a closed window, a replaced screen or a finished dialog is actually freed.

## [0.2.1] — 2026-10-09

v0.2.0 was tagged, but its packaged Linux and macOS apps could not start, so no binaries were ever
published for it. Everything in 0.2.0 is in this release; use 0.2.1 for the installers.

### Fixed

- **The packaged Linux and macOS apps crashed on start.** The PyInstaller spec bundled
  no data files, so the frozen app could not find its theme stylesheets (`app/resources/track2data-light.qss`) and
  failed with `FileNotFoundError` before showing a window; the bundled fonts and icons would have been skipped too.
  The Windows build was missing the same files. The spec now ships `app/resources`. Found by the release workflow's smoke test on the v0.2.0 tag, which is why
  v0.2.0 has no binaries. Running from source was not affected.
- **The release workflow no longer fails when the release already exists.** Publishing a release from the
  GitHub web page to create the tag leaves a release behind, and `gh release create` then failed after every
  build had passed, so no binaries were attached. The publish step now uploads to the existing release
  (keeping its notes) and creates one only when there is none.

## [0.2.0] — 2026-10-09

### Added

- **Teal Field interface refresh.** Light and dark themes (system default, remembered), a
  painted stage sidebar with live summaries, a footer bar in place of the toolbar, a run-log
  drawer, toasts, and a restyle of all nine screens. New with it: a command palette (Ctrl+K), a
  Sessions detail pane and tracked-coverage column, Calibration mode cards, a Processing setup
  check with a segmented workers control, a Preview quality grid (traffic-light cells and a plain
  "why this needs a look" card per session), editable saved zones (drag the white handles, delete),
  a metrics preset pill with per-tab counts, and an export receipt dialog. Atkinson Hyperlegible
  and IBM Plex Mono load from `app/resources/fonts/` when present.
- **Side-view depth: a camera-view setting and IL-15 vertical position.** The Calibration
  screen has a new *Camera view* setting (Not set / Top-down / Side view), saved with the
  project. It defaults to Not set, so existing projects behave exactly as before. Declaring a
  side view switches on IL-15, which reports each animal's depth as a fraction of the water
  column (0 = surface, 1 = floor), the mean distance below the surface in cm when calibrated,
  the spread, and the share of frames that fell outside the column. The column is the vertical
  span of the main zones, so draw a main zone from the waterline to the floor on the Zones
  screen. With no main zone the values are empty and `depth_extent_source` says why; the video
  frame is never used instead. Frames outside the column are dropped and counted, not clipped.
  A metric the camera view rules out is greyed on the Metrics screen with the fix in its tooltip,
  skipped with a stated reason in the run's README, and a side view with no water column gets a
  warning on the Zones stage. The per-session README and `manifest.json` record the view and the
  water column used, and `list-metrics` has a VIEW column. Adding the setting changes
  `project_hash` once for every project, as any new manifest field does.
- **Ctrax raw `.mat` input** ("Save Tracks as Matlab File"). One session per file; the frame
  rate comes from the file's timestamps (an average over the whole span) and the frame size is
  asked for, because Ctrax measures y from the bottom and the height is needed to put it back in
  image coordinates. Ctrax track ids are fragments, not animals: every id is a slot, the session
  is identity-free by construction, and an optional `top_n` keeps only the longest tracks.
  Checked against the real 12,033-frame sample. `trx.mat` is not claimed (a different format).
  The scan can now list the variables of a classic MATLAB file from its headers.
- **SLEAP analysis HDF5 input** (File > Export Analysis HDF5). One session per file; frame rate
  and frame size are asked for (the file records neither); one real skeleton node stands for the
  animal and the whole skeleton, its edges and the point scores are stored beside it. The layout is
  checked, not guessed: a file whose occupancy, node names or track names disagree with `tracks`
  is refused with a clear error. Tracks with no names (or SLEAP's synthetic `track_0...`) are
  positional, so the session is identity-free by construction. Checked against the two real
  sample files. The scan can now take a read-only look at an HDF5 file's top level.
- **DeepLabCut CSV input** (also Lightning Pose and EKS tables). The scan recognises prediction
  tables, offers the keypoints and animals found, and asks for the frame rate and frame size the
  file does not record (never defaulted). One real keypoint stands for the animal (the one you
  name, else the best covered after a 0.6 likelihood cutoff), the whole skeleton is stored beside
  it, `single` and positional `ind1...` animals are handled, and a likelihood column that is all
  zero (EKS) is ignored rather than erasing the recording. Checked against the real two-mice and
  EKS sample files. `.h5` and SLEAP follow.
- **Shared building blocks for pose readers** (`track2data/readers/assemble.py`), the groundwork for
  DeepLabCut and SLEAP input. `Session.keypoints` (new, default `None`) keeps a pose tracker's
  whole skeleton (float32, names, edges, likelihood, and which keypoint was used and why) beside
  the one position per animal that metrics use; no metric reads it, so no number changes. The
  export's README and `manifest.json` now say which keypoint stood for the animal, how it was
  chosen, the likelihood cutoff and its coverage. The preprocessed-session cache schema is bumped
  to 2, so older cache entries are rebuilt once.
- **Formats we can name but not read are now named.** A scan recognises SLEAP `.slp`
  projects, `trx.mat`, FlyTracker `-track.mat`, DANNCE `save_data_AVG.mat`, Multi-Worm Tracker
  `.blobs`, AnimalTA detailed files, DeepLabCut 3-D tables and FicTrac logs, and says what to do
  instead (for `.slp`: export Analysis HDF5), in the confirm dialog, `track2data scan` and
  `scan --json` (`recognised`), instead of "nothing recognised". Matched only by what the format
  fixes (a name, suffix, folder or header row); nothing is added.
- **GUI driver verbs `scan`, `confirm` and `shot-dialog`** drive the scan, the confirm dialog and
  Add as a user would, and a guard makes every file picker answer "cancelled" instead of blocking.
- **Wiki: the pages between an export and a result.** Five new pages in
  `docs/wiki/`, written for the step the repository documentation did not
  cover — what to do with the numbers once they exist. *Analysis Recipes*
  works four designs (open-field thigmotaxis, shoaling cohesion, activity and
  freezing, within-session habituation) from `metrics_long.csv` to a fitted
  model, naming the metrics to select and the columns they produce.
  *Statistics and Pseudoreplication* states the unit of replication for each
  metric family — notably that every GL-\* metric is one value per session, so
  a tank of eight fish is one observation — plus bounded-ratio models, count
  offsets, circular headings and a reporting checklist. *Glossary* maps every
  term to the column that carries it. *Known Issues* is the dated list of what
  is currently wrong or in flux, which a tagged release cannot hold.
  *Reanalysing After a Metric Fix* answers the question the pre-1.0 warning
  raises: whether a dataset exported weeks ago is still current, via
  `manifest.json`, the changelog and a diff of the long tables.

  The wiki is now published from `docs/wiki/` by `.github/workflows/wiki.yml`
  rather than copied by hand, which had already drifted in three of six pages
  within a day. `scripts/check_wiki.py` — in the test gate via
  `tests/test_docs/test_wiki.py` — resolves every `[[wiki link]]`, checks every
  repository link points at a file and heading that exist, rejects relative
  links (they do not resolve from a wiki page) and fails on a page orphaned
  from `_Sidebar.md`. A `_Footer.md` now carries the licence and the
  version-scope caveat on every page, and `README.md` links the wiki at last:
  wiki pages are excluded from code search and from search-engine crawling, so
  an unlinked wiki is unreachable.
- **Wiki: install, recording, compatibility and citation pages.** Four more
  pages in `docs/wiki/`, covering what a user needs before and around a run.
  *Install and First Run* walks the unsigned-binary dialogs on each OS, the
  checksum verification that makes them safe to accept, what the app writes and
  where (`.t2d_cache` beside the project file, nothing outside the output
  directory), and how to uninstall. *Before You Record* is the pre-experiment
  checklist for the decisions that cannot be fixed afterwards: frame rate, a
  scale object in frame or body lengths accepted as the unit, identities,
  session-folder naming as `session_id`, and a metadata CSV template in both
  per-session and per-animal shapes with the Validator-label-versus-position
  trap spelled out. *Compatibility* is one table for idtracker.ai 6.x, legacy
  v5 and unsupported v4, the formats a scan names but cannot read, the pickle
  gate, the three OS install routes and the Python versions under CI.
  *Citing Track2Data* gives the idtracker.ai and software BibTeX, states that
  there is no release DOI yet and to cite the `app_version` / `project_hash`
  from `manifest.json` instead, and points at `METRIC_REFERENCES.csv` and the
  export's own `codebook.csv` for the per-metric citations a behavioural
  reviewer expects.
- **`scripts/validate_blob_diagnostics.py`** — run it on a directory of real
  `session_*` folders to settle what the synthetic tests cannot: how far the
  blob-derived body length sits from the session-wide value (issue #72), how
  fully fragment `identity`/`certainty` are populated and how D-14 moves with
  its certainty cut, and whether `identity_corrected_solving_jumps` exists and
  fires in real blob pickles (D-15). Writes a per-session CSV and a Markdown
  summary; the blob part needs `--allow-pickle`.
- **Calibration-click spread in session mode.** The Validator's
  length-calibration clicks behind `length_unit` now yield a relative SD that
  session mode records (`PreprocessedSession.px_per_cm_rel_sd`), writes to
  `sessions.csv` (`length_calibration_n`, `length_calibration_rel_sd`, appended
  after the existing columns) and warns about above 5%, in pre-flight and in
  the run log, even for a one-session project. `None` means "no estimate"
  (fewer than two clicks), never zero error.
- **Locate Video… on the Sessions screen.** A Video column shows Found / Not
  found / Located, and a button points the selected session at its video file
  when the path idtracker.ai recorded does not exist on this machine. The
  choice is stored in the project (`ProjectManifest.video_overrides`) and
  applied on every import.
- **Batch-comparability warnings.** `Engine.consistency_warnings()` now also
  flags sessions whose idtracker.ai segmentation parameters differ (body
  length and area are defined by them) or whose `resolution_reduction` /
  `id_image_size` differ (identity matching across sessions needs them equal).
  The run README records `last_validated`, `data_policy` and the spread of the
  Validator's length-calibration clicks.
- **D-12 `fragment_quality_scores`** exposes `fragment_connectivity` and
  `silhouette_score` as a selectable diagnostic.
- **D-13..D-16 diagnostics.** D-13 per-identity fragment certainty
  (frame-weighted); D-14 certain-fragment frame fraction (0.5 certainty cut,
  a Track2Data threshold, plus `identity_is_fixed`); D-15 tracker correction
  census, read from the blob layer and only when `blob_diagnostics` is set and
  pickle loading is allowed (NaN otherwise, never 0); D-16 preprocessing
  distortion index (RMS displacement, share of altered frames, path-length
  ratio).
- **`CalibrationConfig.body_length_source = "blobs"`** (opt-in, default
  `"session"`) derives per-identity body length from `list_of_blobs.pickle`.
  Needs `security.allow_pickle_trajectories`; changes `*_cm` values, so it is
  not the default.
- **Reader diagnostic codes:** `IDT_VIDEO_PATH_UNREACHABLE`,
  `IDT_VERSION_UNKNOWN`, `IDT_PARTIAL_SESSION`, `IDT_BODY_LENGTH_UNRELIABLE`
  and `IDT_RESOURCE_FORK_IGNORED` are now logged. `Engine.set_video_path()`
  stores a located video in `ProjectManifest.video_overrides`.
- `tiny_real_h5` and `tiny_real_calibrated` test fixtures; `tiny_real`
  now ships a dict `identities_groups`.
- `scripts/extract_bboxes.py` prints a deprecation warning when run.

- **Readers can declare options and be read by name.** The first step towards
  importing output from trackers other than idtracker.ai. A reader can now
  declare the options its files do not record (frame rate, frame size, which
  keypoint stands for the animal) as `parameters`, and say whether it was tested
  against real tracker output (`verification`). `read_session` takes
  `reader=` and `options=`, so a confirmed choice can be replayed instead of
  re-detected. A required option that is missing is a coded error
  (`READER_OPTION_MISSING`), never a default: a made-up frame rate would
  silently corrupt every speed metric.

  All of it is additive. A reader written against the original one-argument
  `read(folder)` keeps working, because a keyword is passed only to a reader that
  declares it. Session ids now come from one helper (`track2data.core.ids`), and
  `SessionRef` rejects ids that could escape the output directory; every id that
  loaded before still loads. The design and rollout plan are in
  `docs/tracker-formats/`.

- **A session remembers which reader read it, and the export says so.** A project
  entry now records the reader chosen for it (by detection or by the user) and
  that reader's options, and every later use replays the choice instead of
  detecting again. A session whose reader is not installed fails with
  `READER_NOT_AVAILABLE`; it is never read by a different reader, which could
  turn the same files into different numbers. Projects saved before this still
  load and write byte-identical per-session CSVs; only the project hash changes,
  once. One thing is newly visible: an idtracker.ai v5 project on the default
  body-length calibration now gets a note that its sessions carry no body
  length. That calibration was already being skipped without a word, so nothing
  about the numbers changes, only that they are now told.

  For a session from any tracker other than idtracker.ai, the per-session
  `README.md` and `manifest.json` carry a "Source software provenance" section:
  the software and reader, whether the reader was tested against real tracker
  output, whether it was detected or chosen, its options, and the name of the
  file it read. The idtracker.ai section is unchanged. Two cautions are shown
  before a run (`validate`, the GUI) and in `PROJECT_SUMMARY.md`, and never block
  it: a reader written from documentation and never checked against real output,
  and body-length calibration chosen for sessions that carry no body length
  (they are exported in pixels only). `Engine.scan` looks at a folder and reports
  which software wrote it.

  The same steps are available headlessly. `track2data list-readers` shows what can be
  read and what each reader must be told; `track2data scan ROOT` says which software wrote
  a folder, with the evidence; `track2data add PROJECT ROOT` shows the suggestion, lets
  you amend it (`--reader`, `--option fps=30`, `--exclude`, `--rename`), and adds the
  sessions only after you confirm. `python -m track2data` runs the same CLI from the
  code on the current path.

  The session cache and the GUI's session probe use the saved reader too. The
  same folder read with a different frame rate is a different cached session
  (the cache key now includes the reader and its options), a reopened project
  re-probes each session with the reader it was added with, and a session
  renamed between runs keeps its own id when its result comes from the cache.

- **`track2data sensitivity` — recompute metrics across a grid of
  preprocessing settings.** The strongest methodological objection this class
  of tool attracts is that the preprocessing choices, not the animals, drive
  the result. It is a fair objection, and nothing in a normal export answered
  it. This does: re-run a session across a grid of smoothing windows and
  `max_gap_frames`, and report per column how far the value moved.

  The headline is a **coefficient of variation** (SD / |mean|), which is
  unitless and so comparable between a path length in cm and a bounded
  fraction. Computed per individual and then averaged, not pooled — pooling
  would mix genuine between-animal variation into a number meant to measure
  parameter sensitivity alone. No "is this robust?" verdict is printed:
  where that line sits depends on the effect size being claimed, which the
  tool cannot know.

  On the shipped example it reports IL-7's freezing-bout count moving 6.7%
  across the grid while IL-1's path length moves 1.2% — which is exactly the
  kind of thing worth knowing before publishing either.

- **A documentation site** at <https://mbel-tech.github.io/Track2Data/>,
  built with `mkdocs-material` and published by a GitHub Pages workflow.
  7,000+ lines of markdown existed in this repo with nothing rendering them.
  The site is *assembled* from those files rather than duplicating them — a
  second hand-maintained copy would go stale, which is the failure mode this
  project has hit repeatedly.

  The one generated page is the **metric catalogue**: all 45 metrics with
  formula, per-column units, assumptions, warnings and DOI, built from the
  registry so it cannot drift from the code. `mkdocs build --strict` runs in
  CI, so a broken internal link fails there rather than shipping a 404 to
  someone following a citation.

- **`docs/INTEROPERABILITY.md`** — where Track2Data sits between the trackers
  and the statistics, why it deliberately does neither, and a documented
  mapping onto the `movement` package's xarray layout with a working snippet.
  Documented before implementing, per the audit, and it surfaces two things
  that do *not* map cleanly: `movement`'s `confidence` is a pose estimator's
  positional confidence while idtracker.ai's `id_probabilities` is identity
  confidence — the position can be exact while the identity is a coin flip —
  and zones and calibration have no home in a pose schema at all.

- **A runnable example** (`examples/`). A complete two-minute, four-fish
  project — `cd examples && track2data run example.t2d.json -o out` — so a
  new user can see the shape of the output before pointing the tool at their
  own data.

  The session is deliberately **simulated behaviour, not random noise**: two
  fish hug the wall and two use the centre, with freezing bouts and short
  tracking dropouts, so the exported metrics differ between individuals in a
  way a reader can interpret. Random positions would exercise the code while
  teaching nothing, since every metric would land on its null value. A test
  asserts the thigmotaxis split actually shows up in Z-1.

  It ships as an inert **CSV bundle, not a pickled `.npy`**. Committing a
  pickle would hand out an execution vector as a "try this" example — and
  Track2Data would refuse to open it without an opt-in, so the walkthrough's
  first command would fail. `make_example_session.py` regenerates it, and a
  test checks it still reproduces the committed bytes.

  With starter analysis scripts for R (`lme4`/`glmmTMB`) and Python
  (`statsmodels`) that both read `metrics_long.csv`, join the codebook for
  units and D-11 for data quality, refuse to pool sessions that disagree on
  frame rate, and explain the four traps specific to this data:
  pseudo-replication across animals in one tank, unequal tracking durations,
  ratios of small counts, and preprocessing choices being analysis choices.

- **Analytic-truth tests** (`tests/test_metrics/test_analytic_truth.py`).
  R-parity shows this pipeline agrees with a reference R pipeline; it cannot
  show either is right, since two implementations of the same misreading
  agree perfectly. These compute metrics from trajectories whose true value
  is derivable on paper: a straight track of known step length (IL-1, IL-2),
  a fixed lattice (GL-1, exactly), a square wave in and out of a zone (Z-1,
  exactly 10 s), a closed circle (IL-1 circumference) and a half circle
  (IL-5 tortuosity = π/2). Frame-rate scaling is pinned as an exact factor
  of two, which is the arithmetic behind the mixed-frame-rate warning.

  This is the acceptance criterion for the PP-3 rewrite. One test makes the
  reason explicit: an identity swap leaves GL-1 *completely unchanged* while
  destroying IL-1, so a group-level check would notice nothing.

- **`CITATION.cff`, PyPI publishing, and a release checklist.** GitHub's
  "Cite this repository" button now works, and it cites idtracker.ai
  alongside this tool — a paper citing Track2Data without the tracker
  misattributes the part of the pipeline that did the hard work, so a test
  pins that reference. `tests/test_version_consistency.py` also pins the
  version, which otherwise goes stale and makes every citation name a
  release that did not produce the results being cited.

  `release.yml` gains a `pypi` job publishing the engine wheel via **trusted
  publishing** (OIDC — no API token stored anywhere), with `twine check`
  first, because a PyPI version can never be re-uploaded. The desktop
  binaries serve someone clicking through a wizard; a wheel serves the
  headless and HPC cases a binary cannot.

  Both Zenodo and PyPI need a **one-time manual setup** that cannot live in
  a workflow file. `docs/dev/RELEASING.md` is the checklist for each,
  including which of Zenodo's two DOIs goes where.

  `pyproject.toml` gains the author, keywords, classifiers and project URLs
  a PyPI page needs.

- **`SECURITY.md` and `.github/dependabot.yml`.** For a project that ships
  desktop binaries built from PyPI wheels, dependency updates are a real
  supply-chain control rather than paperwork: a vulnerable transitive
  dependency reaches users as a signed-looking executable rather than as
  something they chose to install. Dependabot is grouped and monthly, because
  an update stream nobody reads trains the maintainer to merge without
  looking. `SECURITY.md` covers private reporting, scope, and — at length —
  how to handle a session folder someone else sent you.

- **Property-based invariants for every preprocessing step**
  (`tests/test_preprocess/test_preprocess_invariants.py`). `hypothesis` was a
  declared dev dependency with zero uses anywhere; it now pins the promises
  each step makes: no step mutates its input, `gap_fill` never introduces a
  NaN or fills a gap longer than `max_gap_frames`, `jump_detect` never fills
  a gap it did not create (the generalised form of a real regression),
  smoothing never changes which frames have a position, and
  `identity_switch` only ever permutes — it never alters a coordinate.

  The generator draws gaps as explicit runs rather than an independent coin
  flip per frame. That matters: with per-cell flips only 2 examples in 200
  contained a gap long enough to exercise `max_gap_frames`, and none
  contained an animal that was never detected, so the headline property was
  passing vacuously.

- **`track2data/py.typed`, and mypy in CI.** Ruff's `ANN` rules have required
  annotations throughout the engine since early on, but nothing verified they
  were *correct*, and PEP 561 meant a downstream type checker ignored all of
  them anyway for want of a marker file. Both are fixed: the marker ships in
  the wheel, and `mypy` runs as part of the required `CI passed` gate.

  Getting there fixed 87 real type errors, which fell into five patterns:
  `Metric`'s class attributes were declared as instance variables, making all
  45 concrete metrics' assignments errors (they are `ClassVar` now, which is
  what they always were); `Metric.compute` declared its parameter as `object`
  and every subclass narrowed it, an unsound override 36 times over (it is
  `Any`, with the reason written down: D-1..D-10 take a `Session` and
  everything else a `PreprocessedSession`, and that split is real);
  `_effective_cfg` took a bare `type`; the reader contract did not carry
  `allow_pickle`; and `idtrackerai_v5._find_trajectory` returned `str` where a
  `Literal` was required.

  `warn_unused_ignores` then found **8 stale `# type: ignore` comments** — the
  accumulation the audit flagged — all now removed.


- **Input provenance: the manifest's central claim is now checkable.**
  `SessionRef.sha256` was always `""`, so "these bytes produced these
  numbers" — the whole point of the manifest for a tool whose deliverable
  ends up in a figure — could not be verified by anyone.

  The reader now records which trajectory file it actually read
  (`Session.trajectory_source`); it has to, because `_load_payload` falls
  back through the formats present in a folder, so the file that was read
  is not always the highest-ranked one and cannot be re-derived afterwards.
  Every run hashes that file and records the digest and filename in
  `sessions.csv`. The GUI fills `SessionRef.sha256` on import, which also
  makes `ProjectManifest.project_hash()` cover the inputs rather than only
  the parameters.

  That in turn gives a **staleness check**: when a session folder's
  trajectory file no longer matches the hash the project recorded, the run
  says so loudly. Silently re-exporting a source folder used to change what
  a "reproduced" run meant, with nothing anywhere to notice.

  Never fatal — an input that cannot be hashed costs provenance, not
  results.

- **D-11 Metric Input Provenance, and a `was_jump_replaced` per-frame
  column.** No summary metric said how much of its input was real. A
  session with 92 % coverage and one with 41 % produced indistinguishable
  `path_length_px` rows; D-1 was the only handle, and it measures the
  tracker's raw output rather than what the metrics consumed.

  D-11 reports, per individual: `n_frames_used` (frames non-NaN *after*
  preprocessing — a metric cannot be affected by a frame it never saw),
  plus `frac_interpolated`, `frac_jump_replaced` and `frac_measured`.
  Keyed on `(session_id, individual_id)`, the same key the exporters merge
  summary metrics on, so any metric row can be joined to the quality of the
  data behind it.

  Separately, `master_fish_by_frame.csv` gains `was_jump_replaced`. This is
  **new information, not a split of `was_interpolated`**, which was already
  gap-fill-only by design: a jump-replaced position started life as a real
  measurement that `jump_detect` judged implausible, and was previously
  visible only as an aggregate count in `PreprocessReport`. The mask is
  captured mid-pipeline, since smoothing moves every position afterwards
  and "differs from the input" stops isolating the step once it runs.

- **Cross-session consistency reporting, and a `sessions.csv` in every
  export.** Nothing previously guarded against pooling sessions that are
  not interchangeable. `fps` alone reaches the numbers in four places —
  `compute_kinematics` scales speed and acceleration by it, `JumpCfg`
  thresholds are per *frame*, `SmoothCfg.window` is a frame count (5 frames
  is 167 ms at 30 fps and 83 ms at 60 fps), and path length is a sum over
  inter-frame steps — so a project pooling 30 fps and 60 fps sessions, a
  normal consequence of a camera change mid-study, produced systematically
  different metric values per group with nothing in the export to say so.

  New `track2data.core.session_consistency` reports every way a project's
  sessions disagree: frame rate, group size, video resolution, calibration
  mode, and calibration availability. Each warning names the affected
  sessions and the consequence, not just the discrepancy.

  Surfaced in three places: `Engine.consistency_warnings()` for
  programmatic use, the GUI's Validate action and the CLI's `validate`
  command, and every run's output.

  **These warn, they do not block.** A mixed-frame-rate design is
  legitimate when the analyst knows and can model it; the failure being
  prevented is not knowing. `Engine.validate()` keeps returning only
  blocking issues.

- **Two project-level files at the root of every run's output directory.**
  `sessions.csv` — one row per session with `fps`, `n_frames`,
  `duration_s`, `n_animals`, video resolution, calibration mode,
  `length_unit`, the `px_per_cm` actually used, and identity-free state, so
  a downstream analyst can filter or build a covariate directly. Sessions
  that failed keep a row carrying their id and error, because a silently
  shorter table reads as a smaller study.

  `PROJECT_SUMMARY.md` — the human-readable counterpart, leading with
  anything that makes the sessions non-poolable. Named `PROJECT_SUMMARY.md`
  rather than `README.md` so it cannot be confused with the per-session
  README the `readme` exporter writes into each session folder.

  Both are built from summaries the run already collected, so they cost no
  additional session reads, and neither can fail a run: a bookkeeping file
  that cannot be written is logged, not raised.

- **idtracker.ai v4 preparation:** folders that look like v4 output now fail with a specific
  `V4_NOT_SUPPORTED` message instead of the generic "no reader" one; `scripts/inspect_idtrackerai_output.py`
  describes any idtracker.ai folder (pickles are only opened with `--allow-pickle`);
  `docs/IDTRACKERAI_V4_SAMPLES.md` lists what to send. The v4 reader itself is still not implemented.
- **Signing readiness (no certificates needed):** `packaging/check_signing_readiness.py`
  classifies each platform as sign / skip / partial from the secret names present, and
  `release.yml` now uses it, so a half-configured platform (e.g. a macOS certificate
  without its notarisation password) fails the job at once instead of mid-signing;
  `packaging/verify_release.py` checks a download against `SHA256SUMS.txt` (and the
  AppImage GPG signature); `docs/RELEASE_CHECKLIST.md` lists the steps and known risks;
  CI now runs `actionlint` over the workflows.
- **`scripts/benchmark_parallel.py`** times `Engine.run` for several worker counts
  and cache modes on synthetic (or real) sessions, with per-stage and per-metric
  breakdowns and per-configuration peak memory; `docs/BENCHMARKING.md` explains it
  and records one local data point (4 sessions of 20,000 frames x 10 animals:
  71.2 s sequential, 22.0 s with 4 workers on 4 cores). A manual-only workflow
  runs it on a hosted runner. Not run on real long sessions yet.

- **Per-animal metadata.** A metadata CSV with one row per animal (map its
  animal column to *Individual ID*) now gives each animal its own values, matched
  by validator label or 0-based position. Further columns (weight, sex, ...) are
  carried via *Also include these columns*. Values constant across a session also
  reach group tables; per-animal values never do. Identity-free sessions get none,
  unmatched animals and keys are reported on the Metadata screen and logged once.
  Supersedes D-010. The Metadata screen also stopped resetting `join_keys` and
  `join_regex` whenever a mapping was edited.

- **Timepoint binning.** Setting *Time bins* on the Metrics screen
  (`MetricSelection.timepoint_minutes`, previously stored but ignored) computes
  each metric per bin of true video time and adds `bin_index`, `bin_start_s`,
  `bin_end_s` (and `bin_index` in `master_fish_by_frame`). Data-derived values
  (activity threshold, fitted bout criterion) are resolved once on the whole
  session so bins are comparable; whole-track metrics (IL-5, IL-9) and the
  diagnostics stay whole-session. New `Metric.window_safe` and
  `Metric.resolve_for_windows`.

- **User guide with screenshots** as one document, `docs/guide/USER_GUIDE.md`
  (one chapter per screen, output file reference, troubleshooting), also
  published as `docs/guide/Track2Data_User_Guide.pdf` (author and copyright:
  Martina Bellio, 2026; rebuild with `scripts/build_user_guide.py`).
  Screenshots come from the real app via `scripts/generate_guide_screenshots.py`;
  `tests/test_docs/test_guide.py` fails if a section, link or image goes missing.
  **Help ▸ Open user guide** opens it.

- **Calibration "Measure on frame"** (Custom mode): click both ends of an
  object of known length on a session frame, enter its real length, and the
  pixels-per-unit scale is filled in. Body Length mode now shows the median
  and range of the sessions' body lengths instead of a generic sentence.
- **Export screen shows R and Python code** to load the files just written
  (feather, CSV or Excel), with a Copy button.

- **Trajectory viewer** (Preview ▸ Trajectories). Load a session (reusing the
  project cache) and scrub or play its tracked paths with per-animal
  trails, raw vs processed overlays (to see what gap filling, jump removal
  and smoothing changed), saved zones and an occupancy heatmap. Previously
  no screen drew a single trajectory.

- **Metadata screen** offers every canonical field (Trial, Group, Timepoint
  as well as the original four), auto-matches column aliases ("date",
  "condition", "tank", …), shows "N of M sessions matched" with the
  unmatched session names, and repopulates after reopening a project.
  Individual ID is shown disabled: the join is per session (D-010).
- **Metrics screen** gained a search box (name or ID), presets (standard
  locomotor, thigmotaxis & space use, social dynamics, all), a
  "Selected n / 34" counter, and a note that diagnostics always run.

- **Zone canvas is usable.** Selected vertices are joined by edges and
  shaded once they form a polygon; saved zones are shown shaded with their
  names; the wheel zooms, middle-drag pans and Fit resets; Ctrl+Z / Undo
  point removes the last vertex; Rectangle and Circle tools create a zone by
  dragging; custom vertices can be dragged. A polygon is still finished with
  Save Zone (the old right-click-to-finish handling never existed here).

- **Wizard sidebar shows stage status and Next is gated.** Each stage gets
  ✓ / ⚠ / ✗ / ○ with a tooltip explaining it (`ui/store/stage_status.py`);
  Next stays disabled, with a reason, while Project, Sessions or Metrics are
  empty or Calibration is invalid. Creating or opening a project now moves
  on to Sessions. `WizardSidebar.mark_complete` was never called before.

- **`Engine.run(n_workers=N)` now runs sessions in parallel** (spawned
  processes; workers rebuild the Engine from the serialised manifest and
  stream progress events back over a queue). The Processing screen has a
  Workers control (default 1). On the four-session test fixture the pool
  is slower than sequential because process start-up dominates, so use it
  for long sessions.
- **Cancel now takes effect inside a session.** `Engine.run(cancel_check=...)`
  is polled between sessions, preprocessing steps and metrics; the GUI's
  Cancel button passes it (previously it was only noticed at stage
  boundaries, so a long session ran to completion).

- **Preprocessed-session cache is now wired in.** `Engine(manifest,
  cache_dir=...)` stores each session's `PreprocessedSession` and reuses it
  when the session files (path, size, mtime) and the preprocessing,
  calibration and zone settings are unchanged, so previewing and then
  exporting no longer re-imports and re-preprocesses every session. The GUI
  uses `<project>/.t2d_cache`; the CLI opts in with `track2data run
  --cache-dir`. `CacheStore` gained pickled object entries; corrupt entries
  are treated as misses.

- **Opt-in data-derived bout/visit/dwell thresholds (Sibly et al. 1990
  log-survivorship bout-criterion interval).** New module
  `track2data/metrics/bouts.py` fits a two-segment ("broken-stick") line
  to the log-survivorship curve of a session's own pooled run-length
  distribution and takes the segments' crossover as the threshold
  separating short, spurious runs (tracking flicker, brief pauses) from
  genuine ones. Wired to a new per-metric `derive_bout_criterion`
  switch on **IL-7** (`min_bout_frames`), **Z-3** (`min_visit_frames`)
  and **Z-4**/**Z-5** (`min_dwell_frames`, inherited by **Z-6**/**Z-9**),
  exposed as a checkbox in the ⚙ config dialog on the Metrics screen.

  **The switch defaults to off, so no existing project's numbers
  change.** Turning it on is a deliberate, per-metric choice, because it
  moves results substantially. Measured on a synthetic 6-minute,
  4-animal fixture built for this feature (the embargoed real
  idtracker.ai corpus was not available in this environment — these are
  not corpus numbers, but they show the actual magnitude, not just the
  direction): IL-7 freezing-bout counts fell 6–28% per animal (e.g. 18
  bouts → 13) as the fitted threshold (28 frames) absorbed brief speed
  dips the fixed default of 5 had counted as freezing; Z-3 zone-visit
  counts fell 90–94% per animal (e.g. 204 → 12), because the fixed
  default of 1 frame counts every single-frame boundary flicker as a
  distinct visit while the fitted threshold (29 frames) does not; Z-9's
  mean dwell time rose correspondingly (e.g. 0.20 s → 1.83 s).

  Every affected metric now emits two extra columns —
  `min_bout_frames_used`/`min_visit_frames_used`/`min_dwell_frames_used`
  and `bout_criterion_effective` (`fixed`, `log_survivorship`, or
  `fixed_fallback` when the switch was on but the fit did not
  converge) — so the threshold actually applied, and any fallback, is
  visible in the exported data rather than only in the docs. The switch
  takes precedence over an explicit threshold in
  `MetricSelection.config` -- ticking it means "let the data decide",
  which a typed number would contradict -- but preserves that value
  rather than clearing it, so unticking restores it. The ⚙ dialog greys
  the threshold row out while the switch is on, so a control the metric
  will not read does not look editable.
- **`MetricParameter.disabled_by`**, which greys out a config row whose
  value another (boolean) parameter overrides -- so the ⚙ dialog cannot
  offer an editable control the metric will ignore.
- **`MetricParameter.auto_label`**, so a parameter left unset can say
  what that actually means. The generic "Auto (data-driven)" is right
  for IL-4's `threshold_px_s` but would be wrong for a threshold whose
  unset behaviour depends on another parameter, so IL-7's
  `min_bout_frames` shows "Default (5, or fitted)" instead.
- **11 new metrics from the 2026-08 reference audit's proposals**,
  taking the catalogue from 33 to 44: **IL-9** Home-Base Occupancy,
  **IL-10** Roaming Entropy, **IL-11** Circular Statistics of Heading,
  **IL-14** Wall-Distance Thigmotaxis, **GL-11** Order-State
  Classification (polarised/milling/swarm), **GL-13** Topological k-NN
  Counts, **GL-15** Group Elongation/Anisotropy, **Z-7** Zone Transition
  Matrix & Sequence Entropy, **Z-8** Zone Preference Index (Jacobs' D),
  **Z-9** Zone Dwell-Time Distribution, and **D-10** Physical-
  Plausibility Violation Rate -- the only diagnostic independent of
  idtracker.ai's own self-report, screening `Session.raw_xy` directly
  for implausible steps and single-frame "teleport" jumps. Nine other
  proposals were deliberately not built; see `docs/dev/ROADMAP.md`'s
  "Reserved metric IDs" table for which, and why.
- **`track2data/metrics/references.py`**, a canonical bibliography of
  ~35 verified works. Metrics now cite a shared `Reference` object
  (`MetricDocumentation.primary_reference` / `.supporting_references`)
  rather than retyping citation strings, so two metrics citing the same
  paper are byte-identical by construction. `docs/references.bib` is
  generated from it alongside `docs/METRIC_REFERENCES.csv` (which
  gained a `supporting_references` column) by
  `scripts/generate_metric_references.py`, and both are pinned by
  `tests/test_metric_references_consistency.py`.
- **New "session" calibration mode** (`CalibrationConfig.mode = "session"`).
  Uses each session's own `length_unit` -- idtracker.ai's px-to-real-unit
  ratio from the validator's Length Calibration tool -- so different
  sessions in the same project can have their own calibration, instead of
  one project-wide scalar value. The Calibration screen now shows three
  modes (Body length / Custom / Session calibration) with a unit picker,
  a required "I confirm" checkbox, and a per-session readiness list so a
  session missing `length_unit` is visible before running.
  `Engine.validate()` blocks the run and names every session missing it
  rather than letting each one fail individually mid-pipeline.
- **`IDT_LENGTH_UNIT_INVALID` warning** is now logged when a session's
  `length_unit` is a genuinely corrupt value (non-numeric, non-finite, or
  a non-positive number other than idtracker.ai's own `-1` "never
  calibrated" sentinel) -- distinguishing "never calibrated" from
  "corrupt value", both of which previously normalised to `None`
  identically and silently.
- **Per-metric configuration is now wired end to end.**
  `Metric.compute(session, cfg)` has accepted a config dict since it was
  written, and six built-in metrics read one, but nothing in the
  pipeline ever passed one -- every `cfg`-reading branch in every metric
  was dead code. `MetricSelection.config` (keyed `metric_id ->
  {param_name: value}`) now feeds `Engine.compute_metrics()`, layered as
  metric defaults, then the user's saved overrides, then this session's
  own derived values (`track2data/metrics/derived.py`) for parameters
  that can't be user-typed, such as IL-3's arena centre or Z-2's zone
  areas.
- **Z-2 (Area-Corrected Occupancy) produces output for the first time.**
  It always returned an empty `DataFrame` in production, since it
  requires `cfg['roi_areas']`/`cfg['total_arena_area']` and nothing ever
  supplied them. With zones defined, these are now derived automatically
  via `zones.geometry.roi_area_px2` (also previously fully tested but
  never called in production).
- **New configurable parameters** across 9 metrics, settable via
  `MetricSelection.config` (GUI wiring for the ⚙ dialog itself is
  tracked separately): IL-3's `inner_radius_fraction` (default 0.5,
  the historical hardcoded value); IL-4's `threshold_multiplier`
  (default 0.1, the historical hardcoded value); GL-6's
  `cohesion_source` (`'nnd'`/`'iid'`, default `'nnd'`, matching this
  metric's prior NND-only behaviour -- see `METRICS_SPEC.md` §8 open
  question 3); Z-3's `min_visit_frames`, Z-4's and Z-5's (and, by
  forwarding, Z-6's) `min_dwell_frames` -- all default to 1 (every
  run counts, matching prior behaviour) and debounce brief boundary
  flicker when raised. IL-7's already-configurable `threshold_px_s`/
  `min_bout_frames` and GL-3's/GL-8's `stationary_threshold_px_s` are
  now formally declared in each metric's `parameters` schema too.
- **The Metrics screen's ⚙ button now works.** It previously did
  nothing but show a "not yet implemented" message. It now opens
  `MetricConfigDialog`, rendering one widget per declared
  `MetricParameter` (a spin box, combo box, or checkbox depending on
  `kind`), with a per-row ↺ reset-to-default and Save/Cancel. It is
  disabled, with an explanatory tooltip, for metrics that declare
  no parameters. A `derived=True` parameter (IL-3's centre/
  radius, Z-2's zone areas) renders read-only -- it is computed per
  session and can never be saved as a user override. A parameter with
  no declared default (IL-4's and IL-7's `threshold_px_s`, both
  "auto-computed from data when unset") shows "Auto (data-driven)"
  rather than defaulting the control to 0 -- 0 is a real, very
  different threshold from "let the engine compute one" -- and leaving
  it on Auto omits the key from the saved config entirely. Saved edits
  persist into `MetricSelection.config[metric_id]`, round-tripping
  through the project manifest like any other setting.
- **`docs/METRIC_REFERENCES.csv`** — the scientific reference behind
  every metric, in one citable, machine-readable table (`metric_id`,
  `level`, `priority`, `metric_name`, `reference`, `doi`). Generated
  from the code by `scripts/generate_metric_references.py` and pinned
  by `tests/test_metric_references_consistency.py`, which fails if the
  committed file, the code, and `METRICS_SPEC.md` ever disagree — so
  adding a metric without regenerating is caught in CI rather than
  silently publishing a stale list.
- **A "Request a metric" issue form**
  (`.github/ISSUE_TEMPLATE/metric_request.yml`), the repository's
  first. Collects the metric's level (the four `Metric.level` values,
  so a request maps onto the engine's own vocabulary), its name, and a
  DOI. GitHub issue forms have no regex validation, so a companion
  workflow labels a DOI-less request `needs-doi` with an explanatory
  comment and clears the label once the author edits one in.

### Changed

- **Coverage now measures the whole shipped package, with two floors.**
  `[tool.coverage.run] source` listed `track2data` alone, so the single 80 %
  figure measured the engine while `tests/test_ui/` (14 files) and
  `tests/test_app/` ran against no floor at all — and the number was
  naturally read as whole-project coverage. `app` and `ui` are now included,
  and CI enforces two thresholds from the one coverage run: **90 % on the
  engine** (~96 % today) and **85 % on the GUI** (~90 %). Two rather than
  one, because a well-covered GUI must not be able to mask an engine
  regression: an engine bug silently changes numbers that end up in a
  figure, while a GUI bug is visible to the person hitting it. Policy
  documented in `docs/TECHNICAL_SPEC.md` §11.1a.

- **The README leads with the user path.** It opened with a list of eight
  internal design documents, PRD first. It now opens with what the tool is
  for, what it deliberately does not do (no tracking, no statistics), how to
  install it, a five-line quickstart, an example of the output table, and
  how to cite it. `PRD.md`, `DECISIONS.md`, `docs/ROADMAP.md` and
  `docs/UI_DESIGN.md` moved to `docs/dev/`; `idtrackerai_output_structure.md`
  moved into `docs/`; `extract_bboxes.py` moved to `scripts/`. Every internal
  markdown link was repaired and is checked to resolve.

- **`docs/dev/ROADMAP.md` cut to milestones** (258 → 149 lines). The
  completed M1–M3 task lists were a third place recording what shipped,
  alongside the CHANGELOG and the issue tracker; three places to update meant
  two went stale.

- **`scripts/extract_bboxes.py` is marked unmaintained and known-wrong.**
  The audit recommended condensing `docs/EXTRACT_BBOXES_FIX.md` into a
  CHANGELOG entry and deleting it. That would have been wrong: the four
  defects it catalogues were **never applied to this copy** — `blob.contours`
  is still there at line ~47 — so the document is a pending correction guide,
  not a fix narrative. It moved to `docs/dev/` and the script now says so in
  its module docstring, along with a pointer to the packaged blob reader,
  which does the same job behind a restricted unpickler.

- **Five metrics were returning columns they did not declare.**
  `Metric.output_columns` is what the UI, the exporters and the generated
  docs promise, and IL-1 (`path_length_cm`, `path_length_bl`), IL-2
  (`mean_speed_cm_s`, `mean_speed_bl_s`), GL-1 (`mean_nnd_cm`,
  `mean_nnd_bl`), GL-5 and GL-7 (`*_cm_s`) all under-declared. All are
  emitted unconditionally — NaN when uncalibrated rather than absent — so
  they are now declared.

  The 33 per-metric `test_output_columns_present` tests could not catch
  this: each asserted a hardcoded list of names was *present*, a subset
  check against a literal that never read `output_columns` at all. They are
  replaced by one parametrised test over the whole registry asserting set
  **equality**, run against both a calibrated and an uncalibrated session —
  which also pins that the calibration-dependent columns never change the
  schema's shape. Metrics are run through the engine's effective config, so
  derived parameters (IL-3's arena radius, which gates
  `time_in_centre_pct`) are supplied as they are in a real run.

- **Speed, acceleration and heading are now Savitzky–Golay derivatives.**
  **Every speed, acceleration and turning value will change.** The previous
  estimator had two compounding defects:

  1. *A half-frame offset.* Speed was a forward difference assigned to frame
     *t*, which actually estimates the derivative at *t + ½*. On a uniformly
     accelerating trajectory the resulting bias is exactly `a·Δt/2`, every
     frame, in the same direction — now pinned by a regression test.
  2. *Squared noise.* Acceleration was a first difference **of that first
     difference**, so positional noise was amplified twice over.

  Both quantities now come from one filtered derivative of position each,
  using the Savitzky–Golay filter family already applied to positions — no
  new dependency, since `scipy` was already required.

  Measured on a synthetic correlated random walk with realistic positional
  noise (3000 frames at 30 fps; **not** corpus numbers — the embargoed
  corpus was not available here — but they show the magnitude, not just the
  direction): mean speed **−10.6 %**, max speed **−55.1 %**, mean |accel|
  **−76.1 %**, max |accel| **−71.3 %**. The old maxima were largely noise.

  Two further improvements fall out of the method: there is no longer a
  special case at the end of a session (a forward difference had nowhere to
  look, so the last frame's speed and the last two accelerations were NaN —
  an artefact of the arithmetic, not a property of the data), and a single
  missing position no longer destroys its neighbour's value, because
  derivatives are taken per contiguous segment and never bridge a gap.

  **The old estimator is retained** as
  `PreprocessConfig.kinematics.method = "forward_difference"` for one
  release, so a project can reproduce earlier numbers; its artefacts are
  pinned by tests as known behaviour rather than as goals.

- **IL-6 acceleration is documented as tangential**, i.e. the rate of change
  of speed `d|v|/dt` — which is what it always was, and what the metric spec
  says, but the distinction was never written down. It is obtained from the
  exact identity `(v · a)/|v|` rather than by differencing a differenced
  series. It is *not* the magnitude of the acceleration vector: an animal
  circling at constant speed reports zero, and the centripetal component
  belongs to the turning metrics. A test pins this, so the two can never be
  swapped silently.

- **Caveats the estimator cannot fix are now recorded on the metrics they
  affect.** IL-1 records that summing step lengths sums `|dx|` rather than
  `dx`, so `E[|dx|] > |E[dx]|` whenever there is positional noise: path
  length is biased *upward*, always, and the bias grows with frame rate —
  making path length non-comparable across the mixed-rate projects
  `sessions.csv` now surfaces. IL-8 records that stationary frames carry no
  heading and are therefore absent from its denominator, so a mostly-still
  animal's turn rate is estimated from a small, non-random subset of its
  behaviour.


- **PP-3 is dramatically faster and no longer degrades quadratically.**
  Measured on synthetic 8-animal sessions: an hour-long session (108k
  frames) went from 47.8 s to 4.7 s on the full-scan path, and to 0.07 s
  when fragment boundaries are available. The nested Python loop that
  rebuilt a distance matrix already computable by broadcasting is gone.
  A crowded session, where many permutations are accepted, previously did
  not terminate in any useful time; the running permutation is now
  materialised in one pass, keeping the whole step linear in frame count.
  Performance guards with explicit budgets were added so either
  regression fails in CI rather than in someone's afternoon.

- **PP-3's tests now assert what the step did to the data.** Several
  previously asserted only `out.shape == xy.shape` — including one that
  injected a real identity swap and never checked whether it had been
  corrected, which is how these defects survived. Added
  `tests/test_preprocess/test_identity_switch_crossing_regression.py`
  covering the canonical crossing cases.

- **`master_fish_by_frame.csv` is written in chunks** without the extra
  `copy()` and unconditional re-sort, halving traced peak memory on a
  2.16 M-row table (133 MB to 67 MB; output byte-identical, same speed).
  The Excel exporter continues the per-frame table on "Fish by Frame 2", ...
  instead of failing past Excel's 1,048,576-row sheet limit.

- **Second reference-audit pass: primary citations corrected on 11
  metrics, supporting references added to ~20 more.** An external
  audit resolved every DOI in the repo against Crossref and found none
  fabricated and none wrong, but several attributions named a paper
  that does not actually support the metric:
  **IL-4** (Activity/Freezing Fraction) cited Stewart et al. 2012, a
  conceptual review with no operational velocity threshold; a
  configurable-threshold metric needs a protocol source, so IL-4 and
  **IL-7** (Freezing-Bout Count & Duration) now cite Cachat et al. 2010,
  which gives one (Stewart moves to supporting).
  **IL-8** (Turn Rate) cited Couzin et al. 2002, a *simulation* paper
  where turning is a model parameter, not a measurement protocol; now
  cites Kareiva & Shigesada 1983 (correlated-random-walk turn-angle
  analysis), with Mwaffo 2015's zebrafish-specific formulation as
  supporting.
  **Z-4** (Zone Transitions) cited a real but Crossref-unindexed book
  chapter (Fagen & Young 1978 in Colgan's *Quantitative Ethology*) that
  no reader could resolve; now cites Bakeman & Gottman 1997.
  **GL-1** (NND) cited Pitcher 1973 as primary, but the statistic
  itself originates with Clark & Evans 1954; Pitcher moves to
  supporting as the schooling-specific application.
  **GL-3** (Polarisation) cited Couzin et al. 2002, but the polar order
  parameter is Vicsek 1995's; Couzin now supports it.
  **GL-4** (Convex Hull Area) turned out not to be reference-less after
  all — the minimum convex polygon (of which this is the 2-D case)
  originates with Mohr 1947.
  **GL-7** (NN-Matched Speed) now cites Bernardin & Stiefelhagen 2008
  (CLEAR MOT), matching what the code actually computes (a greedy,
  one-pass nearest-neighbour match — not the Hungarian/assignment-
  problem solve the previous "greedy or Hungarian" spec text implied).
  Z-3, Z-5, GL-2, and GL-6 had a real citation but no DOI (Martin &
  Bateson 2007 and Krause & Ruxton 2002's book DOIs); both are now
  filled in. Full detail and the audit's own verdict table are in the
  commit history; nothing above changes what any metric computes.
- **Z-2 (Area-Corrected Occupancy) marked superseded by Z-8** (`Metric.
  superseded_by`, rendered in the ⓘ dialog and the metrics-screen row).
  Z-2's unbounded, asymmetric ratio cannot be meaningfully averaged
  across animals or compared across arena designs; Z-8 (Jacobs' D) is
  bias-corrected and bounded [-1, +1] on the same underlying data. Z-2
  itself is untouched — no existing project's exported numbers change.
- **Spec-vs-code corrections (no numeric change):** GL-7's spec
  described "greedy or Hungarian matching" and "solve assignment
  problem"; the implementation has only ever been greedy, one pass —
  the spec now says so. IL-5's spec named no specific tortuosity
  estimator; it now states the code computes the reciprocal of the
  whole-track straightness index D/L, not sinuosity or a fractal
  estimator, per Benhamou 2004's own point that these are not
  interchangeable. D-5's spec said "pass-through + categorical" instead
  of naming the actual `fraction_identified >= 0.5` rule the code has
  always used. GL-10's spec now states it computes RMS distance to the
  centroid specifically, not SD of positions or mean pairwise distance.
  D-1's spec now states its denominator explicitly (frames ×
  individuals). Z-6's spec now states that the `inf` convention for an
  animal that never enters is this tool's own choice, not something its
  citation (a rodent light/dark-box paradigm) specifies.
- **Metric citations corrected and completed.** All 33 metrics now
  carry a reference; 15 previously had none at all (every zone metric
  and every diagnostic). The code and `METRICS_SPEC.md` disagreed on
  14 metrics and have been reconciled, with the code as the single
  source of truth. Three substantive corrections:
  **GL-1** (Nearest-Neighbour Distance) cited Couzin et al. 2002 and
  carried its DOI — copy-pasted from GL-3/GL-8. Couzin 2002 is about
  collective memory and spatial sorting, not nearest-neighbour
  distance; GL-1 now cites Pitcher 1973, as the spec had said all
  along. **GL-4** (Convex Hull Area) attributed convex-hull area to
  Buhl et al. 2006, which characterises order via alignment and
  density rather than hull area; replaced with an honest generic
  description and no DOI. **GL-8** named two papers but carried one
  DOI, making it read as covering both; reduced to the single work the
  DOI belongs to. Where no specific work applies, citations now say so
  plainly instead of borrowing an unrelated one.
- **`METRICS_SPEC.md` now documents D-6, D-7, D-8 and D-9**, which had
  been shipping with no section at all — the document described 29 of
  the 33 metrics that actually run, violating its own §6.6 rule that
  every metric must have one.
- **IL-3 (Distance from Arena Centre) now measures each animal from the
  arena it occupies.** With several `main`-level zones — the
  `exclusive_rois` layout, where identities are physically partitioned
  between separate arenas and the pipeline already refuses to compute
  group metrics across them — IL-3 used a single session-wide centre.
  That point sits in the empty gap between arenas, so every animal's
  distance was measured from somewhere none of them ever swam. On a
  two-arena session, an animal sitting dead centre of its own arena
  scored `mean_centre_distance_px = 1196` and `time_in_centre_pct = 0`;
  it now scores `36.5` and `1.0`.

  Which arena an animal belongs to comes from the zone assignment the
  pipeline already computes, taking the *modal* arena across its tracked
  frames so a few stray boundary frames can't move it. An animal never
  seen inside any arena falls back to the session-level centre. With a
  single arena — the common case — every animal shares one centre
  exactly as before, so those projects see **no change**.

  `cfg` gained `centres` / `arena_radii` (one entry per animal,
  `derived=True`, so never user-settable). The scalar `centre` /
  `arena_radius` keys still work for anyone calling `compute()`
  directly.

- **IL-3 (Distance from Arena Centre)'s centre/radius fallback changed.**
  Previously, with no `cfg['centre']` supplied (which was always the
  case -- see above), IL-3 fell back to the centroid of every tracked
  position in the session: a circular definition where "the centre"
  drifts toward wherever the animal happened to spend time, biasing the
  metric it's meant to measure. It now derives the centre/radius from
  the project's own "main"-level zone geometry when one is defined, or
  the video frame's own geometric centre otherwise -- both fixed,
  data-independent references. If you were relying on the old
  centroid-of-positions fallback, `cfg['centre']`/`cfg['arena_radius']`
  are no longer settable overrides for this reason (see "Per-metric
  configuration" above -- derived parameters always win).

- **Body-length calibration mode no longer reads `length_unit`.**
  Previously, whenever a session happened to carry a `length_unit`,
  `bodylength` mode silently divided by it and set `px_per_cm` from it --
  every `*_cm` export column was quietly calibrated from a value the user
  never confirmed using. `body_length_cm` is now always stored in pixel
  units (the field name is a long-standing misnomer, kept for interface
  stability) regardless of whether `length_unit` is present. If your
  project relied on the implicit calibration, switch to the new
  **"session" calibration mode** for the same ratio, now with an explicit
  user confirmation step.

### Removed

- **Agent planning artefacts** (`docs/superpowers/plans/`, `docs/superpowers/specs/`)
  — 1,978 lines of working notes for one already-shipped UI redesign. They
  are in the git history and in the PR that shipped it.

- **`track2data/readers/idtrackerai_v4.py`.** A stub whose `detect()` always
  returned `False` and whose `read()` raised `NotImplementedError`: it could
  never be selected, and could only fail if it somehow were. D-012 had already
  removed its entry point, but the class stayed registered as a built-in,
  where it did nothing except violate the reader contract that `read()` returns
  a `Session`. A class that raises on use is worse than an absent one. The
  decision record keeps the history.

- **`codebook.csv` in every export.** One row per exported column with its
  unit, level, originating metric, definition, citation and DOI, generated
  from the registry. That turns "45 cited metrics" from a README claim into
  a machine-readable artefact shipped with the data.

  It also fixes a unit trap nothing else records: **every `*_pct` column in
  this project holds a fraction in [0, 1], not a percentage.** `time_pct =
  0.42` means 42 %, and a reader trusting the suffix records 0.42 %. All
  eight such columns (`time_pct`, `time_in_centre_pct`, `home_base_time_pct`,
  `wall_contact_time_pct`, `polarised_time_pct`, `milling_time_pct`,
  `swarm_time_pct`) are documented as fractions. The names are unchanged —
  renaming them would break every existing analysis script — so the codebook
  is where the units are stated truthfully.

  A test asserts every column in the registry resolves to a known unit, so a
  new metric cannot ship a codebook row reading "unknown".

- **`metrics_long.csv` — a genuinely long table.** Despite its name, the
  `csv_long` exporter only wrote *wide* tables: one row per session ×
  individual with a column per metric, with `metric_id` dropped during the
  merge. The new file is
  `session_id, individual_id, zone_name, from_zone, to_zone, metric_id,
  column, value, unit` — one row per measured value, across individual,
  group, zone and diagnostic metrics at once. It keeps `metric_id`, so a
  value can be traced back through the codebook to the work that defines it,
  and it joins to `codebook.csv` on `column`.

### Fixed

- **Zone occupancy no longer counts the gap marker between tracking intervals as a frame.** Time in
  zone (Z-1), area-corrected occupancy (Z-2) and the zone preference index (Z-8) divided by every
  processed row, including the single NaN separator row kept at each unfilled gap, so a session with
  short intervals read slightly low (20 tracked frames all in a zone gave 95 %, not 100 %). They now
  divide by real frames. Added an end-to-end test that runs every metric and exporter on a
  multi-interval session, with gaps kept as breaks or bridged, whole-session and time-binned.

- **Project saving and result freshness (GUI).** Changes are saved automatically after a short pause
  (footer: *Unsaved changes* / *Saved* / *Not saved*); Save, Close, New and Open first commit pending
  edits, including a number typed but not yet confirmed, and are blocked when saving fails, so a
  failure never loses work. The manifest is written atomically, a reopened project saves back to its
  own file, and New will not overwrite an existing project. Preview and the sidebar now say when the
  results come from older settings (export-format changes do not count, reverting does clear it), a
  run is judged against the settings it started with, a run that finishes for a replaced project is
  ignored, and a run with no successful session is no longer labelled *Results ready*. Export says
  it recomputes under the current settings.

- **Zones drawn for any tracker other than idtracker.ai were not in video pixels.** Only
  idtracker.ai sessions supplied a backdrop; every other reader got a blank 640x480 Zones canvas
  and saved zones recorded no frame size, so hand-drawn zones (and the Z-1 to Z-9, IL-3 and IL-14
  results that use them) were only right if the video happened to be 640x480. The canvas is now
  the size of the video frame and the first zone saved records it. The canvas is still blank for
  those trackers: there is no picture to draw on yet. **Zones you drew on the old blank canvas
  are not relabelled; redraw them.**
- **The "superseded by Z-8" note on Z-2 disappeared as soon as a project was open.** The
  identity pass on the Metrics screen reset every tooltip it did not own.

- **The test process no longer aborts at exit.** After every GUI test passed, pytest could crash in Qt
  teardown (`QObject: shared QObject was deleted directly`, exit 134), failing the CI test jobs.
  Standalone screens, tables and dialogs created in tests are now registered with pytest-qt so they
  are destroyed before Qt shuts down. Test-only change; the cleanup comes from the GUI audit's
  reproduction of the same crash in the Preview tests.

- **Sessions tracked in separate intervals are processed on real elapsed time.** The stored rows were
  treated as consecutive frames, so a move between two stationary stretches 40 seconds apart read as
  ~1,060 px/s, and smoothing, speed, acceleration and jump detection all worked on that. Each
  unobserved stretch is now kept as a break (one NaN separator row, never exported), so no value is
  computed across it. New **Interpolate across gaps between tracking intervals** option on the
  Preprocessing screen (off by default; limit 30 s, adjustable) rebuilds gaps up to that length frame
  by frame as a straight line between each animal's last and next observed position. These frames are
  estimates: `was_interpolated` true, `in_tracking_interval` false, tracker confidence left empty,
  counted by D-11 and flagged on Z-5 events (`estimated`). Needs stable identities and an observed
  position on both sides; never extrapolates; identity-free sessions are never bridged. Sessions
  without such gaps are unchanged. Cache schema 6. If you analysed multi-interval sessions, re-run:
  speed, acceleration and everything derived from them near the junctions changes.

- **Zone events now use the same clock as the per-frame table.** Z-5 reported the stored row
  number as `frame` and `row / fps` as `t_s`, so with tracking that started after frame 0 an
  entry showed at 0.4 s while the same observation was at 40.4 s (frame 1010) in
  `master_fish_by_frame`, and disjoint intervals added the omitted spans on top. Z-5 now reports the
  original video frame and `t_s = frame / fps`; time bins no longer add a second offset. Sessions
  starting at frame 0 are unchanged. Frames that were not tracked are never bridged: a stay is cut
  at a gap, no exit is invented there, and an `enter` that is only the first observed frame after a
  gap carries `after_gap = True` (new column). Z-9 drops a visit that began in a gap. Z-6 keeps
  "time since the start of tracking" but now reports `origin_frame` and `first_entry_after_gap`, and
  time omitted between intervals counts as elapsed time. Interval metadata that overlaps, is out of
  order or does not match the data now logs a warning and falls back to the row position. Cache
  schema 5. If you exported zone events from sessions with a tracking interval, re-export.

- **The Preview quality grid no longer calls poor identification "Good".** A session with identities
  requested but only 10 % of animals identified was shown as Good with Identity "n/a", because D-5
  reports `identity_free` for it as well as for sessions tracked without identities on purpose. D-5
  now also records why (`identity_free_reason`: declared, low_identification, unknown,
  not_applicable) and the identification rate (`identified_fraction`). The grid leaves deliberate
  identity-free tracking (including your Identity-free tick) unjudged, flags low identification with
  its rate, and shows "Unknown" when the tracker does not say. `identity_stability_status` values
  are unchanged.
- **The crossing percentage in the grid now means what it says.** It was D-8's share of *fragment
  duration* worded as a share of frames, which falls as the group grows (10 crossed frames of 100
  with five animals read 2.0 %). D-8 gains `crossing_unique_frame_fraction` (the share of tracked
  frames with animals in contact, overlaps counted once) and the grid uses it, with the 2 % / 5 %
  limits that were written for a share of frames. `crossing_frame_fraction` keeps its meaning and is
  documented as a fragment-duration share.

- **Dragging a zone vertex can no longer ruin the zone.** The edit was applied without checking the
  shape, so a normal drag could collapse a polygon to zero area (zone assignment then matched
  nothing) while the zone stayed in the project. An edit is now refused, with a message and the
  handle restored, if it would leave fewer than three distinct points, a non-finite coordinate, edges
  that cross, or no area. Name, level, sign and the other zones are untouched. Polygons imported
  from a tracker's `roi_list` are not subject to this rule; the engine still repairs them.

- **Distance and freezing no longer report zero for an animal that was never measured.** IL-1
  returned `path_length_px = 0` (and 0 cm / 0 BL) for an animal with no valid pair of consecutive
  positions, and IL-7 returned 0 bouts and 0 s of freezing for an animal with no usable speed.
  Both are now NaN, in whole-session and time-bin results and in every export. A real zero (valid
  positions that did not move; usable speeds with no qualifying bout) is unchanged, a partly
  observed path keeps its observed length, and missing speeds still break bouts. If you analysed
  sessions where some animals were poorly tracked, re-export: those animals used to contribute
  zeros.

- **The session cache honours import settings.** The cache key left out blob diagnostics, pickle
  permission and the session's video override, so after changing one of them a rerun could be
  served the old session: no correction data, fallback body lengths, or the old video path.
  All three are in the key now (the video override only for the session it belongs to, by the
  manifest's session id), so a changed setting re-imports once. Revoking pickle permission
  re-imports without any blob data. Cache schema 4.

- **A reader saved with a session now gets the project's import settings.** Sessions added through
  the confirmation workflow record their reader, and that import path skipped blob-derived body
  lengths, tracker-correction diagnostics and the replacement video. All three now apply on every
  import path, once, under the same pickle permission. The replacement video is looked up under
  the manifest's session id, which can differ from the id the reader derives. Blob enrichment is
  limited to idtracker.ai readers. Cached sessions made by the faulty path are not reused (cache
  schema 3), so a rerun may recompute once.
- **A session in the legacy idtracker.ai layout could not be opened by auto-detection.**
  A raw `trajectories.npy` array beside a `video_object.npy` was claimed first by the
  unified reader, which then failed with `IDT_FORMAT_AMBIGUOUS` ("expected a dict, got
  ndarray"), so the legacy reader was unreachable from `read_session`, the CLI and the
  app; only calling it directly worked. The unified reader now declines that layout
  (it looks at the `.npy` header, never unpickling), so detection reaches the legacy
  reader. A raw array with no `video_object.npy` is still claimed, so reading it
  explains the problem instead of "no reader recognised the folder".

- **The D-5 identity-stability diagnostic no longer calls a tracker "weak" for
  not reporting identification quality.** With no `fraction_identified` it
  defaulted to 0.0, so any session from a tracker that does not report one
  (everything but idtracker.ai) would have read "weak" however well it kept
  identities. It now reports `not_assessed`.

- **PP-3 identity-switch correction now corrects identity switches.** The
  step was unsound in three compounding ways, all of which changed data
  for the worse when enabled. It remains **off by default**, so no
  existing project's numbers change unless it was deliberately switched
  on in the manifest.

  1. *Silent no-op for dyads.* The Tier-1 gate compared distances **among
     conspecifics within a single frame**, so self-distance had to be
     excluded — leaving one finite distance at `n_animals == 2` and a
     ratio test that could never fire. On a synthetic dyadic crossing
     with a persistent swap at frame 21, the step reported 0 frames
     corrected and left mean absolute error at 16.0 px, unchanged. Dyads
     are one of the commonest designs in the target literature.
  2. *Corrections did not persist.* An identity switch is a **persistent**
     relabelling, but the permutation was applied one frame at a time for
     the 5 frames of `consolidate_window` and never propagated. On a
     4-animal crossing this corrected 6 frames, moved mean absolute error
     only from 8.00 px to 7.35 px, left 32 of 60 frames on the wrong
     identity, and introduced a 14 px per-frame step where the true step
     is 2 px — converting one discontinuity into several, which is worse
     for speed, acceleration and IL-1 than leaving the switch alone.
  3. *Implementation did not match its own docstring.* The documented
     algorithm (predicted next positions extrapolated from *t-1* to *t*,
     matched against observations at *t+1*) was never implemented; what
     ran was a proximity detector that fired whenever two animals were
     close relative to a third, regardless of whether the assignment was
     actually ambiguous. Tier-2 assigned on a constant-*position*
     prediction, which fails precisely in the moving-crossing case it
     exists for. One computed cost matrix was never read.

  The rewrite uses constant-velocity prediction, keeps an accepted
  permutation in effect until something later supersedes it, and accepts
  a permutation only when it beats the tracker's own labelling by
  `tier1_ratio` — so a crossing on its own, where the two costs tie, no
  longer triggers a swap.

  **`consolidate_window` is retained for manifest compatibility and is no
  longer read.** `tier1_ratio` keeps its name and default (1.5) but is now
  the acceptance margin rather than a nearest-neighbour ratio.

- **PP-3 uses idtracker.ai fragment boundaries when the session has them.**
  `preprocess.pipeline` now passes `fragment_swap_boundaries(session.fragments)`
  into `correct_switches`, mirroring how the crossing mask already reaches
  `fill_gaps`. Fragment boundaries are the only frames where a swap is
  physically possible, so everywhere else the search could only manufacture
  false positives. Sessions without `preprocessing/list_of_fragments.json`
  fall back to scanning every frame, as before — fragment data is a bonus,
  never a requirement.

- **Metadata screen scrolls** instead of squashing its rows once the per-animal controls were added.

- **Adding sessions no longer waits for, or disturbs, a pipeline run.** Session
  probes now run in their own task lane. Before, a probe queued behind a long
  run (blank frame counts until it ended), a failed probe popped the
  "Pipeline run failed" dialog, and every probe start flashed the toolbar
  Cancel button. Cancel now only targets the run lane, queued probes are
  dropped when a project is created or opened (and on quit, instead of
  draining the whole backlog), and shutdown shares one deadline across lanes.

- **Exports with metadata no longer contain `treatment_x` / `treatment_y`.**
  Session metadata is attached to every metric frame, and the exporters merged
  those frames on all shared columns or on the id keys alone, so any
  multi-metric export with metadata got duplicated suffixed columns (and the
  Excel summary stacked metrics into separate rows instead of widening). All
  four exporters now share `exporters/_merge.py`: join on identity keys only,
  keep a column carried by several frames once when its values agree.

- **Parameter screens no longer lose edits.** Calibration, Preprocessing,
  Metadata mapping and Metrics had "Apply" buttons; changing a value and
  navigating away silently discarded it. Edits now auto-commit after a
  200 ms pause and `MainWindow` flushes the outgoing screen on navigation.
  Preprocessing also stopped resetting `identity_switch`, `jump.pct_mult`,
  `smoothing.polyorder` and `coverage.min_track_frames` to defaults on
  every apply, and screens now read the store when constructed.
- **Preprocessing screen exposes identity-switch correction** (default OFF,
  with a risk warning) and the `idtracker_velocity_threshold` jump method.

- **Zone metrics no longer fabricate per-animal results on identity-free
  sessions.** Z-3, Z-4, Z-5, Z-6, Z-7 and Z-9 follow an animal across
  frames, so they now require identity and are skipped; Z-1, Z-2 and Z-8
  (pure occupancy) are emitted pooled, with no `individual_id` column.

- **`*_bl` columns no longer depend on the calibration mode.** The tracker's
  body length is now carried into every mode, so Custom and Session
  calibration also report body lengths.
- **Body-length-normalised metrics (`path_length_bl`, `mean_speed_bl_s`,
  `mean_nnd_bl`) were always NaN** under the recommended Body Length
  calibration, because they were computed only when `px_per_cm` was set
  and that mode leaves it unset. They are now `value_px / body_length_px`,
  independent of `px_per_cm`. `PreprocessedSession` gains `body_length_px`
  and `body_length_in_px()`; `*_cm` columns stay NaN without `px_per_cm`.

The following were found by a review of the metrics work above, before
any of it shipped in a release. The first six produced wrong numbers or
discarded user input rather than failing visibly.

- **Saving a metric's ⚙ configuration discarded any unapplied
  selection.** Saving wrote straight to the project store, whose change
  signal reloads the screen from the manifest -- so every metric ticked
  but not yet applied, plus the quality threshold, silently reverted to
  the last-applied state. The save now carries the on-screen state with
  it, exactly as **Apply selection** does.
- **Z-2 (Area-Corrected Occupancy) produced nothing for a
  self-intersecting arena polygon.** `roi_area_px2` measured the raw
  ring while `assign_zones` repaired it first, so a self-crossing
  polygon -- 2 of 10 in a real idtracker.ai sample -- measured as zero
  area, and Z-2 fell back to the empty output it was just fixed to
  stop producing. A partially-cancelling ring was worse: a plausible
  but wrong area, silently exported. Both now use the same repair.
- **Raising Z-4's `min_dwell_frames` could *increase* the transition
  count it exists to reduce.** The debounce also dropped short runs of
  the "no zone" sentinel, splicing the zones either side of a brief
  tracking dropout into a direct crossing that never happened. Empty
  runs are now always kept: a gap in tracking is missing knowledge, not
  a flicker to smooth over.
- **IL-3's arena radius depended on whether a zone had been drawn.** The
  zone path circumscribed (longer half-extent) while the video-frame
  fallback inscribed (shorter), so the same physical arena gave a 2x
  different radius. On a 2:1 arena the default `inner_radius_fraction`
  boundary landed on the walls, scoring wall-hugging animals as
  centre-dwelling and inverting the thigmotaxis reading. Both paths now
  inscribe.
- **IL-3's centre fell outside the arena when several "main" zones were
  defined.** Pooling them into one bounding box centred it on the empty
  gap between two arenas -- the `exclusive_rois` layout the pipeline
  explicitly supports -- so every centre distance was measured from
  dead space. It now uses the largest such zone and logs that a single
  centre is ill-defined for a multi-arena layout.
- **Opening a ⚙ dialog and pressing Save rewrote values the widget
  couldn't represent.** Values were read back from the spin box even
  for untouched rows, so a stored threshold finer than 6 decimals or
  above the widget's inferred maximum was silently rounded or clamped.
  Untouched rows now round-trip their stored value verbatim.

Three more from the same review, in the contributor-facing tooling
rather than the app:

- **The metric-request DOI check never ran on a triaged request.** It
  fired on `opened` and `edited` only. A metric request that arrives as
  a blank issue and is labelled `metric-request` afterwards emits
  `labeled` — so the check silently skipped exactly the requests that
  came in through triage. It now also runs on `labeled`, and tolerates
  a concurrent label removal instead of failing the run.
- **`scripts/generate_metric_references.py` could silently publish a
  truncated reference list.** The registry imports each metric module
  optionally, so on a venv without `scipy`/`shapely` it holds 23 of the
  33 metrics — and the generator would rewrite the CSV with ten rows
  deleted while printing a success line. It now refuses to write unless
  every built-in metric module imported, and names the one that didn't.
- **The test pinning the DOI regex couldn't fail on the typo it exists
  to catch.** Its extractor read straight across an unescaped `/` — the
  error that terminates the JavaScript regex literal early and would
  throw on every metric request — and returned a truncated pattern that
  still passed every assertion. It now only matches a well-formed
  literal.

And the remaining low-severity items from that review, mostly
robustness against inputs the code accepted but couldn't represent:

- **A `null` in a saved config silently dropped the whole metric.**
  `Engine._effective_cfg()` skipped a `None` *default* so the key stayed
  absent, but copied a `None` *override* straight through — a metric
  then passed its `"key" in cfg` check, failed the conversion, and was
  logged and dropped, leaving the export quietly missing it. The guard
  is now symmetric: a null means "unset".
- **A typo'd `cohesion_source` silently produced NND numbers.** GL-6
  fell through to its default branch for any unrecognised value, so
  `"IID"` or `"iid "` exported nearest-neighbour cohesion while the
  project file recorded the user choosing inter-individual. It now
  raises.
- **Z-2 guarded a zero total arena area but not a negative one.** Zone
  areas are signed, so exclusion polygons outweighing their parent gave
  a negative total that sailed past the check and exported negative
  occupancy fractions that look like real measurements.
- **IL-7 didn't honour the IL-4 threshold rule it claimed to share.**
  IL-4 gained a configurable `threshold_multiplier`; IL-7 kept a
  hardcoded 0.1 while its help text said "same threshold rule as IL-4",
  so raising IL-4's left `active_fraction` and `freezing_bout_count`
  measured against different thresholds in one export. IL-7 now declares
  the same parameter — set independently, which the help text now says.
- **The ⚙ dialog mis-rendered values it couldn't represent.** A saved
  choice outside the declared options was silently replaced by the first
  one; a bool stored as the JSON string `"false"` rendered *checked*,
  the exact opposite of what was stored. Both are now shown faithfully.
- **Opening ⚙ and saving without editing no longer writes anything.**
  It used to freeze every declared default into the project as though
  chosen, so a later change to a metric's default would silently not
  reach it. Untouched, never-configured rows are omitted; the engine
  layers the schema default anyway, so results are unchanged.
- **`METRICS_SPEC.md` documented parameters that don't exist.** IL-4's
  row named `threshold_bl_per_s` (in BL/s) where the code has
  `threshold_px_s` (px/s, auto) and `threshold_multiplier` — setting the
  documented key did nothing, silently, and the shared `0.1` made it
  easy to miss. Z-4's formula row still described the pre-debounce
  implementation. A new test now fails if the spec names a parameter no
  metric declares. Also corrected a metric count stated wrongly in three
  places, and IL-3's `output_columns`, which omitted a column it always
  emits.

### Security

- **Loading a trajectory file no longer executes whatever code it contains.**
  `formats/npy.py` called `np.load(..., allow_pickle=True)` unconditionally
  while its own docstring claimed the GUI/CLI enforced a consent gate first.
  No such gate existed anywhere — a fact `docs/IDTRACKERAI_FORMAT_ANALYSIS.md`
  had already recorded. Since `npy` is one of idtracker.ai's default
  trajectory output formats, that path was reached by importing an *ordinary*
  session folder, which made any shared, downloaded or collaborator-supplied
  folder an execution vector. That matters more for a desktop app that
  invites the user to point a file dialog at data than it would for a library.

  New `ProjectManifest.security.allow_pickle_trajectories`, **defaulting to
  False**, is threaded from the manifest through `Engine.import_session()` →
  `read_session()` → `IDTrackerAiReader.read()` → `_load_payload()` into the
  loader, which now refuses with `IDT_PICKLE_REFUSED` — a documented error
  code that had never been implemented (issue #77).

  **A refusal is not an import failure.** The reader's existing
  format-fallback walk treats it like any other unreadable format, so a
  folder carrying an h5 or csv trajectory alongside the pickled one — which
  a standard idtracker.ai session does — imports exactly as before and never
  prompts. Only a pickle-only folder forces the question, and the error then
  names consent as the cause rather than leaving the user thinking the file
  is corrupt.

  The GUI asks once per project, naming the folder, and persists the answer;
  the CLI reports it. The audit named one ungated call site — there were
  **two**: `idtrackerai_v5.py`'s `video_object.npy` load is a second,
  separately reachable one. It carries metadata only, with a session.json
  fallback, so refusing it degrades the import rather than failing it.

  Third-party readers are unaffected: `read_session()` passes the keyword
  only to readers that set `SessionReader.accepts_allow_pickle`, so one
  written against the original `read(folder)` signature keeps working.

  **Existing projects that import pickle-only session folders will need to
  opt in once**, via the GUI prompt or by setting
  `security.allow_pickle_trajectories` in the project file.

## [0.1.0] — 2026-08-24

First public release: the engine, the wizard GUI, and the CLI, wired
end to end and validated against a real 70-session idtracker.ai corpus.

Binaries for Windows, macOS and Linux are published on the release page.
They are **unsigned** — see [`docs/CODE_SIGNING.md`](docs/CODE_SIGNING.md)
for the per-OS trust path and why the first release cannot be signed.

Everything below is the change history that led here; for a new user
it reads as a description of what the tool does and does not do rather
than as a diff.

### Changed

- **Identity-switch correction is now off by default** (`PreprocessConfig.identity_switch.enabled`,
  was `True`, now `False`). Measured against the real idtracker.ai corpus, the
  corrector re-permuted 17.1% of a recording and injected ~640px single-frame
  teleports (inflating one stationary animal's measured path length from
  218px to 11,639px, +5234%) — it reasons about identity from raw geometry
  alone, with no knowledge of idtracker.ai's own fragment boundaries, the
  only frames where an identity swap is actually possible. Off by default
  pending a fragment-boundary-aware replacement. If you were relying on this
  correction running automatically, set `identity_switch.enabled = true`
  explicitly in your project manifest.

### Fixed

- **Exported provenance could silently report the wrong app version.**
  `ProjectManifest.app_version` — stamped into every exported
  `manifest.json` and the run README's "App version" row — was an
  independent string literal, one of seven places that hardcoded the
  version with nothing coupling them. Cutting a release by bumping
  `track2data/_version.py` would have left every subsequently exported
  dataset claiming it came from the previous version, with nothing
  failing to indicate it. All seven now derive from
  `track2data/_version.py`, pinned by `tests/test_version_consistency.py`.
- **`trial_activity_summary` and `group_dynamics_summary` had one row per
  (individual × metric) instead of one row per individual.** The
  `csv_long` and `feather` exporters merged metric tables on *every*
  shared column name rather than on the key columns, and every metric
  emits a `metric_id` column holding its own ID — so the join key never
  matched and each metric contributed its own near-empty row. A
  3-metric, 2-animal session produced 6 mostly-`NaN` rows where it should
  have produced 2 complete ones. Both exporters now restrict the join to
  `session_id`/`individual_id`, matching what `csv_wide` already did.
  Note: `metric_id` no longer appears as a column in these two summary
  files — it was the column corrupting the join and carried no
  information there; per-metric provenance remains in the run README.
- Session import previously failed on every real idtracker.ai session
  shipping the default `trajectories.h5` output format (0/70 in the real
  corpus used to validate this project) — the reader had no HDF5 loader and
  raised a fatal error instead of falling back to a readable `.npy`/`.csv`
  format sitting in the same folder. All 70 corpus sessions now import.
- The h5/npy/csv format-fallback now also covers a *present but corrupt*
  higher-priority file (e.g. a truncated `trajectories.h5`), not just a
  missing loader — it previously let a raw, unhelpful I/O exception escape
  instead of falling through to a readable format next to it.
- `jump_detect` was erasing `gap_fill`'s deliberate NaN gaps instead of only
  replacing genuinely anomalous jumps, silently fabricating trajectory data
  across long real gaps.
- `frames_per_second`, `body_length`, and trajectory array shape were
  previously fabricated or discarded instead of read/validated, breaking the
  default body-length calibration mode and masking malformed input.
- Diagnostic D-3 (identity-probability stats) returned `NaN` for every
  animal on every real session, since `np.median`/`np.percentile` propagate
  `NaN` and ~44.5% of `id_probabilities` entries are `NaN` on real data;
  switched to `nanmedian`/`nanpercentile`.
- `idtrackerai.log` parsing didn't match the real log format and reported
  every run identically as "Unknown", including genuine crashes.
- `import_sessions()` silently caught and logged an unreadable session
  instead of raising — a bad session in a project was invisible unless
  someone happened to read the log. `Engine.run()` still tolerates a single
  session failing without aborting the rest of a multi-session batch, but
  now surfaces it as that session's own recorded error rather than dropping
  it. The CLI reports failed sessions explicitly and exits non-zero.
- `run_all()`/`Engine.run()` wrote every session in a batch to the same
  output directory, so a 2+ session run silently overwrote all but the last
  session's output. Each session now writes to its own `<out_dir>/<session_id>/`.

### Added

- Standalone binaries for Windows, macOS, and Linux via PyInstaller, built
  and published through a release workflow triggered on version tags.
- Opt-in code-signing support for all three platforms (Authenticode,
  Apple Developer ID + notarisation, and detached GPG). The steps
  activate automatically once the relevant repository secrets exist and
  are skipped entirely otherwise, so enabling signing is a secrets-only
  change. Releases remain unsigned until then — see
  [`docs/CODE_SIGNING.md`](docs/CODE_SIGNING.md), which also explains why
  the first release necessarily cannot be signed.
- `docs/dev/EXTRACT_BBOXES_FIX.md` — a measured +27.8% body-length bias found in
  `scripts/extract_bboxes.py` (a script used in an adjacent pipeline) and its root
  causes.
