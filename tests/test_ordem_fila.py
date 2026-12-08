import json
import tempfile
import unittest
from pathlib import Path
from robo_firebase import CloudRunner, BrBrandRunner

class OrdemFilaTests(unittest.TestCase):
    def test_piloto_respeita_de_uma_a_tres_janelas(self):
        with tempfile.TemporaryDirectory() as folder:
            profile=Path(folder)/'perfil.json'
            for configured, expected in [(1,1), (2,2), (3,3), (4,1), (0,1), (True,1), ('3',1)]:
                with self.subTest(configured=configured):
                    profile.write_text(json.dumps({'parallel_windows':configured}),encoding='utf8')
                    self.assertEqual(CloudRunner(None,profile).window_count(),expected)
                    self.assertEqual(BrBrandRunner(None,profile).window_count(),expected)
            profile.write_text('{}',encoding='utf8')
            self.assertEqual(CloudRunner(None,profile).window_count(),1)
            self.assertEqual(BrBrandRunner(None,profile).window_count(),3)
