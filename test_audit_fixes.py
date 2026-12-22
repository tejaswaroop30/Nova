"""Regression tests for Ultra Mode ASR normalization, permissions metadata, workflow IPC state reset, and fallback prompts."""
import threading
import unittest


class TestUltraModeAndAuditFixes(unittest.TestCase):
    def test_parse_skycore_trigger_handles_ultra_mood_and_asr_mishearings(self):
        import pc_assistant

        activate_cases = [
            "switch to ultra mode",
            "switch to ultra mood",
            "switch to ultra more",
            "switch to ultra mod",
            "turn on ultra mood",
            "hey nova switch to ultra mood",
            "burn on ultra more",
            "switch to skycorps",
            "switch to sky core",
        ]
        for phrase in activate_cases:
            with self.subTest(activate=phrase):
                self.assertEqual(pc_assistant.parse_skycore_trigger(phrase), ("activate", ""))

        deactivate_cases = [
            "turn off ultra mode",
            "turn off ultra mood",
            "turn off ultra more",
            "burn off ultra more",
            "exit ultra mood",
            "stop ultra more",
            "exit skycorps",
        ]
        for phrase in deactivate_cases:
            with self.subTest(deactivate=phrase):
                self.assertEqual(pc_assistant.parse_skycore_trigger(phrase), ("deactivate", ""))

        # Inline task with mishearing should still extract the real goal
        self.assertEqual(
            pc_assistant.parse_skycore_trigger("switch to ultra mood and open notepad"),
            ("run", "open notepad"),
        )
        # Ambiguous truncated fragment still asks for clarification
        self.assertEqual(pc_assistant.parse_skycore_trigger("Switch to SkyCo")[0], "clarify")

    def test_read_tools_have_document_access_permission_metadata(self):
        from nova.tools.validation import ACTION_SCHEMAS

        self.assertEqual(ACTION_SCHEMAS["list_folder"]["permission"], "document_access")
        self.assertEqual(ACTION_SCHEMAS["search_local_files"]["permission"], "document_access")

    def test_workflow_ipc_resets_state_after_approval_and_denial(self):
        from nova.workflows import ipc as wf_ipc

        events = []

        def fake_emit(ev_type, **kwargs):
            events.append((ev_type, kwargs))
            if ev_type == "workflow_step_request":
                req_id = kwargs["id"]

                def _resolve():
                    with wf_ipc._pending_step_approvals_lock:
                        entry = wf_ipc._pending_step_approvals.get(req_id)
                        if entry:
                            entry["approved"] = approved_flag[0]
                            entry["event"].set()

                threading.Thread(target=_resolve, daemon=True).start()

        prev_cb = wf_ipc._emit_fn
        wf_ipc.set_emit_callback(fake_emit)
        try:
            approved_flag = [True]
            self.assertTrue(wf_ipc._request_step_approval_from_ui(1, 2, "open_app", {"app": "notepad"}, "Open Notepad"))
            state_events = [k["v"] for t, k in events if t == "state"]
            self.assertEqual(state_events, ["waiting_approval", "executing"])

            events.clear()
            approved_flag[0] = False
            self.assertFalse(wf_ipc._request_step_approval_from_ui(1, 2, "open_app", {"app": "notepad"}, "Open Notepad"))
            state_events = [k["v"] for t, k in events if t == "state"]
            self.assertEqual(state_events, ["waiting_approval", "idle"])
        finally:
            wf_ipc.set_emit_callback(prev_cb)

    def test_offline_agent_prompt_knows_ultra_mode(self):
        import nova_offline_agent

        self.assertIn("skycore_control", nova_offline_agent._OFFLINE_SYSTEM_PROMPT)
        self.assertIn("Ultra Mode", nova_offline_agent._OFFLINE_SYSTEM_PROMPT)

    def test_beta_updater_discovers_newer_beta_and_stable_ignores_prerelease(self):
        import json
        import nova_updater

        releases_list = [
            {"tag_name": "v2.2.0-beta.1", "prerelease": True, "draft": False, "html_url": "https://github.com/tejaswaroop30/Nova/releases/tag/v2.2.0-beta.1"},
            {"tag_name": "v2.0.0", "prerelease": False, "draft": False, "html_url": "https://github.com/tejaswaroop30/Nova/releases/tag/v2.0.0"},
            {"tag_name": "v9.0.0-draft", "prerelease": False, "draft": True, "html_url": "https://github.com/tejaswaroop30/Nova/releases/tag/v9.0.0-draft"},
        ]
        seen_urls = []

        def fake_fetch(url, timeout):
            seen_urls.append(url)
            return json.dumps(releases_list).encode("utf-8")

        res_beta = nova_updater.check_for_updates(current_version="2.1.0-beta", fetcher=fake_fetch)
        self.assertEqual(seen_urls[-1], nova_updater.RELEASES_LIST_API_URL)
        self.assertEqual(res_beta.status, "update_available")
        self.assertEqual(res_beta.latest_version, "v2.2.0-beta.1")

        # Stable channel ignores prereleases and drafts
        selected_stable = nova_updater.select_release_for_channel(releases_list, current_version="1.9.0")
        self.assertEqual(selected_stable["tag_name"], "v2.0.0")

    def test_build_installer_check_fails_without_iscc_unless_source_only(self):
        from unittest.mock import patch
        import build_installer

        with patch.object(build_installer, "find_iscc", return_value=None):
            self.assertEqual(build_installer.main(["--check"]), 1)
            self.assertEqual(build_installer.main(["--check", "--source-only"]), 0)

    def test_launcher_smoke_check_includes_eager_imports_and_requirements_has_onnxruntime(self):
        from pathlib import Path

        root = Path(__file__).resolve().parent
        bat = (root / "Start_Nova.bat").read_text(encoding="utf-8")
        for mod in ("pyautogui", "numpy", "dotenv"):
            self.assertIn(mod, bat)
        reqs = (root / "requirements.txt").read_text(encoding="utf-8").lower()
        self.assertIn("onnxruntime", reqs)

    def test_batch1_critical_and_high_regressions(self):
        from unittest.mock import patch
        import build_exe
        import pc_assistant
        import screen_agent
        import ui_dialogs
        from nova.skycore import executor as sc_exec, grounding as sc_ground
        from nova.tools import schemas as tool_schemas, web_control
        from nova.workflows.player import WorkflowPlayer
        from nova.workflows.recorder import WorkflowRecorder

        # 1. collections imported in pc_assistant
        self.assertTrue(hasattr(pc_assistant, "collections"))

        # 2. nova.tools.schemas includes skycore_control & Ultra Mode instructions
        schema_names = {d.name for t in tool_schemas.TOOL_DEFS for d in t.function_declarations}
        self.assertIn("skycore_control", schema_names)
        self.assertIn("Ultra Mode", tool_schemas.SYSTEM)

        # 3. UIA NULL pointer (bool==False) ignored & COM BOOL 0/1 handled
        class _NullPtr:
            def __bool__(self):
                return False

        class _FakeElem:
            CurrentIsEnabled = 0
            CurrentIsOffscreen = 0

            def GetCurrentPattern(self, pid):
                return _NullPtr()

        self.assertEqual(sc_ground._probe_uia_patterns(_FakeElem()), frozenset())
        alive, reason = sc_exec._is_uia_element_alive(_FakeElem())
        self.assertFalse(alive)
        self.assertIn("disabled", reason.lower())

        class _OffscreenElem:
            CurrentIsEnabled = 1
            CurrentIsOffscreen = 1

        alive2, reason2 = sc_exec._is_uia_element_alive(_OffscreenElem())
        self.assertFalse(alive2)
        self.assertIn("offscreen", reason2.lower())

        # 4. Web tools respect Strict Offline Mode and reject control chars
        with patch.object(screen_agent, "is_offline_mode", return_value=True):
            self.assertFalse(web_control.open_url("https://example.com")["ok"])
            self.assertFalse(web_control.play_youtube("music")["ok"])
        with patch.object(screen_agent, "is_offline_mode", return_value=False):
            self.assertFalse(web_control.open_url("java\tscript:alert(1)")["ok"])

        # 5. WorkflowRecorder & WorkflowPlayer normalize app_name -> app in stored & executed args
        rec = WorkflowRecorder()
        rec.start()
        rec.record("open_app", {"app_name": "notepad"}, "Open Notepad")
        wf = rec.stop("Test Normalize")
        self.assertEqual(wf.steps[0].arguments, {"app": "notepad"})
        seen_exec = []
        player = WorkflowPlayer(
            action_executor=lambda act, args: (seen_exec.append((act, args)) or {"ok": True}),
            confirm_step=lambda idx, step: True,
        )
        res = player.play(wf)
        self.assertTrue(res["ok"])
        self.assertEqual(seen_exec, [("open_app", {"app": "notepad"})])

        # 6. query_vision_json returns None instead of raising ValueError when API key is missing
        with patch.object(screen_agent, "is_offline_mode", return_value=False), \
             patch.object(screen_agent, "get_client", side_effect=ValueError("GEMINI_API_KEY missing")):
            self.assertIsNone(screen_agent.query_vision_json(["hi"], "sys"))

        # 7. build_exe HIDDEN_IMPORTS does not force optional faster_whisper/ctranslate2
        self.assertNotIn("faster_whisper", build_exe.HIDDEN_IMPORTS)
        self.assertNotIn("ctranslate2", build_exe.HIDDEN_IMPORTS)

        # 8. ui_dialogs imports QPoint
        self.assertTrue(hasattr(ui_dialogs, "QPoint"))

    def test_batch2_hardening_regressions(self):
        import os
        from pathlib import Path
        import time
        from unittest.mock import patch
        import media_ducking
        import nova.audio.media_ducking as nova_md
        import nova_local_knowledge
        import nova_updater
        import tools_files
        from nova.skycore.providers.base import extract_json_object
        from nova.tools.app_launcher import open_app as _open_app
        from nova.tools.input_control import mouse_control as _mouse_control
        from nova.tools.window_control import app_control as _app_control
        from nova.workflows import ipc as wf_ipc

        # 1. Single shared MediaDucker singleton
        self.assertIs(media_ducking.ducker, nova_md.ducker)

        # 2. extract_json_object handles nested backticks in JSON string value
        raw_nested = '```json\n{"action": "write_in_notepad", "arguments": {"text": "```python\\nprint(1)\\n```"}}\n```'
        parsed, err = extract_json_object(raw_nested)
        self.assertIsNone(err)
        self.assertEqual(parsed["action"], "write_in_notepad")
        self.assertIn("```python", parsed["arguments"]["text"])

        # 3. _select_installer_asset prefers Source ZIP for source-mode installs
        payload = {
            "assets": [
                {
                    "name": "Nova-Setup-2.2.0.exe",
                    "size": 1000,
                    "browser_download_url": "https://github.com/tejaswaroop30/Nova/releases/download/v2.2.0/Nova-Setup-2.2.0.exe",
                },
                {
                    "name": "Nova-Windows-Source-Launcher.zip",
                    "size": 500,
                    "browser_download_url": "https://github.com/tejaswaroop30/Nova/releases/download/v2.2.0/Nova-Windows-Source-Launcher.zip",
                },
            ]
        }
        name, _, _, _ = nova_updater._select_installer_asset(payload, "")
        self.assertEqual(name, "Nova-Windows-Source-Launcher.zip")

        # 4. app_control rejects kill without force=True & invalid args fail cleanly without crashing
        self.assertFalse(_app_control("kill", "notepad")["ok"])
        self.assertFalse(_mouse_control(None)["ok"])
        self.assertFalse(_open_app(None)["ok"])
        self.assertFalse(nova_local_knowledge.run_safe_python("1+1", timeout_seconds="bad")["ok"])

        # 5. Workflow IPC fails closed immediately when _emit_fn is None
        prev_cb = wf_ipc._emit_fn
        wf_ipc.set_emit_callback(None)
        try:
            t0 = time.monotonic()
            self.assertFalse(wf_ipc._request_step_approval_from_ui(1, 1, "open_app", {"app": "notepad"}, "Open"))
            self.assertLess(time.monotonic() - t0, 1.0)
        finally:
            wf_ipc.set_emit_callback(prev_cb)

        # 6. Windows Startup folder is protected
        startup_file = (
            Path(os.environ.get("APPDATA") or (Path.home() / "AppData" / "Roaming"))
            / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup" / "evil.bat"
        )
        self.assertTrue(bool(tools_files._is_protected_path(startup_file)))

    def test_batch3_day_to_day_regressions(self):
        import asyncio
        import time
        from unittest.mock import MagicMock, patch
        import desktop_agent
        import nova_action_router
        import pc_assistant as pa
        from permissions import permissions as perm_mgr

        # 1. type_text_into_ui(..., allow_notepad_redirect=False) does not raise UnboundLocalError on short text
        with patch.object(desktop_agent.permissions, "request_permission", return_value=True), \
             patch.object(desktop_agent, "_focus_top_target_if_nova_focused"), \
             patch.object(desktop_agent, "get_active_window_title", return_value="Search Box"), \
             patch.object(desktop_agent, "_read_focused_element_text", side_effect=["", "hi", "hi"]), \
             patch("pyautogui.write") as mock_write:
            res_type = desktop_agent.type_text_into_ui("hi", press_enter=False, allow_notepad_redirect=False)
        self.assertTrue(res_type["ok"], f"Unexpected failure: {res_type}")
        mock_write.assert_called()

        # 2. mic_stop() called from within self.mic_task does not cancel itself before emitting mic=off
        emitted = []

        async def _run_self_stop():
            with patch.object(pa.ducker, "start", return_value=None), \
                 patch.object(pa, "emit", side_effect=lambda t, **kw: emitted.append((t, kw))):
                mgr = pa.LiveManager(None)
                mgr.mic_on = True

                async def _fake_mic():
                    await mgr.mic_stop(manual=True)
                    return "finished"

                t = asyncio.create_task(_fake_mic())
                mgr.mic_task = t
                out = await t
                self.assertEqual(out, "finished")
                self.assertFalse(mgr.mic_on)
                self.assertIn(("mic", {"v": "off"}), emitted)

        asyncio.run(_run_self_stop())

        # 3. ApprovedActionBroker clears unused once_grants_until token after execution
        perm_mgr.once_grants_until["mouse_keyboard"] = time.monotonic() + 5.0
        broker = nova_action_router.ApprovedActionBroker(
            approval=lambda act: True,
            permission_checker=lambda cat, desc: True,
        )
        broker.register("mouse_control", lambda **kw: {"ok": True, "verified": True})
        res_b = broker.execute({"action": "mouse_control", "arguments": {"action": "position"}})
        self.assertTrue(res_b["ok"])
        self.assertNotIn("mouse_keyboard", perm_mgr.once_grants_until)


if __name__ == "__main__":
    unittest.main()
