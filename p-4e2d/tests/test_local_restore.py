"""Check local change masks and background-sensitive erasure with synthetic pixels."""
import sys
sys.dont_write_bytecode = True

from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
try:
    import local_restore as restore
finally:
    sys.path.pop(0)


@unittest.skipIf(restore.Image is None, "Pillow is needed for synthetic pixel checks")
class LocalRestore(unittest.TestCase):
    def test_single_channel_threshold_feather_and_protected_rectangle(self):
        before = restore.Image.new("RGBA", (160, 85), (210, 210, 210, 255))
        candidate = restore.Image.new("RGBA", before.size, (210, 222, 210, 255))
        candidate.paste((197, 210, 210, 255), (24, 16, 45, 29))
        candidate.paste((80, 55, 22, 255), (107, 42, 140, 72))
        guard = (113, 50, 126, 57)
        initial = before.tobytes(), candidate.tobytes()
        result, stats = restore.restore_local_edits(before, candidate, "formula_fix", avoid=[guard])
        self.assertEqual(stats["strong_pixels"], 21 * 13 + 33 * 30)
        self.assertEqual((stats["clusters"], stats["padding_px"], stats["feather_px"]), (2, 10, 3))
        self.assertEqual(result.getpixel((24, 16)), (197, 210, 210, 255))
        self.assertEqual(result.crop(guard).tobytes(), before.crop(guard).tobytes())
        self.assertEqual(result.getpixel((13, 22)), before.getpixel((13, 22)))
        self.assertEqual(result.getpixel((16, 22)), before.getpixel((16, 22)))
        self.assertEqual(stats["tone_match"][0]["rgb_offset"], [0, -12, 0])
        outside = restore._delta(before, result)
        for box in ((14, 6, 55, 39), (97, 32, 150, 82)):
            outside.paste(0, box)
        self.assertIsNone(outside.getbbox())
        self.assertEqual(stats["outside_changed_pixels"], 0)
        self.assertEqual((before.tobytes(), candidate.tobytes()), initial)

    def test_delete_cleans_gray_fringe_preserves_dark_detail_and_other_label(self):
        background = (238, 244, 247, 255)
        before = restore.Image.new("RGBA", (220, 110), background)
        before.paste("black", (22, 40, 49, 52))
        before.paste("black", (137, 40, 164, 52))
        candidate = before.copy()
        for x in (22, 137):
            candidate.paste((212, 219, 220, 255), (x - 1, 39, x + 28, 53))
            candidate.paste(background, (x, 40, x + 27, 52))
        candidate.paste("#115588", (35, 41, 40, 46))
        rows = {"old": {"zone": [15, 34, 60, 59], "lines": []},
                "new": {"zone": [130, 34, 180, 59], "lines": ["Titer"]}}
        result, info = restore.restore_local_edits(before, candidate, "long_title_and_delete", rows)
        self.assertGreater(info["delete_cleanup"]["old"], 0)
        self.assertEqual(result.getpixel((21, 40)), background)
        self.assertEqual(result.getpixel((36, 42)), candidate.getpixel((36, 42)))
        self.assertEqual(result.getpixel((136, 40)), candidate.getpixel((136, 40)))
        self.assertEqual(info["outside_changed_pixels"], 0)

    def test_gradient_interpolation_and_scaled_deletion_coordinates(self):
        before = restore.Image.new("RGB", (128, 100))
        for x in range(128):
            value = 180 + x // 2
            before.paste((value, value + 1, value + 3), (x, 0, x + 1, 100))
        before.paste("black", (35, 40, 69, 53))
        after = before.resize((256, 200), restore.Image.Resampling.BILINEAR)
        after.paste((180, 185, 187), (70, 80, 138, 106))
        rows = {"old": {"zone": [30, 35, 76, 58], "kind": "delete"}}
        result, info = restore.restore_local_edits(before, after, "long_title_and_delete", rows)
        self.assertGreater(info["delete_cleanup"]["old"], 0)
        self.assertLessEqual(abs(result.getpixel((73, 84))[0] - 198), 2)
        self.assertLessEqual(abs(result.getpixel((134, 84))[0] - 213), 2)
        self.assertEqual(info["outside_changed_pixels"], 0)

    def test_textured_edge_and_unboxed_or_absent_terms_do_not_authorize_paint(self):
        before = restore.Image.new("RGB", (180, 80), "white")
        for x in range(2, 179, 2):
            for y in range(80):
                before.putpixel((x, y), (0, 0, 0) if y % 2 else (255, 255, 255))
        after = before.copy()
        after.paste((222, 222, 222), (20, 25, 58, 49))
        rows = {"uncertain": {"lines": []}, "striped": {"zone": [12, 18, 69, 55], "lines": []},
                "absent": {"not_in_figure": True, "lines": [], "zone": [73, 18, 89, 55]}}
        result, info = restore.restore_local_edits(before, after, "long_title_and_delete", rows)
        self.assertEqual(info["delete_cleanup"], {"striped": 0})
        self.assertEqual(after.tobytes(), result.tobytes())
        self.assertEqual(info["outside_changed_pixels"], 0)

    def test_translation_search_ignores_the_edit_and_recovers_native_positions(self):
        paper = (218, 226, 232, 255)
        before = restore.Image.new("RGBA", (240, 160), paper)
        before.paste("#125574", (16, 94, 223, 97))
        before.paste("#125574", (16, 70, 19, 130))
        before.paste("black", (78, 31, 102, 46))
        edited = before.copy()
        edited.paste(paper, (70, 20, 150, 55))
        edited.paste("navy", (88, 27, 122, 45))
        zone = [70, 20, 150, 55]
        rows = {"reading": {"zone": zone, "lines": ["Yield"]}}
        for shift in ((-4, 4), (3, -2), (0, -1), (1, 3), (4, -4)):
            with self.subTest(shift=shift):
                response = restore.Image.new("RGBA", before.size, "black")
                response.paste(edited, shift)
                result, info = restore.restore_local_edits(before, response, "targeted_typo", rows)
                self.assertEqual(info["alignment_offset"], list(shift))
                self.assertEqual((info["dx"], info["dy"]), shift)
                self.assertEqual(info["context_mae"], 0)
                self.assertEqual(info["outside_changed_pixels"], 0)
                self.assertEqual(result.tobytes(), edited.tobytes())

    def test_sparse_native_axes_still_register_beyond_the_sample_budget(self):
        before = restore.Image.new("RGB", (1560, 903), "#e3eae8")
        before.paste("black", (103, 55, 104, 885))
        before.paste("black", (103, 885, 1510, 886))
        candidate = before.copy()
        candidate.paste(before, (2, -3))
        candidate.paste("#367695", (95, 3, 1167, 46))
        aligned, offset, error = restore.register_translation(before, candidate, [[85, 0, 1250, 52]])
        self.assertEqual(offset, [2, -3])
        self.assertEqual(error, 0.0)
        self.assertEqual(aligned.crop((0, 65, 1560, 903)).tobytes(), before.crop((0, 65, 1560, 903)).tobytes())

    def test_independent_boundary_tones_and_unreliable_ring(self):
        paper = (218, 223, 229, 255)
        before = restore.Image.new("RGBA", (240, 120), paper)
        candidate = before.copy()
        rows = {}
        for tag, x, tint in (("A", 30, (224, 219, 238, 255)), ("B", 140, (213, 230, 226, 255))):
            box = (x, 20, x + 70, 78)
            rows[tag] = {"zone": box, "lines": ["Batch"]}
            candidate.paste(tint, box)
            candidate.paste("navy", (x + 18, 41, x + 52, 54))
            # A few non-background edge samples cannot dominate the median.
            candidate.paste("black", (x + 12, 20, x + 16, 22))
        result, info = restore.restore_local_edits(before, candidate, "formula_fix", rows)
        casts = [r["rgb_offset"] for r in info["tone_match"]]
        self.assertIn([-6, 4, -9], casts)
        self.assertIn([5, -7, 3], casts)
        for x in (30, 140):
            self.assertEqual(result.getpixel((x + 17, 43)), paper)
            self.assertEqual(result.getpixel((x + 21, 43)), (0, 0, 128, 255))
        self.assertEqual(info["outside_changed_pixels"], 0)
        invalid = restore.Image.new("RGBA", before.size, "#a32065")
        revised, bias = restore.tone_match(before, invalid)
        self.assertEqual(bias, [0, 0, 0])
        self.assertEqual(revised.tobytes(), invalid.tobytes())

    def test_translation_alone_cannot_claim_a_changed_label(self):
        before = restore.Image.new("RGB", (250, 121), "white")
        before.paste((37, 65, 87), (23, 37, 71, 55))
        moved = before.copy()
        moved.paste(before, (3, -2))
        result, info = restore.restore_local_edits(before, moved, "targeted_typo")
        self.assertEqual(info["alignment_offset"], [3, -2])
        self.assertEqual(info["strong_pixels"], 0)
        self.assertEqual(result.tobytes(), before.tobytes())
        blank = restore.Image.new("RGB", (64, 64), "#eeeeee")
        response = blank.copy()
        response.paste("black", (10, 10, 25, 25))
        for excluded in ([], [(0, 0, 64, 64)]):
            same, offset, _ = restore.register_translation(blank, response, excluded)
            self.assertEqual(offset, [0, 0])
            self.assertIs(same, response)

    def test_threshold_boundary_and_broad_translation_preserve_native_response(self):
        before = restore.Image.new("RGB", (100, 80), "white")
        after = restore.Image.new("RGB", before.size, (249, 249, 249))
        after.paste("black", (0, 0, 45, 80))
        local, info = restore.restore_local_edits(before, after, "targeted_typo")
        self.assertEqual(info["changed_ratio"], .45)
        self.assertEqual(local.getpixel((99, 79)), (255, 255, 255))
        for route in ("glossary_translate", "targeted_typo"):
            if route == "targeted_typo":
                after.putpixel((50, 15), (0, 0, 0))
            kept, stats = restore.restore_local_edits(before, after, route)
            self.assertIs(kept, after)
            self.assertIsNone(stats)


if __name__ == "__main__":
    unittest.main()
