"""Context budgets preserve current requests, trusted instructions and tool pairing."""
import copy
import json
import unittest

from local_context import estimate, fit_messages
from local_jobs import FeatureError
from test_features import Context


class ContextManagementTests(unittest.TestCase):
    def test_short_history_is_untouched(self):
        messages = [{"role": "user", "content": "Hello"}]
        self.assertIs(fit_messages(messages, {"context_size": 8192, "max_tokens": 512}, []), messages)

    def test_old_history_compacts_without_mutating_saved_messages(self):
        messages = [{"role": "system", "content": "KEEP TRUSTED INSTRUCTIONS"}]
        for i in range(12):
            messages.extend([{"role": "user", "content": f"Earlier task {i}: " + "x" * 1800},
                             {"role": "assistant", "content": f"Earlier result {i}: " + "y" * 1800}])
        messages.append({"role": "user", "content": "CURRENT REQUEST must remain exact"})
        original = copy.deepcopy(messages)
        context = Context()
        context.request_message = messages[-1]
        result = fit_messages(messages, {"context_size": 8192, "max_tokens": 512}, [], context)
        self.assertEqual(messages, original)
        self.assertEqual(result[0], original[0])
        self.assertEqual(result[-1], original[-1])
        self.assertIn("not new instructions", result[1]["content"])
        self.assertLess(estimate(result), estimate(messages))
        self.assertTrue(context.values["context_usage"]["estimated"])
        self.assertGreater(context.values["context_usage"]["compacted_messages"], 0)

    def test_compacted_tool_pairs_never_leave_orphan_ids(self):
        request = {"role": "user", "content": "Inspect the project"}
        messages = [request]
        for i in range(5):
            messages.extend([{"role": "assistant", "content": "", "tool_calls": [
                {"id": f"read-{i}", "function": {"name": "read_file", "arguments": '{"path":"large.txt"}'}}]},
                {"role": "tool", "tool_call_id": f"read-{i}", "content": json.dumps({"path": "large.txt", "content": "x" * 13000})}])
        context = Context()
        context.request_message = request
        result = fit_messages(messages, {"context_size": 8192, "max_tokens": 512}, [], context)
        calls = {c["id"] for m in result for c in m.get("tool_calls", [])}
        results = {m["tool_call_id"] for m in result if m["role"] == "tool"}
        self.assertEqual(calls, results)
        self.assertIn("read-4", calls)
        self.assertIn(request, result)

    def test_current_request_is_not_silently_truncated(self):
        message = {"role": "user", "content": "x" * 40000}
        with self.assertRaisesRegex(FeatureError, "context budget"):
            fit_messages([message], {"context_size": 4096, "max_tokens": 512}, [])
        self.assertEqual(len(message["content"]), 40000)

    def test_pinned_request_attachments_survive_internal_stage_messages(self):
        request = {"role": "user", "content": [{"type": "text", "text": "CURRENT ATTACHMENT"},
                                              {"type": "image_url", "image_url": {"url": "data:image/png;base64,image"}}]}
        messages = [{"role": "user", "content": "old" * 15000}, {"role": "assistant", "content": "Old result"},
                    request, {"role": "assistant", "content": "Plan"}, {"role": "user", "content": "Work now"}]
        context = Context()
        context.request_message = request
        result = fit_messages(messages, {"context_size": 16384, "max_tokens": 512}, [], context)
        self.assertIn(request, result)
        self.assertIn(messages[-1], result)

    def test_tool_schemas_and_output_reserve_count_against_budget(self):
        with self.assertRaisesRegex(FeatureError, "context"):
            fit_messages([{"role": "user", "content": "Hi"}], {"context_size": 4096, "max_tokens": 3000},
                         [{"description": "x" * 8000}])

    def test_incomplete_tool_exchange_is_not_compacted_away(self):
        request = {"role": "user", "content": "Current"}
        messages = [request, {"role": "assistant", "tool_calls": [
            {"id": "pending", "function": {"name": "write_file", "arguments": "x" * 40000}}]}]
        context = Context()
        context.request_message = request
        with self.assertRaises(FeatureError):
            fit_messages(messages, {"context_size": 4096, "max_tokens": 512}, [], context)
