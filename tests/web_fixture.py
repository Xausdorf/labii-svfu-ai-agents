import json
import threading
import unittest
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from unittest.mock import patch

from pg_fixture import isolated_database
from teaching_assistant.catalog_db import seed_demo
from teaching_assistant.db import migrate
from teaching_assistant.local_model import ModelDirectory
from teaching_assistant.web import Handler


class WebWorkflowTestCase(unittest.TestCase):
    def setUp(self):
        dsn = self.dsn = isolated_database(self)
        migrate(dsn)
        seed_demo(dsn)
        for module in ("web", "account_http"):
            context = patch(f"teaching_assistant.{module}.database_url", return_value=dsn)
            context.start()
            self.addCleanup(context.stop)

        class TestHandler(Handler):
            models = ModelDirectory(discover=False)
            registration_open = True

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), TestHandler)
        thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.02})
        thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(thread.join)
        self.addCleanup(self.server.shutdown)

    def call(self, path, body=None, headers=None):
        connection = HTTPConnection("127.0.0.1", self.server.server_port, timeout=15)
        try:
            raw = json.dumps(body, ensure_ascii=False).encode() if body is not None else None
            connection.request("GET" if raw is None else "POST", path, raw,
                               {"Content-Type": "application/json", **(headers or {})})
            response = connection.getresponse()
            return response.status, json.loads(response.read()), response.headers
        finally:
            connection.close()
