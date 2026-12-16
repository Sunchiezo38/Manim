from __future__ import annotations

import html
import json
from pathlib import Path


def write_json(path: Path, value) -> None:
    if hasattr(value, "model_dump"):
        value = value.model_dump(mode="json")
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False), encoding="utf-8")


def write_report(job_dir: Path, plan, beat_validation: dict, manifest: dict, fallbacks: list[str]) -> None:
    rows = "".join(f"<tr><td>{i+1}</td><td>{html.escape(c.story_role)}</td><td>{html.escape(c.event_type)}</td>"
                   f"<td>{c.source_start:.2f}–{c.source_end:.2f}</td><td>{c.score:.3f}</td>"
                   f"<td>{html.escape(c.reason)}</td></tr>" for i, c in enumerate(plan.clips))
    body = f"""<!doctype html><meta charset='utf-8'><title>Shorts Engine report</title>
<style>body{{font:15px system-ui;max-width:1100px;margin:40px auto}}table{{border-collapse:collapse}}td,th{{padding:8px;border:1px solid #ccc}}</style>
<h1>Insta360 Shorts Engine report</h1><p>Duration: {plan.duration:.2f}s. Clips: {len(plan.clips)}.</p>
<p>Beat-aligned cuts: {beat_validation['percentage_within_tolerance']:.1f}%.</p>
<p>Active fallbacks: {html.escape(', '.join(fallbacks) or 'none')}.</p>
<table><tr><th>#</th><th>Story role</th><th>Event</th><th>Source time</th><th>Score</th><th>Reason</th></tr>{rows}</table>
<h2>Render validation</h2><pre>{html.escape(json.dumps(manifest['validation'], indent=2))}</pre>"""
    (job_dir / "report.html").write_text(body, encoding="utf-8")
