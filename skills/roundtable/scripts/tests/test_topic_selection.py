"""在 skills/roundtable/scripts 运行：python3 -I -m unittest discover -s tests"""
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import topic_selection as topic  # noqa: E402

KEY = "agent:roundtable:dashboard:11111111-2222-4333-8444-555555555555"
DEFAULTS = {"seats": {"A": "anthropic/a", "B": "openai/b", "C": "deepseek/c"}, "rounds": 3}


class TopicSelectionTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.ws = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def write(self, key=KEY, **changes):
        value = {"schema": 2, "session_key": key, "agent_id": "roundtable", "revision": 1, "mode": "plus",
                 "seats": {"A": "anthropic/a", "C": "deepseek/c"}, "rounds": 5}
        value.update(changes)
        p = self.ws / ".roundtable" / (hashlib.sha256(key.encode()).hexdigest() + ".json")
        p.parent.mkdir(exist_ok=True)
        p.write_text(json.dumps(value))

    def test_no_record_uses_defaults(self):
        self.assertIsNone(topic.load_selection(self.ws, "roundtable", KEY))
        self.assertIsNone(topic.load_selection(self.ws, "roundtable", None))
        self.assertEqual(topic.resolve(DEFAULTS), (DEFAULTS["seats"], 3))

    def test_two_to_six_seats_sorted(self):
        six = {s: f"p/m{s}" for s in "FEDCBA"}
        self.assertEqual(list(topic.validate(six, 1)), list("ABCDEF"))
        self.assertEqual(topic.validate({"A": "p/a", "B": "", "D": "p/d"}, 5), {"A": "p/a", "D": "p/d"})

    def test_bounds_and_invalid_seats(self):
        for n in (0, 6, -1, True, 2.5):
            with self.assertRaises(ValueError):
                topic.validate(DEFAULTS["seats"], n)
        for seats in ({}, {"A": "p/a"}, {"A": "p/a", "B": "p/a"}, {"A": "p/a", "G": "p/g"}, {"A": "p/a", "B": "bad"}):
            with self.assertRaises(ValueError):
                topic.validate(seats, 3)

    def test_mode(self):
        self.write(mode="pro")
        self.assertEqual(topic.load_selection(self.ws, "roundtable", KEY)["mode"], "pro")
        self.assertEqual(topic.resolve_mode("plus"), "plus")
        self.assertEqual(topic.resolve_mode("plus", {"mode": "pro"}), "pro")
        self.assertEqual(topic.resolve_mode("plus", {"mode": "pro"}, "lite"), "lite")
        for bad in ("max", None, ""):
            with self.assertRaises(ValueError):
                topic.validate_mode(bad)
        self.write(mode="max")
        with self.assertRaises(ValueError):
            topic.load_selection(self.ws, "roundtable", KEY)

    def test_default_mode_from_settings(self):
        self.assertEqual(topic.default_mode(self.ws), "plus")
        (self.ws / "settings.json").write_text(json.dumps({"default_mode": "lite"}))
        self.assertEqual(topic.default_mode(self.ws), "lite")
        (self.ws / "settings.json").write_text(json.dumps({"default_mode": "turbo"}))
        with self.assertRaises(ValueError):
            topic.default_mode(self.ws)

    def test_topic_isolation_and_identity(self):
        self.write()
        self.assertEqual(topic.load_selection(self.ws, "roundtable", KEY)["rounds"], 5)
        self.assertIsNone(topic.load_selection(self.ws, "roundtable", KEY + "0"))
        with self.assertRaises(ValueError):
            topic.load_selection(self.ws, "roundtable", "agent:roundtable-plus:x")
        for bad in ({"session_key": KEY + "x"}, {"agent_id": "roundtable-pro"}, {"schema": 1}, {"revision": 0}):
            self.write(**bad)
            with self.assertRaises(ValueError):
                topic.load_selection(self.ws, "roundtable", KEY)

    def test_selection_and_text_overrides(self):
        self.write(seats={"A": "anthropic/a", "C": "deepseek/c", "E": "google/e"})
        selection = topic.load_selection(self.ws, "roundtable", KEY)
        self.assertEqual(topic.resolve(DEFAULTS, selection), ({"A": "anthropic/a", "C": "deepseek/c", "E": "google/e"}, 5))
        seats, n = topic.resolve(DEFAULTS, selection, "A,B", ["B=openai/new"], 1)
        self.assertEqual((seats, n), ({"A": "anthropic/a", "B": "openai/new"}, 1))
        seats, _ = topic.resolve(DEFAULTS, None, None, ["D=xai/d"])
        self.assertEqual(seats, {"A": "anthropic/a", "B": "openai/b", "C": "deepseek/c", "D": "xai/d"})
        seats, _ = topic.resolve(DEFAULTS, None, "A,B,C,D,E,F", [f"{s}=p/{s}" for s in "DEF"])
        self.assertEqual(len(seats), 6)
        self.assertEqual(DEFAULTS["seats"]["B"], "openai/b")

    def test_invalid_text_overrides(self):
        for keys, models in (("A,A", None), ("A,D", None), ("A,B", ["C=deepseek/c"]), ("A,B", ["B=invalid"]),
                             ("A,G", None), (None, ["G=p/g"]), (None, ["AB=p/x"])):
            with self.assertRaises(ValueError):
                topic.resolve(DEFAULTS, None, keys, models, 3)

    def test_roles(self):
        self.write(mode="pro", roles={"judge": "anthropic/opus", "review": ""})
        selection = topic.load_selection(self.ws, "roundtable", KEY)
        self.assertEqual(selection["roles"], {"judge": "anthropic/opus"})
        defaults = {"judge": "anthropic/default-judge", "review": "deepseek/default-review"}
        self.assertEqual(topic.resolve_roles(defaults, selection), {"judge": "anthropic/opus", "review": "deepseek/default-review"})
        self.assertEqual(topic.resolve_roles(defaults, selection, {"review": "openai/r", "judge": None}),
                         {"judge": "anthropic/opus", "review": "openai/r"})
        self.assertEqual(topic.resolve_roles(defaults), defaults)
        self.write(mode="lite", roles={"judge": "anthropic/opus"})
        self.assertEqual(topic.load_selection(self.ws, "roundtable", KEY)["roles"], {"judge": "anthropic/opus"})
        for roles in ({"helper": "anthropic/a"}, {"judge": "invalid"}, {"judge": 3}, "anthropic/a"):
            with self.assertRaises(ValueError):
                topic.validate_roles(roles)
        with self.assertRaises(ValueError):
            topic.resolve_roles({"judge": "anthropic/a", "review": None})


if __name__ == "__main__":
    unittest.main()
