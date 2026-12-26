import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from service import chat_memory
import requests
from types import SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient

import web_app
from service import chat_service as agent
from service import completion_service as pipeline


CASE = {"caseId": "demo", "functions": [{"id": "F1", "name": "温度采集"}], "relations": []}


def answer(text):
    return SimpleNamespace(content=text, tool_calls=[])


def tool_call(name):
    function = SimpleNamespace(name=name, arguments='{"query":"温度告警"}')
    return SimpleNamespace(content=None, tool_calls=[SimpleNamespace(function=function)])


class ChatTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.mock(chat_memory, "DB_PATH", Path(folder.name) / "test.sqlite3")
        self.client = TestClient(web_app.app)
        self.addCleanup(self.client.close)
        self.mock(web_app, "current_case", CASE)
        self.mock(web_app, "normalized_case", CASE)
        self.mock(web_app, "latest_analysis_result", None)
        self.generate = self.mock(agent, "generate")
        self.save = self.mock(web_app, "save_json")
        self.publish = self.mock(web_app, "publish_result")
        self.publish.return_value = {"enabled": True, "success": True}
        self.retrieve = self.mock(pipeline, "retrieve_top_k_cases")
        self.retrieve.return_value = []
        self.qwen = self.mock(pipeline, "call_qwen")
        self.qwen.return_value = '{"missingFunctions":[],"missingRelations":[],"functionUpdates":[]}'

    def mock(self, owner, name, *args):
        replacement = patch.object(owner, name, *args)
        self.addCleanup(replacement.stop)
        return replacement.start()

    def send(self, text, key=None, mode="auto"):
        res = self.client.post("/api/chat", json={"message": text, "session_id": key, "mode": mode})
        self.assertEqual(res.status_code, 200, res.text)
        return res.json()

    def test_memory_and_isolation(self):
        self.generate.return_value = answer("已了解")
        key = self.send("关注电源故障")["session_id"]
        self.send("继续", key)
        messages = self.generate.call_args.args[0]
        self.assertIn("温度采集", str(messages))
        self.assertEqual(messages[-3]["content"], "关注电源故障")
        self.assertNotEqual(key, self.send("继续")["session_id"])
        self.assertNotIn("电源故障", str(self.generate.call_args))
        self.publish.assert_not_called()

    def test_search(self):
        search = self.mock(agent, "retrieve_top_k_cases")
        search.return_value = [{"title": "历史方案"}]
        self.generate.side_effect = [tool_call("search"), answer("案例见参考")]
        result = self.send("查相似案例")
        self.assertEqual(result["sources"], ["历史方案"])
        self.assertIn("历史方案", str(self.generate.call_args))
        self.save.assert_not_called()

    def test_preview_and_single_save(self):
        self.generate.return_value = tool_call("preview")
        result = self.send("补全")
        self.assertIn("温度告警", self.qwen.call_args.args[0])
        self.assertNotIn("raw_text", CASE)
        key = result["session_id"]
        next_result = self.send("再预览", key, "preview")
        self.save.assert_not_called()
        self.publish.assert_not_called()

        def save(data):
            return self.client.post("/api/chat/save", json={
                "session_id": key, "preview_id": data["preview_id"]
            })

        self.assertEqual(save(result).status_code, 409)
        self.assertTrue(save(next_result).json()["success"])
        self.assertEqual(save(next_result).status_code, 409)
        self.save.assert_called_once()
        self.publish.assert_called_once()
        self.assertEqual(self.qwen.call_count, 2)

    def test_invalid_input_and_errors(self):
        post = self.client.post
        self.assertEqual(post("/api/chat", json={"message": "  "}).status_code, 422)
        self.assertEqual(post("/api/chat", json={"message": "问", "session_id": "gone"}).status_code, 409)
        self.generate.side_effect = RuntimeError("secret")
        res = post("/api/chat", json={"message": "问"})
        self.assertEqual(res.status_code, 502)
        self.assertNotIn("secret", res.text)

    def test_knowledge_failure_details(self):
        for error, expected in [
            (requests.ConnectionError("secret"), "无法连接知识库"),
            (requests.Timeout("secret"), "超时"),
            (requests.exceptions.ProxyError("secret"), "代理"),
            (None, "HTTP 502"),
        ]:
            with self.subTest(expected=expected), patch("service.retrieval_service.requests.post") as post:
                response = requests.Response()
                response.status_code = 502
                response._content = b"secret"
                post.return_value = response
                post.side_effect = error
                res = self.client.post("/api/chat", json={"message": "电池", "mode": "search"})
                self.assertEqual(res.status_code, 502)
                self.assertIn(expected, res.json()["detail"])
                self.assertNotIn("secret", res.text)
                self.assertEqual(res.headers["X-Error-Source"], "knowledge")
        self.publish.assert_not_called()

    def test_model_failure_blocks_save(self):
        self.qwen.side_effect = agent.ModelError("Qwen 额度不足")
        res = self.client.post("/api/chat", json={"message": "补全", "mode": "preview"})
        self.assertEqual(res.headers["X-Error-Source"], "model")
        self.assertIn("额度不足", res.json()["detail"])
        self.assertEqual(self.client.post("/api/completion").status_code, 502)
        self.publish.assert_not_called()
        self.save.assert_not_called()

    def test_batch_history(self):
        from service import retrieval_service as retrieval
        self.mock(retrieval.config, "KNOWLEDGE_API_URL", "http://example.test/historical-architectures")
        self.mock(retrieval.config, "KNOWLEDGE_MATCHES_PER_SIGNATURE", 1)
        query = self.mock(retrieval, "_request_knowledge_api")
        item = {"experience_id": "E", "experience_name": "电池冷却", "version": "3", "confidence": 0.9}
        query.return_value = {
            "experiences": [dict(item, function_id=fid) for fid in ("A", "A", "B")],
            "unmatched_functions": [{"function_id": "C", "reason": "无匹配"}]
        }
        case = {"functions": [{"id": fid, "name": "冷却", "object": "动力电池",
                               "effect": [{"value": "降温"}]} for fid in ("A", "B", "C")]}
        matches = retrieval.retrieve_top_k_cases(case, k=10)
        query.assert_called_once()
        body = query.call_args.args[0]
        self.assertEqual(set(body), {"domain", "functions", "component_types", "confidence_threshold"})
        self.assertEqual(body["functions"][0], {
            "function_id": "A", "description": "冷却", "target": "动力电池", "effect": "降温"
        })
        self.assertEqual([m["function_id"] for m in matches], ["A", "B"])
        self.assertEqual(matches.unmatched[0]["function_id"], "C")
        query.return_value = {"matches": []}
        with self.assertRaises(retrieval.KnowledgeAPIError):
            retrieval.retrieve_top_k_cases(case)

    def test_search_without_model_quota(self):
        search = self.mock(agent, "retrieve_top_k_cases")
        search.return_value = [{"title": "冷却案例", "confidence": 0.88}]
        self.generate.side_effect = agent.ModelError("Qwen 额度不足")
        data = self.send("电池冷却", mode="search")
        self.assertIn("冷却案例", data["reply"])
        self.assertIn("未经模型分析", data["reply"])

    def test_memory_window_preview_and_forget(self):
        self.generate.return_value = answer("已了解")
        post = self.client.post
        saved = post("/api/chat/memory", json={"notes": "保留所有功能编号"}).json()
        key = saved["session_id"]
        body = {"session_id": key}
        self.send("早期问题", key)
        for i in range(10):
            self.send(f"继续分析第{i}部分", key)
        self.send("优先分析过温", key)
        self.assertNotIn("早期问题", str(self.generate.call_args))
        self.assertIn("保留所有功能编号", str(self.generate.call_args))
        preview = self.send("按上文补全", key, "preview")
        prompt = self.qwen.call_args.args[0]
        self.assertIn("优先分析过温", prompt)
        self.assertIn("保留所有功能编号", prompt)
        self.assertNotIn("保留所有功能编号", str(self.retrieve.call_args))
        restored = post("/api/chat/restore", json=body).json()
        self.assertEqual(restored["turns"][0]["user"], "早期问题")
        self.assertEqual(restored["turns"][-1]["preview_id"], preview["preview_id"])
        self.assertEqual(post("/api/chat/forget", json=body).status_code, 200)
        self.assertEqual(post("/api/chat/restore", json=body).status_code, 409)

    def test_design_change_and_expiry(self):
        self.generate.return_value = answer("已了解")
        with patch.object(web_app, "normalized_case", dict(CASE, request_id="a", caseId="a")):
            result = self.send("测试")
        body = {"session_id": result["session_id"]}
        def restore():
            return self.client.post("/api/chat/restore", json=body).status_code
        self.assertEqual(restore(), 409)
        with patch.object(web_app, "normalized_case", dict(CASE, request_id="b", caseId="b")):
            self.assertEqual(restore(), 200)
            with patch.dict(web_app.normalized_case, functions=[]):
                self.assertEqual(restore(), 409)
            with patch.object(chat_memory, "RETENTION", -1):
                self.assertEqual(restore(), 409)

    def test_memory_limit(self):
        session = chat_memory.Conversation()
        for i in range(55):
            session.append(str(i), "答复")
        self.assertEqual(len(session.history), 50)
        self.assertEqual(session.history[0]["user"], "5")
        self.assertEqual(session.messages()[0]["content"], "45")

    def test_langgraph_routes(self):
        self.mock(agent, "retrieve_top_k_cases").return_value = []
        for response, expected in [
            (answer("已了解"), ["context", "decide", "finish"]),
            (tool_call("search"), ["context", "decide", "search", "explain", "finish"]),
            (tool_call("preview"), ["context", "decide", "preview", "finish"]),
        ]:
            with self.subTest(expected=expected):
                self.generate.return_value = response
                state = {"case": CASE, "raw_case": CASE, "session": chat_memory.Conversation(),
                         "request": agent.ChatRequest(message="分析设计")}
                updates = agent.CHAT_GRAPH.stream(state, stream_mode="updates")
                self.assertEqual([name for update in updates for name in update], expected)
                self.assertEqual(state["session"].history, [])
        self.publish.assert_not_called()

    def test_invalid_tool_does_not_commit(self):
        self.generate.return_value = answer("已记录")
        key = self.send("第一轮")["session_id"]
        bad_query = tool_call("preview")
        bad_query.tool_calls[0].function.arguments = "{"
        for invalid in [bad_query, tool_call("publish")]:
            self.generate.return_value = invalid
            res = self.client.post("/api/chat", json={"message": "下一轮", "session_id": key})
            self.assertEqual(res.status_code, 502)
            self.assertEqual(res.headers["X-Error-Source"], "model")
        restored = self.client.post("/api/chat/restore", json={"session_id": key}).json()
        self.assertEqual([t["user"] for t in restored["turns"]], ["第一轮"])
        self.qwen.assert_not_called()
        self.publish.assert_not_called()
