"""
Group-level metrics: GL-1, GL-3, GL-5, GL-7, GL-16.

Each class implements :class:`track2data.metrics.base.Metric` and returns
a :class:`pandas.DataFrame` with at least the columns ``session_id`` and
``metric_id``.  Group metrics produce one row per session (no
``individual_id`` column).
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import ClassVar

import numpy as np
import pandas as pd
from scipy.spatial import ConvexHull, QhullError, cKDTree
from scipy.spatial.distance import pdist

from track2data.core.models import PreprocessedSession
from track2data.metrics.base import Metric, MetricDocumentation, MetricParameter
from track2data.metrics.geometry3d import positions_cm
from track2data.metrics.notes import (
    LINE_LIKE_SD_RATIO,
    MIN_AXIS_CONSISTENCY,
    MIN_USABLE_FRAMES,
    NOTE_FRACTION,
    RELIABLE_GROUP_SIZE,
    join_notes,
    usable_frames_note,
)
from track2data.metrics.references import (
    BALLERINI_2008,
    BERNARDIN_STIEFELHAGEN_2008,
    CLARK_EVANS_1954,
    COUZIN_2002,
    DELCOURT_PONCIN_2012,
    KRAUSE_RUXTON_2002,
    MILLER_GERLAI_2007,
    MOHR_1947,
    PITCHER_1973,
    TUNSTROM_2013,
    VICSEK_1995,
)

logger = logging.getLogger(__name__)

#: GL-16 logs a warning when missing depth costs it more than this share of the frames GL-1 uses.
_DEPTH_LOSS_WARN = 0.05

# GL-6's two cohesion definitions. Kept beside the metric's own
# `choices` declaration so the schema the ⚙ dialog offers and the values
# compute() accepts cannot drift apart.
_COHESION_SOURCES = ("nnd", "iid")

# ── GL-1: NearestNeighbourDistance ────────────────────────────────────────────


class NearestNeighbourDistance(Metric):
    """GL-1 — Mean nearest-neighbour distance (NND) across the group."""

    id = "GL-1"
    name = "nearest_neighbour_distance"
    label = "Nearest-Neighbour Distance"
    level = "group"
    priority = "primary"
    requires_identity = False
    output_columns: ClassVar[list[str]] = [
        "session_id",
        "metric_id",
        "mean_nnd_px",
        "median_nnd_px",
        "n_skipped_frames",
        # Emitted unconditionally: NaN when the session is uncalibrated,
        # rather than absent. A column that appears and disappears with
        # the project's calibration state cannot be a stable contract for
        # the exporters, the UI or a downstream script.
        "mean_nnd_cm",
        "mean_nnd_bl",
    ]
    documentation = MetricDocumentation(
        definition=(
            "For each frame the nearest-neighbour distance is computed per animal "
            "(minimum Euclidean distance to any other animal) using a kd-tree. "
            "The group NND per frame is the mean across animals.  The metric "
            "reports the mean and median of frame-level group NNDs."
        ),
        formula_plain=(
            "per-frame per-animal: min_j≠k ||xy[t,k] - xy[t,j]||; "
            "group_nnd[t] = mean_k; metric = mean/median over frames"
        ),
        inputs=["PreprocessedSession.xy"],
        assumptions=["Frames where any animal has NaN position are skipped"],
        warnings=["Skipped-frame count is reported; high counts may bias the metric"],
        # Not Couzin et al. 2002 -- that citation and its DOI were
        # copy-pasted here from GL-3/GL-8, which genuinely do trace to
        # it. Couzin 2002 is about collective memory and spatial
        # sorting. NND as a statistic originates with Clark & Evans;
        # Pitcher is its application to fish schooling specifically.
        primary_reference=CLARK_EVANS_1954,
        supporting_references=[PITCHER_1973, KRAUSE_RUXTON_2002],
    )

    def compute(self, session: PreprocessedSession, cfg: dict | None = None) -> pd.DataFrame:
        """Compute nearest-neighbour distance statistics for *session*.

        Parameters
        ----------
        session:
            A fully preprocessed session.
        cfg:
            Optional configuration dict (unused for this metric).

        Returns
        -------
        pd.DataFrame
            One row with group NND statistics.
        """
        xy = session.xy  # (n_frames, n_animals, 2)
        n_frames, n_animals = xy.shape[0], xy.shape[1]
        # A separator row is not a frame: it is never skipped, so never counted as skipped.
        counted = session.counted_rows()

        if n_animals < 2:
            return pd.DataFrame(
                [
                    {
                        "session_id": session.session_id,
                        "metric_id": self.id,
                        "mean_nnd_px": np.nan,
                        "median_nnd_px": np.nan,
                        "n_skipped_frames": int(counted.sum()),
                    }
                ]
            )

        frame_nnds: list[float] = []
        n_skipped = 0

        for t in range(n_frames):
            if not counted[t]:
                continue
            positions = xy[t]  # (n_animals, 2)
            # Skip frame if any animal has NaN
            if np.isnan(positions).any():
                n_skipped += 1
                continue

            tree = cKDTree(positions)
            # k=2: nearest is self (distance 0), second nearest is the actual NN
            dists, _ = tree.query(positions, k=2)
            nnd_per_animal = dists[:, 1]  # distance to nearest *other* animal
            frame_nnds.append(float(nnd_per_animal.mean()))

        if len(frame_nnds) == 0:
            mean_nnd = np.nan
            median_nnd = np.nan
        else:
            arr = np.array(frame_nnds)
            mean_nnd = float(arr.mean())
            median_nnd = float(np.median(arr))

        row: dict = {
            "session_id": session.session_id,
            "metric_id": self.id,
            "mean_nnd_px": mean_nnd,
            "median_nnd_px": median_nnd,
            "n_skipped_frames": n_skipped,
        }

        row["mean_nnd_cm"] = (
            mean_nnd / session.px_per_cm
            if session.px_per_cm is not None and not np.isnan(mean_nnd)
            else np.nan
        )
        bl_all = session.body_length_in_px()
        # Same rule as GL-16's mean_nnd_3d_bl (which averages in cm); keep the two in step.
        # The all-NaN guard only avoids nanmean's "Mean of empty slice" warning (the value is
        # NaN either way); infinite lengths pass through exactly as before.
        mean_bl_px = (
            float(np.nanmean(bl_all))
            if bl_all is not None and not np.isnan(np.asarray(bl_all, dtype=float)).all()
            else np.nan
        )
        row["mean_nnd_bl"] = (
            mean_nnd / mean_bl_px if mean_bl_px > 0 and not np.isnan(mean_nnd) else np.nan
        )

        return pd.DataFrame([row])


# ── GL-16: 3-D nearest-neighbour distance ─────────────────────────────────────


class NearestNeighbourDistance3D(Metric):
    """GL-16 — Mean nearest-neighbour distance (NND) in 3-D (cm) on a fused session."""

    id = "GL-16"
    name = "nearest_neighbour_distance_3d"
    label = "3-D Nearest-Neighbour Distance"
    level = "group"
    priority = "optional"
    # Like GL-1: an unordered point set per frame, so slot identity is irrelevant.
    requires_identity = False
    requires_depth_scale = True
    output_columns: ClassVar[list[str]] = [
        "session_id",
        "metric_id",
        "mean_nnd_3d_cm",
        "median_nnd_3d_cm",
        "mean_nnd_3d_bl",
        "n_skipped_frames_3d",
        "frac_frames_used_3d",
    ]
    documentation = MetricDocumentation(
        definition=(
            "GL-1 in three dimensions. For each frame the nearest-neighbour distance of "
            "every animal is the minimum Euclidean distance, in cm, to any other animal in "
            "(X, Y, Z) space (X, Y from the top view, Z from the side-view depth times the "
            "tank height; for a native 3-D file, its absolute z). The group NND per frame is the "
            "mean across animals; the metric reports the mean and median of the frame-level values."
        ),
        formula_plain=(
            "P[t,k] = (x/px_per_cm, y/px_per_cm, depth*tank_height_cm); "
            "per-frame per-animal: min_j≠k ||P[t,k] - P[t,j]||; "
            "group_nnd[t] = mean_k; metric = mean/median over frames"
        ),
        inputs=[
            "PreprocessedSession.xy",
            "PreprocessedSession.depth (fused) or PreprocessedSession.z (native 3-D file)",
            "PreprocessedSession.px_per_cm",
            "PreprocessedSession.depth_height_cm (fused only)",
        ],
        assumptions=[
            "The depth comes from a side camera at right angles to the top camera (a native "
            "3-D file holds one animal per session, so this metric is not offered for it)",
            "A frame needs finite X, Y and Z for every animal; other frames are skipped "
            "and counted. GL-1 skips a frame when any animal lacks X or Y; GL-16 also skips it "
            "when any animal lacks a depth, so a frame GL-1 keeps can be skipped here",
            "Body length for the BL column is the mean over animals, as for GL-1",
        ],
        warnings=[
            "Skipped-frame count and frac_frames_used_3d are reported; high counts may bias "
            "the metric, because frames in which every animal is tracked cleanly are "
            "disproportionately frames without crossings, where neighbours are far apart",
            "GL-1 and GL-16 are computed on different frames whenever depth is missing, so "
            "mean_nnd_3d_cm and mean_nnd_cm are not a like-for-like comparison",
            "Over the frames where both are valid the 3-D distance is at least GL-1's "
            "(in cm); not an unconditional inequality, because the frame sets differ",
            "No refraction or parallax correction; a wrong tank height scales every "
            "vertical distance",
            "Without depth or a cm scale all statistics are NaN",
        ],
        primary_reference=CLARK_EVANS_1954,
        supporting_references=[PITCHER_1973, KRAUSE_RUXTON_2002],
    )

    def compute(self, session: PreprocessedSession, cfg: dict | None = None) -> pd.DataFrame:
        """Compute 3-D nearest-neighbour distance statistics for *session*.

        Parameters
        ----------
        session:
            A fused, fully preprocessed session.
        cfg:
            Optional configuration dict (unused for this metric).

        Returns
        -------
        pd.DataFrame
            One row with the group 3-D NND statistics (all NaN without depth or a cm scale).
        """
        pos = positions_cm(session)  # (n_frames, n_animals, 3) or None
        n_frames, n_animals = session.xy.shape[0], session.xy.shape[1]
        counted = session.counted_rows()  # a separator row is not a frame
        frame_nnds: list[float] = []
        n_skipped = int(counted.sum())
        if pos is not None and n_animals >= 2:
            n_skipped = 0
            for t in range(n_frames):
                if not counted[t]:
                    continue
                points = pos[t]
                if np.isnan(points).any():
                    n_skipped += 1
                    continue
                dists, _ = cKDTree(points).query(points, k=2)
                frame_nnds.append(float(dists[:, 1].mean()))

        if frame_nnds:
            arr = np.array(frame_nnds)
            mean_nnd = float(arr.mean())
            median_nnd = float(np.median(arr))
        else:
            mean_nnd = median_nnd = np.nan

        # Share of the real frames (separator rows are not frames) this metric could use.
        n_counted = int(counted.sum())
        frac_used = np.nan
        if pos is not None and n_animals >= 2 and n_counted:
            frac_used = len(frame_nnds) / n_counted
            gl1_frames = int(np.isfinite(session.xy[counted]).all(axis=(1, 2)).sum())
            if gl1_frames and (gl1_frames - len(frame_nnds)) / gl1_frames > _DEPTH_LOSS_WARN:
                logger.warning(
                    "GL-16: session %s uses %d of the %d frames GL-1 uses, because at least "
                    "one animal has no depth in the rest; the two are computed on different "
                    "frames.",
                    session.session_id,
                    len(frame_nnds),
                    gl1_frames,
                )

        # Same rule as GL-1's mean_nnd_bl (nan-mean of the raw per-animal lengths, valid when
        # the mean is positive), averaged in cm so ordinary sessions keep their exact value.
        mean_bl = _mean_body_length_cm(session)
        mean_nnd_bl = mean_nnd / mean_bl if mean_bl > 0 and not np.isnan(mean_nnd) else np.nan

        return pd.DataFrame(
            [
                {
                    "session_id": session.session_id,
                    "metric_id": self.id,
                    "mean_nnd_3d_cm": mean_nnd,
                    "median_nnd_3d_cm": median_nnd,
                    "mean_nnd_3d_bl": mean_nnd_bl,
                    "n_skipped_frames_3d": n_skipped,
                    "frac_frames_used_3d": frac_used,
                }
            ]
        )


def _mean_body_length_cm(session: PreprocessedSession) -> float:
    """Mean body length over animals in cm (NaN when unknown): GL-1's ``mean_nnd_bl`` rule
    (nan-mean of the raw per-animal lengths, valid when positive), taken in cm."""
    bl_px = session.body_length_in_px()
    px_per_cm = session.px_per_cm
    if bl_px is None or px_per_cm is None:
        return np.nan
    bl_cm = np.asarray(bl_px, dtype=np.float64) / px_per_cm
    if np.isnan(bl_cm).all():  # nanmean warns only when every entry is NaN
        return np.nan
    return float(np.nanmean(bl_cm))


def _frame_distances_3d(
    session: PreprocessedSession, per_frame: Callable[[np.ndarray], float]
) -> tuple[list[float], int, bool]:
    """``per_frame(points)`` for every counted frame with a full 3-D position for every animal.

    Returns ``(values, n_skipped, available)``. *available* is False without 3-D positions or
    with fewer than two animals; ``n_skipped`` is then every counted frame, as GL-16 reports it.
    A separator row is not a frame, and a frame with any NaN is skipped and counted.
    """
    pos = positions_cm(session)
    counted = session.counted_rows()
    n_counted = int(counted.sum())
    if pos is None or session.n_animals < 2:
        return [], n_counted, False
    values: list[float] = []
    skipped = 0
    for t in range(pos.shape[0]):
        if not counted[t]:
            continue
        points = pos[t]
        if np.isnan(points).any():
            skipped += 1
            continue
        values.append(per_frame(points))
    return values, skipped, True


def _nnd_of(points: np.ndarray) -> float:
    dists, _ = cKDTree(points).query(points, k=2)
    return float(dists[:, 1].mean())


class InterIndividualDistance3D(Metric):
    """GL-18 — Mean inter-individual distance (IID) in 3-D (cm) on a fused session."""

    id = "GL-18"
    name = "inter_individual_distance_3d"
    label = "3-D Inter-Individual Distance"
    level = "group"
    priority = "optional"
    # Like GL-2: an unordered point set per frame, so slot identity is irrelevant.
    requires_identity = False
    requires_depth_scale = True
    output_columns: ClassVar[list[str]] = [
        "session_id",
        "metric_id",
        "mean_iid_3d_cm",
        "median_iid_3d_cm",
        "mean_iid_3d_bl",
        "n_skipped_frames_3d",
        "frac_frames_used_3d",
    ]
    documentation = MetricDocumentation(
        definition=(
            "GL-2 in three dimensions. For each frame the mean of all pairwise Euclidean "
            "distances between animals, in cm, in (X, Y, Z) space (X, Y from the top view, Z "
            "from the side-view depth times the tank height); the metric reports the mean and "
            "median of the frame-level values."
        ),
        formula_plain=(
            "P[t,k] = (x/px_per_cm, y/px_per_cm, depth*tank_height_cm); "
            "per frame iid[t] = mean(pdist(P[t])); metric = mean/median over frames"
        ),
        inputs=[
            "PreprocessedSession.xy",
            "PreprocessedSession.depth (fused)",
            "PreprocessedSession.px_per_cm",
            "PreprocessedSession.depth_height_cm",
        ],
        assumptions=[
            "The depth comes from a side camera at right angles to the top camera (a native "
            "3-D file holds one animal per session, so this metric is not offered for it)",
            "A frame needs finite X, Y and Z for every animal; other frames are skipped and "
            "counted, so a frame GL-2 keeps can be skipped here",
            "Body length for the BL column is the mean over animals, as for GL-16",
        ],
        warnings=[
            "Skipped-frame count and frac_frames_used_3d are reported; high counts may bias "
            "the metric",
            "GL-2 and GL-18 are computed on different frames whenever depth is missing, so "
            "mean_iid_px and mean_iid_3d_cm are not a like-for-like comparison",
            "No refraction or parallax correction; a wrong tank height scales every vertical "
            "distance",
            "Without depth or a cm scale all statistics are NaN",
        ],
        primary_reference=KRAUSE_RUXTON_2002,
        supporting_references=[MILLER_GERLAI_2007, DELCOURT_PONCIN_2012],
    )

    def compute(self, session: PreprocessedSession, cfg: dict | None = None) -> pd.DataFrame:
        """3-D inter-individual distance statistics for *session* (NaN without depth/scale)."""
        values, skipped, available = _frame_distances_3d(session, lambda p: float(pdist(p).mean()))
        n_counted = int(session.counted_rows().sum())
        mean_iid = float(np.mean(values)) if values else np.nan
        median_iid = float(np.median(values)) if values else np.nan
        mean_bl = _mean_body_length_cm(session)
        return pd.DataFrame(
            [
                {
                    "session_id": session.session_id,
                    "metric_id": self.id,
                    "mean_iid_3d_cm": mean_iid,
                    "median_iid_3d_cm": median_iid,
                    "mean_iid_3d_bl": (
                        mean_iid / mean_bl if mean_bl > 0 and not np.isnan(mean_iid) else np.nan
                    ),
                    "n_skipped_frames_3d": skipped,
                    "frac_frames_used_3d": (
                        len(values) / n_counted if available and n_counted else np.nan
                    ),
                }
            ],
            columns=self.output_columns,
        )


class GroupCohesion3D(Metric):
    """GL-19 — Group cohesion in 3-D = 1 / mean 3-D distance (cm)."""

    id = "GL-19"
    name = "group_cohesion_3d"
    label = "3-D Group Cohesion"
    level = "group"
    priority = "optional"
    requires_identity = False
    requires_depth_scale = True
    output_columns: ClassVar[list[str]] = [
        "session_id",
        "metric_id",
        "cohesion_index_3d",
    ]
    documentation = MetricDocumentation(
        definition=(
            "GL-6 in three dimensions: the reciprocal of the mean 3-D distance in cm, from "
            "nearest-neighbour distance (as GL-16) or from the mean pairwise distance (as "
            "GL-18). Higher values mean a more cohesive (closer) group."
        ),
        formula_plain=(
            "cohesion_index_3d = 1 / mean_NND_3d (cohesion_source='nnd', default), "
            "or 1 / mean_IID_3d (cohesion_source='iid'), in cm"
        ),
        inputs=[
            "PreprocessedSession.xy",
            "PreprocessedSession.depth (fused)",
            "PreprocessedSession.px_per_cm",
            "PreprocessedSession.depth_height_cm",
        ],
        assumptions=[
            "Distances are computed exactly as GL-16 ('nnd') and GL-18 ('iid'); a frame needs "
            "finite X, Y and Z for every animal",
        ],
        warnings=[
            "The index is per cm, so it is not comparable with GL-6, which is per pixel",
            "Undefined (NaN) when the mean distance is 0, when fewer than 2 animals, or "
            "without depth or a cm scale",
        ],
        primary_reference=KRAUSE_RUXTON_2002,
        supporting_references=[DELCOURT_PONCIN_2012],
    )
    parameters: ClassVar[list[MetricParameter]] = [
        MetricParameter(
            name="cohesion_source",
            label="Cohesion source",
            kind="choice",
            default="nnd",
            choices=list(_COHESION_SOURCES),
            help=(
                "Which 3-D distance cohesion is derived from: nearest-neighbour distance (nnd) "
                "or mean inter-individual distance (iid)."
            ),
        ),
    ]

    def compute(self, session: PreprocessedSession, cfg: dict | None = None) -> pd.DataFrame:
        """3-D group cohesion for *session*; ``cfg['cohesion_source']`` is 'nnd' or 'iid'."""
        source = "nnd"
        if cfg is not None and "cohesion_source" in cfg:
            source = cfg["cohesion_source"]
            # Refuse rather than fall through: a typo would export NND numbers while the project
            # records the user choosing IID (the same rule as GL-6).
            if source not in _COHESION_SOURCES:
                raise ValueError(
                    f"cohesion_source must be one of "
                    f"{', '.join(sorted(_COHESION_SOURCES))}; got {source!r}"
                )
        per_frame = _nnd_of if source == "nnd" else (lambda p: float(pdist(p).mean()))
        values, _skipped, _available = _frame_distances_3d(session, per_frame)
        cohesion = np.nan
        if values:
            mean_dist = float(np.mean(values))
            cohesion = 1.0 / mean_dist if mean_dist != 0 else np.nan
        return pd.DataFrame(
            [
                {
                    "session_id": session.session_id,
                    "metric_id": self.id,
                    "cohesion_index_3d": cohesion,
                }
            ],
            columns=self.output_columns,
        )


# ── GL-3: Polarisation ────────────────────────────────────────────────────────


class Polarisation(Metric):
    """GL-3 — Group polarisation (alignment of heading vectors)."""

    id = "GL-3"
    name = "polarisation"
    label = "Polarisation"
    level = "group"
    priority = "primary"
    # Polarisation is built from heading vectors, and a heading is
    # arctan2 of xy[t+1] - xy[t] at a *fixed row index*
    # (preprocess/kinematics.py). On an identity-free session that
    # difference is between two unrelated animals, so the alignment it
    # reports is noise. METRICS_SPEC.md section 4.5 has always listed
    # GL-3 as not identity-free derivable; the flag now says so too.
    requires_identity = True
    output_columns: ClassVar[list[str]] = [
        "session_id",
        "metric_id",
        "mean_polarisation",
        "median_polarisation",
    ]
    documentation = MetricDocumentation(
        definition=(
            "Polarisation measures the alignment of individual heading vectors. "
            "A value of 1 means all individuals move in exactly the same direction; "
            "0 means perfectly random headings."
        ),
        formula_plain=(
            "Φ[t] = ||(1/N) Σ_k ê_k[t]|| "
            "where ê_k is the unit heading vector of moving animal k; "
            "stationary animals (speed ≈ 0) are excluded per frame"
        ),
        inputs=[
            "PreprocessedSession.kinematics.heading_rad",
            "PreprocessedSession.kinematics.speed_px_s",
        ],
        assumptions=[
            "Animals with speed ≈ 0 (below 1e-6 px/s) are excluded from each frame",
            "Frames with fewer than 2 valid headings are skipped",
        ],
        warnings=["Results may be biased when many animals are stationary"],
        # The polar order parameter |mean unit heading| is Vicsek's; Couzin
        # 2002 applies it (and the rotational-order parameter, GL-8) to
        # animal-group simulation specifically.
        primary_reference=VICSEK_1995,
        supporting_references=[COUZIN_2002, TUNSTROM_2013],
    )

    _STATIONARY_THRESHOLD = 1e-6  # px/s — animals slower than this are excluded
    parameters: ClassVar[list[MetricParameter]] = [
        MetricParameter(
            name="stationary_threshold_px_s",
            label="Stationary threshold",
            kind="float",
            default=1e-6,
            minimum=0.0,
            unit="px/s",
            help="Animals slower than this are excluded from each frame's heading average.",
        ),
    ]

    def compute(self, session: PreprocessedSession, cfg: dict | None = None) -> pd.DataFrame:
        """Compute group polarisation for *session*.

        Parameters
        ----------
        session:
            A fully preprocessed session.
        cfg:
            Optional dict.  ``cfg['stationary_threshold_px_s']`` overrides the
            default threshold of 1e-6 px/s for classifying animals as stationary.

        Returns
        -------
        pd.DataFrame
            One row with mean and median polarisation.
        """
        heading = session.kinematics.heading_rad  # (n_frames, n_animals)
        speed = session.kinematics.speed_px_s    # (n_frames, n_animals)

        stationary_thr: float = self._STATIONARY_THRESHOLD
        if cfg is not None:
            stationary_thr = float(cfg.get("stationary_threshold_px_s", stationary_thr))

        n_frames = heading.shape[0]
        frame_polars: list[float] = []

        for t in range(n_frames):
            h_t = heading[t]  # (n_animals,)
            s_t = speed[t]    # (n_animals,)

            # Exclude stationary animals and animals with NaN heading/speed
            moving = (
                (~np.isnan(h_t))
                & (~np.isnan(s_t))
                & (s_t > stationary_thr)
            )
            if moving.sum() < 2:
                continue  # skip frame

            # Unit heading vectors
            cos_h = np.cos(h_t[moving])
            sin_h = np.sin(h_t[moving])
            mean_cos = cos_h.mean()
            mean_sin = sin_h.mean()
            pol = float(np.sqrt(mean_cos**2 + mean_sin**2))
            frame_polars.append(pol)

        if len(frame_polars) == 0:
            mean_pol = np.nan
            median_pol = np.nan
        else:
            arr = np.array(frame_polars)
            mean_pol = float(arr.mean())
            median_pol = float(np.median(arr))

        return pd.DataFrame(
            [
                {
                    "session_id": session.session_id,
                    "metric_id": self.id,
                    "mean_polarisation": mean_pol,
                    "median_polarisation": median_pol,
                }
            ]
        )


# ── GL-5: CentroidSpeed ───────────────────────────────────────────────────────


class CentroidSpeed(Metric):
    """GL-5 — Speed of the group centroid over time."""

    id = "GL-5"
    name = "centroid_speed"
    label = "Centroid Speed"
    level = "group"
    priority = "primary"
    requires_identity = False
    output_columns: ClassVar[list[str]] = [
        "session_id",
        "metric_id",
        "mean_centroid_speed_px_s",
        # Emitted unconditionally: NaN when the session is uncalibrated,
        # rather than absent. A column that appears and disappears with
        # the project's calibration state cannot be a stable contract for
        # the exporters, the UI or a downstream script.
        "mean_centroid_speed_cm_s",
    ]
    documentation = MetricDocumentation(
        definition=(
            "The group centroid is computed each frame as the mean position of all "
            "animals with valid (non-NaN) positions.  Centroid speed is the frame-to-"
            "frame displacement of the centroid multiplied by fps."
        ),
        formula_plain=(
            "C[t] = mean(xy[t, valid, :]); "
            "centroid_speed[t] = ||C[t+1] - C[t]|| * fps"
        ),
        inputs=["PreprocessedSession.xy"],
        assumptions=[
            "NaN animal positions are excluded from the centroid computation",
            "A speed step is taken only between consecutive frames with the same animals "
            "present, so a tracking dropout or return is not counted as movement",
        ],
        warnings=[
            "Highly variable valid-animal counts across frames may bias the metric",
            "Centroid speed is NOT the mean of individual speeds -- it can be "
            "near zero even while every animal moves fast, whenever the group "
            "mills or the animals' velocities cancel",
        ],
        citation="Standard kinematics applied to the group centroid; no single originating work",
        supporting_references=[TUNSTROM_2013],
    )

    def compute(self, session: PreprocessedSession, cfg: dict | None = None) -> pd.DataFrame:
        """Compute centroid speed for *session*.

        Parameters
        ----------
        session:
            A fully preprocessed session.
        cfg:
            Optional configuration dict (unused for this metric).

        Returns
        -------
        pd.DataFrame
            One row with mean (and optionally cm/s) centroid speed.
        """
        xy = session.xy  # (n_frames, n_animals, 2)
        fps = session.fps
        n_frames = session.n_frames

        # Centroid per frame over the animals present in that frame.
        present = ~np.isnan(xy).any(axis=2)  # (n_frames, n_animals)
        centroid = np.full((n_frames, 2), np.nan)
        for t in range(n_frames):
            if present[t].any():
                centroid[t] = xy[t, present[t]].mean(axis=0)

        # Frame-to-frame centroid speed, only between frames with the same animals present:
        # when an animal drops out or returns the centroid jumps by the change of membership,
        # not by any movement, so that step is left out.
        d_centroid = centroid[1:] - centroid[:-1]  # (n_frames-1, 2)
        same_set = (present[1:] == present[:-1]).all(axis=1) & present[1:].any(axis=1)
        valid_pairs = same_set & ~(np.isnan(d_centroid[:, 0]) | np.isnan(d_centroid[:, 1]))
        speeds = np.sqrt((d_centroid[valid_pairs] ** 2).sum(axis=1)) * fps

        mean_speed_px_s = float(speeds.mean()) if len(speeds) > 0 else np.nan

        row: dict = {
            "session_id": session.session_id,
            "metric_id": self.id,
            "mean_centroid_speed_px_s": mean_speed_px_s,
        }

        if session.px_per_cm is not None:
            row["mean_centroid_speed_cm_s"] = (
                mean_speed_px_s / session.px_per_cm
                if not np.isnan(mean_speed_px_s)
                else np.nan
            )
        else:
            row["mean_centroid_speed_cm_s"] = np.nan

        return pd.DataFrame([row])


# ── GL-7: NNMatchedSpeed ──────────────────────────────────────────────────────


class NNMatchedSpeed(Metric):
    """GL-7 — Identity-free speed via greedy nearest-neighbour assignment."""

    id = "GL-7"
    name = "nn_matched_speed"
    label = "NN-Matched Speed"
    level = "group"
    priority = "primary"
    requires_identity = False
    output_columns: ClassVar[list[str]] = [
        "session_id",
        "metric_id",
        "mean_matched_speed_px_s",
        # Emitted unconditionally: NaN when the session is uncalibrated,
        # rather than absent. A column that appears and disappears with
        # the project's calibration state cannot be a stable contract for
        # the exporters, the UI or a downstream script.
        "mean_matched_speed_cm_s",
    ]
    documentation = MetricDocumentation(
        definition=(
            "An identity-free estimate of individual speed.  For each consecutive "
            "frame pair, a greedy nearest-neighbour assignment matches detections "
            "in frame *t* to detections in frame *t+1*.  The mean matched distance "
            "multiplied by fps yields an estimate of typical individual speed."
        ),
        formula_plain=(
            "For each (t, t+1) pair: "
            "greedily match each detection to nearest unmatched detection; "
            "matched_speed[t] = mean(matched_distances) * fps; "
            "metric = mean over frame pairs"
        ),
        inputs=["PreprocessedSession.xy"],
        assumptions=[
            "Frame pairs where any animal has NaN position are skipped",
            "Greedy assignment; not globally optimal",
        ],
        warnings=[
            "Greedy assignment may be biased in crowded scenes",
            "The implementation is greedy nearest-neighbour matching, one "
            "pass, NOT a globally optimal (Hungarian/assignment-problem) "
            "solve -- the citation below is for CLEAR MOT's evaluation "
            "framework, matched to what this metric actually computes.",
        ],
        primary_reference=BERNARDIN_STIEFELHAGEN_2008,
    )

    @staticmethod
    def _greedy_nn_match(pts_a: np.ndarray, pts_b: np.ndarray) -> float:
        """Compute mean matched distance via greedy NN assignment.

        Parameters
        ----------
        pts_a, pts_b:
            Arrays of shape (n, 2) representing detections in frame *t* and
            frame *t+1* respectively.

        Returns
        -------
        float
            Mean matched Euclidean distance.
        """
        n = pts_a.shape[0]
        unmatched = list(range(n))
        total_dist = 0.0
        for i in range(n):
            a = pts_a[i]
            best_j = None
            best_d = np.inf
            for j in unmatched:
                d = float(np.sqrt(((a - pts_b[j]) ** 2).sum()))
                if d < best_d:
                    best_d = d
                    best_j = j
            if best_j is not None:
                total_dist += best_d
                unmatched.remove(best_j)
        return total_dist / n if n > 0 else 0.0

    def compute(self, session: PreprocessedSession, cfg: dict | None = None) -> pd.DataFrame:
        """Compute NN-matched speed for *session*.

        Parameters
        ----------
        session:
            A fully preprocessed session.
        cfg:
            Optional configuration dict (unused for this metric).

        Returns
        -------
        pd.DataFrame
            One row with mean (and optionally cm/s) matched speed.
        """
        xy = session.xy  # (n_frames, n_animals, 2)
        fps = session.fps
        n_frames = session.n_frames

        matched_speeds: list[float] = []

        for t in range(n_frames - 1):
            pts_a = xy[t]    # (n_animals, 2)
            pts_b = xy[t + 1]  # (n_animals, 2)

            # Skip if any animal has NaN in either frame
            if np.isnan(pts_a).any() or np.isnan(pts_b).any():
                continue

            mean_dist = self._greedy_nn_match(pts_a, pts_b)
            matched_speeds.append(mean_dist * fps)

        mean_speed_px_s = float(np.mean(matched_speeds)) if len(matched_speeds) > 0 else np.nan

        row: dict = {
            "session_id": session.session_id,
            "metric_id": self.id,
            "mean_matched_speed_px_s": mean_speed_px_s,
        }

        if session.px_per_cm is not None:
            row["mean_matched_speed_cm_s"] = (
                mean_speed_px_s / session.px_per_cm
                if not np.isnan(mean_speed_px_s)
                else np.nan
            )
        else:
            row["mean_matched_speed_cm_s"] = np.nan

        return pd.DataFrame([row])


# ── GL-2: InterIndividualDistance ─────────────────────────────────────────────


class InterIndividualDistance(Metric):
    """GL-2 — Mean inter-individual distance (IID) per session."""

    id = "GL-2"
    name = "inter_individual_distance"
    label = "Inter-Individual Distance"
    level = "group"
    priority = "primary"
    requires_identity = False
    output_columns: ClassVar[list[str]] = [
        "session_id",
        "metric_id",
        "mean_iid_px",
        "median_iid_px",
    ]
    documentation = MetricDocumentation(
        definition=(
            "Mean of all pairwise Euclidean distances between individuals per frame, "
            "averaged over all frames.  Computed using scipy.spatial.distance.pdist."
        ),
        formula_plain=(
            "per-frame: iid[t] = mean(pdist(xy[t, :])); "
            "metric = mean/median over frames"
        ),
        inputs=["PreprocessedSession.xy"],
        assumptions=["Frames where any animal has NaN position are skipped"],
        warnings=["Skipped NaN frames may bias the metric"],
        primary_reference=KRAUSE_RUXTON_2002,
        supporting_references=[MILLER_GERLAI_2007, DELCOURT_PONCIN_2012],
    )

    def compute(self, session: PreprocessedSession, cfg: dict | None = None) -> pd.DataFrame:
        """Compute IID statistics for *session*.

        Parameters
        ----------
        session:
            A fully preprocessed session.
        cfg:
            Optional configuration dict (unused).

        Returns
        -------
        pd.DataFrame
            One row with mean and median IID.
        """
        xy = session.xy  # (n_frames, n_animals, 2)
        n_frames, n_animals = xy.shape[0], xy.shape[1]

        if n_animals < 2:
            return pd.DataFrame(
                [
                    {
                        "session_id": session.session_id,
                        "metric_id": self.id,
                        "mean_iid_px": np.nan,
                        "median_iid_px": np.nan,
                    }
                ]
            )

        frame_iids: list[float] = []
        for t in range(n_frames):
            positions = xy[t]  # (n_animals, 2)
            if np.isnan(positions).any():
                continue
            dists = pdist(positions)
            if len(dists) > 0:
                frame_iids.append(float(dists.mean()))

        if len(frame_iids) == 0:
            mean_iid = np.nan
            median_iid = np.nan
        else:
            arr = np.array(frame_iids)
            mean_iid = float(arr.mean())
            median_iid = float(np.median(arr))

        return pd.DataFrame(
            [
                {
                    "session_id": session.session_id,
                    "metric_id": self.id,
                    "mean_iid_px": mean_iid,
                    "median_iid_px": median_iid,
                }
            ]
        )


# ── GL-4: ConvexHullArea ──────────────────────────────────────────────────────


class ConvexHullArea(Metric):
    """GL-4 — Mean convex hull area of group positions per frame."""

    id = "GL-4"
    name = "convex_hull_area"
    label = "Convex Hull Area"
    level = "group"
    priority = "primary"
    requires_identity = False
    output_columns: ClassVar[list[str]] = [
        "session_id",
        "metric_id",
        "mean_hull_area_px2",
        "median_hull_area_px2",
        "mean_hull_area_cm2",
        "median_hull_area_cm2",
        "n_frames_used",
        "frac_collinear_frames",
        "note",
    ]
    documentation = MetricDocumentation(
        definition=(
            "Mean convex hull area of the visible animals' positions per frame, "
            "averaged over all usable frames.  A frame needs at least 3 visible "
            "animals; a frame with fewer is skipped."
        ),
        formula_plain=(
            "per-frame: hull_area[t] = ConvexHull(xy[t, visible, :]).volume "
            "(0 when the visible animals are collinear); "
            "metric = mean/median over frames with >=3 visible animals; "
            "cm2 = px2 / px_per_cm^2 when the arena is calibrated"
        ),
        inputs=["PreprocessedSession.xy", "PreprocessedSession.px_per_cm"],
        assumptions=[
            "Animals with a NaN position in a frame are left out of that frame's hull "
            "(the visible animals are used); a frame with fewer than 3 visible animals "
            "is skipped",
            "Collinear animals have a hull of area 0 and count as a usable frame",
        ],
        warnings=[
            "Returns NaN (and a note) when fewer than 3 animals are present, or when "
            "fewer than min_frames frames are usable",
            "The hull of a varying number of visible animals is not comparable across "
            "frames: a missing animal shrinks the hull. n_frames_used counts the frames "
            "that contributed",
            "A note is added when 5% or more of the usable frames are collinear",
        ],
        # An earlier draft of METRICS_SPEC.md attributed this to Buhl et
        # al. 2006 (marching locusts); that paper characterises order via
        # alignment and density, not convex-hull area, so the
        # attribution was dropped rather than carried into the code.
        # Not reference-less after all: the minimum convex polygon (of
        # which this per-frame hull is the 2-D case) originates with
        # Mohr 1947.
        primary_reference=MOHR_1947,
        supporting_references=[KRAUSE_RUXTON_2002],
    )
    parameters: ClassVar[list[MetricParameter]] = [
        MetricParameter(
            name="min_frames",
            label="Minimum usable frames",
            kind="int",
            default=MIN_USABLE_FRAMES,
            minimum=1,
            help="Report NaN (with a note) when fewer frames than this are usable.",
        ),
    ]

    def compute(self, session: PreprocessedSession, cfg: dict | None = None) -> pd.DataFrame:
        """Compute convex hull area statistics for *session*.

        Parameters
        ----------
        session:
            A fully preprocessed session.
        cfg:
            Optional configuration dict (``min_frames``).

        Returns
        -------
        pd.DataFrame
            One row with mean and median hull area (px² and, when calibrated, cm²).
        """
        xy = session.xy  # (n_frames, n_animals, 2)
        n_frames, n_animals = xy.shape[0], xy.shape[1]
        min_frames = int((cfg or {}).get("min_frames", MIN_USABLE_FRAMES))

        frame_areas: list[float] = []
        n_collinear = 0
        for t in range(n_frames if n_animals >= 3 else 0):
            positions = xy[t]
            positions = positions[~np.isnan(positions).any(axis=1)]
            if positions.shape[0] < 3:
                continue
            if _is_collinear(positions):
                frame_areas.append(0.0)
                n_collinear += 1
                continue
            try:
                frame_areas.append(float(ConvexHull(positions).volume))  # area in 2-D
            except QhullError:
                frame_areas.append(0.0)
                n_collinear += 1

        n_used = len(frame_areas)
        notes: list[str] = []
        if n_animals < 3:
            notes.append("NaN: a hull needs at least 3 animals; this session has fewer.")
        elif n_used < max(min_frames, 1):
            notes.append(usable_frames_note(n_used, f"at least {min_frames} needed"))
        frac_collinear = n_collinear / n_used if n_used else np.nan
        if n_used >= max(min_frames, 1) and frac_collinear >= NOTE_FRACTION:
            notes.append(
                f"{n_collinear} of {n_used} usable frames ({frac_collinear:.0%}) were "
                "collinear and count as area 0."
            )

        if n_animals >= 3 and n_used >= max(min_frames, 1):
            arr = np.array(frame_areas)
            mean_area, median_area = float(arr.mean()), float(np.median(arr))
        else:
            mean_area = median_area = np.nan
        scale = session.px_per_cm
        cm2 = float(scale) ** 2 if scale else None
        return pd.DataFrame(
            [
                {
                    "session_id": session.session_id,
                    "metric_id": self.id,
                    "mean_hull_area_px2": mean_area,
                    "median_hull_area_px2": median_area,
                    "mean_hull_area_cm2": mean_area / cm2 if cm2 else np.nan,
                    "median_hull_area_cm2": median_area / cm2 if cm2 else np.nan,
                    "n_frames_used": n_used,
                    "frac_collinear_frames": frac_collinear,
                    "note": join_notes(*notes),
                }
            ],
            columns=self.output_columns,
        )


def _is_collinear(points: np.ndarray, rel_tol: float = 1e-9) -> bool:
    """True when *points* (n, 2) lie on one line (or one point), to a relative tolerance.

    Qhull only fails on an exact degeneracy; near-collinear points give a tiny, noise-sized
    area, so the check is on the ratio of the second to the first singular value.
    """
    centred = points - points.mean(axis=0)
    sv = np.linalg.svd(centred, compute_uv=False)
    return bool(sv[0] <= 0.0 or sv[1] <= rel_tol * sv[0])


# ── GL-6: GroupCohesion ───────────────────────────────────────────────────────


class GroupCohesion(Metric):
    """GL-6 — Group cohesion = 1 / mean_NND."""

    id = "GL-6"
    name = "group_cohesion"
    label = "Group Cohesion"
    level = "group"
    priority = "primary"
    requires_identity = False
    output_columns: ClassVar[list[str]] = [
        "session_id",
        "metric_id",
        "cohesion_index",
    ]
    documentation = MetricDocumentation(
        definition=(
            "Group cohesion defined as the reciprocal of the mean nearest-neighbour "
            "distance.  Higher values indicate a more cohesive (closer) group."
        ),
        formula_plain=(
            "cohesion_index = 1 / mean_NND (cohesion_source='nnd', default), "
            "or 1 / mean_IID (cohesion_source='iid') -- see METRICS_SPEC.md §8 "
            "open question 3"
        ),
        inputs=["PreprocessedSession.xy"],
        assumptions=[
            "cohesion_source='nnd' (default) uses the same NND computation as GL-1; "
            "cohesion_source='iid' uses the same mean-pairwise-distance computation as GL-2"
        ],
        warnings=["Undefined (NaN) when the mean distance = 0 or when fewer than 2 animals"],
        primary_reference=KRAUSE_RUXTON_2002,
        supporting_references=[DELCOURT_PONCIN_2012],
    )
    parameters: ClassVar[list[MetricParameter]] = [
        MetricParameter(
            name="cohesion_source",
            label="Cohesion source",
            kind="choice",
            default="nnd",
            choices=list(_COHESION_SOURCES),
            help=(
                "Which pairwise-distance measure cohesion is derived from: "
                "nearest-neighbour distance (nnd) or mean inter-individual "
                "distance (iid)."
            ),
        ),
    ]

    def compute(self, session: PreprocessedSession, cfg: dict | None = None) -> pd.DataFrame:
        """Compute group cohesion for *session*.

        Parameters
        ----------
        session:
            A fully preprocessed session.
        cfg:
            Optional configuration dict. ``cfg['cohesion_source']`` selects
            ``'nnd'`` (default, same computation as GL-1) or ``'iid'`` (same
            computation as GL-2).

        Returns
        -------
        pd.DataFrame
            One row with cohesion_index.
        """
        xy = session.xy  # (n_frames, n_animals, 2)
        n_frames, n_animals = xy.shape[0], xy.shape[1]

        cohesion_source = "nnd"
        if cfg is not None and "cohesion_source" in cfg:
            cohesion_source = cfg["cohesion_source"]
            # Validate rather than falling through to the nnd branch: a
            # typo ("IID", "iid ") would otherwise export NND numbers
            # while the project file records the user choosing IID --
            # a wrong result wearing the appearance of a correct one.
            if cohesion_source not in _COHESION_SOURCES:
                raise ValueError(
                    f"cohesion_source must be one of "
                    f"{', '.join(sorted(_COHESION_SOURCES))}; got {cohesion_source!r}"
                )

        if n_animals < 2:
            return pd.DataFrame(
                [
                    {
                        "session_id": session.session_id,
                        "metric_id": self.id,
                        "cohesion_index": np.nan,
                    }
                ]
            )

        frame_dists: list[float] = []
        for t in range(n_frames):
            positions = xy[t]
            if np.isnan(positions).any():
                continue
            if cohesion_source == "iid":
                frame_dists.append(float(pdist(positions).mean()))
            else:
                tree = cKDTree(positions)
                dists, _ = tree.query(positions, k=2)
                frame_dists.append(float(dists[:, 1].mean()))

        if len(frame_dists) == 0:
            cohesion = np.nan
        else:
            mean_dist = float(np.mean(frame_dists))
            cohesion = 1.0 / mean_dist if mean_dist != 0 else np.nan

        return pd.DataFrame(
            [
                {
                    "session_id": session.session_id,
                    "metric_id": self.id,
                    "cohesion_index": cohesion,
                }
            ]
        )


# ── GL-8: RotationalOrder ─────────────────────────────────────────────────────


class RotationalOrder(Metric):
    """GL-8 — Rotational order parameter (milling vs. polarised motion)."""

    id = "GL-8"
    name = "rotational_order"
    label = "Rotational Order"
    level = "group"
    priority = "optional"
    # Rotational order needs the same per-individual headings as GL-3, so
    # it inherits GL-3's identity dependence. Also listed as not
    # identity-free derivable in METRICS_SPEC.md section 4.5.
    requires_identity = True
    output_columns: ClassVar[list[str]] = [
        "session_id",
        "metric_id",
        "mean_rotational_order",
        "median_rotational_order",
    ]
    documentation = MetricDocumentation(
        definition=(
            "Rotational order (milling) measures how strongly the group circles "
            "its own centroid rather than translating in a common direction.  A "
            "value of 1 means every individual moves exactly tangentially around "
            "the group centroid in the same rotational sense (milling); 0 means "
            "no net rotation.  It complements polarisation (GL-3): milling shows "
            "high M and low polarisation, coordinated translation shows the "
            "opposite."
        ),
        formula_plain=(
            "M[t] = ||(1/N) Σ_k r̂_k(t) x ê_k(t)||, where r̂_k = (xy[t,k] - C[t]) "
            "/ ||xy[t,k] - C[t]|| is the unit vector from the group centroid to "
            "animal k, ê_k is animal k's unit heading vector, and x is the "
            "scalar 2-D cross product r̂_k.x·ê_k.y - r̂_k.y·ê_k.x; stationary "
            "animals (speed ≈ 0) and animals exactly at the centroid are "
            "excluded per frame"
        ),
        inputs=[
            "PreprocessedSession.xy",
            "PreprocessedSession.kinematics.heading_rad",
            "PreprocessedSession.kinematics.speed_px_s",
        ],
        assumptions=[
            "The group centroid C[t] is the mean position of all animals with a "
            "valid (non-NaN) position in frame t, regardless of speed",
            "Animals with speed ≈ 0 (below 1e-6 px/s) are excluded from each "
            "frame",
            "Animals exactly at the centroid (undefined radial direction) are "
            "excluded from each frame",
            "Frames with fewer than 2 included animals are skipped",
        ],
        warnings=[
            "Same heading-stability caveat as GL-3: results may be biased when "
            "many animals are stationary or headings are noisy"
        ],
        # Couzin 2002 defines this angular-momentum order parameter;
        # Tunstrøm 2013 supplies the empirical milling-state thresholds
        # needed to interpret the value, as a supporting reference rather
        # than folded into one compound citation string.
        primary_reference=COUZIN_2002,
        supporting_references=[TUNSTROM_2013],
    )

    _STATIONARY_THRESHOLD = 1e-6  # px/s — animals slower than this are excluded
    _ZERO_RADIUS_EPS = 1e-9  # px — animals this close to the centroid are excluded
    parameters: ClassVar[list[MetricParameter]] = [
        MetricParameter(
            name="stationary_threshold_px_s",
            label="Stationary threshold",
            kind="float",
            default=1e-6,
            minimum=0.0,
            unit="px/s",
            help="Animals slower than this are excluded from each frame's rotation term.",
        ),
    ]

    def compute(self, session: PreprocessedSession, cfg: dict | None = None) -> pd.DataFrame:
        """Compute group rotational order (milling) for *session*.

        Parameters
        ----------
        session:
            A fully preprocessed session.
        cfg:
            Optional dict.  ``cfg['stationary_threshold_px_s']`` overrides the
            default threshold of 1e-6 px/s for classifying animals as stationary.

        Returns
        -------
        pd.DataFrame
            One row with mean and median rotational order.
        """
        xy = session.xy  # (n_frames, n_animals, 2)
        heading = session.kinematics.heading_rad  # (n_frames, n_animals)
        speed = session.kinematics.speed_px_s  # (n_frames, n_animals)

        stationary_thr: float = self._STATIONARY_THRESHOLD
        if cfg is not None:
            stationary_thr = float(cfg.get("stationary_threshold_px_s", stationary_thr))

        n_frames = xy.shape[0]
        frame_rotational: list[float] = []

        for t in range(n_frames):
            positions = xy[t]  # (n_animals, 2)
            h_t = heading[t]  # (n_animals,)
            s_t = speed[t]  # (n_animals,)

            valid_pos = ~np.isnan(positions[:, 0]) & ~np.isnan(positions[:, 1])
            if valid_pos.sum() == 0:
                continue  # no centroid possible this frame

            centroid = positions[valid_pos].mean(axis=0)

            # Exclude stationary animals and animals with NaN heading/speed/position
            moving = (
                valid_pos
                & (~np.isnan(h_t))
                & (~np.isnan(s_t))
                & (s_t > stationary_thr)
            )
            idx = np.where(moving)[0]
            if idx.size < 2:
                continue  # skip frame

            r = positions[idx] - centroid  # (k, 2)
            r_norm = np.sqrt((r**2).sum(axis=1))
            nonzero = r_norm > self._ZERO_RADIUS_EPS
            if nonzero.sum() < 2:
                continue  # skip frame

            idx = idx[nonzero]
            r_hat = r[nonzero] / r_norm[nonzero, None]
            e_hat = np.column_stack((np.cos(h_t[idx]), np.sin(h_t[idx])))

            cross = r_hat[:, 0] * e_hat[:, 1] - r_hat[:, 1] * e_hat[:, 0]
            m_t = abs(float(cross.mean()))
            frame_rotational.append(m_t)

        if len(frame_rotational) == 0:
            mean_rot = np.nan
            median_rot = np.nan
        else:
            arr = np.array(frame_rotational)
            mean_rot = float(arr.mean())
            median_rot = float(np.median(arr))

        return pd.DataFrame(
            [
                {
                    "session_id": session.session_id,
                    "metric_id": self.id,
                    "mean_rotational_order": mean_rot,
                    "median_rotational_order": median_rot,
                }
            ]
        )


# ── GL-9: GroupCentroidPosition ───────────────────────────────────────────────


class GroupCentroidPosition(Metric):
    """GL-9 — Mean group centroid position (x, y) over the session."""

    id = "GL-9"
    name = "group_centroid_position"
    label = "Group Centroid Position"
    level = "group"
    priority = "primary"
    requires_identity = False
    output_columns: ClassVar[list[str]] = [
        "session_id",
        "metric_id",
        "mean_centroid_x_px",
        "mean_centroid_y_px",
    ]
    documentation = MetricDocumentation(
        definition=(
            "Time-averaged group centroid position.  The centroid per frame is the "
            "mean (x, y) of all animals with valid positions; the metric reports the "
            "mean across frames."
        ),
        formula_plain=(
            "C[t] = mean(xy[t, valid, :]); "
            "metric = mean over frames of C[t]"
        ),
        inputs=["PreprocessedSession.xy"],
        assumptions=["NaN animal positions are excluded per frame"],
        warnings=["Frames where all animals are NaN are skipped"],
        citation=(
            "Standard kinematics (arithmetic mean position); no single "
            "originating work"
        ),
    )

    def compute(self, session: PreprocessedSession, cfg: dict | None = None) -> pd.DataFrame:
        """Compute mean group centroid position for *session*.

        Parameters
        ----------
        session:
            A fully preprocessed session.
        cfg:
            Optional configuration dict (unused).

        Returns
        -------
        pd.DataFrame
            One row with mean centroid coordinates.
        """
        xy = session.xy  # (n_frames, n_animals, 2)
        n_frames = xy.shape[0]

        centroids: list[np.ndarray] = []
        for t in range(n_frames):
            positions = xy[t]  # (n_animals, 2)
            valid = ~np.isnan(positions[:, 0])
            if valid.sum() > 0:
                centroids.append(positions[valid].mean(axis=0))

        if len(centroids) == 0:
            mean_x = np.nan
            mean_y = np.nan
        else:
            arr = np.array(centroids)  # (n_valid_frames, 2)
            mean_x = float(arr[:, 0].mean())
            mean_y = float(arr[:, 1].mean())

        return pd.DataFrame(
            [
                {
                    "session_id": session.session_id,
                    "metric_id": self.id,
                    "mean_centroid_x_px": mean_x,
                    "mean_centroid_y_px": mean_y,
                }
            ]
        )


# ── GL-10: GroupSpread ────────────────────────────────────────────────────────


class GroupSpread(Metric):
    """GL-10 — Group spread: mean RMS distance from centroid per frame."""

    id = "GL-10"
    name = "group_spread"
    label = "Group Spread"
    level = "group"
    priority = "primary"
    requires_identity = False
    output_columns: ClassVar[list[str]] = [
        "session_id",
        "metric_id",
        "mean_group_spread_px",
    ]
    documentation = MetricDocumentation(
        definition=(
            "RMS distance of all animals from the group centroid per frame, averaged "
            "over all valid frames."
        ),
        formula_plain=(
            "spread[t] = sqrt(mean_k(||xy[t,k] - C[t]||^2)); "
            "metric = mean over frames"
        ),
        inputs=["PreprocessedSession.xy"],
        assumptions=["Frames where any animal has NaN position are skipped"],
        warnings=[
            "Skipped frames may bias the metric",
            "This is RMS distance to the centroid specifically -- neither SD "
            "of positions nor mean pairwise distance, which are different "
            "'spread' statistics with different values",
        ],
        citation=(
            "Standard spatial-dispersion measure; complements GL-4 "
            "(convex-hull area). No single originating work"
        ),
        supporting_references=[CLARK_EVANS_1954],
    )

    def compute(self, session: PreprocessedSession, cfg: dict | None = None) -> pd.DataFrame:
        """Compute group spread for *session*.

        Parameters
        ----------
        session:
            A fully preprocessed session.
        cfg:
            Optional configuration dict (unused).

        Returns
        -------
        pd.DataFrame
            One row with mean group spread.
        """
        xy = session.xy  # (n_frames, n_animals, 2)
        n_frames = xy.shape[0]

        frame_spreads: list[float] = []
        for t in range(n_frames):
            positions = xy[t]  # (n_animals, 2)
            if np.isnan(positions).any():
                continue
            centroid = positions.mean(axis=0)
            diffs = positions - centroid
            dist_sq = (diffs**2).sum(axis=1)
            rms_dist = float(np.sqrt(dist_sq.mean()))
            frame_spreads.append(rms_dist)

        mean_spread = np.nan if len(frame_spreads) == 0 else float(np.mean(frame_spreads))

        return pd.DataFrame(
            [
                {
                    "session_id": session.session_id,
                    "metric_id": self.id,
                    "mean_group_spread_px": mean_spread,
                }
            ]
        )


# ── GL-11: Order-state classification ─────────────────────────────────────────


class OrderStateClassification(Metric):
    """GL-11 — Classifies each frame into polarised/milling/swarm using
    the polarisation (GL-3) x rotational-order (GL-8) plane.

    Both order parameters are already computed by GL-3 and GL-8, but
    reported there as independent time series. The 2-D state space is
    the established way to read them together and turns two continuous
    traces into an interpretable behavioural budget.
    """

    id = "GL-11"
    name = "order_state_classification"
    label = "Order-State Classification"
    level = "group"
    priority = "primary"
    # Order-state classification thresholds GL-3's polarisation against
    # GL-8's rotational order, so it is identity-dependent for both of
    # their reasons.
    requires_identity = True
    output_columns: ClassVar[list[str]] = [
        "session_id",
        "metric_id",
        "polarised_time_pct",
        "milling_time_pct",
        "swarm_time_pct",
        "n_classified_frames",
    ]
    documentation = MetricDocumentation(
        definition=(
            "Joint classification of each frame into one of three collective "
            "states from the GL-3 (polarisation, Φ) x GL-8 (rotational order, "
            "M) plane: 'polarised' (Φ >= polarised_threshold), 'milling' "
            "(Φ < polarised_threshold and M >= milling_threshold), or 'swarm' "
            "(neither -- low order in both). Reports the time fraction spent "
            "in each state."
        ),
        formula_plain=(
            "Per frame: compute Φ[t] and M[t] exactly as GL-3/GL-8 do "
            "(same stationary_threshold_px_s); "
            "state[t] = 'polarised' if Φ[t] >= polarised_threshold, "
            "else 'milling' if M[t] >= milling_threshold, else 'swarm'; "
            "*_time_pct = fraction of classified frames in that state"
        ),
        inputs=[
            "PreprocessedSession.xy",
            "PreprocessedSession.kinematics.heading_rad",
            "PreprocessedSession.kinematics.speed_px_s",
        ],
        assumptions=[
            "A frame is classified only when both Φ[t] and M[t] are defined "
            "(same per-frame skip rules as GL-3 and GL-8: >=2 moving animals, "
            "and for M, >=2 of them off the centroid)",
        ],
        warnings=[
            "Threshold choice is a modelling decision, not a physical "
            "constant -- the defaults follow Tunstrøm 2013's empirical "
            "milling-state boundaries for fish schools and may not transfer "
            "to other species or group sizes without re-checking",
        ],
        primary_reference=TUNSTROM_2013,
        supporting_references=[COUZIN_2002, VICSEK_1995],
    )
    _STATIONARY_THRESHOLD = 1e-6
    _ZERO_RADIUS_EPS = 1e-9
    parameters: ClassVar[list[MetricParameter]] = [
        MetricParameter(
            name="polarised_threshold",
            label="Polarised-state threshold (Φ)",
            kind="float",
            default=0.65,
            minimum=0.0,
            maximum=1.0,
            help="Φ at or above this counts a frame as 'polarised'.",
        ),
        MetricParameter(
            name="milling_threshold",
            label="Milling-state threshold (M)",
            kind="float",
            default=0.65,
            minimum=0.0,
            maximum=1.0,
            help="M at or above this (when not already polarised) counts a frame as 'milling'.",
        ),
        MetricParameter(
            name="stationary_threshold_px_s",
            label="Stationary threshold",
            kind="float",
            default=1e-6,
            minimum=0.0,
            unit="px/s",
            help="Same threshold GL-3/GL-8 use to exclude stationary animals per frame.",
        ),
    ]

    def compute(self, session: PreprocessedSession, cfg: dict | None = None) -> pd.DataFrame:
        xy = session.xy
        heading = session.kinematics.heading_rad
        speed = session.kinematics.speed_px_s

        polarised_thr = 0.65
        milling_thr = 0.65
        stationary_thr = self._STATIONARY_THRESHOLD
        if cfg is not None:
            polarised_thr = float(cfg.get("polarised_threshold", polarised_thr))
            milling_thr = float(cfg.get("milling_threshold", milling_thr))
            stationary_thr = float(cfg.get("stationary_threshold_px_s", stationary_thr))

        n_frames = xy.shape[0]
        counts = {"polarised": 0, "milling": 0, "swarm": 0}
        n_classified = 0

        for t in range(n_frames):
            positions = xy[t]
            h_t = heading[t]
            s_t = speed[t]

            moving = (~np.isnan(h_t)) & (~np.isnan(s_t)) & (s_t > stationary_thr)
            if moving.sum() < 2:
                continue

            cos_h = np.cos(h_t[moving])
            sin_h = np.sin(h_t[moving])
            phi = float(np.sqrt(cos_h.mean() ** 2 + sin_h.mean() ** 2))

            valid_pos = ~np.isnan(positions[:, 0]) & ~np.isnan(positions[:, 1])
            if valid_pos.sum() == 0:
                continue
            centroid = positions[valid_pos].mean(axis=0)

            rot_moving = valid_pos & (~np.isnan(h_t)) & (~np.isnan(s_t)) & (s_t > stationary_thr)
            idx = np.where(rot_moving)[0]
            if idx.size < 2:
                continue

            r = positions[idx] - centroid
            r_norm = np.sqrt((r**2).sum(axis=1))
            nonzero = r_norm > self._ZERO_RADIUS_EPS
            if nonzero.sum() < 2:
                continue

            idx2 = idx[nonzero]
            r_hat = r[nonzero] / r_norm[nonzero, None]
            e_hat = np.column_stack((np.cos(h_t[idx2]), np.sin(h_t[idx2])))
            cross = r_hat[:, 0] * e_hat[:, 1] - r_hat[:, 1] * e_hat[:, 0]
            m_val = float(abs(cross.mean()))

            n_classified += 1
            if phi >= polarised_thr:
                counts["polarised"] += 1
            elif m_val >= milling_thr:
                counts["milling"] += 1
            else:
                counts["swarm"] += 1

        if n_classified == 0:
            polarised_pct = milling_pct = swarm_pct = np.nan
        else:
            polarised_pct = counts["polarised"] / n_classified
            milling_pct = counts["milling"] / n_classified
            swarm_pct = counts["swarm"] / n_classified

        return pd.DataFrame(
            [
                {
                    "session_id": session.session_id,
                    "metric_id": self.id,
                    "polarised_time_pct": polarised_pct,
                    "milling_time_pct": milling_pct,
                    "swarm_time_pct": swarm_pct,
                    "n_classified_frames": n_classified,
                }
            ]
        )


# ── GL-13: Topological k-NN counts ────────────────────────────────────────────


class TopologicalNeighbourCounts(Metric):
    """GL-13 — Distances to the 1st..k-th nearest neighbours, and the
    count of neighbours within a metric radius.

    Whether interaction range is metric or topological is a live
    question in the collective-behaviour literature, and the two give
    different answers about density effects. Cheap once GL-1's
    per-frame ``cKDTree`` exists -- this queries the same tree for more
    than one neighbour.
    """

    id = "GL-13"
    name = "topological_neighbour_counts"
    label = "Topological k-NN Counts"
    level = "group"
    priority = "optional"
    requires_identity = False
    output_columns: ClassVar[list[str]] = [
        "session_id",
        "metric_id",
        "k",
        "mean_kth_nn_distance_px",
        "mean_kth_nn_distance_cm",
        "mean_neighbours_within_radius",
        "radius_px_used",
        "n_frames_used",
        "frac_zero_distance",
        "note",
    ]
    documentation = MetricDocumentation(
        definition=(
            "For k = 1..k_max: the mean distance to each animal's k-th "
            "nearest neighbour, averaged over animals and frames. Also the "
            "mean count of neighbours within a fixed metric radius, for "
            "comparison against the topological (rank-based) k-NN counts. "
            "Only frames with at least k_max + 1 visible animals are used, "
            "and the same frames serve every k and the radius count, so the "
            "k rows are comparable with one another."
        ),
        formula_plain=(
            "Per frame with >= k_max+1 visible animals, per animal: query cKDTree for "
            "the k_max nearest other animals; kth_nn_distance[k] = distance to the k-th; "
            "neighbours_within_radius = count of other animals within "
            "radius_px (or radius_cm * px_per_cm when calibrated); "
            "both averaged over all animals and the frames used"
        ),
        inputs=["PreprocessedSession.xy", "PreprocessedSession.px_per_cm"],
        assumptions=[
            "Animals with a NaN position in a frame are left out of that frame",
            "A frame is used only if at least k_max + 1 animals are visible; the same "
            "frame set is used for every k",
        ],
        warnings=[
            "NaN (with a note) when fewer than min_frames frames have k_max + 1 visible "
            "animals, so with k_max >= the group size no frame qualifies",
            "Two animals at exactly the same position give a distance of 0. The value is "
            "kept; a note is added when 5% or more of a k's distances are 0 (a sign of "
            "duplicated detections or a tracking merge)",
            "radius_cm is used only for a calibrated arena; otherwise radius_px is used "
            "and the note says so",
        ],
        primary_reference=BALLERINI_2008,
        supporting_references=[CLARK_EVANS_1954],
    )
    parameters: ClassVar[list[MetricParameter]] = [
        MetricParameter(
            name="k_max",
            label="Maximum neighbour rank (k)",
            kind="int",
            default=3,
            minimum=1,
            help="Report distances for every rank 1..k_max (at least 1).",
        ),
        MetricParameter(
            name="radius_px",
            label="Metric radius",
            kind="float",
            default=50.0,
            minimum=0.0,
            unit="px",
            help="Radius for the topological-vs-metric neighbour-count comparison.",
        ),
        MetricParameter(
            name="radius_cm",
            label="Metric radius (cm)",
            kind="float",
            default=None,
            minimum=0.0,
            unit="cm",
            help=(
                "Radius in cm; used instead of the pixel radius when the arena is "
                "calibrated. Leave empty to use the pixel radius."
            ),
        ),
        MetricParameter(
            name="min_frames",
            label="Minimum usable frames",
            kind="int",
            default=MIN_USABLE_FRAMES,
            minimum=1,
            help="Report NaN (with a note) when fewer frames than this are usable.",
        ),
    ]

    def compute(self, session: PreprocessedSession, cfg: dict | None = None) -> pd.DataFrame:
        xy = session.xy
        n_frames = xy.shape[0]
        cfg = cfg or {}

        k_max = int(cfg.get("k_max", 3))
        if k_max < 1:
            raise ValueError(f"GL-13 k_max must be at least 1 (got {k_max}).")
        min_frames = int(cfg.get("min_frames", MIN_USABLE_FRAMES))
        radius_px = float(cfg.get("radius_px", 50.0))
        scale = session.px_per_cm
        notes: list[str] = []
        radius_cm = cfg.get("radius_cm")
        if radius_cm is not None:
            if scale:
                radius_px = float(radius_cm) * float(scale)
            else:
                notes.append(
                    "radius_cm was ignored because the arena is not calibrated; "
                    f"radius_px ({radius_px:g}) was used."
                )

        kth_distances: dict[int, list[np.ndarray]] = {k: [] for k in range(1, k_max + 1)}
        radius_counts: list[float] = []
        n_used = 0

        for t in range(n_frames):
            positions = xy[t]
            valid = ~np.isnan(positions[:, 0]) & ~np.isnan(positions[:, 1])
            pts = positions[valid]
            if pts.shape[0] < k_max + 1:
                continue
            n_used += 1
            tree = cKDTree(pts)
            # k=0 is each point itself (distance 0); ranks 1..k_max are the neighbours.
            dists, _idx = tree.query(pts, k=k_max + 1)
            for k in range(1, k_max + 1):
                kth_distances[k].append(dists[:, k])

            pair_counts = tree.query_ball_point(pts, r=radius_px)
            # Exclude the point itself from its own neighbour count.
            radius_counts.extend(len(neighbours) - 1 for neighbours in pair_counts)

        enough = n_used >= max(min_frames, 1)
        if not enough:
            notes.append(
                usable_frames_note(
                    n_used, f"at least {min_frames} needed, each with {k_max + 1} visible animals"
                )
            )
        mean_radius_count = float(np.mean(radius_counts)) if enough and radius_counts else np.nan
        zero_ks: list[str] = []
        rows = []
        for k in range(1, k_max + 1):
            values = np.concatenate(kth_distances[k]) if kth_distances[k] else np.empty(0)
            mean_kth = float(values.mean()) if enough and values.size else np.nan
            frac_zero = float(np.mean(values == 0.0)) if values.size else np.nan
            if enough and frac_zero >= NOTE_FRACTION:
                zero_ks.append(f"k={k} ({frac_zero:.0%})")
            rows.append(
                {
                    "session_id": session.session_id,
                    "metric_id": self.id,
                    "k": k,
                    "mean_kth_nn_distance_px": mean_kth,
                    "mean_kth_nn_distance_cm": mean_kth / float(scale) if scale else np.nan,
                    "mean_neighbours_within_radius": mean_radius_count,
                    "radius_px_used": radius_px,
                    "n_frames_used": n_used,
                    "frac_zero_distance": frac_zero,
                }
            )
        if zero_ks:
            notes.append(
                "Many zero distances (animals at the same position): " + ", ".join(zero_ks) + "."
            )
        note = join_notes(*notes)
        for row in rows:
            row["note"] = note
        return pd.DataFrame(rows, columns=self.output_columns)


# ── GL-15: Group elongation / shape anisotropy ────────────────────────────────


class GroupElongation(Metric):
    """GL-15 — Aspect ratio and orientation of the group's shape, from
    the eigenvalues of the per-frame position covariance matrix.

    GL-4 (convex hull area) and GL-10 (RMS spread) are both size-only;
    a school moving fast elongates along its direction of travel at
    roughly constant area or spread. This is the two extra numbers that
    say so.
    """

    id = "GL-15"
    name = "group_elongation"
    label = "Group Elongation / Anisotropy"
    level = "group"
    priority = "optional"
    requires_identity = False
    output_columns: ClassVar[list[str]] = [
        "session_id",
        "metric_id",
        "mean_elongation_ratio",
        "median_elongation_ratio",
        "mean_major_axis_orientation_rad",
        "axis_consistency",
        "n_frames_used",
        "note",
    ]
    documentation = MetricDocumentation(
        definition=(
            "Per-frame shape anisotropy of the group: the ratio of the major "
            "to minor standard deviation (square root of the eigenvalue ratio) of the "
            "position covariance matrix (1.0 = circular, higher = more elongated), "
            "reported as a mean and as a median over frames, plus the orientation of "
            "the major axis and how consistent that axis is across frames."
        ),
        formula_plain=(
            "Per frame: Σ = cov(xy[t, valid, :]) (2x2); "
            "λ1 >= λ2 = eigenvalues(Σ); "
            "elongation_ratio[t] = sqrt(λ1 / λ2); "
            "a frame with sqrt(λ2 / λ1) below 0.01 (the group is a line) is dropped and "
            "counted in the note; "
            "major_axis_orientation[t] = angle of the eigenvector for λ1, averaged as a "
            "doubled-angle circular mean; "
            "axis_consistency = |mean over frames of exp(2i·orientation[t])| (0 to 1); "
            "metric = over frames with >=3 valid animals"
        ),
        inputs=["PreprocessedSession.xy"],
        assumptions=[
            "Requires >=3 valid animal positions in a frame to define a covariance matrix",
            "Angle convention: image coordinates (x to the right, y DOWN), so a positive "
            "angle is clockwise on screen; reported in (-π/2, π/2] because an axis has no "
            "head or tail",
        ],
        warnings=[
            "Orientation is averaged as a circular quantity mod π (an axis "
            "has no head/tail), not as a plain arithmetic mean of angles",
            "Orientation is NaN when axis_consistency is below 0.1: the group has no "
            "stable axis, so a mean angle would be meaningless",
            "The median is the safer summary for line-like groups; the mean is kept for "
            "continuity but is pulled up by near-line frames",
            "The ratio is comparable across group sizes only roughly, and is unreliable "
            "for groups of fewer than 6 animals (a note is added); the minimum group "
            "size stays at 3",
        ],
        primary_reference=TUNSTROM_2013,
        supporting_references=[MOHR_1947],
    )

    def compute(self, session: PreprocessedSession, cfg: dict | None = None) -> pd.DataFrame:
        xy = session.xy
        n_frames = xy.shape[0]
        n_animals = xy.shape[1]

        ratios: list[float] = []
        orientations: list[complex] = []
        n_line_like = 0

        for t in range(n_frames):
            positions = xy[t]
            valid = ~np.isnan(positions[:, 0]) & ~np.isnan(positions[:, 1])
            pts = positions[valid]
            if pts.shape[0] < 3:
                continue

            cov = np.cov(pts.T)
            eigvals, eigvecs = np.linalg.eigh(cov)
            # eigh returns ascending order; take the larger as major axis.
            lam_minor, lam_major = eigvals[0], eigvals[1]
            if (
                lam_major <= 0
                or lam_minor <= 0
                or np.sqrt(lam_minor / lam_major) < LINE_LIKE_SD_RATIO
            ):
                n_line_like += 1
                continue

            ratios.append(float(np.sqrt(lam_major / lam_minor)))

            major_vec = eigvecs[:, 1]
            angle = float(np.arctan2(major_vec[1], major_vec[0]))
            # Average orientation as a mod-pi circular quantity (an axis has
            # no head/tail) via doubled-angle unit vectors.
            orientations.append(np.exp(1j * 2 * angle))

        n_used = len(ratios)
        notes: list[str] = []
        if n_line_like:
            notes.append(
                f"{n_line_like} line-like frame(s) dropped (minor/major spread below "
                f"{LINE_LIKE_SD_RATIO:g})."
            )
        if n_animals < RELIABLE_GROUP_SIZE:
            notes.append(
                f"Group of {n_animals} animals is below {RELIABLE_GROUP_SIZE}: "
                "elongation values are unreliable."
            )

        if n_used == 0:
            mean_ratio = median_ratio = mean_orientation = axis_consistency = np.nan
            notes.append(usable_frames_note(n_used))
        else:
            mean_ratio = float(np.mean(ratios))
            median_ratio = float(np.median(ratios))
            mean_doubled = np.mean(orientations)
            axis_consistency = float(np.abs(mean_doubled))
            if axis_consistency < MIN_AXIS_CONSISTENCY:
                mean_orientation = np.nan
                notes.append(
                    f"Orientation is NaN: axis consistency {axis_consistency:.2f} is below "
                    f"{MIN_AXIS_CONSISTENCY:g} (no stable major axis)."
                )
            else:
                mean_orientation = float(np.angle(mean_doubled) / 2.0)

        return pd.DataFrame(
            [
                {
                    "session_id": session.session_id,
                    "metric_id": self.id,
                    "mean_elongation_ratio": mean_ratio,
                    "median_elongation_ratio": median_ratio,
                    "mean_major_axis_orientation_rad": mean_orientation,
                    "axis_consistency": axis_consistency,
                    "n_frames_used": n_used,
                    "note": join_notes(*notes),
                }
            ],
            columns=self.output_columns,
        )


# ── Registration ──────────────────────────────────────────────────────────────

from track2data.metrics import register as _register  # noqa: E402

_register(NearestNeighbourDistance)
_register(InterIndividualDistance)
_register(Polarisation)
_register(ConvexHullArea)
_register(CentroidSpeed)
_register(GroupCohesion)
_register(NNMatchedSpeed)
_register(RotationalOrder)
_register(GroupCentroidPosition)
_register(GroupSpread)
_register(OrderStateClassification)
_register(TopologicalNeighbourCounts)
_register(GroupElongation)
_register(NearestNeighbourDistance3D)
_register(InterIndividualDistance3D)
_register(GroupCohesion3D)
