"""Real FFmpeg integration checks, including every psychedelic implementation."""
import copy
import concurrent.futures
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

from karton_phonk.render import (
    RenderError, build_filter_graph, detect_gpus, probe_media, render_plan, validate_plan,
)


def _command(args):
    subprocess.run(args, check=True, capture_output=True)


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg required")
class RendererIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory(prefix="karton-render-tests-")
        cls.root = Path(cls.temp.name)
        cls.a = cls.root / "тест клип A.mp4"
        cls.b = cls.root / "тест клип B.mp4"
        cls.music = cls.root / "тест музыка.wav"
        common = ["ffmpeg", "-v", "error", "-y", "-threads", "1", "-filter_threads", "1"]
        _command(common + ["-f", "lavfi", "-i", "testsrc2=size=160x90:rate=20:duration=6",
                           "-c:v", "libx264", "-threads", "1", "-pix_fmt", "yuv420p", str(cls.a)])
        _command(common + ["-f", "lavfi", "-i", "testsrc=size=160x90:rate=20:duration=6",
                           "-vf", "hue=h=100", "-c:v", "libx264", "-threads", "1",
                           "-pix_fmt", "yuv420p", str(cls.b)])
        _command(common + ["-f", "lavfi", "-i", "sine=frequency=110:sample_rate=48000:duration=12",
                           str(cls.music)])

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def plan(self, effects):
        clips, transitions = [], []
        start = 0.0
        for index in range(len(effects) + 1):
            clips.append({"asset_id": f"v{index % 2}", "path": str(self.a if index % 2 == 0 else self.b),
                          "start": .5, "duration": 1.5, "timeline_start": round(start, 6),
                          "focus_x": .5, "focus_y": .5, "label": "moving test"})
            if index < len(effects):
                name = effects[index]
                duration = 0 if name == "cut" else .4
                at = round(start + 1.5 - duration, 6)
                transitions.append({"boundary_index": index, "at": at, "duration": duration,
                                    "name": name, "psychedelic": name.startswith("psychedelic_")})
                start = at
        return {"version": 1, "width": 90, "height": 160, "fps": 20,
                "music": {"path": str(self.music), "start": 0, "gain_db": -4},
                "clips": clips, "transitions": transitions,
                "duration": round(clips[-1]["timeline_start"] + clips[-1]["duration"], 6)}

    def frames(self, path, at, duration):
        result = subprocess.run([
            "ffmpeg", "-v", "error", "-threads", "1", "-ss", str(at), "-i", str(path),
            "-t", str(duration), "-f", "rawvideo", "-pix_fmt", "gray", "-threads", "1", "-",
        ], capture_output=True, check=True)
        return np.frombuffer(result.stdout, dtype=np.uint8).reshape(-1, 160, 90).astype(np.float32)

    def test_all_psychedelic_transitions_render_on_live_frames(self):
        plan = self.plan(["psychedelic_wave", "psychedelic_prism", "psychedelic_tunnel"])
        destination = self.root / "psychedelic.mp4"
        report = render_plan(plan, destination, self.root / "psychedelic-stage", cpu=True)
        self.assertAlmostEqual(report["duration"], plan["duration"], places=2)
        self.assertEqual(report["encoder"], "libx264")
        self.assertFalse(report["gpu_encode_verified"])
        self.assertTrue((self.root / "psychedelic-stage" / "render-report.json").is_file())
        streams = probe_media(destination)["streams"]
        self.assertTrue(any(s["codec_type"] == "audio" for s in streams))
        self.assertEqual(next(s for s in streams if s["codec_type"] == "video")["width"], 90)
        for transition in plan["transitions"]:
            frames = self.frames(destination, transition["at"], transition["duration"])
            self.assertGreater(len(frames), 3)
            frame_changes = np.abs(np.diff(frames, axis=0)).mean(axis=(1, 2))
            self.assertGreater(float(frame_changes.mean()), .5, transition["name"])
        graph = build_filter_graph(plan)
        self.assertNotIn("tpad", graph)
        self.assertNotIn("loop=", graph)

    def test_cut_then_phonk_effect_preserves_timeline(self):
        plan = self.plan(["cut", "slideleft", "fadeblack"])
        report = render_plan(plan, self.root / "mixed.mp4", cpu=True)
        self.assertAlmostEqual(report["duration"], plan["duration"], places=2)
        frames = self.frames(report["output"], .2, .4)
        self.assertGreater(float(np.abs(np.diff(frames, axis=0)).mean()), .5)

    def test_two_second_overlap_never_pads_source(self):
        plan = self.plan(["psychedelic_prism"])
        plan["clips"][0]["duration"] = 3.0
        plan["clips"][1]["duration"] = 3.0
        plan["clips"][1]["timeline_start"] = 1.0
        plan["transitions"][0].update(at=1.0, duration=2.0)
        plan["duration"] = 4.0
        report = render_plan(plan, self.root / "two-seconds.mp4", cpu=True)
        self.assertAlmostEqual(report["duration"], 4.0, places=2)
        frames = self.frames(report["output"], 1.2, 1.5)
        self.assertGreater(float(np.abs(np.diff(frames, axis=0)).mean()), .5)

    def test_concurrent_renders_share_no_intermediate_files(self):
        plan = self.plan(["slideleft"])
        shared_work = self.root / "shared-work"
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            tasks = [pool.submit(render_plan, plan, self.root / f"parallel-{i}.mp4",
                                 shared_work, cpu=True) for i in range(2)]
            reports = [task.result() for task in tasks]
        self.assertNotEqual(reports[0]["work_dir"], reports[1]["work_dir"])
        for report in reports:
            self.assertAlmostEqual(report["duration"], plan["duration"], places=2)
            self.assertTrue((Path(report["work_dir"]) / "assemble-command.json").is_file())

    def test_source_overrun_and_short_music_fail(self):
        plan = self.plan(["slideleft"])
        plan["clips"][0]["start"] = 5.5
        with self.assertRaisesRegex(RenderError, "exceeds source"):
            render_plan(plan, self.root / "must-not-render.mp4", cpu=True)
        plan = self.plan(["slideleft"])
        plan["music"]["start"] = 11.0
        with self.assertRaisesRegex(RenderError, "Music is shorter"):
            render_plan(plan, self.root / "must-not-render.mp4", cpu=True)

    def test_rejects_nonfinite_invalid_overlap_and_unknown_effect(self):
        plan = self.plan(["slideleft"])
        for key, value in (("fps", float("nan")), ("duration", float("inf"))):
            invalid = copy.deepcopy(plan)
            invalid[key] = value
            with self.assertRaises(RenderError):
                validate_plan(invalid)
        plan["transitions"][0]["at"] += .2
        with self.assertRaisesRegex(RenderError, "timeline"):
            validate_plan(plan)
        plan = self.plan(["nonexistent"])
        with self.assertRaisesRegex(RenderError, "Unsupported"):
            validate_plan(plan)


class GPUProbeTests(unittest.TestCase):
    def test_gpu_indices_are_independently_tested(self):
        calls = []

        def fake_run(args, **kwargs):
            calls.append(args)
            return subprocess.CompletedProcess(args, 0, "0\n1\n" if args[0] == "nvidia-smi" else "", "")

        with patch("karton_phonk.render.shutil.which", return_value="/mock/bin"), \
                patch("karton_phonk.render._run", side_effect=fake_run):
            report = detect_gpus([0, 1])
        self.assertEqual(report["usable"], [0, 1])
        self.assertEqual([args[args.index("-gpu") + 1] for args in calls[1:]], ["0", "1"])

    def test_cpu_mode_never_claims_gpu(self):
        report = detect_gpus([0, 1], cpu=True)
        self.assertEqual(report["usable"], [])


if __name__ == "__main__":
    unittest.main()
