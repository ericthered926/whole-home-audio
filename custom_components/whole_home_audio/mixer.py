"""Relative-delta volume mixer for grouped matrix-amp zones (0.0..1.0 scale)."""
from __future__ import annotations

MIN_VOLUME = 0.0
MAX_VOLUME = 1.0


def _clamp(level: float, max_volume: float = MAX_VOLUME) -> float:
    upper = max(MIN_VOLUME, min(MAX_VOLUME, float(max_volume)))
    return round(max(MIN_VOLUME, min(upper, float(level))), 3)


class ProportionalMixer:
    """Apply relative deltas across zones so per-room balance is preserved.

    Each zone keeps its own offset; clamping at 0.0..max_volume is the only distortion.
    """

    def __init__(self, max_volume: float = MAX_VOLUME) -> None:
        self.max_volume = max(MIN_VOLUME, min(MAX_VOLUME, float(max_volume)))
        self._levels: dict[str, float] = {}

    def set_level(self, entity_id: str, level: float) -> None:
        self._levels[entity_id] = _clamp(level, self.max_volume)

    def get(self, entity_id: str) -> float | None:
        return self._levels.get(entity_id)

    @property
    def levels(self) -> dict[str, float]:
        return dict(self._levels)

    def apply_delta(self, delta: float, only: set[str] | None = None) -> dict[str, float]:
        """Add ``delta`` to tracked zones and return updated levels.

        Zones outside ``only`` are untouched (no phantom offsets when they join later).
        """
        out: dict[str, float] = {}
        for entity_id, level in self._levels.items():
            if only is not None and entity_id not in only:
                continue
            new_level = _clamp(level + delta, self.max_volume)
            self._levels[entity_id] = new_level
            out[entity_id] = new_level
        return out
