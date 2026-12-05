import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import bot_encuestas as general
import ysense_bot as ysense
import ysense_bot_mx as mx
from credenciales_locales import leer_password


class AuditFixes(unittest.IsolatedAsyncioTestCase):
    def test_legacy_passwords_are_migrated_and_preserved(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for mod, attr, loader, legacy in (
                (general, "CONFIG_FILE", general.cargar_config, {"password": "fixture-general"}),
                (mx, "CONFIG_PATH", mx.load_config, {"cuenta": {"password": "fixture-mx"}}),
            ):
                path = root / attr / "config.json"
                path.parent.mkdir()
                path.write_text(json.dumps(legacy), encoding="utf-8")
                with patch.object(mod, attr, path):
                    config = loader()
                    self.assertEqual(loader(), config)
                stored = json.loads(path.read_text(encoding="utf-8"))
                account = stored.get("cuenta", stored)
                self.assertNotIn("password", account)
                expected = legacy.get("cuenta", legacy)["password"]
                self.assertNotIn(expected, path.read_text(encoding="utf-8"))
                self.assertEqual(leer_password(account, path.parent / ".key"), expected)

    def test_panel_state_omits_all_secrets(self):
        cfg = copy.deepcopy(mx.DEFAULT_CONFIG)
        cfg["cuenta"]["password_enc"] = "encrypted"
        cfg["ia"]["api_key"] = cfg["captcha"]["api_key"] = cfg["ui"]["token"] = "private"
        visible = mx.config_panel(cfg)
        self.assertNotIn("password_enc", visible["cuenta"])
        self.assertNotIn("api_key", visible["ia"])
        self.assertNotIn("api_key", visible["captcha"])
        self.assertNotIn("token", visible["ui"])
        self.assertEqual(cfg["ia"]["api_key"], "private")

    async def test_unknown_payout_kept_and_explicit_zero_filtered(self):
        cfg = copy.deepcopy(ysense.DEFAULT_CONFIG)
        cfg["behavior"].update(priorizar_offerwalls=False, min_payout=0.30)
        cfg["selectors"]["survey_card"] = [".card"]
        cards = [MagicMock(is_visible=AsyncMock(return_value=True), inner_text=AsyncMock(return_value=title))
                 for title in ("Sin importe", "$0.00 Sin paga", "$0.20 Bajo mínimo", "$1.20 Normal")]
        page = MagicMock(query_selector_all=AsyncMock(return_value=cards))
        runner = ysense.Runner(MagicMock(), cfg, {}, MagicMock())
        result = await runner._tarjetas(page)
        self.assertEqual([(row[0], row[2]) for row in result], [(cards[3], 1.20), (cards[0], None)])
