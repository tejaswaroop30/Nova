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


if __name__ == "__main__":
    unittest.main()
