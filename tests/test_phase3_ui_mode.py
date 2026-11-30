"""Tests for Phase 3: Simplified vs. Advanced cockpit mode (CLI + API + snapshot)."""
from __future__ import annotations

import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from ctx import cli, config, db, ui, ui_server


class UiModeTests(unittest.TestCase):
    def test_ui_mode_defaults_to_simplified_and_persists_via_cli_and_api(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db.init_db(root)
            self.assertEqual(config.ui_mode(root), "simplified")
            self.assertEqual(ui.snapshot(root)["ui_mode"], "simplified")

            # CLI switch to advanced
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = cli.main(["--root", str(root), "settings", "ui", "--mode", "advanced"])
            self.assertEqual(rc, 0)
            self.assertIn("advanced", buf.getvalue())
            self.assertEqual(config.ui_mode(root), "advanced")
            self.assertEqual(ui.snapshot(root)["ui_mode"], "advanced")

            # API switch back to simplified
            status, body, _ctype = ui.dispatch(
                root, "POST", "/api/settings/ui", {},
                payload={"mode": "simplified"}, token_ok=True,
            )
            self.assertEqual(status, 200)
            self.assertEqual(json.loads(body)["mode"], "simplified")
            self.assertEqual(config.ui_mode(root), "simplified")

            # Invalid mode rejected
            status, _body, _ctype = ui.dispatch(
                root, "POST", "/api/settings/ui", {},
                payload={"mode": "bogus"}, token_ok=True,
            )
            self.assertEqual(status, 400)
            self.assertIn("/api/settings/ui", ui_server.ADMIN_ONLY_PATHS)

        html = ui.render_page()
        self.assertIn("data-ui-mode", html)
        self.assertIn("visibleNavGroups", html)


if __name__ == "__main__":
    unittest.main()
