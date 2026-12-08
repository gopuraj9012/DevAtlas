"""Records the Migration Assistant keeps. Names and links only: never source code or method bodies.

  migration_plans       one plan per codebase migration (target, waves, strategy per project)
  migration_items       one work item per entry point or per project preparation step
  transformation_runs   one run of the runner on a branch (rules applied, AI pages, build and test result)
  parity_recordings     one recorded request/response pair (old app through the YARP recorder, or new app), masked
  parity_results        one replay of a route against old and new (differences in response and SQL)
"""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

TARGET_FRAMEWORKS = ["net10.0"]
PLAN_STATUSES = ["draft", "active", "paused", "done"]
ITEM_KINDS = ["entry_point", "project_prep", "project_convert", "manual"]
ITEM_STATUSES = ["todo", "in_progress", "in_review", "done", "blocked", "wont_do"]
STRATEGIES = ["in_place", "strangler", "rebuild", "undecided"]
RUN_STATUSES = ["queued", "running", "succeeded", "failed", "cancelled"]

COLLECTIONS = {
    "migration_plans": [[("codebase", 1)], [("status", 1), ("updated_at", -1)]],
    "migration_items": [[("plan_id", 1), ("wave", 1), ("status", 1)], [("plan_id", 1), ("entry_id", 1)]],
    "transformation_runs": [[("plan_id", 1), ("started_at", -1)]],
    "parity_results": [[("plan_id", 1), ("route", 1), ("at", -1)], [("replay_id", 1), ("route", 1)]],
    "parity_replays": [[("plan_id", 1), ("started_at", -1)]],
    "parity_screens": [[("result_id", 1)], [("plan_id", 1)]],
    "gateway_requests": [[("plan_id", 1), ("status", 1), ("requested_at", -1)]],
    "parity_sql": [[("plan_id", 1), ("recording_id", 1), ("t", 1)]],
    "parity_recordings": [[("plan_id", 1), ("entry_id", 1), ("side", 1)], [("plan_id", 1), ("rid", 1)], [("plan_id", 1), ("at", -1)]],
}


class PlanIn(BaseModel):
    project: str = Field(min_length=1, max_length=120, description="slug of a project that has a code map")
    name: str | None = Field(default=None, max_length=160)
    target_framework: Literal["net10.0"] = "net10.0"
    notes: str | None = Field(default=None, max_length=4000)


class PlanUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=160)
    status: Literal["draft", "active", "paused", "done"] | None = None
    notes: str | None = Field(default=None, max_length=4000)


class PlanAIIn(BaseModel):
    enabled: bool


class GenerateIn(BaseModel):
    replace: bool = False


class StrategyOverride(BaseModel):
    path: str = Field(min_length=1, max_length=500)
    strategy: Literal["in_place", "strangler", "rebuild"]
    note: str | None = Field(default=None, max_length=500)


class GithubExportIn(BaseModel):
    repo: str = Field(min_length=3, max_length=201)
    labels: list[str] = Field(default_factory=lambda: ["migration", "dotnet-10"], max_length=10)
    waves: list[int] | None = Field(default=None, max_length=100)
    statuses: list[Literal["todo", "in_progress", "in_review", "done", "blocked", "wont_do"]] | None = None
    limit: int = Field(default=100, ge=1, le=300)


class JiraExportIn(BaseModel):
    project_key: str = Field(min_length=1, max_length=20)
    issue_type: str = Field(default="Task", min_length=1, max_length=60)
    labels: list[str] = Field(default_factory=lambda: ["migration", "dotnet-10"], max_length=10)
    waves: list[int] | None = Field(default=None, max_length=100)
    statuses: list[Literal["todo", "in_progress", "in_review", "done", "blocked", "wont_do"]] | None = None
    limit: int = Field(default=100, ge=1, le=300)


class BoardsExportIn(BaseModel):
    organization: str = Field(min_length=1, max_length=128)
    project: str = Field(min_length=1, max_length=128)
    work_item_type: str = Field(default="Task", min_length=1, max_length=60)
    tags: list[str] = Field(default_factory=lambda: ["migration", "dotnet-10"], max_length=10)
    area_path: str | None = Field(default=None, max_length=256)
    iteration_path: str | None = Field(default=None, max_length=256)
    waves: list[int] | None = Field(default=None, max_length=100)
    statuses: list[Literal["todo", "in_progress", "in_review", "done", "blocked", "wont_do"]] | None = None
    limit: int = Field(default=100, ge=1, le=300)


class RunIn(BaseModel):
    source_path: str = Field(min_length=2, max_length=500)
    item_ids: list[str] = Field(default_factory=list, max_length=500)
    steps: list[Literal["sdk_style", "retarget", "multitarget", "code_fixes", "scaffold", "razor_pages", "codebehind", "classic_asp", "corewcf", "rest_api", "grpc_api", "remoting", "reports", "state_map", "rewrite", "recorder", "adapters", "characterize", "gateway", "build_fix"]] = Field(default_factory=lambda: ["sdk_style", "retarget"], min_length=1)
    base_run_id: str | None = None   # start from that run's branch (for example convert on top of the preparation run)
    rules: list[Literal["httpcontext", "appsettings", "binaryformatter"]] = Field(default_factory=lambda: ["httpcontext", "appsettings", "binaryformatter"])
    build: bool = True
    tests: bool = False


class RecorderRules(BaseModel):
    mask_headers: list[str] = Field(default_factory=list, max_length=100)
    mask_fields: list[str] = Field(default_factory=list, max_length=100)
    mask_patterns: list[str] = Field(default_factory=list, max_length=50)


class RecordingsIn(BaseModel):
    content: str = Field(min_length=2, max_length=50_000_000, description="JSON lines written by the DevAtlas recorder")
    file_name: str | None = Field(default=None, max_length=200)


class ParityRulesIn(BaseModel):
    compare_headers: list[str] | None = Field(default=None, max_length=60)
    body_patterns: list[str] | None = Field(default=None, max_length=60)
    ignore_json_paths: list[str] | None = Field(default=None, max_length=60)
    threshold: int | None = Field(default=None, ge=50, le=100)
    webforms: Literal["auto", "on", "off"] | None = None
    visual_tolerance: float | None = Field(default=None, ge=0, le=50)


class ParitySettingsIn(BaseModel):
    old_url: str | None = Field(default=None, max_length=300)
    new_url: str | None = Field(default=None, max_length=300)
    rules: ParityRulesIn | None = None


class ReplayIn(BaseModel):
    entry_ids: list[str] = Field(default_factory=list, max_length=2000)
    include_unsafe: bool = False      # also replay POST/PUT/DELETE (they change data in the test environment)
    screenshots: bool = False         # 5.6: also compare screenshots of GET pages that return HTML (needs the old app's URL)
    limit: int = Field(default=200, ge=1, le=2000)


class GatewayRequestIn(BaseModel):
    entry_id: str = Field(min_length=1, max_length=1000)
    note: str | None = Field(default=None, max_length=500)


class GatewayDecisionIn(BaseModel):
    note: str | None = Field(default=None, max_length=500)


class GatewaySwitchIn(BaseModel):
    entry_id: str = Field(min_length=1, max_length=1000)
    target: Literal["old", "new"]
    note: str | None = Field(default=None, max_length=500)


class PullRequestIn(BaseModel):
    title: str | None = Field(default=None, max_length=200)


class ItemIn(BaseModel):
    title: str = Field(min_length=3, max_length=300)
    kind: Literal["entry_point", "project_prep", "project_convert", "manual"] = "manual"
    project: str | None = Field(default=None, max_length=200)
    entry_id: str | None = Field(default=None, max_length=500)
    wave: int = Field(default=1, ge=0, le=99)
    strategy: Literal["in_place", "strangler", "rebuild", "undecided"] = "undecided"
    estimate_days: float | None = Field(default=None, ge=0, le=1000)
    owner: str | None = Field(default=None, max_length=120)
    notes: str | None = Field(default=None, max_length=4000)


class ItemUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=3, max_length=300)
    status: Literal["todo", "in_progress", "in_review", "done", "blocked", "wont_do"] | None = None
    wave: int | None = Field(default=None, ge=0, le=99)
    strategy: Literal["in_place", "strangler", "rebuild", "undecided"] | None = None
    estimate_days: float | None = Field(default=None, ge=0, le=1000)
    actual_days: float | None = Field(default=None, ge=0, le=1000)
    owner: str | None = Field(default=None, max_length=120)
    pr_url: str | None = Field(default=None, max_length=500, pattern=r"^https://[^\s]+$")
    notes: str | None = Field(default=None, max_length=4000)
