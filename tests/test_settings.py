import json
import tempfile
import unittest
from pathlib import Path

import app_common
from app_common import AppSettings


class AppSettingsTests(unittest.TestCase):
    def setUp(self):
        # AppSettings.save 实际调用的是 app_common 命名空间里的校验函数
        # （修复 P3-6：此前 patch main 的绑定无效，测试靠临时目录恰好在
        #   home 之下这一平台巧合通过）。现在显式绕过目录校验。
        self.tmp = Path(tempfile.mkdtemp())
        self._orig_validator = app_common._validated_output_file
        app_common._validated_output_file = lambda p, base: Path(p)

    def tearDown(self):
        app_common._validated_output_file = self._orig_validator

    def test_round_trip(self):
        p = self.tmp / "settings.json"
        s = AppSettings(path=p)
        s.set("dl_type", "mp3")
        s.set("output_dir", "D:/out")
        s2 = AppSettings(path=p)
        self.assertEqual(s2.get("dl_type"), "mp3")
        self.assertEqual(s2.get("output_dir"), "D:/out")

    def test_corrupted_file_falls_back_to_defaults(self):
        p = self.tmp / "settings.json"
        p.write_text("{broken json", encoding="utf-8")
        s = AppSettings(path=p)
        self.assertEqual(s.get("dl_type"), "mp4")
        self.assertEqual(s.get("theme"), "superhero")

    def test_unknown_keys_are_dropped(self):
        p = self.tmp / "settings.json"
        p.write_text(json.dumps({"hacker_key": "x", "theme": "flatly"}),
                     encoding="utf-8")
        s = AppSettings(path=p)
        self.assertEqual(s.data["theme"], "flatly")
        self.assertNotIn("hacker_key", s.data)


if __name__ == "__main__":
    unittest.main()
