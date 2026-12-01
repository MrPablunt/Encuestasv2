import copy
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import ysense_bot as ysense


class AuditFixes(unittest.IsolatedAsyncioTestCase):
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
