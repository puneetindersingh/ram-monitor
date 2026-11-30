import contextlib
import io
import json
import unittest

from ram_monitor import cli
from ram_monitor.__main__ import main


class CliTests(unittest.TestCase):
    def test_json(self):
        out = []
        self.assertEqual(cli.run(as_json=True, out=out.append), 0)
        data = json.loads(out[0])
        self.assertGreater(data["memory"]["total"], 0)
        self.assertTrue(data["items"])
        self.assertTrue(all(item["kind"] == "section" for item in data["items"]))

    def test_text(self):
        out = []
        cli.run(top=5, out=out.append)
        text = "\n".join(out)
        self.assertIn("Memory in use:", text)
        self.assertIn("NAME", text)

    def test_flat_json(self):
        out = []
        cli.run(as_json=True, flat=True, out=out.append)
        items = json.loads(out[0])["items"]
        self.assertTrue(items)
        self.assertTrue(all(i["kind"] == "process" and "pid" in i for i in items))

    def test_version_flag(self):
        buf = io.StringIO()
        with self.assertRaises(SystemExit) as ctx, contextlib.redirect_stdout(buf):
            main(["--version"])
        self.assertEqual(ctx.exception.code, 0)
        self.assertIn("RAM Monitor", buf.getvalue())


if __name__ == "__main__":
    unittest.main()
