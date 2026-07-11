from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from video_transform import output_path_for, prefixed_sources


class VideoTransformPrefixTests(unittest.TestCase):
    def test_empty_prefix_selects_all_files(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            source_dir = Path(temp_dir)
            (source_dir / "one.mov").write_bytes(b"")
            (source_dir / "two.mp4").write_bytes(b"")
            (source_dir / "nested").mkdir()

            sources = prefixed_sources(source_dir, "")

        self.assertEqual([source.name for source in sources], ["one.mov", "two.mp4"])

    def test_empty_prefix_preserves_output_stem(self) -> None:
        target = output_path_for(Path("Holiday Clip.mov"), Path("new"), "", ".mp4")

        self.assertEqual(target, Path("new") / "Holiday Clip.mp4")

    def test_non_empty_prefix_is_removed_from_output_name(self) -> None:
        target = output_path_for(Path("AHoliday Clip.mov"), Path("new"), "A", ".mp4")

        self.assertEqual(target, Path("new") / "Holiday Clip.mp4")


if __name__ == "__main__":
    unittest.main()
