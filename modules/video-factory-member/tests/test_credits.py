import tempfile
import unittest
from pathlib import Path
import sys

VIDEO_FACTORY_DIR = Path(__file__).resolve().parents[1] / "video_factory"
if str(VIDEO_FACTORY_DIR) not in sys.path:
    sys.path.insert(0, str(VIDEO_FACTORY_DIR))

import make_reel


class CreditsTests(unittest.TestCase):
    def test_credits_file_records_stock_source_license_and_ai_model(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "CREDITS.md"
            make_reel._write_credits_file(
                output,
                {
                    1: {
                        "provider": "Pexels",
                        "title": "A boy at a desk",
                        "creator": "Cottonbro Studio",
                        "source_url": "https://www.pexels.com/video/4709297/",
                        "license_name": "Pexels License",
                        "license_url": make_reel.PEXELS_LICENSE_URL,
                    },
                    2: {
                        "provider": "gpt-image-2",
                        "model": "cx/gpt-image-2",
                        "title": "Generated image",
                    },
                },
                title="Credits demo",
                engine="fast",
            )
            text = output.read_text(encoding="utf-8")
            self.assertIn("Cottonbro Studio", text)
            self.assertIn("https://www.pexels.com/video/4709297/", text)
            self.assertIn("Pexels License", text)
            self.assertIn("Model: cx/gpt-image-2", text)


if __name__ == "__main__":
    unittest.main()
