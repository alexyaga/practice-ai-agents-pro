import json
import threading
import tempfile
import unittest
import urllib.error
import urllib.request
from http.cookiejar import CookieJar
from unittest.mock import patch

from app import create_server
from school_assistant.providers import PUBLIC_QUESTIONS, PublicGPT
from school_assistant.core import Assistant
from test_workflows import FakePublic


class PublicBoundary(unittest.TestCase):
    def setUp(self):
        self.provider = PublicGPT()
        self.provider.key = "unit-test-key"

    def test_closed_document_rejected_before_network(self):
        with patch("urllib.request.urlopen") as network:
            with self.assertRaises(ValueError):
                self.provider.answer(PUBLIC_QUESTIONS["program"], [{"id": "contract", "access": "closed"}])
            network.assert_not_called()

    def test_raw_question_rejected_before_network(self):
        with patch("urllib.request.urlopen") as network:
            with self.assertRaises(ValueError):
                self.provider.answer("Меня зовут Секретов. Мой договор 123", [{"id": "program", "access": "open"}])
            network.assert_not_called()

    def test_payload_and_usage_from_responses_api(self):
        from io import BytesIO
        data = {"status": "completed", "output": [{"content": [{"type": "output_text", "text": "Ответ [program:1]"}]}], "usage": {"input_tokens": 120, "output_tokens": 20}}
        with patch("urllib.request.urlopen", return_value=BytesIO(json.dumps(data).encode())) as network:
            doc = Assistant(FakePublic()).documents["program"]
            result = self.provider.answer(PUBLIC_QUESTIONS["program"], [doc])
        request = network.call_args.args[0]
        payload = json.loads(request.data)
        self.assertFalse(payload["store"])
        self.assertEqual(request.full_url, "https://api.openai.com/v1/responses")
        self.assertEqual(result["input_tokens"], 120)
        self.assertNotIn("Марина", payload["input"])
        self.assertNotIn("УЦ-2026-014", payload["input"])

    def test_timeout_returns_error_without_exposing_key(self):
        with patch("urllib.request.urlopen", side_effect=TimeoutError("unit-test-key")):
            result = self.provider.answer(PUBLIC_QUESTIONS["program"], [{"id": "program", "access": "open"}])
        self.assertEqual(result["status"], "error")
        self.assertNotIn(self.provider.key, str(result))

    def test_short_context_retains_critical_condition(self):
        fake = FakePublic()
        a = Assistant(fake)
        s = a.new_session()
        a.compare_context(s)
        full, short = [docs[0] for _, docs in fake.calls]
        self.assertLess(len(json.dumps(short)), len(json.dumps(full)))
        self.assertEqual(short["sections"]["3"], full["sections"]["3"])
        self.assertEqual(fake.calls[0][0], fake.calls[1][0])


class HTTPBoundary(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp_directory = tempfile.TemporaryDirectory()
        cls.server = create_server(0, Assistant(FakePublic()), database_path=cls.temp_directory.name + "/test.sqlite3")
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f"http://127.0.0.1:{cls.server.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join()
        cls.temp_directory.cleanup()

    def setUp(self):
        self.client = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(CookieJar()))

    def get(self, path):
        with self.client.open(self.base+path) as response:
            return json.load(response)

    def post(self, path, body, origin=None):
        request = urllib.request.Request(self.base+path, data=json.dumps(body).encode(), headers={"Content-Type":"application/json", "Origin": origin or self.base})
        with self.client.open(request) as response:
            return json.load(response)

    def test_full_workflow_and_session_isolation(self):
        self.get("/api/state")
        result = self.post("/api/chat", {"text":"Проверь мой договор и составь запрос", "mode":"positive"})
        self.assertTrue(result["pending_consent"])
        self.assertEqual(result["stub_calls"], 0)
        self.assertEqual(self.post("/api/consent", {"allow":True})["stub_calls"], 1)
        self.assertEqual(self.get("/api/document/addendum")["access"], "closed")
        other = urllib.request.build_opener()
        with other.open(self.base+"/api/state") as response:
            self.assertEqual(json.load(response)["stub_calls"], 0)

    def test_closed_source_denied_without_grant(self):
        with self.assertRaises(urllib.error.HTTPError) as error:
            self.get("/api/document/contract")
        self.assertEqual(error.exception.code, 403)

    def test_foreign_origin_denied(self):
        with self.assertRaises(urllib.error.HTTPError) as error:
            self.post("/api/chat", {"text":"Мой договор"}, origin="https://example.com")
        self.assertEqual(error.exception.code, 403)

    def test_new_topic_cancels_pending_consent(self):
        self.post("/api/chat", {"text":"Проверь мой договор", "mode":"positive"})
        self.post("/api/chat", {"text":"Сколько стоит курс?"})
        with self.assertRaises(urllib.error.HTTPError):
            self.post("/api/consent", {"allow":True})


if __name__ == "__main__":
    unittest.main()
