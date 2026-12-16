from __future__ import annotations

import importlib.util
import shutil
from pathlib import Path

import cv2

from ...raw_backend import inspect_x5_container
from .blend import blend_frames
from .calibration import ImuCameraCalibration, discover_pb, parse_pb_calibration
from .decoder import PersistentDualTrackDecoder
from .projection import equirectangular_map, remap


class OpenSourceX5RawBackend:
    name = "open_source_x5_raw"

    def is_available(self) -> bool:
        return shutil.which("ffmpeg") is not None and importlib.util.find_spec("scipy") is not None

    def probe_clip(self, source: str | Path) -> dict:
        result = inspect_x5_container(source); pb = discover_pb(source)
        result.update({"pb_sidecar": str(pb) if pb else None, "pb_available": pb is not None})
        return result

    def load_calibration(self, source: str | Path):
        pb = discover_pb(source)
        if not pb: raise FileNotFoundError(f"Matching X5 PB sidecar not found for {source}")
        return parse_pb_calibration(pb)

    def extract_imu(self, source: str | Path) -> list[dict]:
        if importlib.util.find_spec("telemetry_parser") is None:
            raise RuntimeError("telemetry-parser is required for real X5 IMU extraction")
        import telemetry_parser
        return telemetry_parser.Parser(str(source)).normalized_imu()

    def export_frame(self, source: str | Path, timestamp: float, output: str | Path, width: int = 1920,
                     imu_calibration: ImuCameraCalibration | None = None) -> dict:
        lenses, fingerprint = self.load_calibration(source)
        if imu_calibration and imu_calibration.camera_fingerprint != fingerprint:
            raise RuntimeError("IMU calibration belongs to another camera/card fingerprint")
        decoder = PersistentDualTrackDecoder(source, timestamp, .1)
        try: front, back = next(iter(decoder))
        finally: decoder.close()
        maps = [equirectangular_map(lens, width, width//2,
                imu_calibration.rotation if imu_calibration and imu_calibration.production_ready() else None) for lens in lenses]
        result = blend_frames(remap(front, maps[0]), remap(back, maps[1]), maps[0][2], maps[1][2])
        output = Path(output)
        output.parent.mkdir(parents=True, exist_ok=True)
        encoded, payload = cv2.imencode(output.suffix or ".jpg", result)
        if not encoded: raise RuntimeError(f"Cannot encode {output}")
        output.write_bytes(payload.tobytes())
        return {"source":str(source),"output":str(output),"timestamp":timestamp,"width":width,"calibration_fingerprint":fingerprint,
                "stabilized":bool(imu_calibration and imu_calibration.production_ready()),"master_source":"INSV"}

    def export_equirect_range(self, source: str | Path, output: str | Path, start: float, end: float, width: int = 1920,
                               imu_calibration: ImuCameraCalibration | None = None) -> dict:
        # Correctness-first batch path. Audio mux and per-frame stabilization
        # are quality-gated before production enablement.
        raise RuntimeError("Range export not production-enabled until real PB/IMU validation passes")

    export_proxy_range = export_equirect_range
    export_master_range = export_equirect_range

    def diagnostics(self, source: str | Path | None = None) -> dict:
        result = {"available":self.is_available(),"windows_native":True,"wsl_required":False,
                  "persistent_decoder":True,"production_final_allowed":False}
        if source: result.update(self.probe_clip(source))
        return result
