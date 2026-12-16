from __future__ import annotations

import math
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np


VEHICLES = {"car", "motorcycle", "bicycle", "bus", "truck"}


@dataclass
class Detection:
    class_name: str
    confidence: float
    bbox: tuple[float, float, float, float]
    timestamp: float = 0
    view_yaw: float = 0
    view_pitch: float = 0
    spherical_yaw: float = 0
    spherical_pitch: float = 0


class ObjectDetector(ABC):
    name: str
    trained: bool = False

    @abstractmethod
    def detect(self, image: np.ndarray, timestamp: float = 0, view_yaw: float = 0) -> list[Detection]: ...


class HeuristicObjectDetector(ObjectDetector):
    name, trained = "heuristic_fallback", False

    def detect(self, image: np.ndarray, timestamp: float = 0, view_yaw: float = 0) -> list[Detection]:
        return []


class OpenCVDNNDetector(ObjectDetector):
    """ONNX detector adapter with CUDA target and deterministic CPU fallback."""
    name, trained = "opencv_dnn_onnx", True

    def __init__(self, model: str | Path, classes: list[str], use_cuda: bool = True):
        if not Path(model).is_file():
            raise FileNotFoundError(f"Detector weights not found: {model}")
        self.net = cv2.dnn.readNetFromONNX(str(model))
        self.classes = classes
        self.device = "cpu"
        if use_cuda and cv2.cuda.getCudaEnabledDeviceCount() > 0:
            self.net.setPreferableBackend(cv2.dnn.DNN_BACKEND_CUDA)
            self.net.setPreferableTarget(cv2.dnn.DNN_TARGET_CUDA_FP16)
            self.device = "cuda"

    def detect(self, image: np.ndarray, timestamp: float = 0, view_yaw: float = 0) -> list[Detection]:
        self.net.setInput(cv2.dnn.blobFromImage(image, 1/255, (640, 640), swapRB=True))
        output = np.squeeze(self.net.forward())
        if output.ndim != 2:
            raise RuntimeError(f"Unsupported detector output shape: {output.shape}")
        rows = output.T if output.shape[0] < output.shape[1] else output
        height, width = image.shape[:2]
        boxes, scores, class_ids = [], [], []
        for row in rows:
            class_scores = row[4:]
            class_id = int(np.argmax(class_scores))
            confidence = float(class_scores[class_id])
            if confidence < .35 or class_id >= len(self.classes):
                continue
            cx, cy, w, h = map(float, row[:4])
            x1, y1 = (cx-w/2)*width/640, (cy-h/2)*height/640
            boxes.append([x1, y1, w*width/640, h*height/640]); scores.append(confidence); class_ids.append(class_id)
        keep = cv2.dnn.NMSBoxes(boxes, scores, .35, .45)
        detections = []
        for index in np.array(keep).reshape(-1) if len(keep) else []:
            x, y, w, h = boxes[int(index)]
            center_offset = ((x+w/2)/max(width, 1)-.5)*90
            detections.append(Detection(self.classes[class_ids[int(index)]], scores[int(index)],
                (x, y, x+w, y+h), timestamp, view_yaw, 0, (view_yaw+center_offset+180)%360-180, 0))
        return detections


@dataclass
class Track:
    track_id: int
    class_name: str
    confidence: float
    timestamps: list[float] = field(default_factory=list)
    bboxes: list[tuple[float, float, float, float]] = field(default_factory=list)
    spherical_yaws: list[float] = field(default_factory=list)
    spherical_pitches: list[float] = field(default_factory=list)

    @property
    def apparent_size(self) -> float:
        if not self.bboxes: return 0
        x1, y1, x2, y2 = self.bboxes[-1]
        return max(0, x2-x1)*max(0, y2-y1)

    @property
    def approach_score(self) -> float:
        if len(self.bboxes) < 2: return 0
        def area(box): return max(0, box[2]-box[0])*max(0, box[3]-box[1])
        return max(0.0, area(self.bboxes[-1])-area(self.bboxes[0]))


def angular_distance(a: float, b: float) -> float:
    return abs((a-b+180) % 360-180)


def dedupe_spherical(detections: list[Detection], tolerance_deg: float = 12) -> list[Detection]:
    output: list[Detection] = []
    for item in sorted(detections, key=lambda d: -d.confidence):
        if not any(item.class_name == kept.class_name and angular_distance(item.spherical_yaw, kept.spherical_yaw) <= tolerance_deg
                   and abs(item.spherical_pitch-kept.spherical_pitch) <= tolerance_deg for kept in output):
            output.append(item)
    return output


class SphericalCentroidTracker:
    def __init__(self, max_distance_deg: float = 20):
        self.max_distance_deg, self.tracks, self.next_id = max_distance_deg, {}, 1

    def update(self, detections: list[Detection]) -> list[Track]:
        for detection in detections:
            candidates = [track for track in self.tracks.values() if track.class_name == detection.class_name]
            track = min(candidates, key=lambda t: angular_distance(t.spherical_yaws[-1], detection.spherical_yaw), default=None)
            if track is None or angular_distance(track.spherical_yaws[-1], detection.spherical_yaw) > self.max_distance_deg:
                track = Track(self.next_id, detection.class_name, detection.confidence)
                self.tracks[self.next_id] = track
                self.next_id += 1
            track.timestamps.append(detection.timestamp); track.bboxes.append(detection.bbox)
            track.spherical_yaws.append(detection.spherical_yaw); track.spherical_pitches.append(detection.spherical_pitch)
        return list(self.tracks.values())


def classify_context(vehicle_count: int, person_count: int, road_confidence: float, indoor_confidence: float) -> str:
    if indoor_confidence >= .6: return "indoor_generic"
    if road_confidence >= .55 and vehicle_count: return "road"
    if person_count >= 3: return "crowd"
    return "unknown"


def context_event_label(*, raw_flow: float, ego_motion: float, residual_motion: float, vehicle_count: int,
                        road_confidence: float, indoor_confidence: float) -> str:
    if indoor_confidence >= .6:
        return "indoor_activity" if residual_motion > .1 else "indoor_static"
    if road_confidence >= .55 and vehicle_count >= 3 and residual_motion > .08:
        return "traffic_dense"
    if road_confidence >= .55 and vehicle_count and residual_motion > .15:
        return "relative_vehicle_motion"
    if raw_flow > .2 and ego_motion >= raw_flow*.7:
        return "ego_motion_only"
    return "generic_dynamic" if residual_motion > .08 else "static"


def event_similarity(a: dict, b: dict) -> float:
    type_score = 1.0 if a.get("event_type") == b.get("event_type") else 0.0
    context_score = 1.0 if a.get("environment") == b.get("environment") else 0.0
    motion_score = 1.0-max(0.0, min(1.0, abs(float(a.get("motion", 0))-float(b.get("motion", 0)))))
    objects_a, objects_b = set(a.get("objects", [])), set(b.get("objects", []))
    object_score = len(objects_a & objects_b)/len(objects_a | objects_b) if objects_a | objects_b else 1.0
    return .35*type_score + .25*context_score + .2*motion_score + .2*object_score
