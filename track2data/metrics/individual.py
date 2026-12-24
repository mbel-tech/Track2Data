"""
Individual-level metrics: IL-1 to IL-11 and IL-14 to IL-17.

Each class implements :class:`track2data.metrics.base.Metric` and returns
a :class:`pandas.DataFrame` with at least the columns ``session_id``,
``metric_id``, and ``individual_id``.
"""

from __future__ import annotations

import logging
from typing import ClassVar

import numpy as np
import pandas as pd

from track2data.core.models import PreprocessedSession
from track2data.metrics.base import Metric, MetricDocumentation, MetricParameter
from track2data.metrics.bouts import compute_bout_criterion_interval
from track2data.metrics.geometry3d import body_length_cm, positions_cm, vertical_speed
from track2data.metrics.notes import (
    MEAN_HEADING_ALPHA,
    MIN_HEADINGS,
    MIN_RESULTANT_LENGTH,
    TURN_WINDOW_S,
    join_notes,
)
from track2data.metrics.references import (
    BENHAMOU_2004,
    BENHAMOU_2013,
    BERENS_2009,
    BJORNERAAS_2010,
    CACHAT_2010,
    EGAN_2009,
    EILAM_GOLANI_1989,
    FREUND_2013,
    HALL_1934,
    KALUEFF_2013,
    KAREIVA_SHIGESADA_1983,
    MARQUES_2018,
    MARTIN_BATESON_2007,
    MAXIMINO_2010,
    MWAFFO_2015,
    SCHNORR_2012,
    SIBLY_1990,
    SIMON_1994,
    STEWART_2012,
)

logger = logging.getLogger(__name__)


def _bl_px(session: PreprocessedSession, k: int) -> float:
    """Body length of animal ``k`` in pixels; NaN when unavailable."""
    bl = session.body_length_in_px()
    return float(bl[k]) if bl is not None else np.nan


def _activity_threshold(speed: np.ndarray, cfg: dict | None) -> float:
    """IL-4 / IL-7 activity threshold: ``cfg['threshold_px_s']`` verbatim, else
    ``mean(speed) * threshold_multiplier`` (default 0.1) over all valid frames."""
    if cfg is not None and "threshold_px_s" in cfg:
        return float(cfg["threshold_px_s"])
    multiplier = 0.1
    if cfg is not None and "threshold_multiplier" in cfg:
        multiplier = float(cfg["threshold_multiplier"])
    valid = speed[~np.isnan(speed)]
    return float(np.mean(valid) * multiplier) if len(valid) > 0 else 0.0


# ── IL-1: PathLength ──────────────────────────────────────────────────────────


class PathLength(Metric):
    """IL-1 — Total distance travelled (path length) per individual."""

    id = "IL-1"
    name = "path_length"
    label = "Distance Travelled"
    level = "individual"
    priority = "primary"
    requires_identity = True
    output_columns: ClassVar[list[str]] = [
        "session_id",
        "metric_id",
        "individual_id",
        "path_length_px",
        # Emitted unconditionally: NaN when the session is uncalibrated,
        # rather than absent. A column that appears and disappears with
        # the project's calibration state cannot be a stable contract for
        # the exporters, the UI or a downstream script.
        "path_length_cm",
        "path_length_bl",
    ]
    documentation = MetricDocumentation(
        definition="Total distance travelled by each individual over the session.",
        formula_plain="sum of ||xy[t+1,k] - xy[t,k]|| for non-NaN consecutive frame pairs",
        inputs=["PreprocessedSession.xy"],
        assumptions=[
            "Post-smoothing xy is used; gaps produce no displacement",
            "An animal with no valid consecutive pair of positions has no measured "
            "distance: it reports NaN (pixels and converted units), never 0",
            "Interpolated frames contribute a straight line, which understates "
            "the real path across a gap -- see D-11's frac_interpolated for how "
            "much of this value rests on them",
        ],
        warnings=[
            "Under-smoothed data inflates path length. This is not a rounding "
            "effect but a systematic bias: summing step lengths sums "
            "|dx| rather than dx, and E[|dx|] > |E[dx]| whenever there is "
            "positional noise, so the inflation is always upward and grows "
            "with frame rate (more, shorter steps means a larger share of "
            "each step is noise). Comparing path length across sessions "
            "recorded at different frame rates is therefore comparing "
            "different amounts of inflation -- see sessions.csv.",
        ],
        citation="Standard kinematics",
        supporting_references=[MARTIN_BATESON_2007],
    )

    def compute(self, session: PreprocessedSession, cfg: dict | None = None) -> pd.DataFrame:
        """Compute path length for every individual in *session*.

        Parameters
        ----------
        session:
            A fully preprocessed session.
        cfg:
            Optional configuration dict (unused for this metric).

        Returns
        -------
        pd.DataFrame
            One row per individual with columns ``session_id``, ``metric_id``,
            ``individual_id``, ``path_length_px``, and optionally
            ``path_length_cm`` / ``path_length_bl``.
        """
        xy = session.xy  # (n_frames, n_animals, 2)
        n_animals = session.n_animals

        records: list[dict] = []
        for k in range(n_animals):
            traj = xy[:, k, :]  # (n_frames, 2)
            # Consecutive displacements, skipping pairs where either frame is NaN
            diff = traj[1:] - traj[:-1]  # (n_frames-1, 2)
            valid = ~(np.isnan(diff[:, 0]) | np.isnan(diff[:, 1]))
            # No valid consecutive pair means no displacement was ever measured: that is
            # unavailable, not a distance of zero. (An empty sum is 0.0, which would read as
            # "did not move" for an animal that was never tracked.)
            if valid.any():
                path_px = float(np.sqrt((diff[valid] ** 2).sum(axis=1)).sum())
            else:
                path_px = float("nan")

            row: dict = {
                "session_id": session.session_id,
                "metric_id": self.id,
                "individual_id": k,
                "path_length_px": path_px,
            }

            row["path_length_cm"] = (
                path_px / session.px_per_cm if session.px_per_cm is not None else np.nan
            )
            bl_px = _bl_px(session, k)
            row["path_length_bl"] = path_px / bl_px if bl_px > 0 else np.nan

            records.append(row)

        return pd.DataFrame(records)


# ── IL-2: Speed ───────────────────────────────────────────────────────────────


class Speed(Metric):
    """IL-2 — Mean, median, and max speed per individual."""

    id = "IL-2"
    name = "speed"
    label = "Speed (mean / median / max)"
    level = "individual"
    priority = "primary"
    requires_identity = True
    output_columns: ClassVar[list[str]] = [
        "session_id",
        "metric_id",
        "individual_id",
        "mean_speed_px_s",
        "median_speed_px_s",
        "max_speed_px_s",
        # Emitted unconditionally: NaN when the session is uncalibrated,
        # rather than absent. A column that appears and disappears with
        # the project's calibration state cannot be a stable contract for
        # the exporters, the UI or a downstream script.
        "mean_speed_cm_s",
        "mean_speed_bl_s",
    ]
    documentation = MetricDocumentation(
        definition="Mean, median, and maximum speed of each individual over the session.",
        formula_plain="mean/median/max of kinematics.speed_px_s per animal (NaN excluded)",
        inputs=["PreprocessedSession.kinematics.speed_px_s"],
        assumptions=["speed_px_s is pre-computed by the kinematics pipeline"],
        warnings=["Max speed is sensitive to remaining jump artefacts"],
        citation="Standard kinematics",
        supporting_references=[BJORNERAAS_2010],
    )

    def compute(self, session: PreprocessedSession, cfg: dict | None = None) -> pd.DataFrame:
        """Compute speed statistics for every individual in *session*.

        Parameters
        ----------
        session:
            A fully preprocessed session.
        cfg:
            Optional configuration dict (unused for this metric).

        Returns
        -------
        pd.DataFrame
            One row per individual.
        """
        speed = session.kinematics.speed_px_s  # (n_frames, n_animals)
        n_animals = session.n_animals

        records: list[dict] = []
        for k in range(n_animals):
            s = speed[:, k]
            valid = s[~np.isnan(s)]

            mean_s = float(np.mean(valid)) if len(valid) > 0 else np.nan
            median_s = float(np.median(valid)) if len(valid) > 0 else np.nan
            max_s = float(np.max(valid)) if len(valid) > 0 else np.nan

            row: dict = {
                "session_id": session.session_id,
                "metric_id": self.id,
                "individual_id": k,
                "mean_speed_px_s": mean_s,
                "median_speed_px_s": median_s,
                "max_speed_px_s": max_s,
            }

            row["mean_speed_cm_s"] = (
                mean_s / session.px_per_cm
                if session.px_per_cm is not None and not np.isnan(mean_s)
                else np.nan
            )
            bl_px = _bl_px(session, k)
            row["mean_speed_bl_s"] = (
                mean_s / bl_px if bl_px > 0 and not np.isnan(mean_s) else np.nan
            )

            records.append(row)

        return pd.DataFrame(records)


# ── IL-3: CentreDistance ──────────────────────────────────────────────────────


class CentreDistance(Metric):
    """IL-3 — Mean distance from arena centre per individual."""

    id = "IL-3"
    name = "centre_distance"
    label = "Distance from Arena Centre"
    level = "individual"
    # Arena-plan geometry: meaningless in a side view. "unknown" stays in so a project that never
    # declared a view keeps both metrics.
    valid_camera_views = frozenset({"top", "unknown"})
    priority = "primary"
    requires_identity = True
    output_columns: ClassVar[list[str]] = [
        "session_id",
        "metric_id",
        "individual_id",
        "mean_centre_distance_px",
        # Emitted whenever an arena radius is known, which -- since the
        # radius became a derived parameter -- is every run.
        "time_in_centre_pct",
    ]
    documentation = MetricDocumentation(
        definition=(
            "Mean Euclidean distance of each individual from the centre of the "
            "arena it occupies, over the session.  Also reports the fraction of "
            "time spent within the inner part of that arena (radius = "
            "arena_radius * inner_radius_fraction, default half)."
        ),
        formula_plain=(
            "d[t,k] = ||xy[t,k] - centre[k]||; "
            "mean_centre_distance_px = mean over non-NaN frames; "
            "time_in_centre_pct = fraction of non-NaN frames with "
            "d[t,k] < arena_radius[k] * inner_radius_fraction"
        ),
        inputs=["PreprocessedSession.xy", "PreprocessedSession.main_zone"],
        assumptions=[
            "The centre and radius are derived per session from the project's "
            "own main-level zone geometry, or the video frame when no zones are "
            "defined; with several main arenas each animal is measured from the "
            "one it occupies"
        ],
        warnings=[
            "For a non-circular arena, centre-distance is interpretable only "
            "with a clearly defined origin",
            "In a non-circular (e.g. rectangular) arena, centre-distance is not "
            "monotonic in distance-to-wall -- a corner-hugging animal can score "
            "the same centre-distance as one near a wall's midpoint; see IL-14 "
            "for the wall-distance-specific measure",
        ],
        primary_reference=SCHNORR_2012,
        supporting_references=[SIMON_1994, HALL_1934],
    )
    parameters: ClassVar[list[MetricParameter]] = [
        MetricParameter(
            name="centre", label="Arena centre", kind="float", derived=True,
            help="Derived from the project's main zone, or the video frame centre.",
        ),
        MetricParameter(
            name="arena_radius", label="Arena radius", kind="float", derived=True, unit="px",
        ),
        MetricParameter(
            name="centres", label="Arena centre per animal", kind="float", derived=True,
            help=(
                "With several main zones, each animal is measured from the arena "
                "it occupies rather than from one shared centre."
            ),
        ),
        MetricParameter(
            name="arena_radii", label="Arena radius per animal", kind="float",
            derived=True, unit="px",
        ),
        MetricParameter(
            name="inner_radius_fraction",
            label="Inner-radius fraction",
            kind="float",
            default=0.5,
            minimum=0.0,
            maximum=1.0,
            help=(
                "Fraction of arena_radius defining the 'inner' zone for "
                "time_in_centre_pct (0.5 = inner half)."
            ),
        ),
    ]

    def compute(self, session: PreprocessedSession, cfg: dict | None = None) -> pd.DataFrame:
        """Compute centre-distance statistics for every individual in *session*.

        Parameters
        ----------
        session:
            A fully preprocessed session.
        cfg:
            Optional configuration dict.  Keys:
            ``centres`` — one ``[x, y]`` arena centre per animal, so each
            animal is measured from the arena it occupies (see
            ``metrics/derived.py``). Takes precedence over ``centre``.
            ``arena_radii`` — one radius per animal, likewise.
            ``centre`` — a single ``[x, y]`` centre shared by every animal.
            ``arena_radius`` — a single radius; enables ``time_in_centre_pct``.
            ``inner_radius_fraction`` — fraction of the arena radius defining
            the "inner" zone for ``time_in_centre_pct`` (default 0.5).

        Returns
        -------
        pd.DataFrame
            One row per individual.
        """
        xy = session.xy  # (n_frames, n_animals, 2)
        n_animals = session.n_animals

        # Determine centre
        if cfg is not None and "centre" in cfg:
            centre = np.asarray(cfg["centre"], dtype=np.float64)
        else:
            # Compute mean of all non-NaN positions across all animals
            all_x = xy[:, :, 0].ravel()
            all_y = xy[:, :, 1].ravel()
            valid = ~(np.isnan(all_x) | np.isnan(all_y))
            if valid.sum() > 0:
                centre = np.array([np.mean(all_x[valid]), np.mean(all_y[valid])])
            else:
                centre = np.array([0.0, 0.0])

        arena_radius: float | None = None
        if cfg is not None and "arena_radius" in cfg:
            arena_radius = float(cfg["arena_radius"])

        # Per-animal geometry, when the session provides it. Under the
        # exclusive_rois layout each animal lives in its own arena, so a
        # single shared centre would sit in the gap between arenas and
        # measure every distance from a point no animal ever occupies.
        centres_per_animal = None
        if cfg is not None and cfg.get("centres") is not None:
            centres_per_animal = np.asarray(cfg["centres"], dtype=np.float64)

        radii_per_animal = None
        if cfg is not None and cfg.get("arena_radii") is not None:
            radii_per_animal = [float(r) for r in cfg["arena_radii"]]

        inner_radius_fraction = 0.5
        if cfg is not None and "inner_radius_fraction" in cfg:
            inner_radius_fraction = float(cfg["inner_radius_fraction"])

        records: list[dict] = []
        for k in range(n_animals):
            # This animal's own arena, falling back to the session-level
            # centre/radius when no per-animal geometry was supplied.
            if centres_per_animal is not None and k < len(centres_per_animal):
                animal_centre = centres_per_animal[k]
            else:
                animal_centre = centre

            if radii_per_animal is not None and k < len(radii_per_animal):
                animal_radius: float | None = radii_per_animal[k]
            else:
                animal_radius = arena_radius

            traj = xy[:, k, :]  # (n_frames, 2)
            valid_mask = ~np.isnan(traj[:, 0])
            valid_traj = traj[valid_mask]

            if len(valid_traj) == 0:
                mean_dist = np.nan
                row: dict = {
                    "session_id": session.session_id,
                    "metric_id": self.id,
                    "individual_id": k,
                    "mean_centre_distance_px": mean_dist,
                }
                if animal_radius is not None:
                    row["time_in_centre_pct"] = np.nan
                records.append(row)
                continue

            diffs = valid_traj - animal_centre  # (n_valid, 2)
            dists = np.sqrt((diffs**2).sum(axis=1))
            mean_dist = float(dists.mean())

            row = {
                "session_id": session.session_id,
                "metric_id": self.id,
                "individual_id": k,
                "mean_centre_distance_px": mean_dist,
            }

            if animal_radius is not None:
                inner_radius = animal_radius * inner_radius_fraction
                time_in_centre = float((dists < inner_radius).mean())
                row["time_in_centre_pct"] = time_in_centre

            records.append(row)

        return pd.DataFrame(records)


# ── IL-4: Activity ────────────────────────────────────────────────────────────


class Activity(Metric):
    """IL-4 — Active / freezing fraction per individual."""

    id = "IL-4"
    name = "activity"
    label = "Activity / Freezing Fraction"
    level = "individual"
    priority = "primary"
    requires_identity = True
    output_columns: ClassVar[list[str]] = [
        "session_id",
        "metric_id",
        "individual_id",
        "active_fraction",
        "freezing_fraction",
        "threshold_px_s",
    ]
    documentation = MetricDocumentation(
        definition=(
            "Fraction of frames in which each individual is classified as active "
            "(speed > threshold) or frozen (speed ≤ threshold)."
        ),
        formula_plain=(
            "active[t,k] = (speed[t,k] > threshold); "
            "active_fraction = mean over non-NaN frames"
        ),
        inputs=["PreprocessedSession.kinematics.speed_px_s"],
        assumptions=[
            "Threshold can be supplied via cfg['threshold_px_s']; "
            "otherwise estimated as mean(speed) * 0.1 pooled across all animals"
        ],
        warnings=["Threshold choice strongly affects classification"],
        primary_reference=CACHAT_2010,
        supporting_references=[STEWART_2012, KALUEFF_2013, EGAN_2009],
    )
    parameters: ClassVar[list[MetricParameter]] = [
        MetricParameter(
            name="threshold_px_s",
            label="Activity threshold",
            kind="float",
            unit="px/s",
            help="Speed above which an animal counts as active. Auto-computed when unset.",
        ),
        MetricParameter(
            name="threshold_multiplier",
            label="Auto-threshold multiplier",
            kind="float",
            default=0.1,
            minimum=0.0,
            help=(
                "Only used when threshold_px_s is unset: the auto threshold "
                "is mean(speed) * threshold_multiplier."
            ),
        ),
    ]

    @classmethod
    def resolve_for_windows(cls, session: object, cfg: dict | None) -> dict:
        speed = session.kinematics.speed_px_s  # type: ignore[attr-defined]
        return {"threshold_px_s": _activity_threshold(speed, cfg)}

    def compute(self, session: PreprocessedSession, cfg: dict | None = None) -> pd.DataFrame:
        """Compute activity / freezing fractions for every individual.

        Parameters
        ----------
        session:
            A fully preprocessed session.
        cfg:
            Optional dict.  If ``cfg['threshold_px_s']`` is present it is used
            as the activity threshold; otherwise a data-driven threshold is
            computed as ``mean(speed_px_s) * cfg['threshold_multiplier']``
            (default multiplier 0.1).

        Returns
        -------
        pd.DataFrame
            One row per individual.
        """
        speed = session.kinematics.speed_px_s  # (n_frames, n_animals)

        # Determine threshold
        threshold = _activity_threshold(speed, cfg)

        n_animals = session.n_animals
        records: list[dict] = []
        for k in range(n_animals):
            s = speed[:, k]
            mask = ~np.isnan(s)
            if mask.sum() == 0:
                active_frac = np.nan
                freezing_frac = np.nan
            else:
                active_frac = float((s[mask] > threshold).mean())
                freezing_frac = 1.0 - active_frac

            records.append(
                {
                    "session_id": session.session_id,
                    "metric_id": self.id,
                    "individual_id": k,
                    "active_fraction": active_frac,
                    "freezing_fraction": freezing_frac,
                    "threshold_px_s": threshold,
                }
            )

        return pd.DataFrame(records)


# ── IL-5: Tortuosity ──────────────────────────────────────────────────────────


_EPSILON = 1e-6  # guard against zero displacement
#: METRICS_SPEC IL-5: undefined when start == end, so capped rather than reported as ~1e9.
_TORTUOSITY_CAP = 1e6


class Tortuosity(Metric):
    """IL-5 — Path tortuosity (path length / straight-line distance) per individual."""

    id = "IL-5"
    window_safe = False
    name = "tortuosity"
    label = "Tortuosity"
    level = "individual"
    priority = "primary"
    requires_identity = True
    output_columns: ClassVar[list[str]] = ["session_id", "metric_id", "individual_id", "tortuosity"]
    documentation = MetricDocumentation(
        definition=(
            "Ratio of total path length to the straight-line (Euclidean) distance "
            "between the first and last valid positions -- the reciprocal of the "
            "straightness index D/L, computed once over the whole track (no "
            "windowing). A value of 1 indicates a perfectly straight path; higher "
            "values indicate more tortuous paths. This is one of several "
            "tortuosity estimators in the literature (straightness index, "
            "sinuosity, fractal dimension); Benhamou 2004's central finding is "
            "that these are not interchangeable and are scale-dependent, so this "
            "citation supports the straightness-index form specifically, not "
            "tortuosity in general."
        ),
        formula_plain="min(path_length / max(||end - start||, ε), 1e6), ε=1e-6",
        inputs=["PreprocessedSession.xy"],
        assumptions=[
            "Missing frames before the first or after the last position are ignored; a "
            "missing frame between them makes the value NaN, because the path would skip "
            "the gap while the straight line spans it",
        ],
        warnings=[
            "Very short paths or static animals give unreliable tortuosity",
            "Whole-track D/L is scale- and duration-dependent; comparing "
            "sessions of different length or sampling rate is not meaningful "
            "without accounting for this",
        ],
        primary_reference=BENHAMOU_2004,
        supporting_references=[KAREIVA_SHIGESADA_1983, BENHAMOU_2013],
    )

    def compute(self, session: PreprocessedSession, cfg: dict | None = None) -> pd.DataFrame:
        """Compute tortuosity for every individual in *session*.

        Parameters
        ----------
        session:
            A fully preprocessed session.
        cfg:
            Optional configuration dict (unused for this metric).

        Returns
        -------
        pd.DataFrame
            One row per individual with columns ``session_id``, ``metric_id``,
            ``individual_id``, and ``tortuosity``.
        """
        xy = session.xy  # (n_frames, n_animals, 2)
        n_animals = session.n_animals

        records: list[dict] = []
        for k in range(n_animals):
            traj = xy[:, k, :]  # (n_frames, 2)
            valid_mask = ~np.isnan(traj[:, 0])
            valid_traj = traj[valid_mask]  # only non-NaN rows

            idx = np.flatnonzero(valid_mask)
            if len(valid_traj) < 2:
                tortuosity = np.nan
            elif len(idx) != idx[-1] - idx[0] + 1:
                # A gap between the first and last positions: the path length would skip
                # it while the straight line spans it, giving values below 1.
                tortuosity = np.nan
            else:
                # Path length over non-NaN consecutive frame pairs
                diff = traj[1:] - traj[:-1]  # (n_frames-1, 2) — may contain NaN
                valid_diff = ~(np.isnan(diff[:, 0]) | np.isnan(diff[:, 1]))
                path_len = float(np.sqrt((diff[valid_diff] ** 2).sum(axis=1)).sum())

                # Straight-line distance between first and last valid positions
                start = valid_traj[0]
                end = valid_traj[-1]
                straight = float(np.sqrt(((end - start) ** 2).sum()))
                tortuosity = min(path_len / max(straight, _EPSILON), _TORTUOSITY_CAP)

            records.append(
                {
                    "session_id": session.session_id,
                    "metric_id": self.id,
                    "individual_id": k,
                    "tortuosity": tortuosity,
                }
            )

        return pd.DataFrame(records)


# ── IL-6: Acceleration ────────────────────────────────────────────────────────


class Acceleration(Metric):
    """IL-6 — Mean absolute, RMS, and max acceleration per individual."""

    id = "IL-6"
    name = "acceleration"
    label = "Acceleration (mean abs / RMS / max)"
    level = "individual"
    priority = "primary"
    requires_identity = True
    output_columns: ClassVar[list[str]] = [
        "session_id",
        "metric_id",
        "individual_id",
        "mean_abs_accel_px_s2",
        "rms_accel_px_s2",
        "max_accel_px_s2",
    ]
    documentation = MetricDocumentation(
        definition=(
            "Mean absolute acceleration, root-mean-square acceleration, and maximum "
            "absolute acceleration per individual over the session."
        ),
        formula_plain=(
            "mean_abs = mean(|a[t,k]|); "
            "rms = sqrt(mean(a[t,k]^2)); "
            "max = max(|a[t,k]|) — all NaN frames excluded"
        ),
        inputs=["PreprocessedSession.kinematics.accel_px_s2"],
        assumptions=[
            "accel_px_s2 is pre-computed by the kinematics pipeline",
            "This is the TANGENTIAL acceleration -- the rate of change of "
            "speed, d|v|/dt -- not the magnitude of the acceleration vector. "
            "An animal turning at constant speed reports zero here, because "
            "its speed is not changing; the centripetal component belongs to "
            "the turning metrics (IL-8, IL-11).",
            "Undefined, and reported as NaN, while an animal is stationary: "
            "with no direction of travel there is no tangent to project onto.",
        ],
        warnings=[
            "Remaining jump artefacts inflate max acceleration",
            "Values depend on PreprocessConfig.kinematics.method. The default "
            "'savgol' takes one filtered derivative per quantity; the retained "
            "'forward_difference' differences an already-differenced series, "
            "which amplifies positional noise twice over and inflates max "
            "acceleration in particular.",
        ],
        citation="Standard kinematics",
    )

    def compute(self, session: PreprocessedSession, cfg: dict | None = None) -> pd.DataFrame:
        """Compute acceleration statistics for every individual in *session*.

        Parameters
        ----------
        session:
            A fully preprocessed session.
        cfg:
            Optional configuration dict (unused for this metric).

        Returns
        -------
        pd.DataFrame
            One row per individual.
        """
        accel = session.kinematics.accel_px_s2  # (n_frames, n_animals)
        n_animals = session.n_animals

        records: list[dict] = []
        for k in range(n_animals):
            a = accel[:, k]
            valid = a[~np.isnan(a)]

            if len(valid) == 0:
                mean_abs = np.nan
                rms = np.nan
                max_abs = np.nan
            else:
                abs_valid = np.abs(valid)
                mean_abs = float(abs_valid.mean())
                rms = float(np.sqrt((valid**2).mean()))
                max_abs = float(abs_valid.max())

            records.append(
                {
                    "session_id": session.session_id,
                    "metric_id": self.id,
                    "individual_id": k,
                    "mean_abs_accel_px_s2": mean_abs,
                    "rms_accel_px_s2": rms,
                    "max_accel_px_s2": max_abs,
                }
            )

        return pd.DataFrame(records)


# ── IL-7: FreezingBouts ───────────────────────────────────────────────────────


def _true_run_lengths(mask: np.ndarray) -> list[int]:
    """Return the lengths of every contiguous run of ``True`` in a 1-D boolean array.

    A ``False`` entry — including one produced by excluding a NaN frame —
    always ends the current run; runs on either side of it are never
    silently merged together.
    """
    lengths: list[int] = []
    current = 0
    for val in mask:
        if val:
            current += 1
        else:
            if current > 0:
                lengths.append(current)
            current = 0
    if current > 0:
        lengths.append(current)
    return lengths


class FreezingBouts(Metric):
    """IL-7 — Freezing-bout count and duration statistics per individual."""

    id = "IL-7"
    name = "freezing_bouts"
    label = "Freezing-Bout Count & Duration"
    level = "individual"
    priority = "optional"
    requires_identity = True
    output_columns: ClassVar[list[str]] = [
        "session_id",
        "metric_id",
        "individual_id",
        "freezing_bout_count",
        "mean_freezing_duration_s",
        "total_freezing_duration_s",
        "min_bout_frames_used",
        "bout_criterion_effective",
    ]
    documentation = MetricDocumentation(
        definition=(
            "Number and duration of discrete freezing (immobility) bouts per "
            "individual.  A bout is a run of consecutive inactive frames "
            "(speed ≤ threshold, same threshold rule as IL-4) that is at "
            "least `min_bout_frames` frames long."
        ),
        formula_plain=(
            "inactive[t,k] = speed[t,k] <= threshold (NaN frames excluded); "
            "run-length encode inactive; keep runs >= min_bout_frames; "
            "freezing_bout_count = number of qualifying runs; "
            "total_freezing_duration_s = sum(qualifying run lengths) / fps; "
            "mean_freezing_duration_s = total_freezing_duration_s / freezing_bout_count; "
            "min_bout_frames defaults to a fixed 5 frames, or -- when "
            "derive_bout_criterion is switched on -- to the Sibly et al. 1990 "
            "log-survivorship bout-criterion interval (see metrics/bouts.py) "
            "fit to this session's own pooled inactive-run lengths across all "
            "individuals, still falling back to the fixed 5 when that fit "
            "does not converge"
        ),
        inputs=[
            "PreprocessedSession.kinematics.speed_px_s",
            "cfg['min_bout_frames'] (explicit override; else per derive_bout_criterion)",
            "cfg['derive_bout_criterion'] (bool, default False)",
        ],
        assumptions=[
            "Same as IL-4",
            "An animal with no usable speed (all NaN) reports NaN count and durations, not 0 "
            "bouts: nothing was classified. Missing speeds break a run, they never join two",
        ],
        warnings=[
            "Discards short pauses; min duration is study-specific",
            "min_bout_frames_used and bout_criterion_effective report the "
            "threshold actually applied and which criterion produced it "
            "('fixed', 'log_survivorship', or 'fixed_fallback' when a "
            "requested log-survivorship fit did not converge)",
            "With derive_bout_criterion switched on the threshold is fit "
            "per session, so it can differ session to session -- check "
            "min_bout_frames_used before comparing freezing-bout counts "
            "across sessions",
        ],
        primary_reference=CACHAT_2010,
        supporting_references=[SIBLY_1990],
    )
    _FIXED_DEFAULT_MIN_BOUT_FRAMES = 5
    parameters: ClassVar[list[MetricParameter]] = [
        MetricParameter(
            name="threshold_px_s",
            label="Freezing threshold",
            kind="float",
            unit="px/s",
            help=(
                "Speed at or below which an animal counts as inactive. "
                "Auto-computed from this session's own data when unset."
            ),
        ),
        MetricParameter(
            name="threshold_multiplier",
            label="Auto-threshold multiplier",
            kind="float",
            default=0.1,
            minimum=0.0,
            help=(
                "Only used when threshold_px_s is unset: the auto threshold is "
                "mean(speed) * threshold_multiplier. Same rule as IL-4, but set "
                "independently -- changing IL-4's does not change this one."
            ),
        ),
        MetricParameter(
            name="derive_bout_criterion",
            label="Derive bout length from data",
            kind="bool",
            default=False,
            help=(
                "Off (default): a bout is any run of 5+ inactive frames. "
                "On: fit the Sibly et al. 1990 log-survivorship "
                "bout-criterion interval to this session's own inactive-run "
                "lengths and use that instead, so brief tracking dips are "
                "separated from genuine freezing by the data rather than by "
                "a round number. Falls back to 5 frames if the fit does not "
                "converge. Overrides Minimum bout length while it is on."
            ),
        ),
        MetricParameter(
            name="min_bout_frames",
            label="Minimum bout length",
            kind="int",
            minimum=1,
            unit="frames",
            auto_label="Default (5, or fitted)",
            disabled_by="derive_bout_criterion",
            help=(
                "Runs of consecutive inactive frames shorter than this are not "
                "a bout. Ignored while 'Derive bout length from data' is on, "
                "which supplies the threshold instead; the value is kept and "
                "applies again when that switch is turned off."
            ),
        ),
    ]

    @classmethod
    def resolve_for_windows(cls, session: object, cfg: dict | None) -> dict:
        """Activity threshold and (when derived) the bout criterion, both fit on
        the whole session so windows stay comparable."""
        speed = session.kinematics.speed_px_s  # type: ignore[attr-defined]
        threshold = _activity_threshold(speed, cfg)
        out: dict = {"threshold_px_s": threshold}
        if cfg is not None and cfg.get("derive_bout_criterion", False):
            pooled = [
                length
                for k in range(speed.shape[1])
                for length in _true_run_lengths((speed[:, k] <= threshold) & ~np.isnan(speed[:, k]))
            ]
            bci = compute_bout_criterion_interval(pooled)
            if bci.converged:
                out["_bout"] = (int(bci.threshold_frames), "log_survivorship")
            else:
                out["_bout"] = (cls._FIXED_DEFAULT_MIN_BOUT_FRAMES, "fixed_fallback")
        return out

    def compute(self, session: PreprocessedSession, cfg: dict | None = None) -> pd.DataFrame:
        """Compute freezing-bout statistics for every individual in *session*.

        Parameters
        ----------
        session:
            A fully preprocessed session.
        cfg:
            Optional dict.  ``cfg['threshold_px_s']`` overrides the IL-4-style
            activity threshold (default: data-driven ``mean(speed) * 0.1``).
            ``cfg['min_bout_frames']``, when given, is used verbatim and no
            fit is attempted. Otherwise ``cfg['derive_bout_criterion']``
            (bool, default ``False``) decides: off keeps the fixed default
            of 5 frames, on fits the log-survivorship bout-criterion
            interval to this session's own data.

        Returns
        -------
        pd.DataFrame
            One row per individual.
        """
        speed = session.kinematics.speed_px_s  # (n_frames, n_animals)

        # Threshold: the same rule as IL-4 Activity, including its
        # configurable multiplier. IL-7 used to hardcode 0.1 while
        # claiming parity, so raising IL-4's multiplier left
        # active_fraction and freezing_bout_count measured against
        # different thresholds in the same export, with nothing saying so.
        # The two are set independently -- one metric's config never
        # reaches another's cfg -- so both must be changed together.
        threshold = _activity_threshold(speed, cfg)

        fps = session.fps
        n_animals = session.n_animals

        # Inactive runs are needed both to pool the bout-criterion fit
        # (across every individual, for a session-wide threshold that
        # doesn't depend on which animal happens to have more freezing
        # bouts) and to apply it per individual below, so compute them
        # once up front rather than twice.
        inactive_per_animal = []
        for k in range(n_animals):
            s = speed[:, k]
            # NaN frames count as neither active nor inactive: excluding them
            # here also means they break, rather than merge, adjacent runs.
            inactive_per_animal.append((s <= threshold) & ~np.isnan(s))

        derive = bool(cfg.get("derive_bout_criterion", False)) if cfg is not None else False

        if cfg is not None and cfg.get("_bout") is not None:
            # Pre-resolved on the whole session (timepoint binning): every
            # window reports the same criterion instead of refitting its own.
            min_bout_frames, bout_criterion_effective = cfg["_bout"]
        elif derive:
            # The switch wins over an explicit min_bout_frames: ticking it
            # means "let the data decide", which a typed threshold would
            # contradict. The typed value is not discarded -- it is still
            # stored, and applies again the moment the switch goes off.
            pooled_runs = [
                length
                for inactive in inactive_per_animal
                for length in _true_run_lengths(inactive)
            ]
            bci = compute_bout_criterion_interval(pooled_runs)
            if bci.converged:
                min_bout_frames = bci.threshold_frames
                bout_criterion_effective = "log_survivorship"
            else:
                min_bout_frames = self._FIXED_DEFAULT_MIN_BOUT_FRAMES
                bout_criterion_effective = "fixed_fallback"
        elif cfg is not None and cfg.get("min_bout_frames") is not None:
            min_bout_frames = int(cfg["min_bout_frames"])
            bout_criterion_effective = "fixed"
        else:
            min_bout_frames = self._FIXED_DEFAULT_MIN_BOUT_FRAMES
            bout_criterion_effective = "fixed"

        records: list[dict] = []
        for k in range(n_animals):
            run_lengths = _true_run_lengths(inactive_per_animal[k])
            qualifying = [n for n in run_lengths if n >= min_bout_frames]

            bout_count: float = len(qualifying)
            if bool(np.isnan(speed[:, k]).all()):
                # Nothing was classified as active or inactive, so "no bouts" would claim a
                # finding the data cannot support.
                bout_count = total_duration = mean_duration = float("nan")
            elif bout_count > 0:
                total_duration = float(sum(qualifying) / fps)
                mean_duration = float(total_duration / bout_count)
            else:
                total_duration = 0.0
                mean_duration = 0.0

            records.append(
                {
                    "session_id": session.session_id,
                    "metric_id": self.id,
                    "individual_id": k,
                    "freezing_bout_count": bout_count,
                    "mean_freezing_duration_s": mean_duration,
                    "total_freezing_duration_s": total_duration,
                    "min_bout_frames_used": min_bout_frames,
                    "bout_criterion_effective": bout_criterion_effective,
                }
            )

        return pd.DataFrame(records)


# ── IL-8: TurnRate ────────────────────────────────────────────────────────────


class TurnRate(Metric):
    """IL-8 — Mean and median turn rate (heading change) per individual."""

    id = "IL-8"
    name = "turn_rate"
    label = "Turn Rate (Heading Change)"
    level = "individual"
    priority = "advanced"
    requires_identity = True
    output_columns: ClassVar[list[str]] = [
        "session_id",
        "metric_id",
        "individual_id",
        "mean_turn_rate_rad_per_s",
        "median_turn_rate_rad_per_s",
    ]
    documentation = MetricDocumentation(
        definition=(
            "Mean and median rate of heading change per individual, computed "
            "from frame-to-frame heading vectors."
        ),
        formula_plain=(
            "theta[t,k] = heading_rad[t,k] = atan2(dy, dx) of the displacement "
            "vector; dtheta = wrap(theta[t+1,k] - theta[t,k]) with "
            "wrap(x) = atan2(sin(x), cos(x)); "
            "turn_rate = mean(|dtheta|) * fps (median computed analogously)"
        ),
        inputs=["PreprocessedSession.kinematics.heading_rad"],
        assumptions=[
            "Heading is well-defined (i.e. speed > small ε)",
            "Frames where the animal did not move carry no heading, so they "
            "are absent from the denominator rather than counted as a zero "
            "turn. The reported rate therefore describes moving frames only.",
        ],
        warnings=[
            "Stationary frames produce undefined heading; these are skipped. "
            "This silently thins the sample: an animal that spends most of a "
            "session still contributes few frames here, and its turn rate is "
            "estimated from a small and non-random subset of its behaviour. "
            "Check D-11's frac_measured and IL-4's activity fraction before "
            "comparing turn rates between animals of very different activity.",
            "Reports only turn RATE (magnitude), discarding direction -- see "
            "IL-11 for a directional / circular-statistics treatment that "
            "also reveals left/right bias",
        ],
        primary_reference=KAREIVA_SHIGESADA_1983,
        supporting_references=[MWAFFO_2015, MARQUES_2018],
    )

    def compute(self, session: PreprocessedSession, cfg: dict | None = None) -> pd.DataFrame:
        """Compute turn-rate statistics for every individual in *session*.

        Parameters
        ----------
        session:
            A fully preprocessed session.
        cfg:
            Optional configuration dict (unused for this metric).

        Returns
        -------
        pd.DataFrame
            One row per individual.
        """
        heading = session.kinematics.heading_rad  # (n_frames, n_animals)
        fps = session.fps
        n_animals = session.n_animals

        records: list[dict] = []
        for k in range(n_animals):
            theta = heading[:, k]
            theta_t = theta[:-1]
            theta_t1 = theta[1:]
            valid = ~(np.isnan(theta_t) | np.isnan(theta_t1))

            if valid.sum() == 0:
                mean_rate = np.nan
                median_rate = np.nan
            else:
                dtheta = theta_t1[valid] - theta_t[valid]
                # Robust wrap into (-pi, pi]; deliberately not a naive modulo.
                wrapped = np.arctan2(np.sin(dtheta), np.cos(dtheta))
                turn_rates = np.abs(wrapped) * fps
                mean_rate = float(turn_rates.mean())
                median_rate = float(np.median(turn_rates))

            records.append(
                {
                    "session_id": session.session_id,
                    "metric_id": self.id,
                    "individual_id": k,
                    "mean_turn_rate_rad_per_s": mean_rate,
                    "median_turn_rate_rad_per_s": median_rate,
                }
            )

        return pd.DataFrame(records)


# ── Shared: occupancy-grid histogram (IL-9, IL-10) ───────────────────────────


def _occupancy_grid_counts(
    traj: np.ndarray, bin_size_px: float, origin: tuple[float, float] | None = None
) -> tuple[np.ndarray, np.ndarray]:
    """Frame counts per visited grid cell, for a single animal's non-NaN
    trajectory -- the shared input to IL-9 (home base) and IL-10
    (roaming entropy), so the grid is binned once per call site rather
    than twice per metric.

    Returns ``(counts, cell_ids)``, both aligned: ``counts[i]`` is the
    number of frames in cell ``cell_ids[i]``. IL-10 only needs
    ``counts``; IL-9 needs ``cell_ids`` too, to check whether the same
    physical cell is the mode across two different slices of the
    trajectory -- which requires both slices to be binned against the
    same *origin*, not each against its own minimum position (two
    slices binned independently would each start numbering from
    "wherever that slice happened to start", so index 0 in one slice
    is not the same cell as index 0 in the other).
    """
    valid = ~np.isnan(traj[:, 0])
    pts = traj[valid]
    if len(pts) == 0:
        return np.array([], dtype=np.float64), np.array([], dtype=np.int64)

    if origin is None:
        origin = (float(pts[:, 0].min()), float(pts[:, 1].min()))

    x_bins = np.floor((pts[:, 0] - origin[0]) / bin_size_px).astype(np.int64)
    y_bins = np.floor((pts[:, 1] - origin[1]) / bin_size_px).astype(np.int64)
    # Large fixed stride, not (y_bins.max() + 2) -- that stride varies
    # per call, so the same (x_bin, y_bin) pair would collide with a
    # DIFFERENT cell_id in another call with a different y-extent,
    # defeating the whole point of comparing cell_ids across slices.
    cell_ids = x_bins * 1_000_000 + y_bins
    unique_ids, counts = np.unique(cell_ids, return_counts=True)
    return counts.astype(np.float64), unique_ids


_DEFAULT_OCCUPANCY_BIN_PX = 20.0

_OCCUPANCY_BIN_PARAM = MetricParameter(
    name="bin_size_px",
    label="Grid bin size",
    kind="float",
    default=_DEFAULT_OCCUPANCY_BIN_PX,
    minimum=1.0,
    unit="px",
    help=(
        "Side length of each occupancy-grid cell. Not calibration-derived -- "
        "Session.body_length_reliable is always False (see METRICS_SPEC.md "
        "§2.1), so this stays in pixels and should be tuned to the arena's "
        "own pixel scale rather than assumed comparable across sessions."
    ),
)


# ── IL-9: Home-base occupancy ─────────────────────────────────────────────────


class HomeBaseOccupancy(Metric):
    """IL-9 — Highest-occupancy grid locus and its share of total time."""

    id = "IL-9"
    window_safe = False
    name = "home_base_occupancy"
    label = "Home-Base Occupancy"
    level = "individual"
    priority = "primary"
    requires_identity = True
    output_columns: ClassVar[list[str]] = [
        "session_id",
        "metric_id",
        "individual_id",
        "home_base_time_pct",
        "home_base_stable",
    ]
    documentation = MetricDocumentation(
        definition=(
            "Identifies each individual's highest-occupancy grid cell (its "
            "'home base') and reports the fraction of total tracked time "
            "spent there, plus whether the same cell remains the top cell "
            "when the session is split into first and second halves."
        ),
        formula_plain=(
            "Bin non-NaN xy into bin_size_px square cells; "
            "home_base_time_pct = max(cell counts) / total valid frames; "
            "home_base_stable = True iff the top cell of the first half of "
            "the session equals the top cell of the second half"
        ),
        inputs=["PreprocessedSession.xy", "cfg['bin_size_px'] (default 20.0)"],
        assumptions=["Zone-free: no drawn regions needed, unlike Z-1..Z-9"],
        warnings=[
            "Grid resolution (bin_size_px) directly sets what counts as "
            "'the same locus' -- too coarse merges genuinely separate "
            "loci, too fine fragments one real home base into many cells",
            "home_base_stable is a binary same-cell/different-cell flag, "
            "not a continuous stability score",
        ],
        primary_reference=EILAM_GOLANI_1989,
        supporting_references=[FREUND_2013],
    )
    parameters: ClassVar[list[MetricParameter]] = [_OCCUPANCY_BIN_PARAM]

    def compute(self, session: PreprocessedSession, cfg: dict | None = None) -> pd.DataFrame:
        bin_size_px = _DEFAULT_OCCUPANCY_BIN_PX
        if cfg is not None and "bin_size_px" in cfg:
            bin_size_px = float(cfg["bin_size_px"])

        xy = session.xy
        n_animals = session.n_animals
        records: list[dict] = []

        for k in range(n_animals):
            traj = xy[:, k, :]
            counts, _cell_ids = _occupancy_grid_counts(traj, bin_size_px)
            if counts.size == 0:
                home_base_pct = np.nan
                stable = False
            else:
                home_base_pct = float(counts.max() / counts.sum())

                valid_traj = traj[~np.isnan(traj[:, 0])]
                origin = (float(valid_traj[:, 0].min()), float(valid_traj[:, 1].min()))
                half = traj.shape[0] // 2
                first_counts, first_ids = _occupancy_grid_counts(
                    traj[:half], bin_size_px, origin=origin
                )
                second_counts, second_ids = _occupancy_grid_counts(
                    traj[half:], bin_size_px, origin=origin
                )
                stable = bool(
                    first_counts.size
                    and second_counts.size
                    and first_ids[np.argmax(first_counts)] == second_ids[np.argmax(second_counts)]
                )

            records.append(
                {
                    "session_id": session.session_id,
                    "metric_id": self.id,
                    "individual_id": k,
                    "home_base_time_pct": home_base_pct,
                    "home_base_stable": stable,
                }
            )

        return pd.DataFrame(records)


# ── IL-10: Roaming entropy ────────────────────────────────────────────────────


class RoamingEntropy(Metric):
    """IL-10 — Shannon entropy of the spatial-occupancy distribution."""

    id = "IL-10"
    name = "roaming_entropy"
    label = "Roaming Entropy"
    level = "individual"
    priority = "primary"
    requires_identity = True
    output_columns: ClassVar[list[str]] = [
        "session_id",
        "metric_id",
        "individual_id",
        "roaming_entropy_bits",
        "roaming_entropy_normalised",
        "n_visited_cells",
    ]
    documentation = MetricDocumentation(
        definition=(
            "Shannon entropy of each individual's normalised grid-occupancy "
            "distribution -- separates an animal circling one corner "
            "(low entropy) from one exploring the whole arena (high "
            "entropy), a distinction IL-1 (total distance) cannot make."
        ),
        formula_plain=(
            "Same occupancy grid as IL-9; p_i = count_i / total valid frames "
            "over visited cells i; roaming_entropy_bits = -sum(p_i * log2(p_i)); "
            "roaming_entropy_normalised = roaming_entropy_bits / log2(n_visited_cells) "
            "(1.0 = uniform use of every visited cell), NaN when n_visited_cells <= 1"
        ),
        inputs=["PreprocessedSession.xy", "cfg['bin_size_px'] (default 20.0, shared with IL-9)"],
        assumptions=["Zone-free: no drawn regions needed, unlike Z-1..Z-9"],
        warnings=[
            "Grid resolution (bin_size_px) directly affects the entropy "
            "value -- comparing entropies computed at different bin sizes "
            "is not meaningful",
            "roaming_entropy_normalised divides by log2 of the number of "
            "CELLS VISITED, not the number of cells the arena could hold -- "
            "it measures evenness of use among visited cells, not coverage "
            "of the arena",
        ],
        primary_reference=FREUND_2013,
        supporting_references=[EILAM_GOLANI_1989],
    )
    parameters: ClassVar[list[MetricParameter]] = [_OCCUPANCY_BIN_PARAM]

    def compute(self, session: PreprocessedSession, cfg: dict | None = None) -> pd.DataFrame:
        bin_size_px = _DEFAULT_OCCUPANCY_BIN_PX
        if cfg is not None and "bin_size_px" in cfg:
            bin_size_px = float(cfg["bin_size_px"])

        xy = session.xy
        n_animals = session.n_animals
        records: list[dict] = []

        for k in range(n_animals):
            traj = xy[:, k, :]
            counts, _cell_ids = _occupancy_grid_counts(traj, bin_size_px)
            n_cells = int(counts.size)

            if n_cells == 0:
                entropy_bits = np.nan
                entropy_norm = np.nan
            else:
                p = counts / counts.sum()
                entropy_bits = float(-(p * np.log2(p)).sum())
                entropy_norm = float(entropy_bits / np.log2(n_cells)) if n_cells > 1 else np.nan

            records.append(
                {
                    "session_id": session.session_id,
                    "metric_id": self.id,
                    "individual_id": k,
                    "roaming_entropy_bits": entropy_bits,
                    "roaming_entropy_normalised": entropy_norm,
                    "n_visited_cells": n_cells,
                }
            )

        return pd.DataFrame(records)


# ── IL-11: Circular statistics of heading ────────────────────────────────────


def rayleigh_p_value(n: int, r: float) -> float:
    """Rayleigh-test p-value for ``n`` headings with mean resultant length ``r``.

    Zar (1999) closed form as implemented in CircStat's ``circ_rtest``
    (Berens 2009): with R = n·r,
    ``p = exp(sqrt(1 + 4n + 4(n² − R²)) − (1 + 2n))``. It stays inside [0, 1] for
    every n, unlike the older series expansion, whose correction terms grow with
    Z = n·r² and leave [0, 1] for large samples. The exponent is evaluated as
    ``−4R² / ((1 + 2n) + sqrt((1 + 2n)² − 4R²))`` (algebraically the same) so that
    nothing cancels catastrophically when n is large.
    """
    if n < 1 or not np.isfinite(r):
        return float("nan")
    r = min(max(float(r), 0.0), 1.0)
    big_r2 = (n * r) ** 2
    a = 1.0 + 2.0 * n
    root = np.sqrt(max(a * a - 4.0 * big_r2, 0.0))
    p = float(np.exp(-4.0 * big_r2 / (a + root)))
    return min(max(p, 0.0), 1.0)


class CircularHeadingStats(Metric):
    """IL-11 — Mean heading direction, concentration, Rayleigh test, and
    left/right turn bias per individual."""

    id = "IL-11"
    name = "circular_heading_stats"
    label = "Circular Statistics of Heading"
    level = "individual"
    priority = "advanced"
    requires_identity = True
    output_columns: ClassVar[list[str]] = [
        "session_id",
        "metric_id",
        "individual_id",
        "mean_heading_rad",
        "resultant_length",
        "rayleigh_p",
        "left_right_turn_bias",
        "n_headings",
        "n_frames_used",
        "n_turns",
        "note",
    ]
    documentation = MetricDocumentation(
        definition=(
            "Circular-statistics summary of each individual's heading: the "
            "mean direction, the concentration r (resultant length, 0 = "
            "uniformly distributed headings, 1 = all headings identical), a "
            "Rayleigh test p-value for non-uniformity, and a signed turn-bias "
            "score (mean sign of frame-to-frame heading change). The sign "
            "convention is documented in docs/dev/IL11_SIGN_CHECK.md: positive "
            "means the heading angle increases from frame to frame (clockwise "
            "on screen in image coordinates), and is awaiting a check against "
            "a real clip. "
            "IL-8 reports only turn RATE (magnitude), discarding direction; "
            "wall-following and rotational arena artefacts are only visible "
            "here. Also the correct statistical framework for any angular "
            "metric -- arithmetic means of angles are wrong (the mean of "
            "359° and 1° is 0°, not 180°)."
        ),
        formula_plain=(
            "Frames used = frames with a valid heading and speed >= min_speed_px_s. "
            "C = mean(cos(heading)), S = mean(sin(heading)) over the frames used; "
            "resultant_length r = sqrt(C^2 + S^2); "
            "rayleigh_p = exp(sqrt(1 + 4n + 4(n^2 - R^2)) - (1 + 2n)) with R = n*r "
            "(Zar 1999, as in CircStat circ_rtest; valid for any n); "
            "mean_heading_rad = atan2(S, C), reported only if rayleigh_p <= 0.05 and "
            "r >= 0.1; "
            "turns: each frame's heading is compared with the previous valid heading "
            "no more than 0.5 s earlier; changes of exactly 0° and 180° are ignored; "
            "left_right_turn_bias = mean(sign(wrapped change)) over the turns, "
            "n_turns = their number"
        ),
        inputs=[
            "PreprocessedSession.kinematics.heading_rad",
            "PreprocessedSession.kinematics.speed_px_s",
        ],
        assumptions=[
            "Heading is well-defined only while the animal moves; frames slower than "
            "min_speed_px_s (the rest threshold, default 0 = no filter) are excluded",
            "Heading = atan2(vy, vx) in image coordinates (x right, y down); an "
            "increasing heading is a clockwise turn on screen",
        ],
        warnings=[
            "NaN mean heading, r and p (with a note) when fewer than 10 headings "
            "remain: the Rayleigh test is meaningless on so few angles",
            "mean_heading_rad is NaN when rayleigh_p > 0.05 or r < 0.1: a mean "
            "direction of a nearly uniform sample is noise",
            "rayleigh_p tests only for non-uniformity, not for any specific "
            "mean direction -- a small p-value says headings are not random, "
            "not that they point any particular way. With very many frames a "
            "tiny bias becomes significant; read r alongside p",
            "Successive frames are strongly autocorrelated, so n_headings is not "
            "the number of independent observations and p is optimistic",
            "left_right_turn_bias sign convention is unverified against a real clip "
            "(see docs/dev/IL11_SIGN_CHECK.md); do not interpret it as left/right yet",
        ],
        primary_reference=BERENS_2009,
        supporting_references=[KAREIVA_SHIGESADA_1983],
    )
    parameters: ClassVar[list[MetricParameter]] = [
        MetricParameter(
            name="min_speed_px_s",
            label="Minimum speed (rest threshold)",
            kind="float",
            default=0.0,
            minimum=0.0,
            unit="px/s",
            help=(
                "Frames where the animal moves slower than this are left out: its "
                "heading is noise when it is resting. 0 keeps every frame."
            ),
        ),
    ]

    def compute(self, session: PreprocessedSession, cfg: dict | None = None) -> pd.DataFrame:
        heading = session.kinematics.heading_rad
        speed = session.kinematics.speed_px_s
        n_animals = session.n_animals
        cfg = cfg or {}
        min_speed = float(cfg.get("min_speed_px_s", 0.0) or 0.0)
        max_gap = max(int(round(TURN_WINDOW_S * float(session.fps))), 1)
        records: list[dict] = []

        for k in range(n_animals):
            theta = np.array(heading[:, k], dtype=float)
            if min_speed > 0:
                moving = speed[:, k] >= min_speed  # NaN speed compares False: excluded
                theta[~moving] = np.nan
            valid = ~np.isnan(theta)
            theta_valid = theta[valid]
            n = int(theta_valid.size)
            notes: list[str] = []

            mean_heading = r = rayleigh_p = np.nan
            if n < MIN_HEADINGS:
                notes.append(
                    f"NaN: need at least {MIN_HEADINGS} headings for the Rayleigh test "
                    f"(got {n})."
                )
            else:
                c_bar = float(np.mean(np.cos(theta_valid)))
                s_bar = float(np.mean(np.sin(theta_valid)))
                r = float(np.sqrt(c_bar**2 + s_bar**2))
                rayleigh_p = rayleigh_p_value(n, r)
                if rayleigh_p > MEAN_HEADING_ALPHA or r < MIN_RESULTANT_LENGTH:
                    notes.append(
                        f"Mean heading is NaN: headings are not clearly directed "
                        f"(Rayleigh p = {rayleigh_p:.3g}, r = {r:.3f}; needs "
                        f"p <= {MEAN_HEADING_ALPHA:g} and r >= {MIN_RESULTANT_LENGTH:g})."
                    )
                else:
                    mean_heading = float(np.arctan2(s_bar, c_bar))

            # Turns: each valid heading against the previous valid heading, if that
            # one is at most 0.5 s earlier; 0 and 180 degree changes carry no sign.
            idx = np.flatnonzero(valid)
            signs: list[float] = []
            if idx.size >= 2:
                gaps = np.diff(idx)
                diffs = theta[idx[1:]] - theta[idx[:-1]]
                wrapped = np.arctan2(np.sin(diffs), np.cos(diffs))
                keep = (
                    (gaps <= max_gap)
                    & (np.abs(wrapped) > 1e-9)
                    & (np.abs(np.abs(wrapped) - np.pi) > 1e-9)
                )
                signs = np.sign(wrapped[keep]).tolist()
            n_turns = len(signs)
            turn_bias = float(np.mean(signs)) if n_turns else np.nan

            records.append(
                {
                    "session_id": session.session_id,
                    "metric_id": self.id,
                    "individual_id": k,
                    "mean_heading_rad": mean_heading,
                    "resultant_length": r,
                    "rayleigh_p": rayleigh_p,
                    "left_right_turn_bias": turn_bias,
                    "n_headings": n,
                    "n_frames_used": n,
                    "n_turns": n_turns,
                    "note": join_notes(*notes),
                }
            )

        return pd.DataFrame(records, columns=self.output_columns)


# ── IL-14: Wall-distance thigmotaxis ──────────────────────────────────────────


class WallDistanceThigmotaxis(Metric):
    """IL-14 — Distance to the nearest arena boundary, and wall-contact time.

    IL-3 measures distance from the arena CENTRE, which conflates wall
    proximity with corner geometry in any non-circular arena -- in a
    rectangular tank the centre distance is not monotonic in wall
    distance. This measures the actual thigmotaxis construct: distance
    to the nearest boundary.
    """

    id = "IL-14"
    name = "wall_distance_thigmotaxis"
    # As IL-3: distance to the arena boundary only makes sense in plan view.
    valid_camera_views = frozenset({"top", "unknown"})
    label = "Wall-Distance Thigmotaxis"
    level = "individual"
    priority = "primary"
    requires_identity = True
    output_columns: ClassVar[list[str]] = [
        "session_id",
        "metric_id",
        "individual_id",
        "mean_wall_distance_px",
        "wall_contact_time_pct",
    ]
    documentation = MetricDocumentation(
        definition=(
            "Mean Euclidean distance of each individual to the nearest point "
            "on the boundary of the arena it occupies, plus the fraction of "
            "time spent within wall_contact_threshold_px of that boundary."
        ),
        formula_plain=(
            "d[t,k] = distance from xy[t,k] to the boundary of the animal's "
            "own arena polygon (Shapely Polygon.exterior.distance); "
            "mean_wall_distance_px = mean over non-NaN frames; "
            "wall_contact_time_pct = fraction of non-NaN frames with "
            "d[t,k] < wall_contact_threshold_px"
        ),
        inputs=[
            "PreprocessedSession.xy",
            "cfg['arena_polygon_vertices_per_animal'] (derived per session)",
        ],
        assumptions=[
            "The arena boundary is derived per session from the project's own "
            "main-level zone geometry (same source as IL-3), or the video "
            "frame rectangle when no zones are defined; with several main "
            "arenas each animal is measured from the one it occupies",
            "Only additive ('+') polygons contribute; subtractive exclusion "
            "holes are not treated as walls for this metric",
        ],
        warnings=[
            "Requires shapely (an optional dependency; see pyproject.toml's "
            "'zones' extra) -- unlike every other IL-* metric",
            "wall_contact_threshold_px has no calibration-derived default "
            "for the same reason as D-10: Session.body_length_reliable is "
            "always False (METRICS_SPEC.md §2.1)",
        ],
        primary_reference=SIMON_1994,
        supporting_references=[SCHNORR_2012, MAXIMINO_2010],
    )
    parameters: ClassVar[list[MetricParameter]] = [
        MetricParameter(
            name="arena_polygon_vertices",
            label="Arena boundary",
            kind="float",
            derived=True,
            help="Derived from the project's main zone, or the video frame rectangle.",
        ),
        MetricParameter(
            name="arena_polygon_vertices_per_animal",
            label="Arena boundary per animal",
            kind="float",
            derived=True,
            help=(
                "With several main zones, each animal is measured from the "
                "arena it occupies rather than from one shared boundary."
            ),
        ),
        MetricParameter(
            name="wall_contact_threshold_px",
            label="Wall-contact threshold",
            kind="float",
            default=20.0,
            minimum=0.0,
            unit="px",
            help="Distance from the boundary counted as 'wall contact'.",
        ),
    ]

    def compute(self, session: PreprocessedSession, cfg: dict | None = None) -> pd.DataFrame:
        from shapely.geometry import Point, Polygon

        xy = session.xy
        n_animals = session.n_animals

        polygons_vertices = None
        if cfg is not None and cfg.get("arena_polygon_vertices_per_animal") is not None:
            polygons_vertices = cfg["arena_polygon_vertices_per_animal"]

        fallback_vertices = None
        if cfg is not None and cfg.get("arena_polygon_vertices") is not None:
            fallback_vertices = cfg["arena_polygon_vertices"]

        threshold = 20.0
        if cfg is not None and "wall_contact_threshold_px" in cfg:
            threshold = float(cfg["wall_contact_threshold_px"])

        def _polygon_for(k: int) -> Polygon | None:
            vertices = None
            if polygons_vertices is not None and k < len(polygons_vertices):
                vertices = polygons_vertices[k]
            elif fallback_vertices is not None:
                vertices = fallback_vertices
            if not vertices:
                return None
            poly = Polygon(vertices)
            return poly if poly.is_valid else poly.buffer(0)

        records: list[dict] = []
        for k in range(n_animals):
            polygon = _polygon_for(k)
            traj = xy[:, k, :]
            valid_mask = ~np.isnan(traj[:, 0])
            valid_traj = traj[valid_mask]

            if polygon is None or len(valid_traj) == 0:
                mean_dist = np.nan
                contact_pct = np.nan
            else:
                boundary = polygon.exterior
                dists = np.array(
                    [boundary.distance(Point(p[0], p[1])) for p in valid_traj],
                    dtype=np.float64,
                )
                mean_dist = float(dists.mean())
                contact_pct = float((dists < threshold).mean())

            records.append(
                {
                    "session_id": session.session_id,
                    "metric_id": self.id,
                    "individual_id": k,
                    "mean_wall_distance_px": mean_dist,
                    "wall_contact_time_pct": contact_pct,
                }
            )

        return pd.DataFrame(records)


# ── IL-15: Vertical position (depth) ──────────────────────────────────────────

#: Above this share of tracked frames outside the water column, IL-15 logs a warning: the zones
#: probably do not match the video, or the tracker is following reflections.
_OUTSIDE_EXTENT_WARN = 0.05


def _has_zone_extent(cfg: dict | None) -> bool:
    column = (cfg or {}).get("water_column") or {}
    top, bottom = column.get("top_px"), column.get("bottom_px")
    return top is not None and bottom is not None and bottom > top


class VerticalPosition(Metric):
    """IL-15 — Depth in the water column, from a side-view recording.

    Depth is a fraction: 0 at the water surface, 1 at the tank floor. The surface and floor are
    the top and bottom edges of the project's main zones (see ``zones.extent``). Only a project
    that declared a side camera view is offered this metric: on a top-down recording the y axis
    is not depth. On a fused 3-D session the depth comes from the fusion's water column instead
    (the surface and floor rows of the pair's fusion settings), whatever the camera view.
    """

    id = "IL-15"
    name = "vertical_position"
    label = "Vertical Position (Depth)"
    level = "individual"
    priority = "optional"
    requires_identity = True
    valid_camera_views = frozenset({"side"})
    uses_depth = True
    output_columns: ClassVar[list[str]] = [
        "session_id",
        "metric_id",
        "individual_id",
        "mean_depth_fraction",
        "median_depth_fraction",
        "sd_depth_fraction",
        # Emitted unconditionally: NaN when the session is uncalibrated, rather than absent.
        "mean_depth_cm",
        "frac_outside_extent",
        "depth_extent_source",
    ]
    documentation = MetricDocumentation(
        definition=(
            "Where each individual swims in the water column: the mean, median and standard "
            "deviation of depth as a fraction of the column (0 = water surface, 1 = tank "
            "floor), the mean distance below the surface in cm when the session is "
            "calibrated, and the share of tracked frames that fell outside the column."
        ),
        formula_plain=(
            "T, B = top and bottom image rows of the main zones (T < B); "
            "d[t,k] = (y[t,k] - T) / (B - T) for frames with T <= y[t,k] <= B; "
            "mean/median/SD (n-1) of d over those frames; "
            "mean_depth_cm = mean(y - T) / px_per_cm; "
            "frac_outside_extent = share of non-NaN frames with y < T or y > B"
        ),
        inputs=[
            "PreprocessedSession.xy (the y column)",
            "cfg['water_column'] (derived per session from the main zones)",
            "PreprocessedSession.px_per_cm (optional)",
            "native 3-D session: PreprocessedSession.depth, derived from the absolute z and the "
            "water column entered on the Calibration page (surface z, floor z)",
        ],
        assumptions=[
            "The project declares a side camera view (Calibration screen); the top edge of "
            "the main zones is the water surface and the bottom edge the tank floor",
            "The camera is upright: image rows grow downward, so a larger y is deeper",
            "Every main-level additive zone is pooled into one column, so tanks side by side "
            "share it; tanks stacked on top of each other would pool into one tall column",
            "Frames outside the column are dropped and counted, never clipped to the surface "
            "or floor",
            "Interpolated frames are included",
            "A native 3-D file (Anipose, DeepLabCut 3-D) takes its depth from the absolute z "
            "and the surface and floor z entered by the user (depth_extent_source = "
            "water_column); positions outside that column are dropped and counted. Without the "
            "water column there is no depth and depth_extent_source is none:no_water_column",
            "On a fused 3-D session frac_outside_extent is the share of the side view's own "
            "samples that fell outside the column, so top-view gaps do not change it",
        ],
        warnings=[
            "No refraction or parallax correction: a fish near the front glass looks "
            "larger and sits at a different apparent depth than one at the back, and depth "
            "in cm uses a single scale for the whole picture",
            "A column taken from zones that do not match the video, or a tracker following "
            "reflections, shows up as a high frac_outside_extent",
            "Without a main zone there is no depth: the values are NaN and "
            "depth_extent_source says why. The video frame is never used instead",
            "Depth is measured from the surface; height above the floor is 1 - depth",
        ],
        citation=(
            "Standard descriptive statistic of vertical position in the water column; no "
            "single originating work defines this mean-depth fraction. The construct, vertical "
            "position as a behavioural measure in novel-tank assays, is in the supporting "
            "references."
        ),
        supporting_references=[CACHAT_2010, EGAN_2009, MAXIMINO_2010, STEWART_2012, KALUEFF_2013],
    )
    parameters: ClassVar[list[MetricParameter]] = [
        MetricParameter(
            name="water_column",
            label="Water column",
            kind="float",
            derived=True,
            help=(
                "Derived from the project's main zones: the top edge is the water surface, "
                "the bottom edge the tank floor. On a fused session the depth comes from the "
                "fusion's water column and this is not used."
            ),
        ),
    ]

    def compute(self, session: PreprocessedSession, cfg: dict | None = None) -> pd.DataFrame:
        if session.depth is not None:
            return self._compute_fused(session)
        if session.z is not None and not _has_zone_extent(cfg):
            # a native 3-D session has no zones; the missing piece is the water column
            cfg = {"water_column": {"source": "none:no_water_column"}}
        return self._compute_zones(session, cfg)

    def _compute_fused(self, session: PreprocessedSession) -> pd.DataFrame:
        """Depth from the fused depth array (already a 0-1 fraction; NaN where missing or outside
        the water column). Outside samples were dropped by the fusion and are counted in
        ``depth_outside_mask`` (sliced with the depth, so a time window counts its own), so the
        share outside is that count over all valid samples."""
        assert session.depth is not None
        height = session.depth_height_cm
        records: list[dict] = []
        for k in range(session.n_animals):
            d = session.depth[:, k]
            d = d[np.isfinite(d)]
            mask = session.depth_outside_mask
            n_out = int(mask[:, k].sum()) if mask is not None else None
            row: dict = {
                "session_id": session.session_id,
                "metric_id": self.id,
                "individual_id": k,
                "mean_depth_fraction": np.nan,
                "median_depth_fraction": np.nan,
                "sd_depth_fraction": np.nan,
                "mean_depth_cm": np.nan,
                "frac_outside_extent": np.nan,
                # a native 3-D session got its depth from the entered water column
                "depth_extent_source": "water_column" if session.z is not None else "fusion",
            }
            # without the mask the outside share is unknown (NaN), never 0. The denominator is
            # the side view's own samples when the fusion recorded them: counting only samples
            # that also have a depth would let top-view gaps inflate the share.
            side = session.depth_side_valid
            if n_out is None:
                total = 0
            elif side is not None:
                total = int(side[:, k].sum())
            else:
                total = n_out + d.size
            if total and n_out is not None:
                row["frac_outside_extent"] = float(n_out / total)
            if d.size:
                mean = float(d.mean())
                row["mean_depth_fraction"] = mean
                row["median_depth_fraction"] = float(np.median(d))
                if d.size > 1:
                    row["sd_depth_fraction"] = float(d.std(ddof=1))
                if height is not None:
                    row["mean_depth_cm"] = mean * float(height)
            if total and n_out is not None and n_out / total > _OUTSIDE_EXTENT_WARN:
                logger.warning(
                    "IL-15: %.0f%% of animal %d's side-view samples in session %s fall outside "
                    "the water column; check the surface and floor rows in the fusion settings "
                    "and the side tracking.",
                    100 * n_out / total,
                    k,
                    session.session_id,
                )
            records.append(row)
        return pd.DataFrame(records, columns=self.output_columns)

    def _compute_zones(self, session: PreprocessedSession, cfg: dict | None) -> pd.DataFrame:
        column = (cfg or {}).get("water_column") or {}
        top, bottom = column.get("top_px"), column.get("bottom_px")
        source = str(column.get("source", "none:not_derived"))
        has_extent = top is not None and bottom is not None and bottom > top
        if not has_extent:
            top = bottom = None
            if not source.startswith("none:"):
                source = "none:degenerate_zone"

        records: list[dict] = []
        for k in range(session.n_animals):
            y = session.xy[:, k, 1]
            tracked = y[np.isfinite(y)]
            row: dict = {
                "session_id": session.session_id,
                "metric_id": self.id,
                "individual_id": k,
                "mean_depth_fraction": np.nan,
                "median_depth_fraction": np.nan,
                "sd_depth_fraction": np.nan,
                "mean_depth_cm": np.nan,
                "frac_outside_extent": np.nan,
                "depth_extent_source": source,
            }
            if top is not None and bottom is not None and tracked.size:
                inside = tracked[(tracked >= top) & (tracked <= bottom)]
                outside = float((tracked.size - inside.size) / tracked.size)
                row["frac_outside_extent"] = outside
                if inside.size:
                    d = (inside - top) / (bottom - top)
                    row["mean_depth_fraction"] = float(d.mean())
                    row["median_depth_fraction"] = float(np.median(d))
                    if inside.size > 1:
                        row["sd_depth_fraction"] = float(d.std(ddof=1))
                    if session.px_per_cm is not None:
                        row["mean_depth_cm"] = float((inside - top).mean() / session.px_per_cm)
                if outside > _OUTSIDE_EXTENT_WARN:
                    logger.warning(
                        "IL-15: %.0f%% of animal %d's tracked frames in session %s fall outside "
                        "the water column (%s); check the main zones against the video.",
                        100 * outside,
                        k,
                        session.session_id,
                        source,
                    )
            records.append(row)

        return pd.DataFrame(records, columns=self.output_columns)


# ── IL-16: PathLength3D ───────────────────────────────────────────────────────


class PathLength3D(Metric):
    """IL-16 — Distance travelled in 3-D (cm) on a fused top + side session."""

    id = "IL-16"
    name = "path_length_3d"
    label = "3-D Distance Travelled"
    level = "individual"
    priority = "optional"
    requires_identity = True
    requires_depth_scale = True
    output_columns: ClassVar[list[str]] = [
        "session_id",
        "metric_id",
        "individual_id",
        # Emitted unconditionally: NaN when the session has no depth or no cm scale.
        "path_length_3d_cm",
        "path_length_3d_bl",
        "n_valid_steps",
    ]
    documentation = MetricDocumentation(
        definition=(
            "Total distance travelled by each individual through the water, in cm, from the "
            "top view's horizontal position and the side view's depth of a fused 3-D session, "
            "or from the (x, y, z) positions of a native 3-D file (Anipose, DeepLabCut 3-D)."
        ),
        formula_plain=(
            "sum of ||P[t+1,k] - P[t,k]|| over frame pairs where both positions are finite, "
            "with P = (x_px / px_per_cm, y_px / px_per_cm, depth * tank_height_cm) for a fused "
            "session, or P = (x, y, z) in the project unit for a native 3-D file"
        ),
        inputs=[
            "PreprocessedSession.xy",
            "PreprocessedSession.depth (fused) or PreprocessedSession.z (native 3-D file)",
            "PreprocessedSession.px_per_cm",
            "PreprocessedSession.depth_height_cm (fused only)",
        ],
        assumptions=[
            "The depth comes from a side camera at right angles to the top camera, and the "
            "fusion's water column and tank height give the vertical scale; a native 3-D file "
            "carries an absolute z in the project's length unit instead (no tank height)",
            "A step counts only when all three coordinates (x, y, depth) are finite at both "
            "of its frames; an animal with no such step reports NaN (cm and BL), never 0, and "
            "n_valid_steps says how many steps the length rests on",
            "Interpolated frames contribute a straight line, which understates the real path "
            "across a gap -- see D-11's frac_interpolated",
            "A native 3-D file's z goes through the same gap filling and smoothing as x and y, "
            "and a sample outside the water column (when one is set) is left out, so a step "
            "touching it is dropped, never clipped",
        ],
        warnings=[
            "Under-smoothed data inflates the length, exactly as for IL-1: summing step "
            "lengths sums |dx| rather than dx, so positional noise always adds length and the "
            "inflation grows with frame rate. Depth noise adds to it as well; a native 3-D "
            "file's z is smoothed with the same settings as x and y.",
            "No refraction or parallax correction: a fish near the front glass looks larger "
            "and sits at a different apparent depth than one at the back.",
            "A wrong tank height scales every vertical distance, and so the 3-D length, by the "
            "same factor.",
            "Needs a cm scale for the top view; without it (or without depth) every column "
            "is NaN.",
        ],
        citation="Standard kinematics",
        supporting_references=[MARTIN_BATESON_2007],
    )

    def compute(self, session: PreprocessedSession, cfg: dict | None = None) -> pd.DataFrame:
        """3-D path length for every individual; NaN columns without depth or a cm scale."""
        pos = positions_cm(session)
        records: list[dict] = []
        for k in range(session.n_animals):
            n_steps = 0
            path_cm = float("nan")
            if pos is not None:
                diff = pos[1:, k, :] - pos[:-1, k, :]
                valid = np.isfinite(diff).all(axis=1)
                n_steps = int(valid.sum())
                if n_steps > 0:
                    path_cm = float(np.sqrt((diff[valid] ** 2).sum(axis=1)).sum())
            bl_cm = body_length_cm(session, k)
            records.append(
                {
                    "session_id": session.session_id,
                    "metric_id": self.id,
                    "individual_id": k,
                    "path_length_3d_cm": path_cm,
                    "path_length_3d_bl": path_cm / bl_cm if bl_cm > 0 else float("nan"),
                    "n_valid_steps": n_steps,
                }
            )
        return pd.DataFrame(records, columns=self.output_columns)


# ── IL-17: Speed3D ────────────────────────────────────────────────────────────


class Speed3D(Metric):
    """IL-17 — Speed in 3-D (cm/s) on a fused top + side session."""

    id = "IL-17"
    name = "speed_3d"
    label = "3-D Speed (mean / median / max)"
    level = "individual"
    priority = "optional"
    requires_identity = True
    requires_depth_scale = True
    uses_kinematics_cfg = True
    output_columns: ClassVar[list[str]] = [
        "session_id",
        "metric_id",
        "individual_id",
        # Emitted unconditionally: NaN when the session has no depth or no cm scale.
        "mean_speed_3d_cm_s",
        "median_speed_3d_cm_s",
        "max_speed_3d_cm_s",
        "mean_speed_3d_bl_s",
    ]
    documentation = MetricDocumentation(
        definition=(
            "Mean, median and maximum speed of each individual through the water, in cm/s, "
            "combining the top view's horizontal speed with the vertical speed of the side "
            "view's depth in a fused 3-D session, or of the absolute z of a native 3-D file."
        ),
        formula_plain=(
            "per frame sqrt(vh^2 + vz^2), vh = kinematics.speed_px_s / px_per_cm, "
            "vz = vertical speed of depth * tank_height_cm from the same estimator as the "
            "pipeline's kinematics; mean/median/max over frames where both are finite"
        ),
        inputs=[
            "PreprocessedSession.kinematics.speed_px_s",
            "PreprocessedSession.depth (fused) or PreprocessedSession.z (native 3-D file)",
            "PreprocessedSession.px_per_cm",
            "PreprocessedSession.depth_height_cm (fused only)",
            "KinematicsCfg (the pipeline's estimator and window)",
        ],
        assumptions=[
            "The horizontal part is exactly IL-2's speed in cm/s; the vertical part is the "
            "speed of the depth series in cm/s from the same estimator and window the "
            "pipeline used for the horizontal speed",
            "A frame counts only where both the horizontal and the vertical speed are finite; "
            "where the estimator returns NaN for the vertical speed (the last frame of the "
            "forward-difference estimator, a depth segment too short for the window) the "
            "frame is left out, never counted as zero",
            "The depth comes from a side camera at right angles to the top camera; a native "
            "3-D file's vertical series is its absolute z (in the project unit), gap-filled and "
            "smoothed like x and y, with samples outside the water column (when one is set) "
            "left out",
        ],
        warnings=[
            "Max speed is sensitive to remaining jump artefacts, and to depth noise, which "
            "adds to the speed as the positional noise does for IL-2.",
            "No refraction or parallax correction. A wrong tank height scales every vertical "
            "speed by the same factor.",
            "Needs a cm scale for the top view; without it (or without depth) every column "
            "is NaN.",
        ],
        citation="Standard kinematics",
        supporting_references=[BJORNERAAS_2010],
    )

    def compute(self, session: PreprocessedSession, cfg: dict | None = None) -> pd.DataFrame:
        """3-D speed statistics per individual; NaN columns without depth or a cm scale.

        ``cfg["kinematics"]`` (a ``KinematicsCfg`` or its dict) is the estimator the pipeline
        used; the Engine supplies it, and the default ``KinematicsCfg()`` applies without it.
        """
        speed_3d: np.ndarray | None = None
        scale = session.px_per_cm
        # The Engine precomputes the whole-session series (sliced with the session); a direct
        # compute() call estimates it on its own session.
        vz = session.z_speed
        if vz is None:
            vz = vertical_speed(session, (cfg or {}).get("kinematics") or {})
        if vz is not None and scale is not None:
            vh = session.kinematics.speed_px_s / float(scale)
            speed_3d = np.sqrt(vh**2 + vz**2)  # NaN where either is NaN

        records: list[dict] = []
        for k in range(session.n_animals):
            mean_s = median_s = max_s = float("nan")
            if speed_3d is not None:
                valid = speed_3d[:, k][np.isfinite(speed_3d[:, k])]
                if len(valid) > 0:
                    mean_s = float(np.mean(valid))
                    median_s = float(np.median(valid))
                    max_s = float(np.max(valid))
            bl_cm = body_length_cm(session, k)
            records.append(
                {
                    "session_id": session.session_id,
                    "metric_id": self.id,
                    "individual_id": k,
                    "mean_speed_3d_cm_s": mean_s,
                    "median_speed_3d_cm_s": median_s,
                    "max_speed_3d_cm_s": max_s,
                    "mean_speed_3d_bl_s": mean_s / bl_cm if bl_cm > 0 else float("nan"),
                }
            )
        return pd.DataFrame(records, columns=self.output_columns)


class VerticalSpeed3D(Metric):
    """IL-18 — Vertical speed (cm/s) of a fused top + side session, or of a native 3-D file's z."""

    id = "IL-18"
    name = "vertical_speed_3d"
    label = "Vertical Speed (mean / median / max)"
    level = "individual"
    priority = "optional"
    requires_identity = True
    requires_depth_scale = True
    uses_kinematics_cfg = True
    output_columns: ClassVar[list[str]] = [
        "session_id",
        "metric_id",
        "individual_id",
        # Emitted unconditionally: NaN when the session has no depth or no cm scale.
        "mean_vertical_speed_cm_s",
        "median_vertical_speed_cm_s",
        "max_vertical_speed_cm_s",
        "mean_vertical_speed_bl_s",
    ]
    documentation = MetricDocumentation(
        definition=(
            "Mean, median and maximum speed of each individual along the vertical axis, in "
            "cm/s: how fast it climbs or dives, regardless of how fast it swims sideways. It is "
            "the vertical part of IL-17 reported on its own, for a fused 3-D session (the side "
            "view's depth times the tank height) or a native 3-D file (its absolute z)."
        ),
        formula_plain=(
            "|vz| per frame, the derivative of the vertical coordinate in cm from the same "
            "estimator and window as the pipeline's kinematics; mean/median/max over frames "
            "where it is finite"
        ),
        inputs=[
            "PreprocessedSession.depth (fused) or PreprocessedSession.z (native 3-D file)",
            "PreprocessedSession.depth_height_cm (fused only)",
            "PreprocessedSession.px_per_cm",
            "KinematicsCfg (the pipeline's estimator and window)",
        ],
        assumptions=[
            "The speed is unsigned (|vz|), so a climb and a dive count the same; a signed or "
            "split climb/dive measure is not offered",
            "Where the estimator returns NaN (the last frame of the forward-difference "
            "estimator, a depth segment too short for the window) the frame is left out, never "
            "counted as zero",
            "The depth comes from a side camera at right angles to the top camera; a native "
            "3-D file's vertical series is its absolute z, with samples outside the water "
            "column (when one is set) left out",
        ],
        warnings=[
            "Max speed is sensitive to depth noise and remaining jump artefacts.",
            "No refraction or parallax correction. A wrong tank height scales every vertical "
            "speed by the same factor.",
            "Needs a cm scale for the top view; without it (or without depth) every column "
            "is NaN.",
        ],
        citation="Standard kinematics",
        supporting_references=[BJORNERAAS_2010],
    )

    def compute(self, session: PreprocessedSession, cfg: dict | None = None) -> pd.DataFrame:
        """Vertical speed statistics per individual; NaN columns without depth or a cm scale.

        ``cfg["kinematics"]`` is the estimator the pipeline used (the Engine supplies it); the
        whole-session series the Engine precomputed (``session.z_speed``) wins, so a window sees
        the whole-session estimate at its edge frames.
        """
        vz = session.z_speed
        if vz is None:
            vz = vertical_speed(session, (cfg or {}).get("kinematics") or {})

        records: list[dict] = []
        for k in range(session.n_animals):
            mean_s = median_s = max_s = float("nan")
            if vz is not None:
                valid = vz[:, k][np.isfinite(vz[:, k])]
                if len(valid) > 0:
                    mean_s = float(np.mean(valid))
                    median_s = float(np.median(valid))
                    max_s = float(np.max(valid))
            bl_cm = body_length_cm(session, k)
            records.append(
                {
                    "session_id": session.session_id,
                    "metric_id": self.id,
                    "individual_id": k,
                    "mean_vertical_speed_cm_s": mean_s,
                    "median_vertical_speed_cm_s": median_s,
                    "max_vertical_speed_cm_s": max_s,
                    "mean_vertical_speed_bl_s": mean_s / bl_cm if bl_cm > 0 else float("nan"),
                }
            )
        return pd.DataFrame(records, columns=self.output_columns)


# ── Registration ──────────────────────────────────────────────────────────────

from track2data.metrics import register as _register  # noqa: E402

_register(PathLength)
_register(Speed)
_register(CentreDistance)
_register(Activity)
_register(Tortuosity)
_register(Acceleration)
_register(FreezingBouts)
_register(TurnRate)
_register(HomeBaseOccupancy)
_register(RoamingEntropy)
_register(CircularHeadingStats)
_register(WallDistanceThigmotaxis)
_register(VerticalPosition)
_register(PathLength3D)
_register(Speed3D)
_register(VerticalSpeed3D)
