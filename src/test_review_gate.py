import tempfile
import unittest
from pathlib import Path

from review_gate import reconcile


class ReviewGateTests(unittest.TestCase):
    def test_later_carousel_slide_and_different_video_scene_need_separate_dispositions(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "preview.webp").write_bytes(b"preview")
            first, fifth, archived = [root / name for name in ("first.jpg", "fifth.jpg", "archive.jpg")]
            first.write_bytes(b"first")
            fifth.write_bytes(b"fifth")
            archived.write_bytes(b"fifth")
            keys = ["post/1", "post/5", "archive/post/fifth.jpg"]
            scope = {
                "ig_images": dict(zip(keys, map(str, [first, fifth, archived]))),
                "youtube": {"abcdefghijk": {}},
                "posts": {"post": {"slides": [{"index": 1, "path": str(first)}, {"index": 5, "path": str(fifth)}]}},
            }
            scan = {
                "ig-photos": {"compared_keys": keys, "scores": dict(zip(keys, [.75, .6004, .6004]))},
                "abcdefghijk": {"frames": 2, "frame_scores": [[12, .8], [50, .7]], "interval": 4},
            }

            def card(number, url):
                return dict(id=str(number), number=number, image="preview.webp", url=url)

            catalog = [
                card(1, "https://www.instagram.com/p/post/?img_index=1"),
                card(2, "https://www.youtube.com/watch?v=abcdefghijk&t=12s"),
            ]

            def check(decisions):
                return reconcile(scope, scan, catalog, {}, .6, decisions, root)

            missing_frame = "video:abcdefghijk@50.000"
            first_report = check({})
            self.assertEqual(set(first_report["pending"]), {"photo:post/5", missing_frame})
            self.assertFalse(first_report["complete"])

            catalog.append(card(3, "https://www.instagram.com/p/post/?img_index=5"))
            rejection = {missing_frame: {"status": "rejected", "reason": "Other SKU identified on screen"}}
            self.assertTrue(check(rejection)["complete"])

            scope["posts"]["post"]["slides"].append({"index": 9, "path": str(fifth)})
            self.assertEqual(check(rejection)["unindexed_slides"], ["post/9"])
            self.assertFalse(check(rejection)["complete"])

    def test_truncated_legacy_results_cannot_certify_completion(self):
        with tempfile.TemporaryDirectory() as folder:
            scope = {"youtube": {"abcdefghijk": {}}}
            scan = {"abcdefghijk": {"frames": 1, "picks": []}}
            report = reconcile(scope, scan, [], {}, .6, {}, Path(folder))
        self.assertEqual(report["legacy_truncated_scores"], ["abcdefghijk"])
        self.assertFalse(report["complete"])


if __name__ == "__main__":
    unittest.main()
