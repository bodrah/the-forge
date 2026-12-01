"""System resource monitoring independent of Crystools/Comfy (outline §7)."""
from __future__ import annotations

from prompt_factory.resources.monitor import sample_resources, ResourcesSnapshot

__all__ = ["sample_resources", "ResourcesSnapshot"]
