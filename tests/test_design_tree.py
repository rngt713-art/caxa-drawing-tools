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

    def test_recursive_orphan_cleanup_and_preserve_products(self):
        with _support.temp_dir("design_tree_orphan_") as root:
            cache = design_tree.DesignTreeCache(
                os.path.join(root, "tree.sqlite3"),
                account_key="offline",
            )
            cache.replace_skeleton(
                [
                    {"object_id": 1, "name": "保留目录", "path": "保留目录"},
                    {"object_id": 2, "name": "淘汰目录", "path": "淘汰目录"},
                ],
                [],
            )
            keep_folder = design_tree.folder_node_id("保留目录")
            drop_folder = design_tree.folder_node_id("淘汰目录")
            cache.replace_folder_products(
                keep_folder,
                [{"object_id": 10, "identity": "P-KEEP", "name": "保留产品"}],
            )
            cache.replace_folder_products(
                drop_folder,
                [{"object_id": 20, "identity": "P-DROP", "name": "淘汰产品"}],
            )
            keep_prod = design_tree.product_node_id(10, "保留目录")
            drop_prod = design_tree.product_node_id(20, "淘汰目录")
            cache.replace_product_roots(
                [keep_prod],
                [{"object_id": 100, "identity": "K.ROOT", "name": "保留根"}],
            )
            cache.replace_product_roots(
                [drop_prod],
                [{"object_id": 200, "identity": "D.ROOT", "name": "淘汰根"}],
            )
            drop_root = design_tree.part_node_id(drop_prod, 200)
            cache.replace_part_children(
                drop_root,
                [{"child_id": 201, "child_identity": "D.C1", "child_name": "子1"}],
            )
            drop_child = design_tree.part_node_id(drop_root, 201)
            cache.replace_part_children(
                drop_child,
                [{"child_id": 202, "child_identity": "D.G1", "child_name": "孙1"}],
            )

            cache.replace_skeleton(
                [{"object_id": 1, "name": "保留目录", "path": "保留目录"}],
                [],
            )
            self.assertIsNotNone(cache.node(keep_prod))
            self.assertIsNotNone(cache.node(design_tree.part_node_id(keep_prod, 100)))
            self.assertIsNone(cache.node(drop_folder))
            self.assertIsNone(cache.node(drop_prod))
            self.assertIsNone(cache.node(drop_root))
            self.assertIsNone(cache.node(drop_child))
            self.assertIsNone(cache.node(design_tree.part_node_id(drop_child, 202)))
            self.assertTrue(cache.meta("folder_products_loaded:" + keep_folder))
            self.assertEqual(cache.meta("folder_products_loaded:" + drop_folder), "")

    def test_partial_paging_state_leaf_hint_clear_and_chunked_delete(self):
        with _support.temp_dir("design_tree_adv_") as root:
            cache = design_tree.DesignTreeCache(
                os.path.join(root, "tree.sqlite3"),
                account_key="offline",
            )
            cache.replace_skeleton(
                [
                    {"object_id": 1, "name": "CatA", "path": r"CatA\SubB"},
                    {"object_id": 2, "name": "CatA", "path": "CatA"},
                ],
                [],
            )
            sub_node = cache.node(design_tree.folder_node_id("CatA/SubB"))
            self.assertEqual(sub_node["parent_id"], design_tree.folder_node_id("CatA"))
            cache.replace_folder_products(
                sub_node["node_id"],
                [{"object_id": 10, "identity": "P10", "name": "产品10"}],
            )
            prod_node = design_tree.product_node_id(10, "CatA/SubB")
            cache.replace_product_roots(
                [prod_node],
                [{"object_id": 100, "identity": "01.100", "name": "根零件"}],
            )
            root_part = design_tree.part_node_id(prod_node, 100)

            cache.replace_part_children(
                root_part,
                [
                    {
                        "child_id": 101,
                        "child_identity": "01.101",
                        "child_name": "叶子件",
                        "has_children": False,
                        "link_id": 1,
                    }
                ],
                complete=False,
                total_count=2,
            )
            self.assertEqual(cache.node(root_part)["children_state"], "partial")
            self.assertEqual(
                cache.node(
                    design_tree.part_edge_node_id(root_part, 1037, 1)
                )["children_state"],
                "complete",
            )
            cache.append_part_children(
                root_part,
                [
                    {
                        "child_id": 101,
                        "child_identity": "01.101",
                        "child_name": "重复子件借用",
                        "reference": True,
                        "link_id": 2,
                    }
                ],
                complete=True,
                total_count=2,
            )
            self.assertEqual(cache.node(root_part)["children_state"], "complete")
            self.assertEqual(len(cache.children(root_part)), 2)
            self.assertIsNotNone(
                cache.node(design_tree.part_edge_node_id(root_part, 1037, 2))
            )

            bulk_folders = [
                {"object_id": 1000 + i, "name": f"Dir{i}", "path": f"Dir{i}"}
                for i in range(650)
            ]
            cache.replace_skeleton(bulk_folders, [], preserve_products=False)
            self.assertGreater(cache.count(), 600)
            cache.replace_skeleton([], [], preserve_products=False)
            self.assertEqual(cache.count(), 1)

            cache.replace_folder_products(
                design_tree.folder_node_id("CatA"),
                [{"object_id": 30, "identity": "P30", "name": "P30"}],
            )
            cache.clear()
            self.assertEqual(cache.count(), 0)
            self.assertEqual(
                cache.meta("folder_products_loaded:" + design_tree.folder_node_id("CatA")),
                "",
            )

            path_a = design_tree.account_cache_path(
                {"server_ip": "offline-fixture", "server_port": 1, "user": "offline-fixture", "fixture_root": os.path.join(root, "snapA")},
                root,
            )
            path_b = design_tree.account_cache_path(
                {"server_ip": "offline-fixture", "server_port": 1, "user": "offline-fixture", "fixture_root": os.path.join(root, "snapB")},
                root,
            )
            self.assertNotEqual(path_a, path_b)

    def test_sort_design_rows_ascii_alpha_and_caxa_order(self):
        rows = [
            {"node_id": "p_z", "kind": "product", "identity": "P01", "name": "Prod"},
            {"node_id": "f_zh", "kind": "folder", "identity": "中文目录", "name": "中文目录"},
            {"node_id": "f_lower", "kind": "folder", "identity": "aDir", "name": "aDir"},
            {"node_id": "f_upper_b", "kind": "folder", "identity": "BDir", "name": "BDir"},
            {"node_id": "f_upper_a", "kind": "folder", "identity": "ADir", "name": "ADir"},
            {
                "node_id": "pt_2",
                "kind": "part",
                "identity": "01.B",
                "name": "B件",
                "data": {"serial_no": 20, "link_id": 2},
            },
            {
                "node_id": "pt_1",
                "kind": "part",
                "identity": "01.a",
                "name": "a件",
                "data": {"serial_no": 5, "link_id": 1},
            },
            {
                "node_id": "pt_0",
                "kind": "part",
                "identity": "01.C",
                "name": "C件",
                "data": {"serial_no": 1, "link_id": 3},
            },
        ]

        ascii_asc = design_tree.sort_design_rows(rows, "ascii_asc")
        self.assertEqual(
            [r["node_id"] for r in ascii_asc],
            ["f_upper_a", "f_upper_b", "f_lower", "f_zh", "p_z", "pt_2", "pt_0", "pt_1"],
        )

        alpha_asc = design_tree.sort_design_rows(rows, "alpha_asc")
        self.assertEqual(
            [r["node_id"] for r in alpha_asc],
            ["f_upper_a", "f_lower", "f_upper_b", "f_zh", "p_z", "pt_1", "pt_2", "pt_0"],
        )

        ascii_desc = design_tree.sort_design_rows(rows, "ascii_desc")
        self.assertEqual(
            [r["node_id"] for r in ascii_desc],
            ["f_zh", "f_lower", "f_upper_b", "f_upper_a", "p_z", "pt_1", "pt_0", "pt_2"],
        )

        alpha_desc = design_tree.sort_design_rows(rows, "alpha_desc")
        self.assertEqual(
            [r["node_id"] for r in alpha_desc],
            ["f_zh", "f_upper_b", "f_lower", "f_upper_a", "p_z", "pt_0", "pt_2", "pt_1"],
        )

        caxa_ord = design_tree.sort_design_rows(rows, "caxa_order")
        self.assertEqual(
            [r["node_id"] for r in caxa_ord if r["kind"] == "part"],
            ["pt_0", "pt_1", "pt_2"],
        )

    def test_sort_filters_none_and_root_products_and_dedup_children_count(self):
        sorted_rows = design_tree.sort_design_rows(
            [None, {"node_id": "p1", "kind": "product", "identity": "P1", "name": "P1"}],
            "ascii_asc",
        )
        self.assertEqual([r["node_id"] for r in sorted_rows], ["p1"])

        product_rows = [
            {
                "node_id": "p114",
                "kind": "product",
                "identity": "03.OF.015-06012",
                "name": "OFT114",
            },
            {
                "node_id": "p110",
                "kind": "product",
                "identity": "",
                "name": "OFT110",
            },
            {
                "node_id": "p111",
                "kind": "product",
                "identity": "OFT111",
                "name": "OFT111",
            },
            {
                "node_id": "p115",
                "kind": "product",
                "identity": "03.OF.005-06012",
                "name": "OFT115",
            },
        ]
        self.assertEqual(
            [
                row["name"]
                for row in design_tree.sort_design_rows(
                    product_rows, "ascii_asc"
                )
            ],
            ["OFT110", "OFT111", "OFT114", "OFT115"],
        )
        self.assertEqual(
            [
                row["name"]
                for row in design_tree.sort_design_rows(
                    product_rows, "alpha_asc"
                )
            ],
            ["OFT110", "OFT111", "OFT114", "OFT115"],
        )

        with _support.temp_dir("design_tree_root_prod_") as root:
            cache = design_tree.DesignTreeCache(
                os.path.join(root, "tree.sqlite3"),
                account_key="offline",
            )
            cache.replace_skeleton([], [], preserve_products=False)
            cache.replace_folder_products(
                design_tree.ROOT_NODE_ID,
                [{"object_id": 77, "identity": "P77", "name": "RootProd"}],
            )
            self.assertIsNotNone(cache.node(design_tree.product_node_id(77, "")))

            prod_node = design_tree.product_node_id(77, "")
            cache.replace_product_roots(
                [prod_node],
                [{"object_id": 700, "identity": "01.700", "name": "RootPart"}],
            )
            part_node = design_tree.part_node_id(prod_node, 700)
            cache.replace_part_children(
                part_node,
                [
                    {"child_id": 701, "child_identity": "01.701", "child_name": "Sub"},
                    {"child_id": 701, "child_identity": "01.701", "child_name": "SubDup"},
                ],
                complete=True,
            )
            self.assertEqual(cache.node(part_node)["children_total"], 1)


if __name__ == "__main__":
    unittest.main()
