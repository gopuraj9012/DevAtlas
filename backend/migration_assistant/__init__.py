"""Migration Assistant: plans, work items, transformation runs and parity results for moving legacy .NET to .NET 10.

Phase 0 (foundations): the data model, the service and its endpoints, and the workspace check. Later phases add the
planner (waves, strategies), the runner (branches, builds, pull requests) and the parity harness on top of these records.
"""
from .api import build_router  # noqa: F401
from .models import TARGET_FRAMEWORKS  # noqa: F401
