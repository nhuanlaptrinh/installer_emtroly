import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1] / "video_factory"
sys.path.insert(0, str(ROOT))

import video_library
import make_reel


class VideoLibraryTests(unittest.TestCase):
    def test_index_reads_sidecar_and_searches_vietnamese_without_accents(self):
        with tempfile.TemporaryDirectory() as raw:
            library = Path(raw)
            clip = library / "buoi-sang.mp4"
            clip.write_bytes(b"video")
            clip.with_suffix(".txt").write_text("Cà phê sáng trong văn phòng", encoding="utf-8")
            with patch.object(video_library, "_probe", return_value={"duration": 12.0, "width": 1080, "height": 1920, "fps": "30/1"}):
                index = video_library.build_index(library)
            matches = video_library.search_index(index, "ca phe sang")
            self.assertEqual(matches[0]["path"], str(clip.resolve()))
            self.assertEqual(matches[0]["transcript"], "Cà phê sáng trong văn phòng")
            self.assertTrue((library / video_library.INDEX_NAME).is_file())

    def test_incremental_index_keeps_transcript(self):
        with tempfile.TemporaryDirectory() as raw:
            library = Path(raw)
            clip = library / "demo.mov"
            clip.write_bytes(b"video")
            clip.with_suffix(".txt").write_text("đi bộ", encoding="utf-8")
            metadata = {"duration": 4.0, "width": 720, "height": 1280, "fps": "30/1"}
            with patch.object(video_library, "_probe", return_value=metadata) as probe:
                first = video_library.build_index(library)
                second = video_library.build_index(library)
            self.assertEqual(first["videos"][0]["transcript"], second["videos"][0]["transcript"])
            self.assertEqual(probe.call_count, 1)

    def test_make_reel_selects_clip_and_transcript_start(self):
        with tempfile.TemporaryDirectory() as raw:
            library = Path(raw)
            clip = library / "walking.mp4"
            clip.write_bytes(b"video")
            indexed = {
                "videos": [{
                    "path": str(clip.resolve()),
                    "duration": 10.0,
                    "transcript": "Đi bộ trong công viên",
                    "segments": [{"start": 3.2, "end": 6.0, "text": "Đi bộ trong công viên"}],
                }]
            }
            with patch.object(video_library, "build_index", return_value=indexed), patch.object(
                video_library, "search_index", return_value=indexed["videos"]
            ):
                scenes = [{"voice": "Đi bộ trong công viên"}]
                selected = make_reel._apply_video_library_selection(
                    {"video_library": {"directory": str(library), "auto_select": True}}, scenes
                )
            self.assertEqual(scenes[0]["video"], str(clip.resolve()))
            self.assertEqual(scenes[0]["clip_start"], 3.2)
            self.assertEqual(selected[1]["provider"], "Self-recorded library")


if __name__ == "__main__":
    unittest.main()
