"""Phase A contract tests for CaxaHelper, CaxaBridge, FixtureBridge, and CaxaQueryService."""

from __future__ import annotations

import os
from pathlib import Path
import re
import shutil
import subprocess
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

import _support
from caxa.bridge import CaxaBridge, CaxaError, READ_COMMANDS
from part_context import (
    CancellationToken,
    PageCursor,
    PartBasic,
    PartContextResolver,
    PathEdge,
    ProductRef,
    ReadState,
    ReferenceState,
    RequestPriority,
)
from query_service import CaxaQueryService, QueryCancelledError


CSC = shutil.which("csc") or os.path.join(
    os.environ.get("WINDIR", r"C:\Windows"),
    "Microsoft.NET",
    "Framework",
    "v4.0.30319",
    "csc.exe",
)


class ScriptedBridge:
    """Minimal bridge returning scripted envelopes or raising scripted errors."""

    def __init__(self, handler):
        self.handler = handler
        self.calls: list[dict] = []
        self.aborted = False
        self.stopped = False
        self._session_generation = 0

    @property
    def session_generation(self) -> int:
        return self._session_generation

    def login(self, *_args, **_kwargs):
        self._session_generation += 1
        return {"ok": True, "logged_in": True}

    def stop(self):
        self.stopped = True

    def abort(self):
        self.aborted = True

    def call(self, cmd: dict, timeout: float = 0, idempotent=None):
        self.calls.append(dict(cmd))
        return self.handler(cmd, self)


def _connected_service(bridge, cache_root: str) -> CaxaQueryService:
    svc = CaxaQueryService(
        bridge_factory=lambda: bridge,
        cache_root=cache_root,
    )
    svc.connect(
        {
            "server_ip": "192.168.1.28",
            "server_port": 8900,
            "user": "Tester",
            "password": "",
        }
    )
    return svc


class HelperStaticAndCompiledContractTests(unittest.TestCase):
    def test_csharp_helper_source_contracts(self):
        source = _support.read_helper_source()
        self.assertIn("TryParseReferenceFlag(", source)
        self.assertIsNone(re.search(r"\bParseReferenceFlag\b", source))
        self.assertNotIn("bool.TryParse(referenceText", source)
        self.assertIn('case "part_basic_by_id":', source)
        self.assertIn('case "find_part_relation":', source)
        self.assertIn('case "ensure_part_name":', source)
        self.assertIn("CmdEnsurePlmComRegistered(req)", source)
        self.assertIn("_helperSessionGeneration", source)

        find_plm_section = source.split(
            "static string FindPlmComApiDll()", 1
        )[1].split(
            "static List<string> GetCaxaDependencyDirectories(", 1
        )[0]
        self.assertIn("GetCaxaRegistryInstallLocations()", find_plm_section)
        self.assertIn("IsX86PeFile(", find_plm_section)

        register_section = source.split(
            "static Dictionary<string, object> RegisterPlmCom(", 1
        )[1].split(
            "static Dictionary<string, object> CmdEnsurePlmComRegistered(", 1
        )[0]
        self.assertIn(
            "TryActivateExistingPlmCom(out verifyError)",
            register_section,
        )
        self.assertIn("post_registration_verified", register_section)
        self.assertIn("EnsureCaxaDependencyPath(dllPath)", register_section)

        ensure_section = source.split(
            "static Dictionary<string, object> CmdEnsurePlmComRegistered(", 1
        )[1].split(
            "static Dictionary<string, object> CmdLogin(", 1
        )[0]
        self.assertIn("RegisterPlmCom(force)", ensure_section)

        login_section = source.split(
            "static Dictionary<string, object> CmdLogin(", 1
        )[1].split(
            "static Dictionary<string, object> CmdLogout(", 1
        )[0]
        self.assertIn(
            "EnsureCaxaDependencyPath(FindPlmComApiDll())",
            login_section,
        )

        part_name_section = source.split(
            "static Dictionary<string, object> CmdEnsurePartName(", 1
        )[1].split(
            "static Dictionary<string, object> CmdCreateProduct(", 1
        )[0]
        self.assertIn("part.Name = requested", part_name_section)
        self.assertIn("part.Update()", part_name_section)
        self.assertIn("ensure_part_name:verify", part_name_section)
        self.assertIn("preserved_existing", part_name_section)

        basic_section = source.split(
            "static Dictionary<string, object> CmdPartBasicById(", 1
        )[1].split("static Dictionary<string, object> CmdPartInfo(", 1)[0]
        self.assertIn("_svc.GetPart(", basic_section)
        self.assertIn("Refresh()", basic_section)
        self.assertIn("Retrieve()", basic_section)
        for forbidden in (
            ".Children(",
            ".ParentParts(",
            ".ParentProducts(",
            "RetrieveAllLinksOfObject",
        ):
            self.assertNotIn(forbidden, basic_section)

        root_sql_section = source.split(
            "static Dictionary<string, object> CmdProductRootPartsSql(", 1
        )[1].split("static Dictionary<string, object> BuildPartChildRow(", 1)[0]
        self.assertIn("T_ProductPartLink", root_sql_section)
        self.assertIn("c.OBJ_ID AS link_id", root_sql_section)
        self.assertIn("c.CLASS_ID AS link_class_id", root_sql_section)
        self.assertIn("c.reference AS reference", root_sql_section)

        parents_sql_section = source.split(
            "static Dictionary<string, object> CmdPartParentsSql(", 1
        )[1].split("static Dictionary<string, object> CmdProductRootPartsSql(", 1)[0]
        self.assertIn("a.CLASS_ID AS LINK_CLASS_ID", parents_sql_section)

        search_sql_section = source.split(
            "static Dictionary<string, object> CmdSearchPartsSql(", 1
        )[1].split("static Dictionary<string, object> CmdQueryProduct(", 1)[0]
        self.assertIn("fetchLimit", search_sql_section)
        self.assertIn('"truncated"', search_sql_section)
        self.assertIn('"has_more"', search_sql_section)

        folder_section = source.split(
            "static Dictionary<string, object> CmdProductFolderPaths(", 1
        )[1].split("static Dictionary<string, object> CmdProductFolderIndex(", 1)[0]
        self.assertIn("force_refresh", folder_section)
        self.assertIn("built_at", folder_section)
        self.assertIn("session_generation", folder_section)
        self.assertIn("CanonicalProductFolderPaths(", folder_section)
        self.assertNotIn("RelatedProducts", folder_section)
        self.assertNotIn("EnsureProductFolderPaths", source)

        relation_section = source.split(
            "static Dictionary<string, object> CmdFindPartRelation(", 1
        )[1].split("static Dictionary<string, object> CmdLinkPartCore(", 1)[0]
        self.assertIn("TryFindPart2PartLinkByChildQuery(", relation_section)
        self.assertIn("FindPart2PartChild(", relation_section)
        self.assertIn('"part_relation_v1"', relation_section)

    @unittest.skipUnless(
        os.name == "nt" and os.path.isfile(CSC),
        "Windows C# compiler required",
    )
    def test_compiled_try_parse_reference_flag_behavior(self):
        source = _support.read_helper_source()
        start = source.index("    static bool TryParseReferenceFlag(")
        end = source.index("\n    }", start) + len("\n    }")
        method_src = source[start:end]
        harness = (
            "using System;\n"
            "class RefCheck {\n"
            + method_src
            + "\n"
            + """
    static void AssertValid(object raw, bool expected)
    {
        bool val;
        if (!TryParseReferenceFlag(raw, out val) || val != expected)
            throw new Exception("Expected " + expected + " for " + (raw ?? "null"));
    }
    static void AssertInvalid(object raw)
    {
        bool val;
        if (TryParseReferenceFlag(raw, out val))
            throw new Exception("Expected false/invalid for " + (raw ?? "null"));
    }
    static void Main()
    {
        AssertValid(false, false);
        AssertValid(true, true);
        AssertValid(0, false);
        AssertValid(1, true);
        AssertValid(0.0, false);
        AssertValid(1.0, true);
        AssertValid((decimal)0, false);
        AssertValid((decimal)1, true);
        AssertValid("false", false);
        AssertValid(" NO ", false);
        AssertValid("n", false);
        AssertValid("0", false);
        AssertValid("否", false);
        AssertValid("True", true);
        AssertValid(" YES ", true);
        AssertValid("y", true);
        AssertValid("1", true);
        AssertValid("是", true);

        AssertInvalid(null);
        AssertInvalid(DBNull.Value);
        AssertInvalid("");
        AssertInvalid("  ");
        AssertInvalid(-1);
        AssertInvalid(2);
        AssertInvalid(0.5);
        AssertInvalid(double.NaN);
        AssertInvalid(double.PositiveInfinity);
        AssertInvalid("2");
        AssertInvalid("-1");
        AssertInvalid("maybe");
    }
}
"""
        )
        with _support.temp_dir("ref_flag_cs_") as tmp:
            cs = Path(tmp) / "RefCheck.cs"
            exe = cs.with_suffix(".exe")
            cs.write_text(harness, encoding="utf-8-sig")
            subprocess.run(
                [CSC, "/nologo", "/platform:x86", "/out:" + str(exe), str(cs)],
                capture_output=True,
                text=True,
                encoding="mbcs",
                errors="replace",
                check=True,
                timeout=30,
            )
            res = subprocess.run(
                [str(exe)],
                capture_output=True,
                text=True,
                encoding="mbcs",
                errors="replace",
                timeout=30,
            )
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)

    @unittest.skipUnless(
        os.name == "nt" and os.path.isfile(CSC),
        "Windows C# compiler required",
    )
    def test_compiled_ensure_part_name_only_fills_blank_and_reads_back(self):
        source = _support.read_helper_source()
        start = source.index(
            "    static Dictionary<string, object> CmdEnsurePartName("
        )
        end = source.index(
            "\n    static Dictionary<string, object> CmdCreateProduct(",
            start,
        )
        method_src = source[start:end]
        harness = (
            "using System;\n"
            "using System.Collections.Generic;\n"
            """
class IEAPPartEntity {
    public string Name { get; set; }
    public int Updates;
    public bool ClearOnUpdate;
    public void Update() {
        Updates++;
        if (ClearOnUpdate) Name = "";
    }
}
class FakeService {
    public bool HasLogin = true;
    public IEAPPartEntity Part;
    public IEAPPartEntity GetPart(int id) { return Part; }
}
class EnsurePartNameHarness {
    static FakeService _svc;
    static Dictionary<string, object> Ok(object extra = null) {
        var result = new Dictionary<string, object> { { "ok", true } };
        if (extra != null)
            foreach (var pair in (Dictionary<string, object>)extra)
                result[pair.Key] = pair.Value;
        return result;
    }
    static Dictionary<string, object> Err(string message) {
        return new Dictionary<string, object> {
            { "ok", false }, { "error", message }
        };
    }
    static Dictionary<string, object> WriteError(
        string message, string stage, Dictionary<string, object> created = null,
        int objectId = 0, string detail = "") {
        var result = Err(message);
        result["stage"] = stage;
        result["partial"] = true;
        result["uncertain"] = true;
        return result;
    }
"""
            + method_src
            + """
    static Dictionary<string, object> Request(int id, string name) {
        return new Dictionary<string, object> {
            { "part_id", id }, { "name", name }
        };
    }
    static void Main() {
        _svc = new FakeService();
        _svc.Part = new IEAPPartEntity { Name = "" };
        var filled = CmdEnsurePartName(Request(7, "天然气压缩机系统"));
        if (!Convert.ToBoolean(filled["ok"]) ||
            !Convert.ToBoolean(filled["changed"]) ||
            Convert.ToString(filled["name"]) != "天然气压缩机系统" ||
            _svc.Part.Updates != 1)
            throw new Exception("blank name was not filled and verified");

        _svc.Part = new IEAPPartEntity { Name = "既有名称" };
        var kept = CmdEnsurePartName(Request(8, "新名称"));
        if (!Convert.ToBoolean(kept["ok"]) ||
            Convert.ToBoolean(kept["changed"]) ||
            !Convert.ToBoolean(kept["preserved_existing"]) ||
            Convert.ToString(kept["name"]) != "既有名称" ||
            _svc.Part.Updates != 0)
            throw new Exception("existing name was overwritten");

        _svc.Part = new IEAPPartEntity {
            Name = "", ClearOnUpdate = true
        };
        var failed = CmdEnsurePartName(Request(9, "无法回读"));
        if (Convert.ToBoolean(failed["ok"]) ||
            Convert.ToString(failed["stage"]) != "ensure_part_name:verify")
            throw new Exception("failed readback was reported as success");
    }
}
"""
        )
        with _support.temp_dir("ensure_part_name_cs_") as tmp:
            cs = Path(tmp) / "EnsurePartNameHarness.cs"
            exe = cs.with_suffix(".exe")
            cs.write_text(harness, encoding="utf-8-sig")
            subprocess.run(
                [
                    CSC,
                    "/nologo",
                    "/platform:x86",
                    "/out:" + str(exe),
                    str(cs),
                ],
                capture_output=True,
                text=True,
                encoding="mbcs",
                errors="replace",
                check=True,
                timeout=30,
            )
            result = subprocess.run(
                [str(exe)],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=30,
            )
            self.assertEqual(
                result.returncode,
                0,
                result.stdout + result.stderr,
            )


class PartReadPortEnvelopeTests(unittest.TestCase):
    def test_envelopes_distinguish_error_partial_empty_and_loaded(self):
        def handler(cmd, _b):
            name = cmd["cmd"]
            if name == "part_basic_by_id":
                pid = cmd["part_id"]
                if pid == 1:
                    return {
                        "ok": False,
                        "error": "part vanished",
                        "stage": "part_basic_by_id",
                        "detail": "COM 0x8004",
                    }
                if pid == 2:
                    return {
                        "ok": True,
                        "part": {
                            "object_id": 2,
                            "identity": "01.A",
                            "name": "零件A",
                        },
                        "complete": False,
                        "errors": ["Creator unreadable"],
                    }
                return {
                    "ok": True,
                    "part": {
                        "object_id": 3,
                        "class_id": 1019,
                        "identity": "01.B",
                        "name": "零件B",
                        "MaterialNo": "M-B",
                    },
                    "complete": True,
                    "errors": [],
                }
            if name == "part_parents_sql":
                pid = cmd["part_id"]
                if pid == 10:
                    return {"ok": True, "parents": [], "complete": True, "errors": []}
                if pid == 11:
                    return {
                        "ok": True,
                        "parents": [],
                        "complete": True,
                        "errors": ["partial read err"],
                    }
                if pid == 12:
                    return {
                        "ok": True,
                        "parents": [
                            {
                                "parent_id": 100,
                                "parent_identity": "01.TOP",
                                "parent_name": "顶层",
                                "reference": "unknown-val",
                                "link_id": 500,
                                "link_class_id": 1037,
                            },
                            {
                                "parent_id": 101,
                                "parent_identity": "01.OWN",
                                "parent_name": "归属父",
                                "reference": 0,
                                "link_id": 501,
                                "link_class_id": 1037,
                            },
                            {
                                "parent_id": 102,
                                "parent_identity": "01.BRW",
                                "parent_name": "借用父",
                                "reference": "是",
                                "link_id": 502,
                                "link_class_id": 1037,
                            },
                        ],
                        "complete": True,
                        "errors": [],
                    }
            if name == "related_objects":
                oid = cmd["object_id"]
                if oid == 20:
                    raise CaxaError("RPC error", stage="related_objects")
                if oid == 21:
                    return {"ok": True, "items": [], "complete": True}
                self.assertIn("folder_paths", cmd["properties"])
                return {
                    "ok": True,
                    "items": [
                        {
                            "class_name": "Product",
                            "object_id": 300,
                            "IdentityNo": "01",
                            "name": "通用件",
                            "folder_paths": ["V1"],
                        }
                    ],
                    "complete": True,
                }
            if name == "product_folder_index":
                return {
                    "ok": True,
                    "items": [{"object_id": 1, "name": "通用件", "path": "通用件"}],
                    "complete": False,
                    "errors": ["folder X timeout"],
                    "built_at": 1234.5,
                    "session_generation": 1,
                }
            raise AssertionError(f"unexpected {cmd}")

        with _support.temp_dir("port_env_") as tmp:
            bridge = ScriptedBridge(handler)
            svc = _connected_service(bridge, tmp)
            self.assertEqual(
                svc.account_key, "192.168.1.28|8900|tester"
            )

            # ok=false -> ERROR keeping stage & detail
            r_err = svc.part_basic_by_id(1)
            self.assertEqual(r_err.state, ReadState.ERROR)
            self.assertFalse(r_err.complete)
            self.assertEqual(r_err.metadata.get("stage"), "part_basic_by_id")
            self.assertEqual(r_err.metadata.get("detail"), "COM 0x8004")
            self.assertIn("part vanished", r_err.errors)

            # ok=true + complete=false + item -> PARTIAL
            r_partial = svc.part_basic_by_id(2)
            self.assertEqual(r_partial.state, ReadState.PARTIAL)
            self.assertFalse(r_partial.complete)
            self.assertEqual(r_partial.value.part_id, 2)

            # ok=true + complete=true -> LOADED
            r_ok = svc.part_basic_by_id(3)
            self.assertEqual(r_ok.state, ReadState.LOADED)
            self.assertTrue(r_ok.complete)
            self.assertEqual(r_ok.value.material_no, "M-B")

            # Confirmed empty -> EMPTY
            p_empty = svc.part_parents_read(10)
            self.assertEqual(p_empty.state, ReadState.EMPTY)
            self.assertTrue(p_empty.complete)

            # ok=true + errors + no items -> ERROR (never EMPTY!)
            p_err = svc.part_parents_read(11)
            self.assertEqual(p_err.state, ReadState.ERROR)
            self.assertFalse(p_err.complete)

            # 3-state reference + warning on UNKNOWN
            p_refs = svc.part_parents_read(12)
            self.assertEqual(p_refs.state, ReadState.LOADED)
            self.assertEqual(
                [e.reference_state for e in p_refs.value],
                [
                    ReferenceState.UNKNOWN,
                    ReferenceState.OWNER,
                    ReferenceState.BORROW,
                ],
            )
            self.assertTrue(p_refs.warnings)

            # part_products_read: failure must be ERROR, not EMPTY
            pr_err = svc.part_products_read(20)
            self.assertEqual(pr_err.state, ReadState.ERROR)
            self.assertFalse(pr_err.complete)
            pr_empty = svc.part_products_read(21)
            self.assertEqual(pr_empty.state, ReadState.EMPTY)
            self.assertTrue(pr_empty.complete)
            pr_ok = svc.part_products_read(22)
            self.assertEqual(pr_ok.state, ReadState.LOADED)
            self.assertEqual(pr_ok.value[0].product_id, 300)
            self.assertEqual(pr_ok.value[0].folder_paths, ("V1",))

            # product_folders_read: ok=true + complete=false + items -> PARTIAL
            folders_res = svc.product_folders_read()
            self.assertEqual(folders_res.state, ReadState.PARTIAL)
            self.assertFalse(folders_res.complete)
            self.assertEqual(folders_res.metadata.get("built_at"), 1234.5)
            svc.close()

    def test_search_parts_read_truncated_and_no_search_for_known_part_id(self):
        def handler(cmd, _b):
            if cmd["cmd"] == "search_parts_sql":
                return {
                    "ok": True,
                    "items": [
                        {"object_id": 10, "identity": "01.01", "name": "零件1"},
                    ],
                    "truncated": True,
                    "has_more": True,
                    "complete": True,
                }
            if cmd["cmd"] == "part_basic_by_id":
                return {
                    "ok": True,
                    "part": {"object_id": 10, "identity": "01.01", "name": "零件1"},
                    "complete": True,
                }
            raise AssertionError(f"unexpected {cmd}")

        with _support.temp_dir("port_search_") as tmp:
            bridge = ScriptedBridge(handler)
            svc = _connected_service(bridge, tmp)
            res = svc.search_parts_read("01.01", limit=1)
            self.assertEqual(res.state, ReadState.LOADED)
            self.assertTrue(res.truncated)
            self.assertIsNone(res.value.unique_candidate)

            # Resolver resolve(part_id=10) must use part_basic_by_id, never search_parts_sql
            bridge.calls.clear()
            resolver = PartContextResolver(svc)
            ctx = resolver.resolve(10, sections={"basic"})
            self.assertEqual(ctx.basic.state, ReadState.LOADED)
            self.assertEqual(
                [c["cmd"] for c in bridge.calls],
                ["part_basic_by_id"],
            )
            svc.close()


class PriorityGateAndCancellationTests(unittest.TestCase):
    def test_interactive_preempts_background_and_aging_prevents_starvation(self):
        gate_entered = threading.Event()
        release_first = threading.Event()
        order: list[str] = []
        lock = threading.Lock()

        def handler(cmd, _b):
            tag = cmd["tag"]
            if tag == "first":
                gate_entered.set()
                release_first.wait(timeout=5.0)
            with lock:
                order.append(tag)
            return {
                "ok": True,
                "part": {"object_id": 1, "identity": "01.1", "name": tag},
                "complete": True,
            }

        with _support.temp_dir("port_prio_") as tmp:
            bridge = ScriptedBridge(handler)
            svc = CaxaQueryService(
                bridge_factory=lambda: bridge,
                cache_root=tmp,
                max_consecutive_foreground=2,
                background_aging_seconds=10.0,
            )
            svc.connect(
                {
                    "server_ip": "127.0.0.1",
                    "server_port": 8900,
                    "user": "tester",
                    "password": "",
                }
            )

            t_first = threading.Thread(
                target=lambda: svc._call(
                    {"cmd": "part_basic_by_id", "tag": "first"},
                    priority=RequestPriority.INTERACTIVE,
                )
            )
            t_first.start()
            self.assertTrue(gate_entered.wait(timeout=2.0))

            # Queue 1 background, 1 visible_prefetch, and 3 interactive requests
            def run_req(tag, prio, token=None):
                try:
                    svc._call(
                        {"cmd": "part_basic_by_id", "tag": tag},
                        priority=prio,
                        token=token,
                    )
                except QueryCancelledError:
                    with lock:
                        order.append("cancelled:" + tag)

            t_bg = threading.Thread(
                target=run_req,
                args=("bg", RequestPriority.BACKGROUND),
            )
            t_vis = threading.Thread(
                target=run_req,
                args=("vis", RequestPriority.VISIBLE_PREFETCH),
            )
            t_fg1 = threading.Thread(
                target=run_req,
                args=("fg1", RequestPriority.INTERACTIVE),
            )
            t_fg2 = threading.Thread(
                target=run_req,
                args=("fg2", RequestPriority.INTERACTIVE),
            )
            t_fg3 = threading.Thread(
                target=run_req,
                args=("fg3", RequestPriority.INTERACTIVE),
            )
            cancel_tok = CancellationToken()
            t_canc = threading.Thread(
                target=run_req,
                args=("pre_cancel", RequestPriority.INTERACTIVE, cancel_tok),
            )

            t_bg.start()
            time.sleep(0.02)
            t_vis.start()
            time.sleep(0.02)
            t_fg1.start()
            time.sleep(0.02)
            t_fg2.start()
            time.sleep(0.02)
            t_fg3.start()
            time.sleep(0.02)
            t_canc.start()
            time.sleep(0.02)
            cancel_tok.cancel()
            time.sleep(0.02)

            release_first.set()
            for th in (t_first, t_bg, t_vis, t_fg1, t_fg2, t_fg3, t_canc):
                th.join(timeout=5.0)
                self.assertFalse(th.is_alive())

            # Cancelled waiter never called bridge or service.abort()
            self.assertFalse(bridge.aborted)
            self.assertFalse(bridge.stopped)
            self.assertNotIn("pre_cancel", [c.get("tag") for c in bridge.calls])
            self.assertIn("cancelled:pre_cancel", order)

            # Interactive fg1 & fg2 preempt bg, then max_consecutive_foreground=2
            # promotes bg before fg3 & vis!
            dispatched = [x for x in order if not x.startswith("cancelled:")]
            self.assertEqual(dispatched[0], "first")
            self.assertEqual(dispatched[1:3], ["fg1", "fg2"])
            self.assertEqual(dispatched[3], "bg")
            self.assertEqual(dispatched[4:], ["fg3", "vis"])
            svc.close()

    def test_token_cancellation_between_commands_does_not_abort_session(self):
        tok = CancellationToken()
        calls = []

        def handler(cmd, _b):
            if cmd["cmd"] == "download_document_version":
                out_dir = Path(cmd["output_dir"])
                out_dir.mkdir(parents=True, exist_ok=True)
                p = out_dir / "B.pdf"
                p.write_bytes(b"%PDF-123456")
                return {"ok": True, "file_path": str(p), "file_size": 11}
            if len(calls) == 0 or cmd["cmd"] == "part_children_sql":
                calls.append(cmd["cmd"])
                if len(calls) == 1:
                    tok.cancel()
            return {
                "ok": True,
                "children": [
                    {
                        "child_id": 201,
                        "child_identity": "01.C1",
                        "child_name": "子1",
                        "reference": False,
                        "link_id": 1,
                        "serial_no": 1,
                    }
                ],
                "has_more": True,
                "next_serial": 1,
                "next_link_id": 1,
                "complete": True,
            }

        with _support.temp_dir("port_tok_") as tmp:
            bridge = ScriptedBridge(handler)
            svc = _connected_service(bridge, tmp)
            docs_res = svc.document_sizes_read(
                [
                    {"object_id": 1, "class_id": 1002, "name": "A.pdf", "file_size": 100},
                    {"object_id": 2, "class_id": 1002, "name": "B.pdf", "file_size": 0},
                ],
                token=CancellationToken(),
            )
            self.assertEqual(docs_res.state, ReadState.LOADED)
            self.assertEqual(docs_res.value[(1002, 1)], 100)
            self.assertEqual(docs_res.value[(1002, 2)], 11)
            # Cancelled before download
            tok2 = CancellationToken()
            tok2.cancel()
            c_res = svc.part_basic_by_id(10, token=tok2)
            self.assertEqual(c_res.state, ReadState.CANCELLED)
            self.assertFalse(bridge.aborted)
            self.assertFalse(bridge.stopped)

            # Subsequent command on the SAME session works normally
            r_page1 = svc.part_children_read(10, cursor=PageCursor(limit=1), token=tok)
            self.assertEqual(r_page1.state, ReadState.LOADED)
            # Token is now cancelled -> second page stops without calling bridge or abort()
            r_page2 = svc.part_children_read(
                10,
                cursor=PageCursor(limit=1, after_serial=1, after_link_id=1),
                token=tok,
            )
            self.assertEqual(r_page2.state, ReadState.CANCELLED)
            self.assertEqual(len(calls), 1)
            self.assertFalse(bridge.aborted)
            self.assertFalse(bridge.stopped)
            svc.close()

    def test_service_session_generation_advances_on_transient_bridge_restart(self):
        class TransientSimBridge(CaxaBridge):
            def __init__(self):
                super().__init__()
                self.replies = []

            def _spawn(self):
                self._proc = SimpleNamespace(
                    stdin=Mock(),
                    stdout=Mock(),
                    stderr=Mock(),
                    poll=lambda: None,
                    terminate=lambda: None,
                    kill=lambda: None,
                    wait=lambda timeout=0: 0,
                )
                self._logged_in = False

            def _send_raw(self, _cmd):
                pass

            def _readline(self, _timeout):
                return self.replies.pop(0)

        with _support.temp_dir("port_gen_") as tmp:
            bridge = TransientSimBridge()
            bridge.replies = ['{"ok":true,"logged_in":true}']
            svc = _connected_service(bridge, tmp)
            gen1 = svc.session_generation
            self.assertEqual(gen1, 1)

            bridge.replies = [
                '{"ok":false,"error":"行为传播执行被终止"}',
                '{"ok":true,"logged_in":true}',
                '{"ok":true,"part":{"object_id":55,"identity":"01.55","name":"部件55"},"complete":true}',
            ]
            res = svc.part_basic_by_id(55)
            self.assertEqual(res.state, ReadState.LOADED)
            self.assertEqual(bridge.session_generation, 2)
            self.assertEqual(svc.session_generation, 2)
            self.assertEqual(res.session_generation, 2)
            svc.close()
            self.assertGreater(svc.session_generation, 2)


if __name__ == "__main__":
    unittest.main()
