"""Persistent design-tree cache regression tests."""

from __future__ import annotations

import os
import unittest

import _support

import design_tree


class DesignTreeCacheTests(unittest.TestCase):
    def test_skeleton_and_lazy_part_cache(self):
        with _support.temp_dir("design_tree_") as root:
            cache = design_tree.DesignTreeCache(
                os.path.join(root, "tree.sqlite3"),
                account_key="offline",
            )
            cache.replace_skeleton(
                [
                    {"object_id": 1, "name": "通用件", "path": "通用件"},
                    {
                        "object_id": 2,
                        "name": "HT合同特殊",
                        "path": "HT合同特殊",
                    },
                    {
                        "object_id": 3,
                        "name": "HGB系列",
                        "path": "HT合同特殊/HGB系列",
                    },
                ],
                [],
            )
            cache.replace_folder_products(
                design_tree.folder_node_id("HT合同特殊/HGB系列"),
                [
                    {
                        "object_id": 20,
                        "identity": "03.HGB.001",
                        "name": "HGB产品",
                        "folder_paths": ["HT合同特殊/HGB系列"],
                    }
                ],
            )

            roots = cache.children(None)
            self.assertEqual(roots[0]["node_id"], design_tree.ROOT_NODE_ID)
            root_children = cache.children(design_tree.ROOT_NODE_ID)
            self.assertEqual(
                [row["name"] for row in root_children],
                ["HT合同特殊", "通用件"],
            )
            hgb_children = cache.children(
                design_tree.folder_node_id("HT合同特殊/HGB系列")
            )
            self.assertEqual(hgb_children[0]["identity"], "03.HGB.001")

            product_node = hgb_children[0]["node_id"]
            cache.replace_product_roots(
                [product_node],
                [
                    {
                        "object_id": 100,
                        "identity": "03.HGB.001",
                        "name": "HGB整机",
                    }
                ],
            )
            part = cache.children(product_node)[0]
            self.assertEqual(part["object_id"], 100)

            cache.replace_part_children(
                part["node_id"],
                [
                    {
                        "child_id": 101,
                        "child_identity": "04.HGB.001",
                        "child_name": "归属子件",
                        "reference": False,
                    },
                    {
                        "child_id": 102,
                        "child_identity": "04.HGB.002",
                        "child_name": "借用子件",
                        "reference": True,
                    },
                ],
            )
            children = cache.children(part["node_id"])
            self.assertEqual(len(children), 2)
            self.assertFalse(children[0]["reference"])
            self.assertTrue(children[1]["reference"])
            self.assertTrue(cache.has_children(part["node_id"]))
            self.assertGreater(cache.last_sync(), 0)
            path = cache.ancestor_path(children[0]["node_id"])
            self.assertEqual(
                [row["kind"] for row in path],
                ["root", "folder", "folder", "product", "part", "part"],
            )

    def test_account_cache_paths_are_isolated(self):
        with _support.temp_dir("design_tree_key_") as root:
            first = design_tree.account_cache_path(
                {
                    "server_ip": "192.0.2.1",
                    "server_port": 8900,
                    "user": "user-a",
                },
                root,
            )
            second = design_tree.account_cache_path(
                {
                    "server_ip": "192.0.2.1",
                    "server_port": 8900,
                    "user": "user-b",
                },
                root,
            )
        self.assertNotEqual(first, second)
        self.assertEqual(first.parent, second.parent)


if __name__ == "__main__":
    unittest.main()
