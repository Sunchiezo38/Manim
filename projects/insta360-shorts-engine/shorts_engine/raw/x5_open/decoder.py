from __future__ import annotations

import subprocess
from pathlib import Path

import numpy as np

from ...raw_backend import inspect_x5_container


class PersistentDualTrackDecoder:
    """Two persistent FFmpeg pipes for a selected RAW range; no per-frame spawn."""
    def __init__(self, source: str | Path, start: float, duration: float, scale: int | None = None):
        layout = inspect_x5_container(source)
        if layout["video_track_count"] != 2:
            raise ValueError("X5 backend requires exactly two lens video tracks")
        self.width = int(layout["video_tracks"][0]["width"]); self.height = int(layout["video_tracks"][0]["height"])
        vf = []
        if scale:
            self.height = round(self.height*scale/self.width); self.width = scale
            vf = ["-vf", f"scale={self.width}:{self.height}"]
        self.frame_bytes = self.width*self.height*3
        self.processes = [subprocess.Popen(["ffmpeg","-v","error","-ss",str(start),"-t",str(duration),"-i",str(source),
            "-map",f"0:v:{track}",*vf,"-f","rawvideo","-pix_fmt","bgr24","-"], stdout=subprocess.PIPE) for track in (0,1)]

    def __iter__(self):
        while True:
            payloads = [process.stdout.read(self.frame_bytes) for process in self.processes]
            if any(len(payload) != self.frame_bytes for payload in payloads): break
            yield tuple(np.frombuffer(payload, np.uint8).reshape(self.height,self.width,3) for payload in payloads)

    def close(self):
        for process in self.processes:
            if process.poll() is None: process.terminate()

