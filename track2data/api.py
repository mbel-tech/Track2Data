"""
High-level Engine facade.

Orchestrates readers, calibration, zones, metadata, preprocessing,
metrics, and exporters.  The facade is intentionally thin: it wires
subsystems together but delegates all logic to them.

Typical usage::

    from track2data.api import Engine
    from track2data.core.manifest import read

    manifest = read(Path("project.t2d.json"))
    engine = Engine(manifest)

    # Everything below in one call, one output subdirectory per session:
    result = engine.run(Path("output/"))

    # ...or drive it by hand, e.g. to inspect intermediate results:
    for session in engine.import_sessions():
        psess = engine.preprocess(session)
        metric_results = engine.compute_metrics(psess)
        payload = engine.build_payload(psess, metric_results)
        engine.export(payload, Path("output/") / session.session_id)
"""

from __future__ import annotations

import contextlib
import dataclasses
import logging
import multiprocessing
import queue as queue_mod
import time
from collections.abc import Callable, Iterator
from concurrent.futures import ProcessPoolExecutor
from functools import cached_property
from pathlib import Path
from typing import TYPE_CHECKING, Any

import numpy as np

from track2data.core.errors import ImportError_
from track2data.core.ids import default_session_id
from track2data.core.models import (
    CALIBRATION_FAILED_STEP,
    MODE_3D_BLOCK_REASON,
    PPStepResult,
    PreprocessedSession,
    PreprocessReport,
    ProjectManifest,
    RunResult,
    Session,
    SessionRef,
    SessionRunResult,
)
from track2data.core.progress import (
    CancellationToken,
    OperationCancelled,
    ProgressCallback,
    ProgressEvent,
    emit,
)
from track2data.core.timeline import timeline_problem
from track2data.readers import find_reader, probe_session, read_session

if TYPE_CHECKING:
    from collections.abc import Sequence

    from track2data.core.models import CameraView, ViewPair
    from track2data.core.runplan import RunPlan, RunUnit, SkippedSession
    from track2data.core.session_consistency import SessionSummary
    from track2data.fusion.fuse import FusedSession
    from track2data.metrics.base import Metric
    from track2data.readers.index import ScanBudget
    from track2data.readers.scan import ScanResult

logger = logging.getLogger(__name__)


_BIN_COLUMNS = ("bin_index", "bin_start_s", "bin_end_s")

#: The validation issue of a native 3-D project whose calibration is not "session": its
#: coordinates are already in the project unit (``length_unit = 1.0``), which only "session"
#: calibration reads.
NATIVE_3D_NEEDS_SESSION_CALIBRATION = (
    "A native 3-D project needs session calibration: its sessions are already in the project's "
    "length unit. Set the calibration mode to 'session' on the Calibration screen."
)


#: A native 3-D project whose length unit was never confirmed (validate and the stage status).
NATIVE_3D_UNIT_NOT_CONFIRMED = (
    "Confirm the length unit of this native 3-D project on the Calibration screen."
)


def native_unit_issue(label: str, unit: str, session_ids: str) -> str:
    """The validation issue of native 3-D sessions in *unit* in a project labelled *label*."""
    return (
        f"The project's length unit is {label!r}, but these native 3-D sessions are in "
        f"{unit!r}: {session_ids}. Set the length unit to {unit!r} on the Calibration screen, "
        f"or add them again with target_unit = {label!r}."
    )


def native_setup_issues(manifest: ProjectManifest, units: dict[str, str]) -> list[str]:
    """What keeps a native 3-D project from running: calibration mode not "session", the unit
    not confirmed, or sessions (*units*: id -> unit) in another unit than the label. Shared by
    :meth:`Engine.validation_issues` (units read from the files) and the stage status (units
    from the saved options), so the two agree."""
    cfg = manifest.calibration
    if cfg.mode != "session":
        return [NATIVE_3D_NEEDS_SESSION_CALIBRATION]
    issues: list[str] = []
    if not cfg.length_unit_confirmed_by_user:
        issues.append(NATIVE_3D_UNIT_NOT_CONFIRMED)
    by_unit: dict[str, list[str]] = {}
    for sid, unit in units.items():
        if unit != cfg.length_unit_label:
            by_unit.setdefault(unit, []).append(sid)
    issues.extend(
        native_unit_issue(cfg.length_unit_label, unit, ", ".join(ids))
        for unit, ids in by_unit.items()
    )
    return issues


def native_mixing_issue(manifest: ProjectManifest) -> str | None:
    """The validation issue of a project whose entries mix native 3-D and pixel sessions (or
    put native ones in a fused 3-D project), from the saved reader names; None when it does
    not."""
    from track2data.readers.native3d import NATIVE_3D_READERS

    native = [r.session_id for r in manifest.sessions if r.reader in NATIVE_3D_READERS]
    if not native:
        return None
    if manifest.mode.dimension == "3d":
        return (
            f"Native 3-D sessions ({', '.join(native)}) cannot be in a 3-D project of top and "
            "side pixel recordings to be fused; remove them."
        )
    pixel = [r.session_id for r in manifest.sessions if r.reader not in NATIVE_3D_READERS]
    if not pixel:
        return None
    return (
        "A project holds either pixel-tracked or native 3-D sessions, and this one has both "
        f"(native 3-D: {', '.join(native)}; pixel-tracked: {', '.join(pixel)}); remove one kind."
    )


@dataclasses.dataclass(frozen=True)
class _ImportFact:
    """What the native project rules need to know about a session being imported."""

    session_id: str
    reader: str | None
    native: bool
    unit: str | None
    vertical_axis: str | None = None

    @classmethod
    def of_session(cls, session: Session) -> _ImportFact:
        from track2data.readers.native3d import DEFAULT_VERTICAL_AXIS, NATIVE_3D_READERS

        native = session.reader in NATIVE_3D_READERS or not session.has_pixel_frame
        attrs = (session.raw_attrs or {}).get("native_3d") or {}
        axis = str(attrs.get("vertical_axis") or DEFAULT_VERTICAL_AXIS) if native else None
        return cls(session.session_id, session.reader, native, session.coordinate_unit, axis)

    @classmethod
    def of_ref(cls, ref: SessionRef) -> _ImportFact:
        from track2data.readers.native3d import ref_target_unit, ref_vertical_axis

        unit = ref_target_unit(ref)
        return cls(
            ref.session_id, ref.reader, unit is not None, unit, ref_vertical_axis(ref)
        )


def _view_note(psess: PreprocessedSession) -> str:
    """What the log adds after a session's camera view: why it is top-view, if it is forced."""
    if psess.z is not None:
        return " (a native 3-D session)"
    return " (a fused session)" if psess.depth is not None else ""


def _with_bin_columns(df: Any, window: Any | None) -> Any:
    """*df* with bin_index/bin_start_s/bin_end_s placed after its key columns.
    ``window=None`` fills them with NaN (a whole-session result in a binned run)."""
    import numpy as np

    df = df.copy()
    values = (
        (np.nan, np.nan, np.nan)
        if window is None
        else (window.index, window.start_s, window.end_s)
    )
    pos = max(
        (df.columns.get_loc(k) + 1 for k in ("session_id", "individual_id") if k in df.columns),
        default=0,
    )
    for offset, (name, value) in enumerate(zip(_BIN_COLUMNS, values, strict=True)):
        df.insert(pos + offset, name, value)
    return df


def _recover_preprocess_report(
    psess: PreprocessedSession | None, exc: BaseException
) -> PreprocessReport | None:
    """Best available PreprocessReport for a failed session run.

    Two ways the step log can survive a failure, and both matter to a
    user staring at a broken run:

    * the failure came after ``preprocess()`` returned (metrics, payload
      build, export) -- the report is on the PreprocessedSession;
    * the failure came from a stage *inside* ``preprocess()`` that runs
      after the pipeline (calibration, zones) -- ``preprocess()`` raises
      PreprocessStageError, which carries the report.

    Returns None only when preprocessing genuinely never got far enough
    to produce one (e.g. import failed, or the pipeline itself blew up).
    """
    from track2data.core.errors import PreprocessStageError

    if psess is not None:
        return psess.report
    if isinstance(exc, PreprocessStageError):
        return exc.report
    return None


# ── parallel worker plumbing (must be module-level to be picklable) ──────────

_WORKER_EVENTS: Any = None
_WORKER_CANCEL: Any = None


def _parallel_init(events: Any, cancel: Any) -> None:
    global _WORKER_EVENTS, _WORKER_CANCEL
    _WORKER_EVENTS, _WORKER_CANCEL = events, cancel


def _parallel_run_one(
    manifest_json: str,
    kind: str,
    index: int,
    out_dir: str,
    exporters: list[str] | None,
    cache_dir: str | None,
) -> SessionRunResult | None:
    """Run one plan unit in a worker process.

    The unit arrives as plain values -- its ``kind`` and its *index* into
    ``manifest.sessions`` (``"session"``) or ``manifest.view_pairs`` (``"pair"``) -- never as the
    plan's own fused arrays: a pair unit fuses again here from the manifest.

    Returns None when cancelled (rather than raising: custom exception types
    do not reliably survive the trip back across the process boundary).
    """
    from track2data.core.models import ProjectManifest
    from track2data.core.progress import OperationCancelled
    from track2data.core.runplan import RunUnit

    manifest = ProjectManifest.model_validate_json(manifest_json)
    engine = Engine(manifest, cache_dir=Path(cache_dir) if cache_dir else None)
    if kind == "pair":
        pair = manifest.view_pairs[index]
        unit = RunUnit(f"{pair.top_session_id}+{pair.side_session_id}", "pair", pair=pair)
    else:
        ref = manifest.sessions[index]
        unit = RunUnit(ref.session_id, "session", ref=ref, index=index)

    def check() -> None:
        if _WORKER_CANCEL.is_set():
            raise OperationCancelled()

    def callback(event: ProgressEvent) -> None:
        check()
        _WORKER_EVENTS.put(event)

    engine._cancel_check = check

    try:
        return engine._run_one_unit(unit, Path(out_dir) / unit.unit_id, exporters, callback)
    except OperationCancelled:
        return None


class Engine:
    """Stateless facade over all engine subsystems."""

    def __init__(self, manifest: ProjectManifest, *, cache_dir: Path | None = None) -> None:
        """*cache_dir* enables the on-disk preprocessed-session cache used by
        ``run()``; None (the default) never reads or writes it."""
        self._manifest = manifest
        self._cache_dir = Path(cache_dir) if cache_dir is not None else None
        # Set for the duration of run(); see run()'s cancel_check.
        self._cancel_check: Callable[[], None] | None = None
        # (session_id, identity_free) -> per-animal metadata, so its warnings
        # are logged once per session rather than once per result frame.
        self._individual_metadata: dict[tuple[str, bool], dict[int, dict[str, Any]]] = {}
        # (metric_id, reason) -> session ids, while an aggregated-skip scope is open (run()).
        self._skip_tally: dict[tuple[str, str], list[str]] | None = None

    @property
    def manifest(self) -> ProjectManifest:
        return self._manifest

    # ── metadata ──────────────────────────────────────────────────────────

    @cached_property
    def _metadata_join(self) -> Any:
        """
        Load, canonically map, and join the manifest's metadata source
        against its session IDs.

        Returns None when no metadata source (or no mapping rule) is
        configured. Computed once and cached: the same join result applies
        to every session processed by this Engine instance.
        """
        src = self._manifest.metadata_source
        rule = self._manifest.mapping
        if src is None or rule is None:
            return None

        from track2data.metadata.join import match
        from track2data.metadata.loader import load
        from track2data.metadata.mapping import apply_mapping

        raw = load(src.path, src.sheet)
        mapped = apply_mapping(raw, rule)
        session_ids = [ref.session_id for ref in self._manifest.sessions]
        return match(session_ids, mapped, rule)

    def _metadata_fields_for(self, session_id: str) -> dict[str, Any]:
        """
        Return the matched canonical metadata fields for *session_id*.

        Empty when metadata isn't configured or this session has no match.
        ``session_id`` and ``individual_id`` are always excluded: the join
        is session-level only, so a metadata-sourced individual_id (e.g.
        from a `fish_id` column alias) would silently overwrite the real
        per-row fish index used throughout the pipeline rather than adding
        useful data.
        """
        join = self._metadata_join
        if join is None:
            return {}
        fields = join.matched.get(session_id, {})
        return {k: v for k, v in fields.items() if k not in ("session_id", "individual_id")}

    def _metadata_key(self, psess: PreprocessedSession) -> str:
        """The session id *psess*'s metadata is filed under.

        A fused pair unit (``"{top}+{side}"``) takes its TOP session's metadata. The id is looked
        up among the manifest's pairs, never split on ``+`` (a session id may contain one).
        """
        if psess.depth is None:
            return psess.session_id
        tops = {
            f"{p.top_session_id}+{p.side_session_id}": p.top_session_id
            for p in self._manifest.view_pairs
        }
        return tops.get(psess.session_id, psess.session_id)

    def _metadata_individual_fields_for(
        self, psess: PreprocessedSession, identity_free: bool
    ) -> dict[int, dict[str, Any]]:
        """Per-animal metadata for one loaded session: animal index -> fields.

        Only when the mapping gives ``individual_id`` (one metadata row per
        animal). Keys are matched to animals per session, so the validator's
        identity labels are available; see ``MappingRule.individual_match``.
        Empty for identity-free sessions, where the row index is a detection
        slot rather than an animal, so a per-animal value would be attached to
        whichever animal happened to occupy the slot.
        """
        cache_key = (psess.session_id, bool(identity_free))
        if cache_key not in self._individual_metadata:
            self._individual_metadata[cache_key] = self._resolve_individual_metadata(
                psess, identity_free
            )
        return self._individual_metadata[cache_key]

    def _resolve_individual_metadata(
        self, psess: PreprocessedSession, identity_free: bool
    ) -> dict[int, dict[str, Any]]:
        from track2data.metadata.join import resolve_animal

        join = self._metadata_join
        rule = self._manifest.mapping
        key_id = self._metadata_key(psess)
        keyed = join.matched_individuals.get(key_id) if join is not None else None
        if not keyed or rule is None:
            return {}
        if identity_free:
            logger.warning(
                "Session %s is identity-free: per-animal metadata is ignored for it "
                "(animals cannot be told apart); session-level metadata still applies.",
                psess.session_id,
            )
            return {}
        n_animals = psess.n_animals
        labels = [str(x).strip().lower() for x in (psess.session.identities_labels or [])]
        # A fused unit keeps only the mapped fish: a metadata index names the TOP session's
        # animal, which sits at fused position source.index(top index) (absent when left out).
        source = psess.source_animal_index
        by_position = rule.individual_match == "index" or not labels
        out: dict[int, dict[str, Any]] = {}
        for key, fields in keyed.items():
            if source is not None and by_position:
                top_idx = resolve_animal(key, [], "index", int(source.max(initial=-1)) + 1)
                found: np.ndarray = (
                    np.flatnonzero(source == top_idx)
                    if top_idx is not None
                    else np.empty(0, dtype=np.int64)
                )
                idx = int(found[0]) if found.size else None
            else:
                idx = resolve_animal(key, labels, rule.individual_match, n_animals)
            if idx is None:
                logger.warning(
                    "Session %s: metadata individual '%s' matches no animal (%s); ignored.",
                    psess.session_id, key,
                    f"labels {labels}" if labels and rule.individual_match == "label"
                    else f"{n_animals} animals, 0-based",
                )
                continue
            out.setdefault(idx, fields)
        for k in range(n_animals):
            if k not in out:
                logger.warning(
                    "Session %s: no metadata row for animal %d; its metadata is left empty.",
                    psess.session_id, k,
                )
        return out

    def _attach_metadata(self, df: Any, psess: PreprocessedSession, identity_free: bool) -> None:
        """Add this session's metadata columns to *df* in place.

        Session-level fields go on every frame. Per-animal fields go only on
        frames that have an ``individual_id`` column (never on group or pooled
        frames), NaN for an animal with no metadata row. A metadata column
        never overwrites a column the frame already has.
        """
        if df is None or len(df.columns) == 0:
            return
        attached: set[str] = set()
        session_fields = self._metadata_fields_for(self._metadata_key(psess))
        for col, val in session_fields.items():
            if col not in df.columns:
                df[col] = val
                attached.add(col)
        if "individual_id" not in df.columns:
            return
        per_animal = self._metadata_individual_fields_for(psess, identity_free)
        rule = self._manifest.mapping
        if (psess.depth is not None or psess.z is not None) and rule is not None:
            carried = {c.strip().lower() for c in (*rule.rules, *rule.extra_columns)}
            for col in ("depth_fraction", "depth_cm", "z_cm"):
                if col in carried and col in df.columns:
                    logger.warning(
                        "metadata column '%s' is ignored in the per-frame table: "
                        "the vertical coordinate from the tracking is used",
                        col,
                    )
        if not per_animal:
            return
        columns = list(dict.fromkeys(c for f in per_animal.values() for c in f))
        for col in columns:
            if col in df.columns and col not in attached:
                continue  # an engine column: never overwritten
            df[col] = df["individual_id"].map({k: f.get(col) for k, f in per_animal.items()})

    # ── session import ─────────────────────────────────────────────────────

    @staticmethod
    def scan(
        roots: Sequence[Path],
        *,
        budget: ScanBudget | None = None,
        progress: ProgressCallback | None = None,
        token: CancellationToken | None = None,
    ) -> ScanResult:
        """Look at the folder(s) a user pointed at and report what is in them.

        Which tracking software wrote the output, with what confidence and on what evidence,
        and which sessions it holds -- ranked, so the first group is the best guess. The first
        step of adding sessions: nothing is read into a session and nothing is added to a
        project until the user has confirmed the result.

        Static because it needs no project (it is how a project gets its first sessions).
        Read-only: never writes, and never unpickles. Raises only ``OperationCancelled``.
        """
        from track2data.readers.scan import scan

        return scan(roots, budget=budget, progress=progress, token=token)

    def import_session(self, folder: Path) -> Session:
        """Auto-detect the reader, read *folder* and apply the project's import settings.

        Trajectory formats that execute code on load are refused unless this project has
        opted in via ``security.allow_pickle_trajectories``. A folder that also carries an h5
        or csv trajectory imports normally either way -- the reader falls through to it.

        A folder read on its own is not a project entry (no entry id to check it against), so
        the project rules of :meth:`register_native_import` are checked by :meth:`import_ref`.
        """
        session = read_session(
            Path(folder), allow_pickle=self._manifest.security.allow_pickle_trajectories
        )
        return self._apply_import_settings(session)

    # ── native 3-D project rules ───────────────────────────────────────────
    #
    # A project holds pixel sessions (including fused pairs) or native 3-D sessions, never both,
    # and a fused 3-D project (dimension "3d") holds no native session: NATIVE_3D_MIXED. A
    # project has one length unit: NATIVE_3D_UNIT_MISMATCH. One rule (_native_rule) serves the
    # add paths, which also set the project up (set_up_native_import, check_native_refs), and
    # every import (check_native_import), which only checks.

    def set_up_native_import(
        self, sessions: Sequence[Session], *, unread_ids: Sequence[str] = ()
    ) -> None:
        """The add entry point: check a batch of sessions being added, and set the project up.

        Every add path calls it once per batch: ``t2d add`` and the GUI's add path (when the
        batch's probes have finished). :meth:`import_sessions` does not: it reads entries that
        are already in the project, so it only checks them. Each session carries the id
        it has in the project; the batch's entries may already be in the manifest, since the
        project "before the batch" is every entry with another id. Mixing and units are checked
        across that project and within the batch. Only when the project had no native session
        before the batch does a native batch set ``calibration.mode = "session"``,
        ``length_unit_label`` to the batch's unit and confirm it; otherwise its unit must be the
        project's label. A batch that changes nothing keeps the manifest object.

        *unread_ids* are entries added in the same batch that could not be read: they are not
        part of the project "before the batch" either.
        """
        update = self._native_rule(
            [_ImportFact.of_session(s) for s in sessions], set_up=True, batch_ids=unread_ids
        )
        if update is not None:
            cfg = self._manifest.calibration
            self._manifest = self._manifest.model_copy(
                update={"calibration": cfg.model_copy(update=update)}
            )

    def register_native_import(self, session: Session) -> None:
        """:meth:`set_up_native_import` for a batch of one session."""
        self.set_up_native_import([session])

    def check_native_refs(self, refs: Sequence[SessionRef]) -> None:
        """The rule of :meth:`set_up_native_import` on entries not read yet, changing nothing.

        Decided from the saved reader names and ``target_unit`` options, so a batch the
        project will refuse is refused before any entry is added. The batch is checked again
        on the sessions once they are read.
        """
        self._native_rule([_ImportFact.of_ref(r) for r in refs], set_up=True)

    def check_native_import(self, session: Session) -> None:
        """The read-only check of every import (:meth:`import_ref`): no mixing, and a native
        session in the project's unit once that unit is confirmed. Never changes the manifest;
        :meth:`validation_issues` reports a project that is not set up."""
        self._native_rule([_ImportFact.of_session(session)], set_up=False)

    def _native_rule(
        self, batch: list[_ImportFact], *, set_up: bool, batch_ids: Sequence[str] = ()
    ) -> dict[str, Any] | None:
        """Raise when *batch* may not join the project; else the calibration update the add
        makes (*set_up*), or None."""
        from track2data.readers.native3d import NATIVE_3D_READERS

        in_batch = {*batch_ids, *(f.session_id for f in batch)}
        existing = [r for r in self._manifest.sessions if r.session_id not in in_batch]
        native_before = [r.session_id for r in existing if r.reader in NATIVE_3D_READERS]
        pixel_before = [r.session_id for r in existing if r.reader not in NATIVE_3D_READERS]
        natives = [f for f in batch if f.native]
        pixels = [f for f in batch if not f.native]
        if natives and self._manifest.mode.dimension == "3d":
            first = natives[0]
            raise ImportError_(
                f"Session {first.session_id!r} is a native 3-D session ({first.reader}), and "
                "this is a 3-D project of top and side pixel recordings to be fused",
                code="NATIVE_3D_MIXED",
                subject=first.session_id,
                remediation="Add native 3-D files to a 2-D project of their own; a fused 3-D "
                "project holds pixel sessions only.",
            )
        remedy = (
            "A project holds either pixel-tracked or native 3-D sessions; add these to a "
            "project of their own."
        )
        if natives and (pixel_before or pixels):
            first = natives[0]
            others = [
                *((r.session_id, r.reader) for r in existing if r.reader not in NATIVE_3D_READERS),
                *((f.session_id, f.reader) for f in pixels),
            ]
            tracked = [i for i, reader in others if reader]
            unread = [i for i, reader in others if not reader]
            parts: list[str] = []
            if tracked:
                parts.append(
                    f"{', '.join(repr(o) for o in tracked)} pixel-tracked "
                    f"({'is' if len(tracked) == 1 else 'are'} in this project or added with it)"
                )
            if unread:
                parts.append(
                    f"{', '.join(repr(o) for o in unread)} "
                    f"{'is' if len(unread) == 1 else 'are'} not a native 3-D file "
                    "(no native reader recognised it)"
                )
            raise ImportError_(
                f"Session {first.session_id!r} is a native 3-D session ({first.reader}), and "
                + " and ".join(parts),
                code="NATIVE_3D_MIXED",
                subject=first.session_id,
                remediation=remedy,
            )
        if pixels and native_before:
            first = pixels[0]
            what = (
                f"is a pixel-tracked session ({first.reader})"
                if first.reader
                else "is not a native 3-D file (no native reader recognised it)"
            )
            raise ImportError_(
                f"Session {first.session_id!r} {what}, "
                f"and this project holds native 3-D sessions ({', '.join(native_before)})",
                code="NATIVE_3D_MIXED",
                subject=first.session_id,
                remediation=remedy,
            )
        if not natives:
            return None
        cfg = self._manifest.calibration
        first = natives[0]
        # One water column serves every session, so they must share the vertical axis it is
        # entered on (flip may differ: it is compensated per session).
        from track2data.readers.native3d import ref_vertical_axis

        axes = [
            (r.session_id, ref_vertical_axis(r))
            for r in existing
            if r.reader in NATIVE_3D_READERS
        ]
        axes += [(f.session_id, f.vertical_axis) for f in natives]
        axis_ref = axes[0]
        for other_id, other_axis in axes[1:]:
            if other_axis != axis_ref[1]:
                raise ImportError_(
                    f"Sessions {axis_ref[0]!r} and {other_id!r} have different vertical axes, "
                    f"{axis_ref[1]!r} and {other_axis!r}; the project's water column is entered "
                    "on one axis",
                    code="NATIVE_3D_AXIS_MISMATCH",
                    subject=other_id,
                    remediation=f"Add it again with vertical_axis = {axis_ref[1]!r}, or add the "
                    "files to projects of their own.",
                )
        for other in natives[1:]:
            if other.unit != first.unit:
                raise ImportError_(
                    f"Sessions {first.session_id!r} and {other.session_id!r} were converted to "
                    f"different units, {first.unit!r} and {other.unit!r}; a project has one "
                    "length unit",
                    code="NATIVE_3D_UNIT_MISMATCH",
                    subject=other.session_id,
                    remediation="Add them with the same target_unit.",
                )
        unit = first.unit
        label = cfg.length_unit_label
        compare = bool(native_before) if set_up else cfg.length_unit_confirmed_by_user
        if compare and unit != label:
            raise ImportError_(
                f"Session {first.session_id!r} was converted to {unit!r}, but this project's "
                f"length unit is {label!r}",
                code="NATIVE_3D_UNIT_MISMATCH",
                subject=first.session_id,
                remediation=f"Add it again with target_unit = {label!r}, or set the project's "
                "length unit on the Calibration screen.",
            )
        if not set_up or native_before:
            return None
        wanted = {
            "mode": "session",
            "length_unit_label": unit,
            "length_unit_confirmed_by_user": True,
        }
        if all(getattr(cfg, key) == value for key, value in wanted.items()):
            return None
        return wanted

    def _apply_import_settings(self, session: Session) -> Session:
        """Settings that act on a freshly read session: blob-derived body lengths, tracker
        corrections and the video override. The one place they are applied, so a saved reader
        and an auto-detected one behave the same. Blob files are idtracker.ai's, so other
        readers' sessions skip the enrichment (the video override still applies)."""
        allow_pickle = self._manifest.security.allow_pickle_trajectories
        blob_capable = session.reader.startswith("idtrackerai")

        if self._manifest.calibration.body_length_source == "blobs" and blob_capable:
            if allow_pickle:
                from track2data.readers.idtrackerai.blobs import (
                    enrich_session_with_blob_body_length,
                )

                session = enrich_session_with_blob_body_length(
                    session, allow_pickle=True
                )
                if session.blob_body_length_source_file is None:
                    logger.warning(
                        "Session %s: body_length_source='blobs' but no usable "
                        "blob pickle was found; keeping the session-wide "
                        "body length.",
                        session.session_id,
                    )
            else:
                logger.warning(
                    "body_length_source='blobs' needs "
                    "security.allow_pickle_trajectories (the blob file is a "
                    "pickle); keeping the session-wide body length for %s.",
                    session.session_id,
                )

        if self._manifest.blob_diagnostics and blob_capable:
            if allow_pickle:
                from track2data.readers.idtrackerai.blobs import (
                    enrich_session_with_blob_corrections,
                )

                session = enrich_session_with_blob_corrections(
                    session, allow_pickle=True
                )
            else:
                logger.warning(
                    "blob_diagnostics needs security.allow_pickle_trajectories "
                    "(the blob file is a pickle); D-15 will be NaN for %s.",
                    session.session_id,
                )

        return self._apply_video_override(session)

    def _apply_video_override(self, session: Session) -> Session:
        """Point *session* at the replacement video the manifest records under its id, when
        that file exists. Only the path changes; fps, size and frame count stay."""
        override = self._manifest.video_overrides.get(session.session_id)
        if override is not None and Path(override).exists():
            session = session.model_copy(
                update={"video": session.video.model_copy(update={"path": Path(override)})}
            )
        return session

    def set_video_path(self, session_id: str, path: Path) -> None:
        """Point *session_id* at its real video file (the "Locate video..." fix).

        idtracker.ai records the machine-specific absolute path the video had
        when it was tracked, which is usually unreachable elsewhere
        (IDT_VIDEO_PATH_UNREACHABLE). The choice is stored in the manifest so
        it only has to be made once per project.
        """
        path = Path(path)
        if not path.is_file():
            raise FileNotFoundError(f"Video file not found: {path}")
        if session_id not in {r.session_id for r in self._manifest.sessions}:
            raise KeyError(f"No session {session_id!r} in this project")
        overrides = {**self._manifest.video_overrides, session_id: path}
        self._manifest = self._manifest.model_copy(update={"video_overrides": overrides})

    def import_ref(self, ref: SessionRef) -> Session:
        """Import the session a manifest entry describes, and check it may be in this project.

        :meth:`read_ref`, then :meth:`check_native_import` (read-only: a native 3-D session
        mixed with pixel ones, or in another unit than the project's confirmed one, is
        refused; the manifest is never changed here, so a run or a validation cannot rewrite
        the project).
        """
        session = self.read_ref(ref)
        self.check_native_import(session)
        return session

    def read_ref(self, ref: SessionRef) -> Session:
        """Read the session a manifest entry describes, without the project checks.

        An entry that records its reader replays that choice, with its saved options, instead of
        detecting again. One that does not (a manifest from before readers could be chosen) is
        auto-detected through :meth:`import_session`, exactly as it always was. A recorded
        reader that is not installed is an error and never a quiet fall back to detection: a
        different reader could read the same files into different numbers.

        Either way the session takes the entry's id, so the output directory, the metadata join
        and the export all key on one name whatever id the reader derived from the files.
        """
        if ref.reader is None:
            # Settings are applied inside import_session, once; only the override is looked
            # up again below, because the manifest keys it by the entry's id and the reader
            # may have derived another.
            session = self.import_session(ref.folder)
            session = session.model_copy(update={"session_id": ref.session_id})
            return self._apply_panel(self._apply_video_override(session), ref)
        try:
            session = read_session(
                Path(ref.folder),
                reader=ref.reader,
                options=ref.reader_options,
                allow_pickle=self._manifest.security.allow_pickle_trajectories,
            )
        except ImportError_ as exc:
            if exc.code != "READER_UNKNOWN":
                raise
            raise ImportError_(
                f"Session {ref.session_id!r} was added with reader {ref.reader!r}, "
                "which is not available here",
                code="READER_NOT_AVAILABLE",
                subject=ref.reader,
                remediation="Install the plug-in that provides this reader, or remove the "
                "session and add it again so a reader is detected afresh.",
            ) from exc
        session = session.model_copy(update={"session_id": ref.session_id})
        return self._apply_panel(self._apply_import_settings(session), ref)

    @staticmethod
    def _apply_panel(session: Session, ref: SessionRef) -> Session:
        """Cut *session* to the entry's panel, the last step of reading it (no panel: as is).

        Raises ValueError when the panel does not fit inside the video.
        """
        if ref.panel is None:
            return session
        from track2data.views.panels import apply_panel

        return apply_panel(session, ref.panel)

    def import_sessions(
        self, *, progress: ProgressCallback | None = None
    ) -> list[Session]:
        """Import all sessions listed in ``manifest.sessions``.

        Raises on the first session that fails to import -- FR-IMP-3
        requires failures be flagged with an actionable message, never
        silently dropped (see issue #7: this used to catch, log, and
        continue, so a bad session in a project was invisible unless
        someone happened to check the log). This is the "import
        everything, or tell me exactly what's wrong" entry point for
        direct/CLI use. ``Engine.run()`` does NOT call this method for
        its own batch resilience -- it imports each session individually
        inside ``_run_one_unit`` so one bad session is captured as
        that session's ``SessionRunResult.error`` instead of aborting an
        entire multi-session run.
        """
        sessions: list[Session] = []
        refs = self._manifest.sessions
        for i, ref in enumerate(refs):
            emit(
                progress,
                ProgressEvent(
                    stage="import",
                    current=i + 1,
                    total=len(refs),
                    session_id=ref.session_id,
                    message=f"Importing {ref.session_id}",
                ),
            )
            # Each entry is checked read-only (import_ref). Nothing is set up here: every entry
            # was in the project before the call, so none is an add, and a project that is not
            # set up stays so (validate says why) rather than being rewritten.
            sessions.append(self.import_ref(ref))
        return sessions

    # ── preprocessed-session cache ─────────────────────────────────────────

    #: Bump when PreprocessedSession's layout or preprocessing semantics change.
    _CACHE_SCHEMA = 7

    def _cache_key(self, ref: SessionRef) -> tuple[Any, str] | None:
        """(store, key) for the session *ref* describes, or None when caching is
        off or impossible.

        The key is the reader that reads it, the options that reader was given, the
        folder's fingerprint and the configs. The reader is the one the entry saved, or
        the one detected for an entry that saved none. The options are in the key because
        they are inputs the files do not record: the same folder read at 25 fps and at
        50 fps is two different sessions.
        """
        if self._cache_dir is None:
            return None
        from track2data import __version__
        from track2data.cache.store import CacheStore
        from track2data.core.hashing import dict_sha256, folder_fingerprint
        from track2data.readers import detect_reader

        reader_name = ref.reader
        if reader_name is None:
            detected = detect_reader(ref.folder)
            if detected is None:
                return None
            reader_name = detected.name
        m = self._manifest
        payload: dict[str, Any] = {
            "schema": self._CACHE_SCHEMA,
            "app": __version__,
            "reader_options": ref.reader_options,
            "import_settings": self._import_settings_fingerprint(ref),
            "preprocess": m.preprocess.model_dump(mode="json"),
            "calibration": m.calibration.model_dump(mode="json"),
            "zones": m.zones.model_dump(mode="json"),
        }
        if ref.panel is not None:
            # Only when set, so the keys of sessions without a panel stay valid.
            payload["panel"] = ref.panel.model_dump(mode="json")
        config_hash = dict_sha256(payload)
        store = CacheStore(self._cache_dir)
        return store, store.key(reader_name, folder_fingerprint(ref.folder), config_hash)

    def _import_settings_fingerprint(self, ref: SessionRef) -> dict[str, Any]:
        """The project settings, besides the configs, that change what importing *ref* returns.

        The cache holds the imported session along with its preprocessed arrays, so any
        setting :meth:`_apply_import_settings` acts on has to be in the key, or a rerun
        after changing it would be served the old session. Pickle permission decides whether
        the blob enrichment can happen at all. The video override is keyed by the manifest's
        id for this entry, so another session's override never invalidates this one; whether
        the file exists is part of it because a missing file is ignored on import.
        """
        m = self._manifest
        override = m.video_overrides.get(ref.session_id)
        fingerprint: dict[str, Any] = {
            "allow_pickle_trajectories": m.security.allow_pickle_trajectories,
            "blob_diagnostics": m.blob_diagnostics,
            "video_override": (
                None if override is None else [str(override), Path(override).exists()]
            ),
        }
        # The user's identity-free answer decides whether gaps may be bridged across tracking
        # intervals during preprocessing. Only when set, so existing keys stay valid.
        identity_free = self._identity_free_override(ref.session_id)
        if identity_free is not None:
            fingerprint["identity_free_override"] = identity_free
        return fingerprint

    def preprocess_ref(self, ref: SessionRef) -> PreprocessedSession:
        """Preprocess the session a manifest entry describes, reusing/filling the cache
        when ``cache_dir`` is set. For callers (e.g. the GUI's trajectory viewer) that
        need the arrays but are not running the whole pipeline. A run and the viewer
        share cache entries, because both key on the entry's reader and options."""
        psess = self._cache_get(ref)
        if psess is None:
            psess = self.preprocess(self.import_ref(ref))
            self._cache_put(ref, psess)
        return psess

    def preprocess_folder(self, folder: Path) -> PreprocessedSession:
        """Like :meth:`preprocess_ref` for a folder that is not a manifest entry: its
        reader is detected and no options are saved for it."""
        folder = Path(folder)
        ref = SessionRef(
            session_id=default_session_id(folder.resolve()), folder=folder, sha256=""
        )
        return self.preprocess_ref(ref)

    def _cache_get(self, ref: SessionRef) -> PreprocessedSession | None:
        keyed = self._cache_key(ref)
        if keyed is None:
            return None
        store, key = keyed
        obj = store.get_object(key)
        if not isinstance(obj, PreprocessedSession):
            return None
        # The entry is keyed by what was read, not by what the session is called: the same
        # files may have been cached under another id (a renamed session, the viewer).
        if obj.session.session_id == ref.session_id:
            return obj
        session = obj.session.model_copy(update={"session_id": ref.session_id})
        return dataclasses.replace(obj, session=session)

    def _cache_put(self, ref: SessionRef, psess: PreprocessedSession) -> None:
        try:
            keyed = self._cache_key(ref)
            if keyed is not None:
                keyed[0].put_object(keyed[1], psess)
        except Exception:
            logger.warning("Could not write preprocessed-session cache.", exc_info=True)

    # ── preprocessing ──────────────────────────────────────────────────────

    def preprocess(self, session: Session) -> PreprocessedSession:
        """
        Apply the full preprocessing pipeline then calibration and zones.

        Steps:
          1. ``preprocess.pipeline.run`` → gap fill, jump detect, identity
             switch, smoothing, coverage validation, kinematics.
          2. Calibration (scalar or body-length) if configured.
          3. Zone assignment if zones are configured.

        Steps 2 and 3 run after step 1 has already produced the step
        report. A failure in either still propagates -- silently
        continuing would emit pixel-unit or zone-less results as if they
        were fine -- but it propagates as a ``PreprocessStageError``
        carrying that report, so callers can surface the step log instead
        of losing it to where the exception happened to be raised.
        """
        from track2data.preprocess.pipeline import run as pp_run

        problem = timeline_problem(session.tracking_intervals, int(session.raw_xy.shape[0]))
        if problem is not None:
            logger.warning(
                "Session %s: %s; frame numbers and times fall back to the stored row position "
                "and are not verified video times.",
                session.session_id,
                problem,
            )
        psess = pp_run(
            session,
            self._manifest.preprocess,
            check=self._cancel_check,
            bridge_allowed=not self.identity_free_for(session),
        )
        return self.apply_calibration_and_zones(psess)

    def _require_native_session_mode(self, session: Session) -> None:
        """Refuse a native 3-D session (no pixel frame) in a project not in session
        calibration: its coordinates are already in the project unit, and another mode would
        turn them into wrong numbers. Raised at preprocess and compute time, so ``t2d run``
        (which does not stop on validation issues) refuses it too."""
        if session.has_pixel_frame or self._manifest.calibration.mode == "session":
            return
        from track2data.core.errors import CalibrationError

        raise CalibrationError(
            f"Session {session.session_id!r} is a native 3-D session, and this project's "
            f"calibration mode is {self._manifest.calibration.mode!r}: "
            + NATIVE_3D_NEEDS_SESSION_CALIBRATION,
            code="NATIVE_3D_NEEDS_SESSION_CALIBRATION",
            subject=session.session_id,
            remediation="Set calibration to Session on the Calibration page.",
        )

    def apply_calibration_and_zones(
        self, psess: PreprocessedSession
    ) -> PreprocessedSession:
        """Steps 2 and 3 of :meth:`preprocess`, on an already-preprocessed session.

        Separated so a caller that ran the pipeline itself -- the
        sensitivity sweep re-runs it once per grid point -- gets the same
        calibration and zone treatment as a normal run rather than a
        re-implementation of it that could drift.
        """
        session = psess.session
        self._require_native_session_mode(session)
        # The tracker's own body length is calibration-independent, so *_bl
        # metrics work whichever mode is chosen. Body-length calibration below
        # then applies its own validation on top of the same values. Done here
        # rather than in preprocess() so a caller that ran the pipeline itself
        # (the sensitivity sweep) gets it too.
        if session.body_length_px is not None:
            psess.body_length_px = np.asarray(session.body_length_px, dtype=np.float64).copy()
        try:
            # Calibration.
            cfg = self._manifest.calibration
            if cfg.mode == "scalar" and cfg.px_per_cm is not None:
                from track2data.calibration.scalar import apply_scalar_calibration
                psess = apply_scalar_calibration(psess, cfg)
            elif cfg.mode == "bodylength":
                try:
                    from track2data.calibration.bodylength import (
                        apply_bodylength_calibration,
                    )
                    psess = apply_bodylength_calibration(psess, cfg)
                except Exception as exc:
                    # Not fatal (the session is exported uncalibrated), but recorded on
                    # the session's own step log so the README, sessions.csv and the run
                    # result say so -- also when this session is later served from cache.
                    logger.warning(
                        "Body-length calibration failed for session %s; it is exported "
                        "uncalibrated.", session.session_id, exc_info=True,
                    )
                    psess.report.steps.append(
                        PPStepResult(
                            step_name=CALIBRATION_FAILED_STEP,
                            affected_frames=0,
                            affected_per_individual=[],
                            notes=(
                                f"Body-length calibration failed ({type(exc).__name__}: "
                                f"{exc}); this session is exported uncalibrated."
                            ),
                        )
                    )
            elif cfg.mode == "session":
                # Deliberately not caught-and-skipped like bodylength
                # above: a missing length_unit here means Engine.validate()
                # should already have blocked the run (fail loudly, name
                # the sessions) rather than silently emitting uncalibrated
                # output under a mode the user explicitly chose because
                # they wanted per-session calibration.
                from track2data.calibration.session_unit import apply_session_calibration
                psess = apply_session_calibration(psess, cfg)

            # A native 3-D session's depth comes from its water column, once that is known.
            if cfg.water_column is not None and psess.z is not None:
                from track2data.calibration.water_column import apply_water_column
                psess = apply_water_column(psess, cfg.water_column)

            # Zone assignment.
            zone_set = self._manifest.zones
            if zone_set.rois:
                from track2data.zones.geometry import assign_zones
                main_zone, sec_zone = assign_zones(psess.xy, zone_set)
                from dataclasses import replace
                psess = replace(psess, main_zone=main_zone, sec_zone=sec_zone)
        except Exception as exc:
            from track2data.core.errors import PreprocessStageError
            raise PreprocessStageError(
                f"Preprocessing succeeded but a later stage failed: {exc}",
                report=psess.report,
                subject=session.session_id,
                remediation=(
                    "Check the calibration and zone settings for this project; "
                    "the preprocessing step log is attached to this result."
                ),
            ) from exc

        return psess

    # ── metrics ────────────────────────────────────────────────────────────

    def _effective_cfg(
        self, metric_cls: type[Metric], psess: PreprocessedSession
    ) -> dict[str, Any]:
        """Build the cfg dict passed to metric_cls().compute().

        Layered, lowest to highest precedence:
          1. The metric's own MetricParameter defaults.
          2. MetricSelection.config[metric_id] -- the user's ⚙-dialog
             overrides, for non-derived parameters only.
          3. This session's own derived values (metrics/derived.py) --
             never user-settable, so they always win, even against a
             stale/hand-edited manifest that tries to set one.
          4. For metrics with ``uses_kinematics_cfg`` (IL-17), the project's
             KinematicsCfg under ``cfg["kinematics"]``: the estimator the
             pipeline used, not user-settable per metric.

        Metric.compute(session, cfg) has accepted this dict since it
        was written, but nothing ever called it with one -- every
        cfg-reading branch in every metric was dead code, and Z-2
        (Area-Corrected Occupancy) always returned an empty DataFrame
        as a direct result. This is the plumbing that was missing.
        """
        from track2data.metrics.derived import derive_metric_params

        cfg: dict[str, Any] = {}
        derived_names = {p.name for p in metric_cls.parameters if p.derived}
        for param in metric_cls.parameters:
            if not param.derived and param.default is not None:
                cfg[param.name] = param.default

        overrides = self._manifest.metrics.config.get(metric_cls.id, {})
        for key, value in overrides.items():
            # `is not None` on both layers, not just the defaults one. A
            # metric tests `"key" in cfg` before reading, so a None here
            # passes that check and then fails the conversion -- and
            # compute_metrics() logs and drops the metric, so the export
            # is silently missing it. Absent means "unset", which is what
            # a null in the manifest is trying to say.
            if key not in derived_names and value is not None:
                cfg[key] = value

        cfg.update(derive_metric_params(metric_cls.id, psess, self._manifest.zones))
        if metric_cls.uses_kinematics_cfg:
            # The estimator the pipeline used for ``psess.kinematics`` (not user-settable here).
            cfg["kinematics"] = self._manifest.preprocess.kinematics.model_dump()
        return cfg

    def native_3d_provenance(
        self, session: Session, psess: PreprocessedSession | None = None
    ) -> dict[str, Any] | None:
        """What the export README says about a native 3-D file: the file's unit and the
        project's, the vertical axis, the flip and the water column (None when not set), and with
        a water column and *psess* the number of samples that fell outside it; None for a session
        that has a pixel frame."""
        if session.has_pixel_frame:
            return None
        attrs = dict((session.raw_attrs or {}).get("native_3d") or {})
        wc = self._manifest.calibration.water_column
        outside = None
        if wc is not None and psess is not None and psess.depth_outside is not None:
            outside = int(sum(int(n) for n in psess.depth_outside))
        provenance: dict[str, Any] = {
            "source_unit": attrs.get("source_unit"),
            "target_unit": attrs.get("target_unit") or session.coordinate_unit,
            "vertical_axis": attrs.get("vertical_axis"),
            "flip": bool(attrs.get("flip", False)),
            "water_column": (
                {"surface_z": wc.surface_z, "floor_z": wc.floor_z} if wc is not None else None
            ),
        }
        if outside is not None:
            provenance["outside_samples"] = outside
        return provenance

    def identity_free_for(
        self, session: Session, explicit: bool | None = None
    ) -> bool:
        """Whether *session* must be treated as identity-free.

        Precedence: an explicit answer from the caller, else the user's
        override for that session, else the session file's own
        ``track_wo_identities``.

        The session file -- not ``SessionRef.track_wo_identities`` -- is the
        fallback on purpose. That field is a *cache* of this same value,
        filled by the GUI's background probe, and it stays None on any path
        that has no probe: a hand-edited manifest, ``track2data init``, or
        any CLI run. Resolving from the cache would mean the CLI silently
        ignored a session that idtracker.ai had declared identity-free,
        which is precisely the case this gate exists for. Only the override
        is genuinely manifest-only state, because only a human can author it.

        ``SessionRef.is_identity_free()`` is the matching predicate for
        callers with no Session in hand (the metrics screen, ``validate()``),
        where the cache is all there is.
        """
        if explicit is not None:
            return explicit
        for ref in self._manifest.sessions:
            if (
                ref.session_id == session.session_id
                and ref.identity_free_override is not None
            ):
                return ref.identity_free_override
        return session.track_wo_identities is True

    def _identity_free_override(self, session_id: str) -> bool | None:
        """The user's own identity-free answer for *session_id*, None when they gave none."""
        for ref in self._manifest.sessions:
            if ref.session_id == session_id:
                return ref.identity_free_override
        return None

    def identity_skipped_metrics(self, identity_free: bool) -> dict[str, str]:
        """Selected metric ids that an identity-free session must not run,
        mapped to the reason, for the export record.

        Empty when *identity_free* is False, so the normal path costs
        nothing. Diagnostics are deliberately absent: they are the evidence
        for *why* these were skipped and are always computed.
        """
        if not identity_free:
            return {}
        from track2data.metrics import get

        reason = (
            "session is identity-free (tracked without identification, or "
            "marked identity-free by the user): the row index is a per-frame "
            "detection slot, not a persistent animal"
        )
        selected = [
            *self._manifest.metrics.individual,
            *self._manifest.metrics.group,
            *self._manifest.metrics.zone,
        ]
        skipped: dict[str, str] = {}
        for mid in selected:
            cls = get(mid)
            if cls is not None and cls.requires_identity:
                skipped[mid] = reason
        return skipped

    def camera_view_for(self, session: Session | None = None) -> CameraView:
        """The camera view *session* was recorded from.

        Project-level today. Every caller asks here rather than reading the manifest, so a
        per-session view (a project mixing top and side recordings) is a change to this one
        method.
        """
        return self._manifest.scene.camera_view

    def camera_view_for_psess(self, psess: PreprocessedSession) -> CameraView:
        """The view metrics are gated on for *psess*: a fused session (it has a depth) and a
        native 3-D one (it has a ``z``) are top-view, anything else is read from its session."""
        if psess.depth is not None or psess.z is not None:
            return "top"
        return self.camera_view_for(psess.session)

    def _pair_inputs(self, pair: ViewPair) -> tuple[PreprocessedSession, PreprocessedSession]:
        from track2data.core.errors import Track2DataError
        from track2data.fusion.fuse import FusionError

        by_id = {ref.session_id: ref for ref in self._manifest.sessions}
        for sid in (pair.top_session_id, pair.side_session_id):
            if sid not in by_id:
                raise FusionError(f"session not in the project: {sid}")
        loaded = []
        for sid in (pair.top_session_id, pair.side_session_id):
            try:
                loaded.append(self.preprocess_ref(by_id[sid]))
            except OperationCancelled:
                raise
            except Track2DataError as exc:
                raise FusionError(f"session {sid} could not be read: {exc}") from exc
        return loaded[0], loaded[1]

    def fuse_pair(self, pair: ViewPair) -> FusedSession:
        """Fuse a matched top/side pair into one session with a depth (see ``track2data.fusion``).

        Both sessions come through :meth:`preprocess_ref` (cached); nothing is stored, so a
        changed setting or offset always gives a fresh result. Raises ``FusionError``.
        """
        from track2data.fusion.fuse import fuse

        top, side = self._pair_inputs(pair)
        same_video = self._manifest.mode.layout == "single_video_two_panels"
        return fuse(top, side, pair, same_video=same_video)

    def fuse_all(
        self,
    ) -> tuple[dict[tuple[str, str], FusedSession], dict[tuple[str, str], str]]:
        """Fuse every pair that has fusion settings: results and error messages, both keyed by
        ``(top_id, side_id)``. Pairs without settings are skipped; a failing pair is reported,
        not raised."""
        from track2data.fusion.fuse import FusionError

        results: dict[tuple[str, str], FusedSession] = {}
        errors: dict[tuple[str, str], str] = {}
        for pair in self._manifest.view_pairs:
            if pair.fusion is None:
                continue
            key = (pair.top_session_id, pair.side_session_id)
            try:
                results[key] = self.fuse_pair(pair)
            except FusionError as exc:
                errors[key] = str(exc)
            except Exception as exc:  # one bad pair must not hide the others
                errors[key] = f"{type(exc).__name__}: {exc}"
        return results, errors

    def suggest_offset(self, pair: ViewPair) -> int | None:
        """The frame offset that best aligns the pair's views, or ``None`` (also when the pair
        cannot be fused). For the fusion dialog, on a worker thread."""
        from track2data.fusion.agreement import suggest_offset

        if self._manifest.mode.layout == "single_video_two_panels":
            return None  # fusion forces the offset to 0 for one video
        try:
            top, side = self._pair_inputs(pair)
            return suggest_offset(top, side, pair)
        except Exception:  # FusionError or anything unexpected: no suggestion
            return None

    def view_skipped_metrics(
        self, session: Session | None = None, *, psess: PreprocessedSession | None = None
    ) -> dict[str, str]:
        """Selected metric ids the camera view rules out, mapped to the reason. With *psess* the
        view is that session's (a fused one is top-view) and a depth metric is allowed when it
        has depth. A native 3-D session (a ``z``) has 3-D data; its depth is the water
        column's. A native session without *psess* is answered from the manifest, which knows
        the water column."""
        from track2data.metrics import get
        from track2data.metrics.availability import (
            manifest_depth_scale,
            manifest_view,
            view_skipped_metrics,
        )

        selected = [
            *self._manifest.metrics.individual,
            *self._manifest.metrics.group,
            *self._manifest.metrics.zone,
        ]
        scale = manifest_depth_scale(self._manifest)
        if psess is None:
            if session is None or not session.has_pixel_frame:
                view, has_depth = manifest_view(self._manifest)
                return view_skipped_metrics(
                    selected, view, get, has_depth=has_depth, depth_scale=scale
                )
            return view_skipped_metrics(
                selected, self.camera_view_for(session), get, depth_scale=scale
            )
        scale.update(
            has_depth=psess.depth is not None or psess.z is not None,
            px_per_cm=psess.px_per_cm,
            depth_height_cm=psess.depth_height_cm,
        )
        if psess.z is not None:
            scale.update(
                dimension="3d",
                native_3d=True,
                native_several_animals=psess.xy.shape[1] >= 2,
            )
        return view_skipped_metrics(
            selected,
            self.camera_view_for_psess(psess),
            get,
            has_depth=psess.depth is not None,
            depth_scale=scale,
        )

    def skipped_metrics(
        self,
        identity_free: bool,
        session: Session | None = None,
        *,
        psess: PreprocessedSession | None = None,
    ) -> dict[str, str]:
        """Every selected metric id this session must not run, mapped to the reason, for the
        export record: the identity gate and the camera-view gate together. A metric that both
        gates rule out carries both reasons."""
        skipped = self.identity_skipped_metrics(identity_free)
        for mid, reason in self.view_skipped_metrics(session, psess=psess).items():
            skipped[mid] = f"{skipped[mid]}; also {reason}" if mid in skipped else reason
        return skipped

    def _bin_seconds(self) -> float | None:
        minutes = self._manifest.metrics.timepoint_minutes
        return float(minutes) * 60.0 if minutes and minutes > 0 else None

    @staticmethod
    def _compute_one(
        cls: type[Metric], psess: PreprocessedSession, cfg: dict[str, Any], identity_free: bool
    ) -> Any:
        """One metric on one (whole or sliced) session. Occupancy-style zone
        metrics are pooled over detection slots on identity-free sessions."""
        if identity_free and cls.pools_when_identity_free:
            from track2data.metrics.zone import pooled_view

            df = cls().compute(pooled_view(psess), cfg)
            return df.drop(columns=["individual_id"], errors="ignore")
        return cls().compute(psess, cfg)

    def _compute_windowed(
        self,
        cls: type[Metric],
        psess: PreprocessedSession,
        cfg: dict[str, Any],
        windows: list[Any],
        identity_free: bool,
    ) -> Any:
        """Run *cls* on each time window and stack the results.

        *cfg* (derived on the whole session by the caller) is extended with
        whatever the metric derives from the data itself, resolved once on the
        whole session, so every bin uses the same threshold.
        """
        import pandas as pd

        from track2data.metrics.binning import slice_psess

        window_cfg = {**cfg, **cls.resolve_for_windows(psess, cfg)}
        parts = []
        for w in windows:
            if self._cancel_check is not None:
                self._cancel_check()
            df = self._compute_one(
                cls, slice_psess(psess, w.start_row, w.stop_row), window_cfg, identity_free
            )
            parts.append(_with_bin_columns(df, w))
        non_empty = [p for p in parts if not p.empty]
        if not non_empty:
            return parts[0] if parts else pd.DataFrame()
        return pd.concat(non_empty, ignore_index=True)

    def _with_whole_session_z_speed(
        self, psess: PreprocessedSession, skipped: Any
    ) -> PreprocessedSession:
        """*psess* with ``z_speed`` set from the whole session's Z, when a metric needs it.

        Runs before any window is cut, so a binned run slices the series with the session (as it
        does the kinematics) instead of re-estimating the derivative inside each bin. Only when a
        selected, not skipped metric has ``uses_kinematics_cfg`` (IL-17) and the session has a Z
        and a cm scale (fused and native 3-D alike); otherwise *psess* is returned unchanged.
        The caller's session is not modified.
        """
        from track2data.metrics import get
        from track2data.metrics.geometry3d import vertical_speed

        sel = self._manifest.metrics
        wanted = False
        for mid in (*sel.individual, *sel.group, *sel.zone):
            cls = get(mid)
            if cls is not None and cls.uses_kinematics_cfg and mid not in skipped:
                wanted = True
        if not wanted:
            return psess
        vz = vertical_speed(psess, self._manifest.preprocess.kinematics)
        return psess if vz is None else dataclasses.replace(psess, z_speed=vz)

    def _log_depth_scale_skip(self, metric_id: str, reason: str, session_id: str) -> None:
        """Log (or, inside :meth:`_aggregated_skip_log`, tally) one depth-scale metric skip."""
        if self._skip_tally is not None:
            self._skip_tally.setdefault((metric_id, reason), []).append(session_id)
            return
        logger.warning("Skipping metric %s for session %s: %s.", metric_id, session_id, reason)

    @contextlib.contextmanager
    def _aggregated_skip_log(self) -> Iterator[None]:
        """Collect the depth-scale skip warnings of every :meth:`compute_metrics` call inside
        the block and log one line per ``(metric, reason)`` with the sessions it affected when
        the block ends (also on an error or a cancellation). ``run()`` opens it, so a run logs
        "IL-16 skipped for 12 sessions: ..." once instead of once per session; a direct
        ``compute_metrics`` call outside a run still logs its own skip at once. A nested scope
        joins the outer one. A parallel run (``n_workers > 1``) does not benefit: its workers
        call ``_run_one_unit`` directly and never open the scope, so they log per session and the
        parent logs nothing for these skips (as before the aggregation)."""
        if self._skip_tally is not None:
            yield
            return
        self._skip_tally = {}
        try:
            yield
        finally:
            tally, self._skip_tally = self._skip_tally, None
            for (metric_id, reason), sessions in sorted(tally.items()):
                if len(sessions) == 1:
                    logger.warning(
                        "Skipping metric %s for session %s: %s.", metric_id, sessions[0], reason
                    )
                    continue
                shown = ", ".join(sessions[:5]) + (", ..." if len(sessions) > 5 else "")
                logger.warning(
                    "%s skipped for %d sessions (%s): %s.",
                    metric_id, len(sessions), shown, reason,
                )

    def compute_metrics(
        self,
        psess: PreprocessedSession,
        *,
        identity_free: bool | None = None,
        failures: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        """
        Compute all selected metrics for *psess*.

        Returns a dict mapping metric_id to a ``pd.DataFrame``.
        Diagnostic metrics (D-1..D-6) are always computed.

        Two guards drop selected metrics for a session:

        * ``Session.exclusive_rois`` is True -> group metrics (see below).
        * the session is identity-free -> every metric whose
          ``requires_identity`` is True. On such a session the row index is
          a per-frame detection slot rather than a persistent animal, so
          any metric that follows an individual across frames returns a
          number that looks publishable and means nothing. The GUI has
          promised this skip in a tooltip since the metrics screen was
          written; this is where it actually happens.

        *identity_free* forces the verdict for callers that already know it
        (``_run_one_unit`` passes the user's override, which may itself
        be None); None resolves it via ``identity_free_for()``.

        During ``run()`` the run's *cancel_check* is called before each
        selected metric, so a cancellation request is noticed between
        metrics; ``OperationCancelled`` propagates out of this method.

        A selected metric that raises is logged and left out of the result;
        when *failures* is given, its id is recorded there with the exception
        text, so the export can say which metrics are missing and why.

        A 3-D project computes fused sessions only (``psess.depth`` is set); the plan itself is
        not rebuilt here, ``run()`` checks it once.
        """
        if self._manifest.mode.dimension == "3d" and getattr(psess, "depth", None) is None:
            raise ValueError("3-D projects compute fused sessions only")
        self._require_native_session_mode(psess.session)

        from track2data.metrics.diagnostic import compute_all_diagnostics

        results: dict[str, Any] = {}

        # Always-on diagnostics. Computed even for an identity-free session:
        # D-5 IdentityStability is precisely the record of that fact, so
        # suppressing the diagnostics would remove the evidence for the
        # skips below.
        results.update(
            compute_all_diagnostics(
                psess,
                identity_free_declared=self._identity_free_override(psess.session_id),
            )
        )

        sel = self._manifest.metrics

        is_identity_free = self.identity_free_for(psess.session, identity_free)
        identity_skipped = self.identity_skipped_metrics(is_identity_free)
        view_skipped = self.view_skipped_metrics(psess.session, psess=psess)
        skipped = self.skipped_metrics(is_identity_free, psess.session, psess=psess)
        if identity_skipped:
            logger.warning(
                "Skipping identity-dependent metrics (%s) for session %s: "
                "the session is identity-free, so per-individual results "
                "would not correspond to individual animals.",
                ", ".join(sorted(identity_skipped)),
                psess.session_id,
            )
        if view_skipped:
            depth_ids = self._depth_scale_ids(view_skipped)
            view_only = {m: r for m, r in view_skipped.items() if m not in depth_ids}
            if view_only:
                logger.warning(
                    "Skipping metrics (%s) for session %s: its camera view is %s%s, "
                    "which they are not meaningful for.",
                    ", ".join(sorted(view_only)),
                    psess.session_id,
                    self.camera_view_for_psess(psess),
                    _view_note(psess),
                )
            for mid in sorted(depth_ids):
                self._log_depth_scale_skip(mid, view_skipped[mid], psess.session_id)

        psess = self._with_whole_session_z_speed(psess, skipped)

        bin_seconds = self._bin_seconds()
        windows = None
        if bin_seconds is not None:
            from track2data.metrics.binning import bin_windows

            windows = bin_windows(psess, bin_seconds)

        def _run(metric_ids: list[str], *, binned: bool = True) -> None:
            from track2data.metrics import get
            for mid in metric_ids:
                if mid in skipped:
                    continue
                # Outside the try below: OperationCancelled must not be
                # swallowed as "metric failed; skipping".
                if self._cancel_check is not None:
                    self._cancel_check()
                cls = get(mid)
                if cls is None:
                    logger.warning("Metric %s not registered; skipping.", mid)
                    continue
                try:
                    cfg = self._effective_cfg(cls, psess)
                    if windows is not None and binned and cls.window_safe:
                        results[mid] = self._compute_windowed(
                            cls, psess, cfg, windows, is_identity_free
                        )
                        continue
                    results[mid] = self._compute_one(cls, psess, cfg, is_identity_free)
                    if windows is not None and binned:
                        # Not meaningful per window: one whole-session row, with
                        # empty bin columns so it never merges into a bin.
                        results[mid] = _with_bin_columns(results[mid], None)
                except OperationCancelled:
                    raise
                except Exception as exc:
                    logger.exception("Metric %s failed; skipping.", mid)
                    if failures is not None:
                        failures[mid] = f"{type(exc).__name__}: {exc}"

        _run(sel.individual)

        if psess.session.exclusive_rois is True and sel.group:
            # With exclusive_rois=True, identities are physically
            # partitioned by ROI (idtracker.ai_usage.md: "Treat each
            # separate ROI as a closed group of identities") -- animals in
            # different partitions can never interact, so every group
            # metric (nearest-neighbour distance, polarisation, cohesion,
            # ...) computed across the whole session is meaningless.
            # Skipping rather than silently producing publishable-looking
            # numbers; per-compartment group metrics (using
            # Session.identities_groups to know which identity is in which
            # partition) would be the correct fix but is a larger,
            # separate change than this guard.
            logger.warning(
                "Skipping group metrics (%s) for session %s: "
                "Session.exclusive_rois=True -- identities are physically "
                "partitioned, so cross-session group metrics are meaningless.",
                ", ".join(sel.group),
                psess.session_id,
            )
        else:
            _run(sel.group)

        _run(sel.zone)
        _run(sel.diagnostic, binned=False)

        for df in results.values():
            self._attach_metadata(df, psess, is_identity_free)

        return results

    def build_fish_by_frame(
        self, psess: PreprocessedSession, *, identity_free: bool | None = None
    ) -> Any:
        """
        Build the master per-frame DataFrame for *psess*.

        Columns: session_id, individual_id, frame, time_s, x_px, y_px,
                 was_interpolated, speed_px_s, heading_rad, main_zone, sec_zone.
        Calibrated columns added when psess.px_per_cm is set.
        individual_label/individual_color added when
        Session.identities_labels/identities_colors are present.
        was_interpolated is True where a position was originally missing
        and is now present after preprocessing -- see
        PreprocessedSession.was_interpolated.

        When ``MetricSelection.quality_threshold`` > 0, rows whose
        ``id_probabilities[frame, animal] < threshold`` have their position/
        kinematics columns masked to NaN (position and derived columns only
        -- session_id/individual_id/frame/time_s survive so the row can
        still be located). id_probability itself is always emitted as a
        column, masked or not, so the applied threshold is auditable from
        the export rather than only from the manifest.

        ``frame``/``time_s`` are the true video frame/time when
        ``Session.tracking_intervals`` reconciles with the array length
        (see ``PreprocessedSession.timeline``); ``in_tracking_interval``
        records whether that mapping was trusted (True) or the raw array
        position was used as a fallback (NaN -- not False, since "outside
        the interval" is not what an unreconciled mapping means).
        """
        import numpy as np
        import pandas as pd

        n_frames = psess.n_frames
        n_animals = psess.n_animals
        fps = psess.fps

        true_frame_per_row, mapping_valid = psess.timeline()
        frames = np.repeat(true_frame_per_row, n_animals)
        individuals = np.tile(np.arange(n_animals), n_frames)
        time_s = frames / fps
        in_interval_fill = True if mapping_valid else np.nan
        in_interval = np.full(n_frames * n_animals, in_interval_fill)
        if psess.tracked_mask is not None:
            # rows inserted for unobserved video are estimates, not tracked frames
            in_interval = np.repeat(psess.tracked_mask, n_animals)

        xy_flat = psess.xy.reshape(-1, 2)
        speed_flat = psess.kinematics.speed_px_s.reshape(-1)
        heading_flat = psess.kinematics.heading_rad.reshape(-1)

        df = pd.DataFrame({
            "session_id": psess.session_id,
            "individual_id": individuals,
            "frame": frames,
            "time_s": time_s,
            "in_tracking_interval": in_interval,
            "x_px": xy_flat[:, 0],
            "y_px": xy_flat[:, 1],
            "was_interpolated": psess.was_interpolated.reshape(-1),
            "speed_px_s": speed_flat,
            "heading_rad": heading_flat,
        })
        if psess.separator_mask is not None:
            # a separator row only keeps two tracking intervals apart; it is not a frame
            df["_separator"] = np.repeat(psess.separator_mask, n_animals)

        # Distinct from was_interpolated, which covers only gap-filled frames
        # that started as NaN. A jump-replaced position started as a real
        # measurement that jump_detect judged implausible -- previously
        # visible only as an aggregate count in PreprocessReport, so no
        # reviewer could tell which rows it touched.
        if psess.jump_replaced is not None:
            df["was_jump_replaced"] = psess.jump_replaced.reshape(-1)
        bin_seconds = self._bin_seconds()
        if bin_seconds is not None:
            df.insert(
                df.columns.get_loc("time_s") + 1,
                "bin_index",
                np.floor(time_s / bin_seconds + 1e-9).astype(np.int64),
            )

        if psess.px_per_cm is not None:
            df["x_cm"] = df["x_px"] / psess.px_per_cm
            df["y_cm"] = df["y_px"] / psess.px_per_cm
            df["speed_cm_s"] = df["speed_px_s"] / psess.px_per_cm

        # a fused session's depth sits beside the position columns (see exporters.schema)
        from track2data.exporters.schema import depth_columns

        for name, values in depth_columns(psess).items():
            df[name] = values

        if psess.main_zone is not None:
            df["main_zone"] = psess.main_zone.reshape(-1)
        if psess.sec_zone is not None:
            df["sec_zone"] = psess.sec_zone.reshape(-1)

        # identities_labels/identities_colors are index-aligned with
        # individual_id (0-based) -- surface them so a user who spent time
        # naming/colouring identities in the idtracker.ai Validator gets
        # them back in the export instead of bare 0..N-1 integers.
        labels = psess.session.identities_labels
        if labels:
            df["individual_label"] = [
                labels[i] if i < len(labels) else None for i in individuals
            ]
        colors = psess.session.identities_colors
        if colors:
            df["individual_color"] = [
                colors[i] if i < len(colors) else None for i in individuals
            ]

        threshold = self._manifest.metrics.quality_threshold
        id_prob = psess.id_probabilities_aligned
        if id_prob is not None:
            df["id_probability"] = id_prob.reshape(-1)
        elif threshold > 0:
            # A threshold was configured but there is nothing to evaluate it
            # against -- record that honestly (an all-NaN column) rather
            # than silently skipping the filter, which would make the
            # manifest's quality_threshold value actively misleading (see
            # MetricSelection.quality_threshold).
            logger.warning(
                "quality_threshold=%.3f configured but session %s has no "
                "id_probabilities; no rows were masked.",
                threshold,
                psess.session_id,
            )
            df["id_probability"] = np.nan

        if threshold > 0 and id_prob is not None:
            below = df["id_probability"] < threshold
            masked_cols = [
                c for c in ("x_px", "y_px", "x_cm", "y_cm", "z_cm", "depth_fraction",
                            "depth_cm", "speed_px_s", "speed_cm_s", "heading_rad")
                if c in df.columns
            ]
            df.loc[below, masked_cols] = np.nan
            # flags describe a depth that is now blank; a boolean cannot be NaN
            for flag in ("depth_interpolated", "depth_jump_replaced"):
                if flag in df.columns:
                    df.loc[below, flag] = False

        self._attach_metadata(
            df, psess, self.identity_free_for(psess.session, identity_free)
        )

        if "_separator" in df.columns:
            df = df[~df["_separator"]].drop(columns="_separator")

        return df.sort_values(["session_id", "individual_id", "frame"]).reset_index(
            drop=True
        )

    # ── payload / export ──────────────────────────────────────────────────

    def build_payload(
        self,
        psess: PreprocessedSession,
        metric_results: dict[str, Any],
        *,
        identity_free: bool | None = None,
        failed_metrics: dict[str, str] | None = None,
    ) -> Any:
        """
        Assemble an ``ExportPayload`` from a preprocessed session and its
        computed metric results, bucketing results by level (IL-*/GL-*/
        Z-*/D-*) and building the master per-frame table.

        *identity_free* must match whatever was passed to
        ``compute_metrics`` for this session, so the payload's
        ``skipped_metrics`` record agrees with what was actually skipped;
        None resolves it the same way ``compute_metrics`` does.
        """
        from track2data.exporters.base import ExportPayload, SessionProvenance

        fish_by_frame = self.build_fish_by_frame(psess, identity_free=identity_free)

        individual_metrics = {k: v for k, v in metric_results.items()
                               if k.startswith("IL-")}
        group_metrics = {k: v for k, v in metric_results.items()
                         if k.startswith("GL-")}
        zone_metrics = {k: v for k, v in metric_results.items()
                        if k.startswith("Z-")}
        diagnostic_metrics = {k: v for k, v in metric_results.items()
                               if k.startswith("D-")}

        session = psess.session
        quality = session.quality or {}
        tracking_log = session.tracking_log or {}

        is_identity_free = self.identity_free_for(session, identity_free)
        # Which of the two inputs actually produced the verdict, so a
        # reader of the export can tell "idtracker.ai said so" from "a human
        # overruled idtracker.ai" -- they warrant different scrutiny.
        ref = next(
            (r for r in self._manifest.sessions if r.session_id == session.session_id),
            None,
        )
        if ref is not None and ref.identity_free_override is not None:
            identity_free_source = "user override"
        elif session.track_wo_identities is not None:
            identity_free_source = "tracker"
        else:
            identity_free_source = "not reported"
        from track2data.calibration.session_unit import length_calibration_spread

        cal_n, cal_rel_sd = length_calibration_spread(session.length_calibrations)
        # What the export says about the software behind the numbers. The reader class knows its
        # display name and whether it was ever tested on real output; the manifest entry knows
        # who chose it and with which options. A reader that is no longer registered has neither.
        reader_cls = find_reader(session.reader)
        camera_view = self.camera_view_for_psess(psess)
        water_column = None
        from track2data.metrics import get as _get_metric
        from track2data.metrics.availability import view_dependent_metrics

        # a fused depth does not come from zones, so there is no zone water column to record
        if psess.depth is None and view_dependent_metrics(metric_results, "side", _get_metric):
            from track2data.metrics.derived import derive_metric_params

            water_column = derive_metric_params("IL-15", psess, self._manifest.zones)[
                "water_column"
            ]
        provenance = SessionProvenance(
            camera_view=camera_view,
            water_column=water_column,
            reader=session.reader,
            source_software=(reader_cls.display_name or reader_cls.name) if reader_cls else None,
            reader_verification=reader_cls.verification if reader_cls else None,
            reader_options=dict(ref.reader_options) if ref is not None else {},
            reader_chosen_by=ref.reader_chosen_by if ref is not None else None,
            detection_confidence=ref.reader_confidence if ref is not None else None,
            source_files=(
                (str(session.trajectory_source),) if session.trajectory_source else ()
            ),
            keypoint_selection=(
                session.keypoints.provenance() if session.keypoints is not None else None
            ),
            native_3d=self.native_3d_provenance(session, psess),
            idtrackerai_version=session.idtrackerai_version,
            trajectory_format=session.trajectory_format,
            trajectory_variant=session.trajectory_variant,
            n_frames=session.n_frames,
            n_animals=session.n_animals,
            has_stable_identities=session.has_stable_identities,
            track_wo_identities=session.track_wo_identities,
            identity_free_effective=is_identity_free,
            identity_free_source=identity_free_source,
            tracking_status=tracking_log.get("status"),
            tracking_failure_summary=tracking_log.get("failure_summary", ""),
            tracking_warnings_count=len(tracking_log.get("warnings", [])),
            estimated_accuracy=quality.get("estimated_accuracy"),
            fraction_identified=quality.get("fraction_identified"),
            silhouette_score=quality.get("silhouette_score"),
            fragment_connectivity=quality.get("fragment_connectivity"),
            length_unit=(
                psess.px_per_cm
                if self._manifest.calibration.mode == "session" and psess.px_per_cm
                else session.length_unit
            ),
            length_unit_label=self._manifest.calibration.length_unit_label,
            length_unit_confirmed_by_user=self._manifest.calibration.length_unit_confirmed_by_user,
            body_length_reliable=session.body_length_reliable,
            blob_body_length_source_file=session.blob_body_length_source_file,
            last_validated=session.last_validated,
            data_policy=session.data_policy,
            length_calibration_n=cal_n,
            length_calibration_rel_sd=cal_rel_sd,
        )

        return ExportPayload(
            session_id=psess.session_id,
            project_name=self._manifest.project_name,
            project_hash=self._manifest.project_hash(),
            app_version=self._manifest.app_version,
            fish_by_frame=fish_by_frame,
            individual_metrics=individual_metrics,
            group_metrics=group_metrics,
            zone_metrics=zone_metrics,
            diagnostic_metrics=diagnostic_metrics,
            preprocess_report=psess.report,
            manifest_json=self._manifest.model_dump_json(indent=2),
            provenance=provenance,
            skipped_metrics=self.skipped_metrics(is_identity_free, psess.session, psess=psess),
            failed_metrics=dict(failed_metrics or {}),
        )

    def export(
        self,
        payload: Any,
        out_dir: Path,
        exporters: list[str] | None = None,
    ) -> list[Path]:
        """Write *payload* to *out_dir* via the requested (or configured
        default) exporters. Returns the list of written paths.

        An unknown exporter name raises ``UnknownExporterError`` before anything is
        written. An exporter that raises does not stop the others; once all have been
        tried, ``ExporterFailedError`` is raised carrying the failures and the files
        that were written.

        Called once per unit inside a run, so it uses the cheap :meth:`_require_not_blocked`
        rather than :meth:`require_computable` (which would fuse every pair again)."""
        self._require_not_blocked()
        from track2data.exporters import get_exporter

        out_dir = Path(out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)

        exporter_names = self._exporter_names(exporters)

        written: list[Path] = []
        failures: dict[str, str] = {}
        for name in exporter_names:
            exp = get_exporter(name)
            assert exp is not None  # checked by _exporter_names
            try:
                written.extend(exp.write(payload, out_dir))
            except Exception as exc:
                logger.exception("Exporter %r failed.", name)
                failures[name] = f"{type(exc).__name__}: {exc}"
        if failures:
            from track2data.core.errors import ExporterFailedError

            raise ExporterFailedError(
                failures, written, subject=str(getattr(payload, "session_id", ""))
            )
        return written

    def _exporter_names(self, exporters: list[str] | None) -> list[str]:
        """The exporters a run writes with; raises ``UnknownExporterError`` for a name
        that is not registered, before anything is written."""
        from track2data.exporters import list_exporters

        names = exporters or [t.exporter_name for t in self._manifest.export_targets]
        if not names:
            names = ["csv_long", "readme"]
        known = list_exporters()
        unknown = [n for n in names if n not in known]
        if unknown:
            from track2data.core.errors import UnknownExporterError

            raise UnknownExporterError(unknown, known)
        return list(names)

    def run_units(self) -> RunPlan:
        """What a run processes (see ``track2data.core.runplan``).

        2-D: one ``session`` unit per ref in manifest order, nothing skipped. 3-D: one ``pair``
        unit per fusable pair in ``manifest.view_pairs`` order; a pair is fusable when it has
        fusion settings and :meth:`fuse_pair` returns (each pair is fused once, and the result is
        kept on the unit). Every session outside a fusable pair is skipped, once, in session
        order, with the reason of the first pair that could not use it ("not in a fusable pair"
        when it is in no pair). A pair that reuses a session an earlier unit already runs is
        skipped without fusing ("session X is already in pair c+d"): a hand-edited manifest can
        put one session in two pairs, which would count its fish twice.
        """
        from track2data.core.runplan import RunPlan, RunUnit, SkippedSession
        from track2data.fusion.fuse import FusionError

        if self._manifest.mode.dimension != "3d":
            refs = self._manifest.sessions
            return RunPlan(
                units=[
                    RunUnit(ref.session_id, "session", ref=ref, index=i)
                    for i, ref in enumerate(refs)
                ]
            )

        plan = RunPlan()
        in_unit: dict[str, str] = {}  # session id -> the unit id that runs it
        reasons: dict[str, str] = {}
        for pair in self._manifest.view_pairs:
            pair_id = f"{pair.top_session_id}+{pair.side_session_id}"
            fused: FusedSession | None = None
            used = [s for s in (pair.top_session_id, pair.side_session_id) if s in in_unit]
            if used:
                reason = f"pair {pair_id}: session {used[0]} is already in pair {in_unit[used[0]]}"
            elif pair.fusion is None:
                reason = f"pair {pair_id}: no fusion settings for this pair"
            else:
                try:
                    fused = self.fuse_pair(pair)
                except FusionError as exc:
                    reason = f"pair {pair_id}: {exc}"
                except Exception as exc:  # one bad pair must not hide the others
                    reason = f"pair {pair_id}: {type(exc).__name__}: {exc}"
            if fused is not None:
                plan.units.append(RunUnit(pair_id, "pair", pair=pair, fused=fused))
                in_unit[pair.top_session_id] = in_unit[pair.side_session_id] = pair_id
            else:
                for sid in (pair.top_session_id, pair.side_session_id):
                    reasons.setdefault(sid, reason)
        for ref in self._manifest.sessions:
            if ref.session_id not in in_unit:
                plan.skipped.append(
                    SkippedSession(
                        ref.session_id, reasons.get(ref.session_id, "not in a fusable pair")
                    )
                )
        return plan

    def _require_not_blocked(self) -> None:
        """The cheap half of :meth:`require_computable`, for calls made once per session inside a
        run (``export``): in a 3-D project it only checks that some pair has fusion settings and
        never fuses. ``run()`` has already built the plan by then, so repeating the full check
        per session would fuse every pair again."""
        if self._manifest.mode.dimension == "3d" and not any(
            p.fusion is not None for p in self._manifest.view_pairs
        ):
            raise ValueError(MODE_3D_BLOCK_REASON)

    def _checked_plan(self) -> RunPlan:
        """The run plan, or the gate's ``ValueError`` when a 3-D project has nothing to run.

        Builds the plan once (in 3-D that fuses every pair). A 3-D project with no pairs raises
        ``MODE_3D_BLOCK_REASON``; one whose pairs all fail raises ``"no pair is ready to fuse:
        ..."`` with the first three distinct reasons. A 2-D plan never refuses.
        """
        if self._manifest.mode.dimension != "3d":
            return self.run_units()
        if not self._manifest.view_pairs:
            raise ValueError(MODE_3D_BLOCK_REASON)
        plan = self.run_units()
        self._check_plan(plan)
        return plan

    def _check_plan(self, plan: RunPlan) -> None:
        """Raise the gate's ``ValueError`` for an already-built 3-D *plan* with no unit."""
        if self._manifest.mode.dimension == "3d" and not plan.units:
            if not self._manifest.view_pairs:
                raise ValueError(MODE_3D_BLOCK_REASON)
            distinct = list(dict.fromkeys(s.reason for s in plan.skipped))
            raise ValueError("no pair is ready to fuse: " + "; ".join(distinct[:3]))

    def require_computable(self) -> RunPlan:
        """Refuse to run a 3-D project that has nothing to run; return the plan otherwise.

        Call once at an entry point (``run``, the CLI, the UI): in 3-D it builds the plan, which
        fuses every pair. Hand the returned plan to ``run(plan=...)`` so the run does not fuse
        every pair again. See :meth:`_checked_plan` for the refusal texts; 2-D never refuses.
        """
        return self._checked_plan()

    # ── full run ───────────────────────────────────────────────────────────

    def run_session(
        self,
        session: Session,
        out_dir: Path,
        exporters: list[str] | None = None,
        *,
        progress: ProgressCallback | None = None,
    ) -> list[Path]:
        """
        End-to-end pipeline for a single session.

        Returns list of written output paths.
        """
        if self._manifest.mode.dimension == "3d":
            raise ValueError("use run() for a 3-D project")
        psess = self.preprocess(session)
        emit(
            progress,
            ProgressEvent(
                stage="preprocess",
                current=1,
                total=3,
                session_id=session.session_id,
                message="Preprocessing complete",
            ),
        )

        failed_metrics: dict[str, str] = {}
        metric_results = self.compute_metrics(psess, failures=failed_metrics)
        payload = self.build_payload(psess, metric_results, failed_metrics=failed_metrics)
        emit(
            progress,
            ProgressEvent(
                stage="metrics",
                current=2,
                total=3,
                session_id=session.session_id,
                message="Metrics computed",
            ),
        )

        written = self.export(payload, out_dir, exporters)
        emit(
            progress,
            ProgressEvent(
                stage="export",
                current=3,
                total=3,
                session_id=session.session_id,
                message="Export complete",
            ),
        )

        return written

    def run(
        self,
        out_dir: Path,
        exporters: list[str] | None = None,
        *,
        progress: ProgressCallback | None = None,
        n_workers: int = 1,
        cancel_check: Callable[[], None] | None = None,
        plan: RunPlan | None = None,
    ) -> RunResult:
        """
        Run the full pipeline for every unit of the run plan (:meth:`run_units`): every session
        of a 2-D project, every fusable top/side pair of a 3-D one. The sessions a 3-D plan
        leaves out are listed, with their reasons, in ``RunResult.skipped``.

        *plan* is a plan the caller already has from :meth:`require_computable` (to show it, or
        because it gated on it); it is checked again for emptiness but not rebuilt, so the pairs
        are not fused a second time. Without it the plan is built and checked here, once.

        Each unit's output is written to ``out_dir/<unit_id>/`` so
        multi-session runs never collide. A session that raises during
        import, preprocessing, metrics, or export is captured as that
        session's ``SessionRunResult.error`` without aborting the rest of
        the batch -- ``OperationCancelled`` is the one exception never
        caught here, since it must propagate to actually stop the run.
        (This is deliberately more forgiving than ``import_sessions()``,
        which fails loud on the first bad session -- see issue #7: a
        single unreadable session in a 70-session batch shouldn't lose
        the other 69, but it must never vanish silently either, hence
        surfacing it as this session's own ``.error`` instead.)

        ``cancel_check`` is a zero-argument callable that raises
        ``OperationCancelled`` once the caller wants the run to stop. It is
        called between sessions, preprocessing steps and metrics -- finer
        than the stage-boundary *progress* events, which stay sparse by
        contract -- so a long session can be interrupted. In a parallel run
        it is polled by the calling process and workers stop at their next
        checkpoint.

        ``n_workers > 1`` runs sessions in a pool of spawned worker processes
        (``min(n_workers, n_sessions)``); each worker rebuilds an Engine from
        the serialised manifest and sends progress events back over a queue,
        so the *progress* callback is only ever called in the calling
        process; a worker fuses its pair again from the manifest rather than
        receiving the plan's arrays. Results come back in plan order. Pick a value with
        ``track2data.core.parallel.worker_count()``. A raise from *progress*
        (``OperationCancelled``) stops the run: workers see a shared flag at
        their next checkpoint and stop.
        """
        if plan is None:
            plan = self._checked_plan()
        else:
            self._check_plan(plan)
        previous_check, self._cancel_check = self._cancel_check, cancel_check
        try:
            with self._aggregated_skip_log():
                return self._run(plan, out_dir, exporters, progress, n_workers, cancel_check)
        finally:
            self._cancel_check = previous_check

    def _run(
        self,
        plan: RunPlan,
        out_dir: Path,
        exporters: list[str] | None,
        progress: ProgressCallback | None,
        n_workers: int,
        cancel_check: Callable[[], None] | None,
    ) -> RunResult:
        exporters = self._exporter_names(exporters)  # fail before any unit runs
        units = plan.units
        n_configured = len(units)
        emit(
            progress,
            ProgressEvent(stage="run", current=0, total=n_configured, message="Run started"),
        )

        results: list[SessionRunResult] = []
        n_pool = min(n_workers, n_configured)
        if n_pool > 1:
            results = self._run_parallel(
                units, Path(out_dir), exporters, progress, n_pool, cancel_check
            )
        else:
            for i, unit in enumerate(units):
                if cancel_check is not None:
                    cancel_check()
                results.append(
                    self._run_one_unit(unit, Path(out_dir) / unit.unit_id, exporters, progress)
                )
                emit(
                    progress,
                    ProgressEvent(
                        stage="session",
                        current=i + 1,
                        total=n_configured,
                        session_id=unit.unit_id,
                        message="Session complete",
                    ),
                )

        self._write_project_summary(Path(out_dir), results, plan.skipped)
        pooled = self._write_all_sessions(Path(out_dir), results)

        emit(
            progress,
            ProgressEvent(
                stage="run", current=n_configured, total=n_configured, message="Run complete"
            ),
        )
        return RunResult(sessions=results, pooled=pooled, skipped=list(plan.skipped))

    def _hash_and_check_input(self, session: Session, ref: SessionRef) -> str:
        """SHA-256 of the trajectory file that produced this session's numbers.

        The export's central provenance claim is "these bytes produced these
        numbers", and it is not checkable without this. Recorded in
        ``sessions.csv`` and in each session's export README.

        Also the staleness check: when the manifest already carries a hash
        for this session and the folder now hashes differently, the source
        data changed after the project was configured. That is worth saying
        loudly -- it is exactly the case where a cached or re-exported
        session folder silently changes what a "reproduced" run means.

        Never fatal: a hash that cannot be computed costs provenance, not
        results.
        """
        from track2data.core.hashing import file_sha256

        source = session.trajectory_source
        if source is None:
            return ""
        try:
            digest = file_sha256(Path(source))
        except OSError:
            logger.warning(
                "Could not hash %s for session %s; the export will record no "
                "input checksum for it.",
                source,
                ref.session_id,
            )
            return ""

        if ref.sha256 and ref.sha256 != digest:
            logger.warning(
                "Session %s: the trajectory file %s has changed since this "
                "project recorded it (manifest %s, now %s). The numbers in "
                "this run come from the current file, not the one the project "
                "was configured against.",
                ref.session_id,
                source.name,
                ref.sha256[:12],
                digest[:12],
            )
        return digest

    def _side_trajectory_sha256(self, pair: ViewPair) -> str:
        """SHA-256 of the side session's trajectory file, computed as for the top session
        (:meth:`_hash_and_check_input`, staleness warning included); "" when the session cannot
        be read. The top session's checksum and staleness check do not cover this file."""
        ref = next(
            (r for r in self._manifest.sessions if r.session_id == pair.side_session_id), None
        )
        if ref is None:
            return ""
        try:
            return self._hash_and_check_input(self.import_ref(ref), ref)
        except Exception:
            logger.warning(
                "Could not read side session %s to hash its trajectory.",
                pair.side_session_id,
                exc_info=True,
            )
            return ""

    def _write_project_summary(
        self,
        out_dir: Path,
        results: list[SessionRunResult],
        skipped: Sequence[SkippedSession] = (),
    ) -> list[Path]:
        """Write the run-root ``sessions.csv`` and ``PROJECT_SUMMARY.md``.

        At the run root rather than inside a session folder, because both
        describe the *project*: which sessions took part, and the ways they
        disagree with each other. A per-session README saying "this project
        mixes frame rates" would be in the wrong place, and repeated once per
        session.

        Built from the summaries the sessions already carried back, so this
        costs no additional session reads.

        Never fatal. A run whose numbers are all computed must not be
        reported as failed because a bookkeeping file could not be written.
        """
        import pandas as pd

        from track2data.core.session_consistency import (
            calibration_spread_warnings,
            heterogeneity_warnings,
            sessions_table,
        )
        from track2data.readers.advisories import reader_advisories

        if not results:
            return []

        summaries = [r.summary for r in results if r.summary is not None]
        errors = {r.session_id: r.error for r in results if r.error}
        warnings = [
            *heterogeneity_warnings(summaries),
            *calibration_spread_warnings(summaries),
        ]
        advisories = reader_advisories(summaries)

        for warning in warnings:
            logger.warning("Session consistency: %s", warning)
        for advisory in advisories:
            logger.warning("Reader: %s", advisory)

        written: list[Path] = []
        try:
            out_dir.mkdir(parents=True, exist_ok=True)

            table_path = out_dir / "sessions.csv"
            fusion = {r.session_id: r.fusion for r in results if r.fusion is not None}
            issues = {r.session_id: r.issues for r in results if r.issues}
            sessions_table(summaries, errors=errors, fusion=fusion, issues=issues).to_csv(
                table_path, index=False, encoding="utf-8", lineterminator="\n"
            )
            written.append(table_path)

            if skipped:
                skipped_path = out_dir / "skipped.csv"
                pd.DataFrame(
                    [(s.session_id, s.reason) for s in skipped],
                    columns=["session_id", "reason"],
                ).to_csv(skipped_path, index=False, encoding="utf-8", lineterminator="\n")
                written.append(skipped_path)

            readme_path = out_dir / "PROJECT_SUMMARY.md"
            readme_path.write_text(
                self._project_readme_text(results, warnings, advisories, skipped),
                encoding="utf-8",
            )
            written.append(readme_path)

            # At the run root, not per session: it describes the schema every
            # session folder shares. Covers the whole registry rather than
            # only this run's selection, so a reader can look up any column
            # they encounter in any table.
            from track2data.exporters.schema import build_codebook

            codebook_path = out_dir / "codebook.csv"
            build_codebook().to_csv(
                codebook_path, index=False, encoding="utf-8", lineterminator="\n"
            )
            written.append(codebook_path)
        except Exception:
            logger.exception("Could not write the run summary to %s", out_dir)
        return written

    @staticmethod
    def _write_all_sessions(out_dir: Path, results: list[SessionRunResult]) -> list[Path]:
        """Write ``all_sessions/``: the session tables stacked, for 2+ sessions.

        Never fatal, for the same reason as the project summary.
        """
        from track2data.exporters.pooled import write_all_sessions

        try:
            return write_all_sessions(out_dir, [r.session_id for r in results if not r.error])
        except Exception:
            logger.exception("Could not write the pooled all_sessions folder to %s", out_dir)
            return []

    def _camera_view_summary(self) -> list[str]:
        """One summary bullet naming the declared camera view; nothing when none was declared,
        so a project that never set one keeps its summary exactly as it was."""
        from track2data.metrics.availability import view_label

        view = self._manifest.scene.camera_view
        return [] if view == "unknown" else [f"- Camera view: {view_label(view)}"]

    def _project_readme_text(
        self,
        results: list[SessionRunResult],
        warnings: list[str],
        advisories: Sequence[str] = (),
        skipped: Sequence[SkippedSession] = (),
    ) -> str:
        """Run-root project summary: what ran, what failed, what not to pool.

        Named PROJECT_SUMMARY.md rather than README.md so it cannot be
        confused with the per-session README the readme exporter writes into
        each session folder -- an export that exists to be a provenance
        record must not have two differently-scoped files with one name.

        The consistency section leads when there is one. Someone reading this
        before writing a Methods section needs to know they have a
        mixed-frame-rate project before they need the session count.
        """
        from track2data.exporters.readme import table_cell

        ok = [r for r in results if not r.error]
        failed = [r for r in results if r.error]

        lines = [
            f"# Track2Data Run — {self._manifest.project_name}",
            "",
            f"- Project hash: `{self._manifest.project_hash()}`",
            self._processed_line(len(ok), len(results), len(skipped)),
            *self._camera_view_summary(),
            "",
            "Per-session outputs are in the subdirectory named after each "
            "session; with two or more sessions, `all_sessions/` stacks their "
            "tables into one file per table. `sessions.csv` lists every "
            "session's frame rate, group size, duration and calibration state.",
            "",
        ]

        if warnings:
            lines += [
                "## Read before pooling these sessions",
                "",
                "The sessions in this project are not interchangeable. Each "
                "point below changes what a cross-session comparison means:",
                "",
            ]
            lines += [f"{i}. {w}" for i, w in enumerate(warnings, start=1)]
            lines += [
                "",
                "None of these stopped the run -- they are design facts, not "
                "errors -- but a result pooled across them without accounting "
                "for them will be wrong. Use `sessions.csv` to filter, or to "
                "build the covariate.",
                "",
            ]
        else:
            lines += [
                "## Session consistency",
                "",
                "All sessions agree on frame rate, group size, video "
                "resolution and calibration state, so nothing about the "
                "recording setup implies a cross-session correction.",
                "",
            ]

        # Kept apart from the pooling warnings above: these say how the sessions were read, not
        # that they disagree, and filing them under "not interchangeable" would mislead.
        if advisories:
            lines += [
                "## Notes on the readers",
                "",
                "What the numbers rest on, which is not visible in them:",
                "",
            ]
            lines += [f"{i}. {a}" for i, a in enumerate(advisories, start=1)]
            lines.append("")

        if skipped:
            lines += [
                "## Skipped sessions",
                "",
                "These sessions were left out of the run, so they have no output folder:",
                "",
                "| Session | Reason |",
                "|---------|--------|",
                *[f"| {table_cell(s.session_id)} | {table_cell(s.reason)} |" for s in skipped],
                "",
                "They are also listed in `skipped.csv`.",
                "",
            ]

        if failed:
            lines += ["## Sessions that failed", ""]
            lines += [f"- `{r.session_id}` — {r.error}" for r in failed]
            lines += [
                "",
                "These produced no metrics, or (when an exporter failed) an "
                "incomplete export. They appear in `sessions.csv` with "
                "their error, so an analysis that expected them can tell they "
                "are missing rather than silently covering fewer animals.",
                "",
            ]

        partial = [r for r in results if not r.error and r.issues]
        if partial:
            lines += ["## Sessions with problems", ""]
            for r in partial:
                lines += [f"- `{r.session_id}` — {issue}" for issue in r.issues]
            lines += [
                "",
                "These sessions were exported, but the listed parts are missing or "
                "qualified. The same notes are in the `issues` column of `sessions.csv` "
                "and in each session's README.",
                "",
            ]

        return "\n".join(lines)

    def _processed_line(self, n_ok: int, n_units: int, n_skipped: int) -> str:
        """The summary's count line: sessions in 2-D, fused-pair units (and skipped sessions)
        in 3-D."""
        if self._manifest.mode.dimension != "3d":
            return f"- Sessions processed: {n_ok} of {n_units}"
        line = f"- Units processed (fused pairs): {n_ok} of {n_units}"
        if n_skipped:
            line += f"; {n_skipped} session{'s' if n_skipped != 1 else ''} skipped"
        return line

    def _run_parallel(
        self,
        units: list[RunUnit],
        out_dir: Path,
        exporters: list[str] | None,
        progress: ProgressCallback | None,
        n_pool: int,
        cancel_check: Callable[[], None] | None = None,
    ) -> list[SessionRunResult]:
        """Run *units* across *n_pool* spawned processes; see ``run()``.

        Each worker gets the unit as ``(kind, index into the manifest)`` (see
        :meth:`_unit_source`), never the plan's fused arrays."""
        # "spawn" on every OS: it is the only start method on Windows and the
        # default on macOS, so Linux behaves the same instead of masking
        # pickling problems only the other two would hit.
        ctx = multiprocessing.get_context("spawn")
        events = ctx.Queue()
        cancel = ctx.Event()
        manifest_json = self._manifest.model_dump_json()
        total = len(units)
        sources = [self._unit_source(unit) for unit in units]
        results: dict[int, SessionRunResult] = {}

        def drain() -> None:
            while True:
                try:
                    event = events.get_nowait()
                except queue_mod.Empty:
                    return
                emit(progress, event)

        with ProcessPoolExecutor(
            max_workers=n_pool,
            mp_context=ctx,
            initializer=_parallel_init,
            initargs=(events, cancel),
        ) as pool:
            futures = {
                pool.submit(
                    _parallel_run_one,
                    manifest_json,
                    sources[i][0],
                    sources[i][1],
                    str(out_dir),
                    exporters,
                    str(self._cache_dir) if self._cache_dir is not None else None,
                ): i
                for i in range(total)
            }
            pending = set(futures)
            try:
                while pending:
                    if cancel_check is not None:
                        cancel_check()
                    drain()
                    finished = [f for f in pending if f.done()]
                    for fut in finished:
                        pending.discard(fut)
                        i = futures[fut]
                        results[i] = self._collect_parallel_result(units[i].unit_id, fut)
                        emit(
                            progress,
                            ProgressEvent(
                                stage="session", current=len(results), total=total,
                                session_id=units[i].unit_id, message="Session complete",
                            ),
                        )
                    if not finished:
                        time.sleep(0.05)
                drain()
            except BaseException:
                # Includes OperationCancelled raised by the progress callback.
                cancel.set()
                for fut in pending:
                    fut.cancel()
                # Keep reading so a worker blocked on a full pipe can exit.
                while any(not f.done() for f in pending):
                    with contextlib.suppress(queue_mod.Empty):
                        events.get(timeout=0.1)
                raise
        return [results[i] for i in range(total)]

    def _unit_source(self, unit: RunUnit) -> tuple[str, int]:
        """``(kind, index)`` locating *unit* in this engine's manifest: an index into
        ``sessions`` for a session unit, into ``view_pairs`` for a pair unit."""
        if unit.kind == "pair":
            assert unit.pair is not None
            key = (unit.pair.top_session_id, unit.pair.side_session_id)
            pairs = self._manifest.view_pairs
            return "pair", next(
                i for i, p in enumerate(pairs) if (p.top_session_id, p.side_session_id) == key
            )
        assert unit.ref is not None
        # The plan carries the ref's own position; re-finding it by id would take the
        # first of two refs that share one.
        if unit.index is not None:
            return "session", unit.index
        refs = self._manifest.sessions
        return "session", next(i for i, r in enumerate(refs) if r is unit.ref)

    @staticmethod
    def _collect_parallel_result(unit_id: str, fut: Any) -> SessionRunResult:
        from track2data.core.progress import OperationCancelled

        try:
            result = fut.result()
        except Exception as exc:  # worker crash / unpicklable result
            logger.exception("Worker for unit %s failed.", unit_id)
            return SessionRunResult(session_id=unit_id, error=f"Worker failed: {exc}")
        if result is None:
            raise OperationCancelled()
        return result

    def _run_one_unit(
        self,
        unit: RunUnit,
        session_out_dir: Path,
        exporters: list[str] | None,
        progress: ProgressCallback | None,
    ) -> SessionRunResult:
        """Run one plan unit for ``run()``, capturing its outcome (including
        any failure -- import, fusion, preprocess, metrics, or export) as a
        SessionRunResult rather than raising -- except OperationCancelled,
        which must propagate to stop the whole run. Keyed throughout by
        ``unit.unit_id`` (the manifest's own identity: the session id, or
        ``"{top}+{side}"`` for a pair), not a reader-derived one, since it
        must be available even when import itself fails.

        A pair unit takes its ``PreprocessedSession`` from the fusion -- the
        plan's own result when it carries one (serial run), a fresh
        :meth:`fuse_pair` otherwise (worker process) -- instead of import and
        preprocessing, and is never written to the preprocessing cache. The
        top session's ref stands in for the pair wherever a ref is needed
        (identity-free override, input checksum). Everything after that is
        the same code for both kinds."""
        import time

        from track2data.core.progress import OperationCancelled
        from track2data.core.runplan import FusionRunInfo
        from track2data.core.session_consistency import SessionSummary

        start = time.monotonic()
        unit_id = unit.unit_id
        psess = None
        fusion: FusionRunInfo | None = None
        try:
            if unit.kind == "pair":
                pair = unit.pair
                assert pair is not None and pair.fusion is not None
                ref = next(
                    r for r in self._manifest.sessions if r.session_id == pair.top_session_id
                )
                fused = unit.fused if unit.fused is not None else self.fuse_pair(pair)
                psess = fused.psess
                applied = pair.fusion
                if self._manifest.mode.layout == "single_video_two_panels":
                    applied = applied.model_copy(update={"frame_offset": 0})  # as fuse applies it
                fusion = dataclasses.replace(
                    FusionRunInfo.from_fused(pair, applied, fused),
                    side_trajectory_sha256=self._side_trajectory_sha256(pair),
                )
                cached = False
            else:
                assert unit.ref is not None
                ref = unit.ref
                psess = self._cache_get(ref)
                cached = psess is not None
            # A cached or fused result carries the Session it was built from, which is all
            # the summary and the input hash below need.
            session = self.import_ref(ref) if psess is None else psess.session
            # The override only, not ref.is_identity_free(): this method is
            # keyed by ref.session_id (see the docstring) because a
            # reader-derived id may differ, so the lookup inside
            # identity_free_for() cannot be trusted here -- but None must
            # still fall through to the session file's own declaration
            # rather than being resolved to False.
            identity_free = ref.identity_free_override
            emit(
                progress,
                ProgressEvent(
                    stage="import", current=1, total=4,
                    session_id=unit_id,
                    message="Import complete (cached)" if cached else "Import complete",
                ),
            )
            if psess is None:
                psess = self.preprocess(session)
                self._cache_put(ref, psess)
            emit(
                progress,
                ProgressEvent(
                    stage="preprocess", current=2, total=4,
                    session_id=unit_id,
                    message="Preprocessing complete (cached)" if cached
                    else "Preprocessing complete",
                ),
            )
            failed_metrics: dict[str, str] = {}
            metric_results = self.compute_metrics(
                psess, identity_free=identity_free, failures=failed_metrics
            )
            payload = self.build_payload(
                psess, metric_results, identity_free=identity_free,
                failed_metrics=failed_metrics,
            )
            payload.fusion = fusion
            emit(
                progress,
                ProgressEvent(
                    stage="metrics", current=3, total=4,
                    session_id=unit_id, message="Metrics computed",
                ),
            )
            from track2data.core.errors import ExporterFailedError

            # Caught here rather than by the handler below, which would drop the summary
            # and the files the other exporters did write.
            failed_exporters: dict[str, str] = {}
            try:
                written = self.export(payload, session_out_dir, exporters)
            except ExporterFailedError as exc:
                written = list(exc.written)
                failed_exporters = exc.failures
            emit(
                progress,
                ProgressEvent(
                    stage="export", current=4, total=4,
                    session_id=unit_id, message="Export complete",
                ),
            )
            diagnostics = {k: v for k, v in metric_results.items() if k.startswith("D-")}
            metric_previews = {
                k: v.head(200) for k, v in metric_results.items() if not k.startswith("D-")
            }
            return SessionRunResult(
                session_id=unit_id,
                written=written,
                diagnostics=diagnostics,
                metric_previews=metric_previews,
                preprocess_report=psess.report,
                duration_s=time.monotonic() - start,
                # Built from the session we already read and the calibration
                # the run actually resolved, so sessions.csv reports what
                # happened rather than what the manifest asked for.
                summary=SessionSummary.from_session(
                    session,
                    calibration_mode=self._manifest.calibration.mode,
                    # The metric gate's own resolution (compute_metrics above), so the
                    # table cannot say "identified" for a session whose metrics were gated.
                    is_identity_free=self.identity_free_for(session, identity_free),
                    px_per_cm=psess.px_per_cm,
                    trajectory_sha256=self._hash_and_check_input(session, ref),
                ),
                fusion=fusion,
                error=(
                    "export failed: "
                    + "; ".join(f"{n}: {m}" for n, m in failed_exporters.items())
                    if failed_exporters else None
                ),
                failed_exporters=failed_exporters,
                failed_metrics=failed_metrics,
                notes=[
                    st.notes for st in psess.report.steps
                    if st.step_name == CALIBRATION_FAILED_STEP
                ],
            )
        except OperationCancelled:
            raise
        except Exception as exc:
            logger.exception("Session %s failed.", unit_id)
            return SessionRunResult(
                session_id=unit_id,
                preprocess_report=_recover_preprocess_report(psess, exc),
                duration_s=time.monotonic() - start,
                error=str(exc),
                fusion=fusion,
            )

    def run_all(
        self,
        out_dir: Path,
        exporters: list[str] | None = None,
        *,
        progress: ProgressCallback | None = None,
    ) -> list[Path]:
        """Run the full pipeline for every session in the manifest.

        Thin wrapper over ``run()`` for callers that only need the
        written paths, not the full ``RunResult`` (diagnostics, metric
        previews, per-session timing/errors).
        """
        return self.run(out_dir, exporters, progress=progress).written  # run() gates

    # ── preview ────────────────────────────────────────────────────────────

    def preview_frame(self, session: Session, frame_index: int = 0) -> bytes | None:
        """Return raw RGB bytes for one video frame, or None if unavailable."""
        from track2data.readers.video_meta import extract_frame

        if session.video.path is None:
            return None
        return extract_frame(session.video.path, frame_index)

    # ── validation ────────────────────────────────────────────────────────

    def validate(self) -> list[str]:
        """
        Return a list of blocking validation issues.
        Empty list means the pipeline is ready to run.

        Cross-session heterogeneity (mixed frame rates, mixed calibration)
        is deliberately NOT reported here: those are legitimate designs as
        long as the analyst knows, so blocking the run would be wrong. See
        :meth:`consistency_warnings`, which the GUI and CLI surface
        alongside this and which ``run()`` records in the export.
        """
        return self.validation_issues()[0]

    def validation_issues(self, plan: RunPlan | None = None) -> tuple[list[str], list[str]]:
        """``(blocking, notes)``: :meth:`validate`'s blocking issues, and the non-blocking notes.

        In a 3-D project the run plan is built (fusing every pair) unless *plan* is given. The
        project is blocked only when the plan has no unit (the gate's refusal text). Every pair
        the plan skips is a note, ``"pair t+s: reason"`` once per pair, and every session in no
        pair is ``"session X: not in a fusable pair"``; those sessions are left out of the run,
        the others still run.
        """
        from track2data.readers.native3d import manifest_native_3d

        issues: list[str] = []
        notes: list[str] = []
        if self._manifest.mode.dimension == "3d":
            if plan is None and self._manifest.view_pairs:
                plan = self.run_units()
            if plan is None:
                issues.append(MODE_3D_BLOCK_REASON)
            else:
                try:
                    self._check_plan(plan)
                except ValueError as exc:
                    issues.append(str(exc))
                for skip in plan.skipped:
                    # a pair's reason already names the pair, and both its sessions share it
                    if skip.reason == "not in a fusable pair":
                        notes.append(f"session {skip.session_id}: {skip.reason}")
                    else:
                        notes.append(skip.reason)
                notes = list(dict.fromkeys(notes))
        if not self._manifest.sessions:
            issues.append("No sessions imported.")
        from track2data.core.ids import session_id_problems

        # The manifest validator checks this on load, but model_copy() does not validate.
        issues.extend(session_id_problems([r.session_id for r in self._manifest.sessions]))
        cfg = self._manifest.calibration
        native = self._manifest.mode.dimension != "3d" and manifest_native_3d(self._manifest)
        mixing = native_mixing_issue(self._manifest)
        if mixing is not None:
            issues.append(mixing)
        if native:
            issues.extend(self._native_setup_issues())
        elif cfg.mode == "scalar" and (cfg.px_per_cm is None or cfg.px_per_cm <= 0):
            issues.append("Scalar calibration selected but px_per_cm is not set.")
        elif cfg.mode == "session":
            issues.extend(self._session_calibration_issues())
        from track2data.exporters import list_exporters

        known = list_exporters()
        unknown = [t.exporter_name for t in self._manifest.export_targets
                   if t.exporter_name not in known]
        if unknown:
            issues.append(
                f"Unknown exporter(s) in the export settings: {', '.join(unknown)}. "
                f"Available: {', '.join(known)}."
            )
        sel = self._manifest.metrics
        if not sel.individual and not sel.group and not sel.zone:
            issues.append("No metrics selected.")
        issues.extend(self._gate_selection_issues())
        issues.extend(self._metric_setting_issues())
        from track2data.metrics.correlated import correlated_selection_notes

        notes.extend(
            correlated_selection_notes([*sel.individual, *sel.group, *sel.zone])
        )
        return issues, notes

    def _metric_setting_issues(self) -> list[str]:
        """One blocking issue per metric setting that is below its declared minimum.

        A setting such as GL-13's ``k_max`` has no meaning below its minimum (a k-th
        neighbour needs k >= 1), so the project is refused rather than the metric failing
        mid-run and being silently dropped from the export.
        """
        from track2data import metrics as metrics_registry

        sel = self._manifest.metrics
        issues: list[str] = []
        for metric_id in [*sel.individual, *sel.group, *sel.zone]:
            cls = metrics_registry.get(metric_id)
            if cls is None:  # not registered: no parameters to check
                continue
            overrides = sel.config.get(metric_id, {})
            for param in cls.parameters:
                value = overrides.get(param.name)
                if param.derived or param.minimum is None or value is None:
                    continue
                if isinstance(value, bool) or not isinstance(value, (int, float)):
                    continue
                if value < param.minimum:
                    issues.append(
                        f"{metric_id} setting '{param.name}' is {value:g}; "
                        f"it must be at least {param.minimum:g}."
                    )
        return issues

    def session_read_issues(self) -> list[str]:
        """One issue per session that cannot be read as the project is set up.

        A pre-flight check, kept apart from :meth:`validation_issues` because it opens every
        session (the cheap ``probe`` path, not a full read): the CLI's ``validate`` runs it,
        the GUI does not on each edit. It reports what ``run`` would fail on for that
        session: a missing video size or frame rate, a pickle without consent, a reader
        that is not installed. The message carries the error code, subject and fix.
        """
        from track2data.core.errors import Track2DataError

        issues: list[str] = []
        allow_pickle = self._manifest.security.allow_pickle_trajectories
        for ref in self._checked_refs(sides=True):
            try:
                if ref.reader is None:
                    probe_session(Path(ref.folder), allow_pickle=allow_pickle)
                else:
                    probe_session(
                        Path(ref.folder),
                        reader=ref.reader,
                        options=ref.reader_options,
                        allow_pickle=allow_pickle,
                    )
            except Track2DataError as exc:
                issues.append(f"session '{ref.session_id}': {exc}")
            except Exception as exc:  # a reader's own failure is still a reason not to run
                issues.append(f"session '{ref.session_id}': cannot be read: {exc}")
        return issues

    def consistency_warnings(self) -> list[str]:
        """Report the ways this project's sessions disagree with each other.

        Non-blocking by design (see :meth:`validate`): pooling 30 fps and 60
        fps sessions is a defensible thing to do deliberately and a serious
        mistake to do by accident, and only the analyst can tell those apart.

        Reads every session folder, like ``_session_calibration_issues()``
        and for the same reason -- this is an explicit pre-flight action, not
        something called on every keystroke, so a complete report is worth
        the I/O. Unreadable sessions are skipped silently here; ``validate()``
        and the run itself both report them.

        Also carries the reader advisories (a reader that was never checked
        against real output; body-length calibration for a tracker that
        reports no body length). They are not disagreements between
        sessions, but they are the same kind of fact: true of the project,
        invisible in the numbers, and worth knowing before pooling them.
        """
        from track2data.core.session_consistency import (
            calibration_spread_warnings,
            heterogeneity_warnings,
        )
        from track2data.readers.advisories import reader_advisories

        summaries = self._session_summaries()
        return [
            *heterogeneity_warnings(summaries),
            *calibration_spread_warnings(summaries),
            *reader_advisories(summaries),
            *self._view_selection_notes(),
        ]

    def _session_summaries(self) -> list[SessionSummary]:
        """Read every session that takes part in the run and summarise it (see
        :meth:`_checked_refs`: in 3-D, the top session of each pair with fusion settings).

        Best-effort: a session that cannot be read contributes nothing rather
        than aborting the report, because the whole point is to describe the
        sessions that *will* take part in the run.
        """
        from track2data.core.session_consistency import SessionSummary

        mode = self._manifest.calibration.mode
        summaries: list[SessionSummary] = []
        for ref in self._checked_refs(sides=False):
            try:
                session = self.import_ref(ref)
            except Exception:
                continue
            summaries.append(
                SessionSummary.from_session(
                    session,
                    calibration_mode=mode,
                    is_identity_free=self.identity_free_for(
                        session, ref.identity_free_override
                    ),
                    px_per_cm=self._resolve_px_per_cm(session),
                )
            )
        return summaries

    def _checked_refs(self, *, sides: bool) -> list[SessionRef]:
        """The sessions a pre-flight check reads: every session in 2-D. In 3-D only the sessions
        of pairs with fusion settings (the others never run): the top sessions, which become the
        units, plus the side sessions when *sides* (they are preprocessed before fusing too)."""
        refs = self._manifest.sessions
        if self._manifest.mode.dimension != "3d":
            return list(refs)
        wanted: set[str] = set()
        for pair in self._manifest.view_pairs:
            if pair.fusion is not None:
                wanted.add(pair.top_session_id)
                if sides:
                    wanted.add(pair.side_session_id)
        return [ref for ref in refs if ref.session_id in wanted]

    def _resolve_px_per_cm(self, session: Session) -> float | None:
        """The px-to-cm ratio this session would be calibrated with, if any.

        Mirrors the branch structure of ``preprocess()``'s calibration step
        without running it: enough to answer "will this session get real
        *_cm columns?", which is what the consistency report turns on.
        """
        cfg = self._manifest.calibration
        if cfg.mode == "scalar":
            return cfg.px_per_cm if cfg.px_per_cm and cfg.px_per_cm > 0 else None
        if cfg.mode == "session":
            from track2data.calibration.session_unit import session_scale

            return session_scale(
                session.length_unit, session.length_calibrations, cfg.session_calibration_stat
            )
        # "bodylength" derives a per-animal scale from body_length_px rather
        # than a single session-wide ratio; it produces *_bl columns whether
        # or not a length_unit exists, so treat the session's own unit as the
        # thing that decides whether *_cm columns are real.
        return session.length_unit

    def _gate_selection_issues(self) -> list[str]:
        """Warn when the identity gate and the camera-view gate would, together, empty the
        whole run.

        The identity half, in full:

        Selecting only identity-dependent metrics on a project where every
        session is identity-free is not an error -- compute_metrics skips
        them and the diagnostics still export -- but the run produces no
        metric output at all, which is worth saying before it starts
        rather than leaving the user to notice the empty CSVs.

        Reads the manifest's cached flags rather than opening every session
        the way _session_calibration_issues() does, so on a CLI project
        (where nothing populates that cache) this stays silent and the run
        proceeds. That is the intended trade: the gate itself resolves from
        the session file and still fires, and the export's "Metrics skipped"
        section records it -- this is only the early warning, not the
        safeguard, and it isn't worth reading 70 session folders for.
        """
        sessions = self._manifest.sessions
        selected = {
            *self._manifest.metrics.individual,
            *self._manifest.metrics.group,
            *self._manifest.metrics.zone,
        }
        if not sessions or not selected:
            return []
        identity = (
            self.identity_skipped_metrics(True)
            if all(ref.is_identity_free() for ref in sessions)
            else {}
        )
        view = self.view_skipped_metrics()
        if len(set(identity) | set(view)) < len(selected):
            return []
        if not view:
            return [
                "Every session is identity-free and every selected metric "
                f"({', '.join(sorted(identity))}) requires identity, so the run "
                "would produce diagnostics only. Select identity-independent "
                "metrics, or untick 'Identity-free' for the sessions that do "
                "preserve identities."
            ]
        depth_ids = self._depth_scale_ids(view)
        reasons = " ".join(f"{mid}: {view[mid]}." for mid in sorted(depth_ids))
        if not identity:
            if depth_ids:
                if len(depth_ids) < len(view):
                    hint = (
                        "Set the camera view on the Calibration screen for the others, or "
                        "select metrics that apply to this project."
                    )
                else:
                    hint = "Select metrics that apply to this project."
                return [
                    f"Every selected metric ({', '.join(sorted(view))}) is ruled out, so the "
                    f"run would produce diagnostics only. {reasons} {hint}"
                ]
            fix = (
                "Set the camera view on the Calibration screen, or select metrics "
                "that apply to this recording."
            )
            return [
                f"Every selected metric ({', '.join(sorted(view))}) needs a different "
                "camera view than the project's, so the run would produce diagnostics "
                f"only. {fix}"
            ]
        causes = "the identity-free sessions or the project's camera view"
        fix = "set the camera view on the Calibration screen"
        if depth_ids:
            causes = "the identity-free sessions or the 3-D requirements"
            fix = "fix the 3-D requirements above"
            if len(depth_ids) < len(view):
                causes = "the identity-free sessions, the camera view or the 3-D requirements"
                fix = "set the camera view on the Calibration screen"
        return [
            f"Every selected metric ({', '.join(sorted(selected))}) is ruled out, by "
            f"{causes}, so the run would produce diagnostics only. {reasons} Untick "
            f"'Identity-free' where identities were preserved, {fix}, or select other "
            "metrics."
        ]

    def _depth_scale_ids(self, skipped: dict[str, str]) -> set[str]:
        """The ids in *skipped* whose reason is a depth-scale one (not a camera-view one)."""
        from track2data.metrics.availability import DEPTH_SCALE_REASONS

        return {mid for mid in skipped if skipped[mid] in DEPTH_SCALE_REASONS}

    def _view_selection_notes(self) -> list[str]:
        """Say which selected metrics the camera view will skip, when others still run.

        When *every* selected metric is ruled out, validate() already blocks the run with its
        own message, so this stays silent rather than repeat it.
        """
        selected = {
            *self._manifest.metrics.individual,
            *self._manifest.metrics.group,
            *self._manifest.metrics.zone,
        }
        view = self.view_skipped_metrics()
        if not view or len(view) >= len(selected):
            return []
        return [
            f"{mid} will be skipped: {reason}." for mid, reason in sorted(view.items())
        ]

    def _native_setup_issues(self) -> list[str]:
        """:func:`native_setup_issues` for this project, with each native session's unit read
        from its file (:meth:`read_ref`, without the import checks, so a session in another
        unit is reported here by name rather than as unreadable). Replaces the session
        calibration check for a native project: its sessions' scale is 1.0 by construction."""
        from track2data.readers.native3d import NATIVE_3D_READERS

        if self._manifest.calibration.mode != "session":
            return native_setup_issues(self._manifest, {})
        units: dict[str, str] = {}
        unreadable: list[str] = []
        for ref in self._manifest.sessions:
            if ref.reader not in NATIVE_3D_READERS:
                continue
            try:
                session = self.read_ref(ref)
            except Exception:
                unreadable.append(ref.session_id)
                continue
            units[ref.session_id] = session.coordinate_unit or ""
        issues = native_setup_issues(self._manifest, units)
        if unreadable:
            issues.append("These native 3-D sessions could not be read: " + ", ".join(unreadable))
        return issues

    def _session_calibration_issues(self) -> list[str]:
        """Fail loudly, name the sessions: for 'session' calibration
        mode, every session the run preprocesses (see _checked_refs: in
        3-D, both sessions of each pair with fusion settings) must carry its own length_unit, or
        the run should be blocked here rather than each affected
        session silently failing calibration one at a time inside
        Engine.run() (see apply_session_calibration's CAL-SESSION-MISSING).
        Reads every session up front (same I/O cost as import_sessions())
        -- validate() is an explicit pre-flight action, not something
        called on every keystroke, so this is worth the cost for a
        complete report instead of a partial one."""
        from track2data.calibration.session_unit import session_scale

        missing: list[str] = []
        unreadable: list[str] = []
        for ref in self._checked_refs(sides=True):
            try:
                session = self.import_ref(ref)
            except Exception:
                unreadable.append(ref.session_id)
                continue
            if (
                session_scale(
                    session.length_unit,
                    session.length_calibrations,
                    self._manifest.calibration.session_calibration_stat,
                )
                is None
            ):
                missing.append(ref.session_id)

        issues: list[str] = []
        if missing:
            issues.append(
                "Session calibration selected but these sessions have no length_unit: "
                + ", ".join(missing)
                + ". Calibrate them in the idtracker.ai validator, give a scale (pixels per cm) "
                "when importing other trackers' files, or switch calibration mode."
            )
        if unreadable:
            issues.append(
                "Session calibration selected but these sessions could not be read to "
                "check length_unit: " + ", ".join(unreadable)
            )
        return issues
