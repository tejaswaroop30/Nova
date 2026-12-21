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


if __name__ == "__main__":
    unittest.main()
