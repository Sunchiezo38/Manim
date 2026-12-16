from __future__ import annotations

from pydantic import BaseModel, Field


class AnalysisWindow(BaseModel):
    source_file: str
    start: float
    end: float
    motion_score: float
    optical_flow_score: float
    scene_change_score: float
    density_score: float
    novelty_score: float
    static_penalty: float
    excitement_score: float
    dominant_view_yaw: float = 0.0
    reason: str


class Event(BaseModel):
    start: float
    end: float
    type: str
    confidence: float
    excitement: float
    reason: str
    dominant_view_yaw: float = 0.0
    dominant_view_pitch: float = -5.0


class Candidate(BaseModel):
    source_file: str
    start: float
    end: float
    duration: float
    event_type: str
    event_confidence: float
    excitement_score: float
    motion_score: float
    relative_motion_score: float
    novelty_score: float
    semantic_tags: list[str] = Field(default_factory=list)
    suggested_yaw: float = 0.0
    suggested_pitch: float = -5.0
    suggested_fov: float = 90.0
    selection_reason: str


class CameraPath(BaseModel):
    yaw_start: float
    yaw_end: float
    pitch_start: float
    pitch_end: float
    fov_start: float
    fov_end: float


class EditClip(BaseModel):
    source: str
    source_start: float
    source_end: float
    timeline_start: float
    timeline_end: float
    event_type: str
    score: float
    reason: str
    story_role: str
    beat_time: float | None = None
    beat_error_ms: float | None = None
    camera: CameraPath
    transition_out: str = "hard_cut"


class EditPlan(BaseModel):
    duration: float
    music: str
    clips: list[EditClip]
    seed: int

