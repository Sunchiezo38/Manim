import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image

from karton_phonk.codex_bridge import (
    MOMENT_FIELDS, REVIEW_SCHEMA, ReviewError, _codex_command,
    prepare_review, run_review, validate_review, load_review, _launch_prepared_interactive,
)


class ReviewTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.image = self.root / "кадр & test.jpg"
        Image.new("RGB", (80, 144), "#4380c0").save(self.image)
        self.manifest = {"assets": [{
            "id": "v001", "path": str(self.root / "video & source.mp4"), "duration": 20,
            "width": 1080, "height": 1920, "fps": 30,
            "samples": [{"time": float(i), "image": str(self.image), "motion": i / 20,
                         "brightness": 0.4} for i in range(20)],
        }]}
        self.moment = {"asset_id": "v001", "start": 1.0, "end": 5.0, "score": 0.8,
                       "energy": 0.6, "label": "Движение", "reason": "Видимое движение; звук неизвестен.",
                       "focus_x": 0.5, "focus_y": 0.5}

    def tearDown(self):
        self.temp.cleanup()

    def test_prepare_contact_sheets_and_fresh_paths(self):
        a = prepare_review(self.manifest, self.root)
        b = prepare_review(self.manifest, self.root)
        self.assertNotEqual(a["output_path"], b["output_path"])
        self.assertFalse(Path(a["output_path"]).exists())
        self.assertEqual(len(a["sheets"]), 2)
        self.assertEqual(a["sheets"][0]["sample_times"], list(map(float, range(12))))
        self.assertEqual(a["sheets"][1]["window_end"], 19.0)
        with Image.open(a["sheets"][0]["image"]) as sheet:
            self.assertEqual(sheet.size, (768, 778))
        prompt = Path(a["prompt_path"]).read_text(encoding="utf-8")
        self.assertIn("а не полный просмотр видео", prompt)
        self.assertIn("диалог неизвестен", prompt)
        self.assertIn("Не пиши код", prompt)
        self.assertEqual(json.loads(Path(a["schema_path"]).read_text())["additionalProperties"], False)

    def test_validate_rejects_nan_wrong_asset_and_unseen_time(self):
        for key, value in (("score", float("nan")), ("asset_id", "fake"), ("end", 22),
                           ("start", -1), ("energy", True), ("focus_x", 1.2)):
            with self.subTest(key=key):
                with self.assertRaises(ReviewError):
                    validate_review({"version": 1, "moments": [{**self.moment, key: value}]}, self.manifest)
        with self.assertRaisesRegex(ReviewError, "observed"):
            validate_review({"version": 1, "moments": [self.moment]}, self.manifest,
                            [{"asset_id": "v001", "window_start": 6, "window_end": 10}])
        with self.assertRaises(ReviewError):
            validate_review({"version": True, "moments": []}, self.manifest)
        with self.assertRaises(ReviewError):
            validate_review({"version": 1, "moments": [{**self.moment, "extra": 2}]}, self.manifest)
        validate_review({"version": 1, "moments": [self.moment]}, self.manifest)

    def test_cli_uses_images_schema_saved_chatgpt_login_and_exact_model(self):
        calls = []

        def fake_run(args, **kwargs):
            calls.append((args, kwargs))
            if args[-2:] == ["login", "status"]:
                return subprocess.CompletedProcess(args, 0, "", "Logged in using ChatGPT")
            output = Path(args[args.index("--output-last-message") + 1])
            output.write_text(json.dumps({"version": 1, "moments": [self.moment]}), encoding="utf-8")
            return subprocess.CompletedProcess(args, 0, "analysis complete", "")

        with patch("karton_phonk.codex_bridge._codex_command", return_value=["codex.exe"]), \
                patch("karton_phonk.codex_bridge.subprocess.run", side_effect=fake_run), \
                patch.dict(os.environ, {"OPENAI_API_KEY": "not-allowed", "CODEX_API_KEY": "not-allowed"}):
            result = run_review(self.manifest, self.root)
        self.assertEqual(result["model"], "gpt-6-astra")
        self.assertEqual(result["analysis_scope"], "sampled_frames_only")
        self.assertEqual(len(result["moments"]), 1)
        args, kwargs = calls[1]
        self.assertEqual(args[args.index("--model") + 1], "gpt-6-astra")
        self.assertIn('model_reasoning_effort="high"', args)
        self.assertEqual(args.count("--image"), 2)
        self.assertEqual(args[args.index("--sandbox") + 1], "read-only")
        self.assertIn("--output-schema", args)
        self.assertEqual(args[-1], "-")
        for _, opts in calls:
            self.assertFalse(opts["shell"])
            self.assertNotIn("OPENAI_API_KEY", opts["env"])
            self.assertNotIn("CODEX_API_KEY", opts["env"])

    def test_cli_rejects_api_auth_and_missing_output(self):
        with patch("karton_phonk.codex_bridge._codex_command", return_value=["codex"]), \
                patch("karton_phonk.codex_bridge.subprocess.run", return_value=subprocess.CompletedProcess([], 0, "Logged in using an API key", "")):
            with self.assertRaisesRegex(ReviewError, "ChatGPT"):
                run_review(self.manifest, self.root)

        def no_output(args, **kwargs):
            text = "Logged in using ChatGPT" if args[-2:] == ["login", "status"] else ""
            return subprocess.CompletedProcess(args, 0, text, "")

        with patch("karton_phonk.codex_bridge._codex_command", return_value=["codex"]), \
                patch("karton_phonk.codex_bridge.subprocess.run", side_effect=no_output):
            with self.assertRaisesRegex(ReviewError, "no JSON output"):
                run_review(self.manifest, self.root)

    def test_cli_rejects_invalid_json_and_model_invented_interval(self):
        for payload, message in (("{broken", "invalid JSON"),
                                 (json.dumps({"version": 1, "moments": [{**self.moment, "end": 15.0}]}), "observed")):
            with self.subTest(payload=payload):
                def fake_run(args, **kwargs):
                    if args[-2:] == ["login", "status"]:
                        return subprocess.CompletedProcess(args, 0, "Logged in using ChatGPT", "")
                    output = Path(args[args.index("--output-last-message") + 1])
                    output.write_text(payload, encoding="utf-8")
                    return subprocess.CompletedProcess(args, 0, "", "")
                with patch("karton_phonk.codex_bridge._codex_command", return_value=["codex.exe"]), \
                        patch("karton_phonk.codex_bridge.subprocess.run", side_effect=fake_run):
                    # batch_size=1 restricts the first batch to its observed 0..11s window.
                    with self.assertRaisesRegex(ReviewError, message):
                        run_review(self.manifest, self.root, batch_size=1)

    def test_shell_shim_never_executes_cmd_exe(self):
        shim = self.root / "codex.cmd"
        shim.write_text("@echo unsafe shell shim", encoding="utf-8")
        script = self.root / "node_modules" / "@openai" / "codex" / "bin" / "codex.js"
        script.parent.mkdir(parents=True)
        script.write_text("// standard package entrypoint", encoding="utf-8")
        with patch("karton_phonk.codex_bridge.shutil.which", side_effect=lambda name: str(shim) if name == "codex" else "node.exe"):
            self.assertEqual(_codex_command(), ["node.exe", str(script)])
        script.unlink()
        with patch("karton_phonk.codex_bridge.shutil.which", side_effect=lambda name: str(shim) if name == "codex" else "node.exe"):
            with self.assertRaisesRegex(ReviewError, "safe Node entrypoint"):
                _codex_command()

    def test_refined_sheets_never_bridge_candidate_gaps(self):
        asset = self.manifest["assets"][0]
        asset["review_intervals"] = [{"start": 0, "end": 4}, {"start": 15, "end": 19}]
        prep = prepare_review(self.manifest, self.root)
        self.assertEqual(len(prep["sheets"]), 2)
        self.assertEqual([(s["window_start"], s["window_end"]) for s in prep["sheets"]], [(0, 4), (15, 19)])
        bridging = {**self.moment, "start": 2, "end": 17}
        with self.assertRaisesRegex(ReviewError, "unobserved candidate"):
            validate_review({"version": 1, "moments": [bridging]}, self.manifest)

    def test_import_provenance_and_explicit_unbound_mode(self):
        raw = {"version": 1, "moments": [self.moment]}
        unbound = load_review(raw, self.manifest)
        self.assertEqual(unbound["mode"], "unbound-manual")
        self.assertEqual(unbound["source_binding"], "unbound")
        self.assertTrue(unbound["warnings"])
        self.manifest["assets"][0]["sha256"] = "a" * 64
        prep = prepare_review(self.manifest, self.root)
        bound = load_review(raw, self.manifest, sidecar=prep)
        self.assertEqual(bound["source_binding"], "sha256-verified")
        self.assertEqual(bound["mode"], "manual-import")
        saved = {**raw, "mode": "codex", "source_fingerprints": {"v001": "a" * 64}}
        self.assertEqual(load_review(saved, self.manifest)["mode"], "codex")
        self.manifest["assets"][0]["sha256"] = "b" * 64
        with self.assertRaisesRegex(ReviewError, "fingerprint mismatch"):
            load_review(saved, self.manifest)
        with self.assertRaisesRegex(ReviewError, "heuristic-preview opt-in"):
            load_review({**raw, "mode": "heuristic-preview"}, self.manifest)
        self.assertEqual(load_review({**raw, "mode": "heuristic-preview"}, self.manifest, allow_heuristic=True)["mode"], "heuristic-preview")

    def test_interactive_helper_attaches_images_without_shell(self):
        prep = prepare_review(self.manifest, self.root)
        calls = []
        def fake_run(args, **kwargs):
            calls.append((args, kwargs))
            return subprocess.CompletedProcess(args, 0, "Logged in using ChatGPT", "")
        with patch("karton_phonk.codex_bridge._codex_command", return_value=["codex.exe"]), \
                patch("karton_phonk.codex_bridge.subprocess.run", side_effect=fake_run):
            _launch_prepared_interactive(Path(prep["metadata_path"]))
        command, options = calls[1]
        self.assertEqual(command.count("--image"), 2)
        self.assertIn("gpt-6-astra", command)
        self.assertFalse(options["shell"])
        self.assertNotIn("capture_output", options)
        self.assertTrue(Path(prep["launcher_path"]).is_file())

    def test_schema_has_all_required_moment_fields(self):
        fields = REVIEW_SCHEMA["properties"]["moments"]["items"]
        self.assertEqual(set(fields["required"]), set(MOMENT_FIELDS))
        self.assertFalse(fields["additionalProperties"])


if __name__ == "__main__":
    unittest.main()
