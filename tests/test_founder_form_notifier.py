import importlib.util
import sqlite3
import unittest
from pathlib import Path

spec = importlib.util.spec_from_file_location("founder_notice", Path(__file__).parents[1] / "deploy/artemis-founder-form-notifier.py")
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


class FounderNotificationTest(unittest.TestCase):
    def setUp(self):
        self.src = sqlite3.connect(":memory:")
        self.state = sqlite3.connect(":memory:")
        self.cutoff = "2026-12-03T16:00:00+00:00"
        self.src.executescript("""
          CREATE TABLE leads(id,created_at,consent,name,message);
          CREATE TABLE tenerife_waitlist(id,created_at,consent,name,page);
          CREATE TABLE artemis_events(source_event_id,created_at,legacy_table,payload);
          INSERT INTO leads VALUES (1,'2026-12-03 15:59:59',1,'historical',''),
             (2,'2026-12-03 16:00:01',1,'Private Name','private details'),
             (3,'2026-12-03 16:00:02',1,'Private Name','TEST'),
             (4,'2026-12-03 16:00:03',0,'no consent','');
          INSERT INTO tenerife_waitlist VALUES
             (1,'2026-12-03T16:01:00+00:00',1,'customer','/tenerife/join/'),
             (2,'2026-12-03T16:01:05+00:00',1,'customer','/tenerife/calculadora/'),
             (3,'2026-12-03T16:01:30+00:00',1,'customer','/tenerife/'),
             (4,'2026-12-03T16:01:50+00:00',1,'TEST customer','/tenerife/');
          INSERT INTO artemis_events VALUES
             ('artemis:submission:newsletter','2026-12-03T16:02:00+00:00',null,'{"capture_origin":"website","intent":"newsletter_only","contact":"private@example.test"}'),
             ('artemis:submission:join','2026-12-03T16:02:05+00:00','tenerife_waitlist','{"capture_origin":"website","intent":"buyer"}'),
             ('artemis:subscription:confirmation','2026-12-03T16:03:00+00:00',null,'{"capture_origin":"website","intent":"newsletter_only"}');
        """)
        self.addCleanup(self.src.close)
        self.addCleanup(self.state.close)
        self.events = []

    def sent(self, token, method, **payload):
        self.events.append(payload)
        return {"chat": {"id": int(mod.CHAT)}, "message_id": len(self.events)}

    def process(self, send):
        return mod.process(self.src, self.state, self.cutoff, lambda: "mock", send)

    def test_only_new_real_forms_and_dedup_without_personal_data(self):
        self.assertEqual(self.process(self.sent)["sent"], 5)
        self.assertEqual(self.process(self.sent)["new"], 0)
        self.assertEqual(len(self.events), 5)
        self.assertTrue(all(p["chat_id"] == mod.CHAT for p in self.events))
        self.assertNotIn("Private", str(self.events))
        self.assertNotIn("example", str(self.events))
        self.assertNotIn("historical", str(self.events))

    def test_rejection_safe_to_retry(self):
        def rejected(*args, **kwargs):
            raise mod.Rejected
        self.assertEqual(self.process(rejected)["rejected"], 1)
        self.assertEqual(self.process(self.sent)["sent"], 5)

    def test_uncertain_not_retried(self):
        def uncertain(*args, **kwargs):
            raise RuntimeError
        self.assertEqual(self.process(uncertain)["needs_review"], 1)
        self.assertEqual(self.process(self.sent)["sent"], 4)
