"""Regression tests for Batch A: Windows OS UIA Map & Fast-Clicking Audit Fixes."""
from __future__ import annotations

import os
import sys
import unittest
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from nova.desktop.click.coordinate import get_virtual_screen_bounds, image_pixels_to_screen_coords
from nova.skycore.engine import SkyAction, SkyCoreEngine
from nova.skycore.executor import _resolve_interaction_pattern
from nova.skycore.grounding import BoundingRect, GroundedTarget, GroundingSource, HybridGroundingEngine
from nova.skycore.reflex import match_skycore_reflex


class TestBatchAUIAAndFastClickFixes(unittest.TestCase):
    def test_1_planner_1024px_click_mouse_scales_to_physical_screen_coords(self):
        """Fix #1 & #16: Vision click_mouse(x, y) on 1024x576 image maps to 1920x1080 + monitor origin."""
        executed = []

        class _Gate:
            def __init__(self):
                self.permissions = MagicMock()
                self.permissions.request_permission.return_value = True

            def classify_high_risk(self, act):
                return None

            def validate_and_execute(self, act, abort_event=None):
                executed.append((dict(act.arguments), act.synthetic_target))
                return {"ok": True, "verified": True, "message": "clicked"}

        def _observer(step_idx):
            return {
                "observation_id": "obs_1",
                "planner_payload": {
                    "screen_meta": {
                        "image_width": 1024,
                        "image_height": 576,
                        "screen_width": 1920,
                        "screen_height": 1080,
                        "origin_x": -1920,
                        "origin_y": 0,
                    }
                },
            }

        def _planner(goal, step_idx, hist, steering, obs):
            if step_idx == 1:
                return SkyAction(action="click_mouse", arguments={"x": 512, "y": 288})
            return None

        eng = SkyCoreEngine(safety_gate=_Gate())
        eng.run_task("click center", _planner, observer=_observer)
        self.assertEqual(len(executed), 1)
        args, synth_target = executed[0]
        # 512/1024 * 1920 + (-1920) = -960; 288/576 * 1080 + 0 = 540
        self.assertAlmostEqual(args["x"], -960, delta=2)
        self.assertAlmostEqual(args["y"], 540, delta=2)
        self.assertEqual(synth_target, (args["x"], args["y"]))

    def test_2_uia_first_excludes_titlebar_chrome_from_content_count(self):
        """Fix #4: 3 window-chrome buttons (Minimize/Maximize/Close) must NOT skip screenshot."""
        cap_calls = []

        def _fake_cap(**kw):
            cap_calls.append(kw)
            return {
                "bytes": b"",
                "screen_width": 1920,
                "screen_height": 1080,
                "origin_x": 0,
                "origin_y": 0,
                "active_window": "Chrome",
            }

        def _chrome_only_uia(hwnd, meta, max_targets):
            return [
                {"name": "Minimize", "control_type": "Button", "rect": BoundingRect(1780, 0, 1820, 30), "hwnd": 101},
                {"name": "Maximize", "control_type": "Button", "rect": BoundingRect(1820, 0, 1860, 30), "hwnd": 101},
                {"name": "Close", "control_type": "Button", "rect": BoundingRect(1860, 0, 1920, 30), "hwnd": 101},
            ]

        g = HybridGroundingEngine(
            capture_fn=_fake_cap,
            uia_discover_fn=_chrome_only_uia,
            active_hwnd_fn=lambda: 101,
            is_window_hung_fn=lambda h: False,
            uia_first=True,
            min_uia_targets=3,
        )
        obs = g.observe(prefer_uia_only=True)
        self.assertFalse(obs.screen_meta.get("uia_only"))
        self.assertEqual(len(cap_calls), 1)
        self.assertEqual(cap_calls[0].get("target_hwnd"), 101)

    def test_3_click_interaction_falls_back_across_checkbox_tab_and_legacy_patterns(self):
        """Fix #6: generic 'click' works on LegacyIAccessible, CheckBox, TabItem, and ComboBox."""
        self.assertEqual(_resolve_interaction_pattern("click", frozenset({"LegacyIAccessiblePattern"})), "LegacyIAccessiblePattern")
        self.assertEqual(_resolve_interaction_pattern("click", frozenset({"TogglePattern"})), "TogglePattern")
        self.assertEqual(_resolve_interaction_pattern("click", frozenset({"SelectionItemPattern"})), "SelectionItemPattern")
        self.assertEqual(_resolve_interaction_pattern("click", frozenset({"ExpandCollapsePattern"})), "ExpandCollapsePattern")
        self.assertEqual(_resolve_interaction_pattern("click", frozenset({"InvokePattern", "TogglePattern"})), "InvokePattern")

    def test_4_prompt_summary_includes_screen_bounds_and_automation_id(self):
        """Fix #12: to_prompt_summary disambiguates colliding names via automation_id & includes bounds."""
        from nova.skycore.grounding import GroundedObservation

        obs = GroundedObservation(
            observation_id="obs_test",
            timestamp="2026-12-21T00:00:00Z",
            monotonic_ts=1.0,
            hwnd=1,
            window_title="Inbox",
            annotated_image_bytes=b"",
            screen_fingerprint="fp_test",
            screen_meta={"screen_width": 1920, "screen_height": 1080, "origin_x": 0, "origin_y": 0},
            targets=(
                GroundedTarget(
                    target_id="t1",
                    marker_id=1,
                    observation_id="obs_test",
                    name="Delete",
                    control_type="Button",
                    rect=BoundingRect(100, 200, 160, 230),
                    source=GroundingSource.UIA,
                    automation_id="row_1_delete_btn",
                    patterns=frozenset({"InvokePattern"}),
                ),
            ),
        )
        summary = obs.to_prompt_summary()
        self.assertIn("Screen: 1920x1080", summary)
        self.assertIn("[aid=row_1_delete_btn]", summary)

    def test_5_reflex_google_meet_and_virtual_bounds(self):
        """Fix #13 & #3: 'open google meet' opens meet.google.com and virtual bounds returns valid rect."""
        act = match_skycore_reflex("open google meet")
        self.assertIsNotNone(act)
        self.assertEqual(act.action, "open_url")
        self.assertEqual(act.arguments.get("url"), "https://meet.google.com")

        vx, vy, vw, vh = get_virtual_screen_bounds()
        self.assertGreater(vw, 0)
        self.assertGreater(vh, 0)

    def test_6_batch_b_self_window_exclusion_updater_and_input_reset(self):
        """Batch B: _is_nova_own_window ignores VS Code/GitHub Nova tabs, updater accepts Nova-Setup, click resets move ts."""
        from desktop_agent import _is_nova_own_window
        from nova_updater import _INSTALLER_NAME_RE, _SOURCE_ZIP_NAME_RE

        # User windows containing 'Nova' must NOT be treated as Nova's own window
        self.assertFalse(_is_nova_own_window(0, "tejaswaroop30/nova - google chrome"))
        self.assertFalse(_is_nova_own_window(0, "nova_upgrade - visual studio code"))
        self.assertFalse(_is_nova_own_window(0, "supernova documentary - youtube"))
        # Nova's own exact/anchored window titles ARE recognized
        self.assertTrue(_is_nova_own_window(0, "nova"))
        self.assertTrue(_is_nova_own_window(0, "nova — personal ai"))
        self.assertTrue(_is_nova_own_window(0, "welcome to nova — quick setup"))

        # Updater accepts both Nova-* and legacy GlassNova-* release asset names
        self.assertTrue(_INSTALLER_NAME_RE.match("Nova-Setup-2.2.0.exe"))
        self.assertTrue(_INSTALLER_NAME_RE.match("GlassNova-Setup-2.1.0-beta.exe"))
        self.assertTrue(_SOURCE_ZIP_NAME_RE.match("Nova-Windows-Source-Launcher.zip"))
        self.assertTrue(_SOURCE_ZIP_NAME_RE.match("GlassNova-Windows-Source-Launcher.zip"))

    def test_7_batch_c_ipc_lock_workflow_validation_store_sandbox_and_walkthrough(self):
        """Batch C: shared IPC emit lock, workflow schema/path-traversal guards, sandbox AST, walkthrough & productivity."""
        import tempfile
        from datetime import datetime, timezone
        from pathlib import Path
        import pc_assistant as pa
        from nova.ipc import protocol as ipc_proto
        from nova.workflows.recorder import WorkflowRecorder
        from nova.workflows.store import WorkflowStore
        from nova.walkthroughs.core import walkthrough_from_plan
        from nova_local_knowledge import _validate_safe_python_ast
        from nova_productivity import build_google_calendar_event_url

        # 1) Shared IPC emit lock between pc_assistant and nova.ipc.protocol
        self.assertIs(pa.emit, ipc_proto.emit)
        self.assertIs(pa._EMIT_LOCK, ipc_proto._EMIT_LOCK)

        # 2) WorkflowRecorder rejects dangerous args via validate_proposed_action
        rec = WorkflowRecorder()
        rec.start()
        with self.assertRaises(ValueError):
            rec.record("open_url", {"url": "javascript:alert(1)"}, "bad url")

        # 3) WorkflowStore.delete rejects path traversal IDs
        with tempfile.TemporaryDirectory() as td:
            st = WorkflowStore(Path(td))
            (Path(td) / "good.json").write_text("{}", encoding="utf-8")
            self.assertFalse(st.delete("../good"))
            self.assertTrue((Path(td) / "good.json").exists())

        # 4) Safe Python AST blocks AsyncFunctionDef and tuple BaseException
        self.assertIsNotNone(_validate_safe_python_ast("async def f(): pass"))
        self.assertIsNotNone(_validate_safe_python_ast("try:\n x=1\nexcept (BaseException,):\n pass"))

        # 5) Walkthrough skips empty {} steps and clears paused on next()
        wt = walkthrough_from_plan("Demo", [{}, {"title": "S1", "instruction": "Do 1"}, {"title": "S2", "instruction": "Do 2"}])
        self.assertEqual(len(wt.steps), 2)
        wt.pause()
        self.assertTrue(wt.paused)
        wt.next()
        self.assertFalse(wt.paused)

        # 6) Productivity calendar URL handles naive vs tz-aware datetime without TypeError
        url = build_google_calendar_event_url("Meet", start_dt=datetime(2026, 12, 21, 10, 0), end_dt=datetime(2026, 12, 21, 9, 0, tzinfo=timezone.utc))
        self.assertIn("calendar.google.com", url)

    def test_8_ultra_mode_handoff_clears_buffers_notify_callbacks_and_releases_modals(self):
        """Normal <-> Ultra Mode fixes: deactivate clears voice buffers, notify_voice_fn, and releases pending modals."""
        import asyncio
        import pc_assistant as pa

        with patch.object(pa.ducker, "start", return_value=None):
            mgr = pa.LiveManager(None)
        mgr._offline_partial = "stale partial"
        mgr._offline_utterance_pcm = bytearray(b"\x10\x00" * 500)
        fake_rec = MagicMock()
        mgr._offline_vosk_rec = fake_rec

        pa._skycore_mode_state["skycore_active"] = True
        pa._skycore_mode_state["notify_chat"] = True
        pa._skycore_mode_state["notify_voice_fn"] = lambda _t: None

        with patch.object(pa, "emit"), \
             patch.object(pa, "_release_pending_confirmations_on_abort") as mock_release:
            handled = asyncio.run(mgr._handle_skycore_utterance_async("Exit Ultra Mode", source="ui_toggle", from_voice=False))
            self.assertTrue(handled)
            self.assertFalse(pa._skycore_mode_state["skycore_active"])
            self.assertFalse(pa._skycore_mode_state["notify_chat"])
            self.assertNotIn("notify_voice_fn", pa._skycore_mode_state)
            self.assertEqual(mgr._offline_partial, "")
            self.assertEqual(len(mgr._offline_utterance_pcm), 0)
            fake_rec.Reset.assert_called_once()
            mock_release.assert_called_once()


if __name__ == "__main__":
    unittest.main()
