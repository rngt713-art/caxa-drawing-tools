"""Compile the real helper link routines against a small offline CAXA double."""
import os
from pathlib import Path
import shutil
import subprocess
import unittest

import _support


CSC = shutil.which("csc") or os.path.join(
    os.environ.get("WINDIR", r"C:\Windows"),
    "Microsoft.NET", "Framework", "v4.0.30319", "csc.exe",
)


FAKE_CAXA = r"""
using System;
using System.Collections.Generic;
using CAXA.A5.EAP.CommonLibrary.Session.ObjectStore;

namespace CAXA.A5.EAP.CommonLibrary {
    class EAPLibEngine {
        public static EAPLibEngine Instance = new EAPLibEngine();
        public static FakeStore Store { get { return Instance.CurSession.ObjectStore; } }
        public FakeSession CurSession = new FakeSession();
    }
    class FakeSession {
        public FakeStore ObjectStore = new FakeStore();
        public MetaInfo.FakeMetaInfo MetaInfo = new MetaInfo.FakeMetaInfo();
    }
}
namespace CAXA.A5.EAP.CommonLibrary.MetaInfo {
    class ICaxClassBase { public short ClassId = 1040; }
    class FakeMetaInfo {
        public ICaxClassBase GetLinkClass(int left, int right) { return new ICaxClassBase(); }
    }
}
namespace CAXA.A5.EAP.CommonLibrary.Session.ObjectStore {
    enum EnumQueryRoleTypes { QueryRoleA = 1, QueryRoleB = 2 }
    enum EnumWhereOperatorTypes { OP_Equal = 1 }
    class FakeLinkClass { public short ClassId = 1037; }
    class FakeRawWhere {
        public string queried_class_role_name, class_name, role_name, property_name;
    }
    class FakeQueryWhere {
        public EnumQueryRoleTypes QueryRoleType;
        public string ClassName, PropertyName, OperatorValue;
        public EnumWhereOperatorTypes OperatorType;
        public FakeRawWhere RawQueryWhere = new FakeRawWhere();
    }
    class FakeQueryCondition {
        public short QueriedClassID;
        public List<FakeQueryWhere> Wheres = new List<FakeQueryWhere>();
        public void AddWhere(FakeQueryWhere w) { Wheres.Add(w); }
    }
    class FakeQueryResult {
        public object[] Items = new object[0];
        public System.Collections.IEnumerable GetAllObjectBases() { return Items; }
    }
    class FakeQuery {
        public FakeQueryCondition QueryCondition = new FakeQueryCondition();
        public FakeQueryResult QueryResult = new FakeQueryResult();
        public FakeStore Store;
        public bool Run() {
            QueryResult.Items = Store.ChildQueryLinks.ToArray();
            return true;
        }
    }
    class ICaxObject { public int ObjectId; }
    class ICaxLinkObject : ICaxObject {
        public ICaxObject RoleAObject, RoleBObject;
        public FakeLinkClass RefLinkClass = new FakeLinkClass();
        public bool Reference;
        public string GetValueAsString(string key) {
            if (string.Equals(key, "reference", StringComparison.OrdinalIgnoreCase))
                return Reference ? "true" : "false";
            return "";
        }
        public void SetValue(string name, object value) {
            if (name == "Reference" && CAXA.A5.EAP.CommonLibrary.EAPLibEngine.Store.ReferenceSetFails)
                throw new Exception("injected Reference assignment failure");
        }
        public bool Insert() {
            FakeStore store = CAXA.A5.EAP.CommonLibrary.EAPLibEngine.Store;
            store.Inserts++;
            return store.InsertResult;
        }
    }
    class FakeStore {
        public int Inserts;
        public bool InsertResult = true;
        public bool ReferenceSetFails;
        public bool UseChildQuery;
        public List<object> ChildQueryLinks = new List<object>();
        public Dictionary<int, ICaxObject> Objects = new Dictionary<int, ICaxObject>();
        public FakeQuery NewQuery() {
            if (!UseChildQuery) return null;
            return new FakeQuery { Store = this };
        }
        public FakeQueryWhere NewQueryWhere() { return new FakeQueryWhere(); }
        public ICaxObject RetrieveObject(short cls, int id) {
            return Objects.ContainsKey(id) ? Objects[id] : null;
        }
        public ICaxLinkObject NewOneLevelLink(short cls, ICaxObject parent, ICaxObject child, object data) {
            return new ICaxLinkObject { ObjectId = 99, RoleAObject = parent, RoleBObject = child };
        }
    }
}
class IEAPPart2PartEntity {
    public short ClassID = 1037;
    public int ObjectID = 98;
    public bool Reference;
    public int AssemblyQuantity;
    public IEAPPartEntity RefSubPart;
    public bool Deleted;
    public void Delete() { Deleted = true; }
}
class IEAPPartEntity : ICaxObject {
    public int ObjectID { get { return ObjectId; } }
    public string IdentityNo { get; set; }
    public int HighCalls;
    public int ChildrenCalls;
    public bool RefreshFails;
    public List<IEAPPart2PartEntity> Links = new List<IEAPPart2PartEntity>();
    public Func<IEAPPart2PartEntity> OnLink;
    public void Refresh() { if (RefreshFails) throw new Exception("injected refresh failure"); }
    public IEAPPart2PartEntity[] Children(object ignored) { ChildrenCalls++; return Links.FindAll(x => !x.Deleted).ToArray(); }
    public IEAPPart2PartEntity LinkSubPart(IEAPPartEntity child, IEAPPart2PartEntity condition) {
        HighCalls++;
        return OnLink == null ? null : OnLink();
    }
}
class IEAPPrd2PartEntity {
    public short ClassID = 1040;
    public int ObjectID = 97;
    public bool Reference;
    public IEAPPartEntity RefPart;
    public void Delete() { }
}
class IEAPProductEntity : ICaxObject {
    public int ObjectID { get { return ObjectId; } }
    public bool RefreshFails;
    public IEAPPrd2PartEntity[] Related = new IEAPPrd2PartEntity[0];
    public void Refresh() { if (RefreshFails) throw new Exception("injected product refresh failure"); }
    public IEAPPrd2PartEntity[] RelatedRootParts(IEAPPrd2PartEntity condition) { return Related; }
    public IEAPPrd2PartEntity LinkRelatedPart(IEAPPartEntity part, IEAPPrd2PartEntity condition) {
        return null;
    }
    public bool UnLinkPart(IEAPPartEntity part, IEAPPrd2PartEntity condition) {
        RefreshFails = true;
        return true;
    }
}
class IEAPProductFolderEntity {
    public int ObjectID = 88;
    public IEAPProductEntity[] RelatedProducts;
    public bool RefreshFails;
    public void Refresh() { if (RefreshFails) throw new Exception("injected folder refresh failure"); }
    public bool UnLinkProduct(IEAPProductEntity product) { RefreshFails = true; return true; }
}
class FakeService {
    public bool HasLogin = true;
    public IEAPPartEntity Parent = new IEAPPartEntity { ObjectId = 1 };
    public IEAPPartEntity Child = new IEAPPartEntity { ObjectId = 2 };
    public IEAPProductEntity Product = new IEAPProductEntity { ObjectId = 3 };
    public IEAPProductFolderEntity Folder = new IEAPProductFolderEntity();
    public IEAPPartEntity GetPart(int id) { return id == 1 ? Parent : Child; }
    public IEAPProductEntity GetProduct(int id) { return Product; }
    public IEAPPart2PartEntity NewPart2Part() { return new IEAPPart2PartEntity(); }
    public IEAPPrd2PartEntity NewPrd2Part() { return new IEAPPrd2PartEntity(); }
}
class Harness {
    static FakeService _svc = new FakeService();
    static List<IEAPProductEntity> GetAllProductsList() {
        return new List<IEAPProductEntity> { _svc.Product };
    }
    static IEAPProductFolderEntity FindProductFolderRecursive(string folder, out string path) {
        path = folder;
        return _svc.Folder;
    }
    static bool _deleteDialogAutoConfirm;
"""


DRIVER = r"""
    static void Check(bool value, string message) {
        if (!value) throw new Exception(message);
    }
    static int Main(string[] args) {
        FakeStore store = CAXA.A5.EAP.CommonLibrary.EAPLibEngine.Store;
        store.Objects[1] = _svc.Parent;
        store.Objects[2] = _svc.Child;
        store.Objects[3] = _svc.Product;
        var request = new Dictionary<string, object> {
            { "parent_id", 1 }, { "child_id", 2 }, { "product_id", 3 }, { "part_id", 2 },
            { "product_folder", "series" }, { "link_id", 98 }, { "link_class_id", 1038 }
        };
        switch (args[0]) {
            case "null-after-write":
            case "exception-after-write":
                _svc.Parent.OnLink = () => {
                    // This client's COM relationship does not expose RefSubPart.
                    _svc.Parent.Links.Add(new IEAPPart2PartEntity());
                    store.Objects[98] = new ICaxLinkObject {
                        RoleAObject = _svc.Parent, RoleBObject = _svc.Child
                    };
                    if (args[0] == "exception-after-write") throw new Exception("after write");
                    return null;
                };
                Check((int)CmdLinkPart(request)["link_id"] == 98, "did not recover existing relationship");
                Check(store.Inserts == 0, "duplicate low-level insert");
                break;
            case "unknown-after-write":
            case "unresolved-endpoint":
                _svc.Parent.OnLink = () => {
                    if (args[0] == "unknown-after-write") _svc.Parent.RefreshFails = true;
                    else _svc.Parent.Links.Add(new IEAPPart2PartEntity());
                    return null;
                };
                Check((bool)CmdLinkPart(request)["uncertain"], "unverifiable absence not reported");
                Check(store.Inserts == 0, "low-level insert with no absence evidence");
                break;
            case "confirmed-absence":
                store.ReferenceSetFails = true; // Default False preserves ownership.
                Check((bool)CmdLinkPart(request)["ok"], "compatibility fallback failed");
                Check(_svc.Parent.HighCalls == 1 && store.Inserts == 1, "fallback path was lost");
                break;
            case "borrow":
                request["reference"] = true;
                Check((bool)CmdLinkPart(request)["ok"], "borrow insert failed");
                Check(_svc.Parent.HighCalls == 0 && store.Inserts == 1, "borrow went through high-level link");
                break;
            case "borrow-reference-failed":
                request["reference"] = true;
                store.ReferenceSetFails = true;
                Check(!(bool)CmdLinkPart(request)["ok"], "untyped borrow falsely reported success");
                Check(_svc.Parent.HighCalls == 0 && store.Inserts == 0, "borrow inserted as ownership");
                break;
            case "product-insert-false":
                request["parent_id"] = 3;
                request["product_link"] = true;
                store.InsertResult = false;
                Check((bool)CmdLinkPart(request)["uncertain"], "Insert(false) reported success");
                Check(store.Inserts == 1, "product fallback not attempted");
                break;
            case "unlink-folder-readback":
                _svc.Folder.RelatedProducts = new[] { _svc.Product };
                Check((bool)CmdUnlinkProductFromFolder(request)["uncertain"], "folder unlink falsely confirmed");
                break;
            case "unlink-product-part-readback":
                _svc.Product.Related = new[] { new IEAPPrd2PartEntity { RefPart = _svc.Child } };
                Check((bool)CmdUnlinkProductPart(request)["uncertain"], "product-part unlink falsely confirmed");
                break;
            case "unlink-wrong-class":
                var link = new IEAPPart2PartEntity { RefSubPart = _svc.Child };
                _svc.Parent.Links.Add(link);
                Check(!(bool)CmdUnlinkPartRelation(request)["ok"] && !link.Deleted, "removed the wrong class");
                break;
            case "child-query-confirmed-absence":
                store.UseChildQuery = true;
                _svc.Child.IdentityNo = "04.CHILD";
                Check((bool)CmdLinkPart(request)["ok"], "child-query insert failed");
                Check(_svc.Parent.ChildrenCalls == 0, "scanned parent.Children(null) unnecessarily");
                Check(store.Inserts == 1, "low-level insert skipped");
                break;
            case "child-query-existing":
                store.UseChildQuery = true;
                _svc.Child.IdentityNo = "04.CHILD";
                store.ChildQueryLinks.Add(new ICaxLinkObject {
                    ObjectId = 98, RoleAObject = _svc.Parent, RoleBObject = _svc.Child, Reference = false
                });
                var existingRes = CmdLinkPart(request);
                Check((bool)existingRes["ok"] && (bool)existingRes["existing"], "did not detect existing child-query link");
                Check((int)existingRes["link_id"] == 98 && (short)existingRes["link_class_id"] == 1037, "wrong link metadata");
                Check(_svc.Parent.ChildrenCalls == 0 && store.Inserts == 0, "touched parent.Children or inserted duplicate");
                break;
            case "child-query-exception-recovery":
                store.UseChildQuery = true;
                _svc.Child.IdentityNo = "04.CHILD";
                _svc.Parent.OnLink = () => {
                    store.ChildQueryLinks.Add(new ICaxLinkObject {
                        ObjectId = 98, RoleAObject = _svc.Parent, RoleBObject = _svc.Child, Reference = false
                    });
                    throw new Exception("after write");
                };
                var recRes = CmdLinkPart(request);
                Check((bool)recRes["ok"] && (int)recRes["link_id"] == 98 && (bool)recRes["recovered_after_exception"], "failed O(1) recovery");
                Check(_svc.Parent.ChildrenCalls == 0 && store.Inserts == 0, "touched parent.Children or inserted duplicate");
                break;
            case "child-query-unreadable-endpoint":
                store.UseChildQuery = true;
                _svc.Child.IdentityNo = "04.CHILD";
                store.ChildQueryLinks.Add(new ICaxLinkObject {
                    ObjectId = 99, RoleAObject = null, RoleBObject = _svc.Child
                });
                var unRes = CmdLinkPart(request);
                Check((bool)unRes["uncertain"] && store.Inserts == 0 && _svc.Parent.ChildrenCalls == 0, "unreadable endpoint must fail closed without inserting");
                break;
            case "find-relation-child-query-existing":
                store.UseChildQuery = true;
                _svc.Child.IdentityNo = "04.CHILD";
                store.ChildQueryLinks.Add(new ICaxLinkObject {
                    ObjectId = 98, RoleAObject = _svc.Parent, RoleBObject = _svc.Child, Reference = true
                });
                var relExisting = CmdFindPartRelation(request);
                Check((bool)relExisting["ok"], "find_part_relation failed");
                Check(Convert.ToString(relExisting["contract"]) == "part_relation_v1", "wrong relation contract");
                Check((bool)relExisting["exists"] && (bool)relExisting["reference"], "existing borrow relation not returned");
                Check((int)relExisting["link_id"] == 98 && Convert.ToString(relExisting["source"]) == "child_query", "wrong relation metadata");
                Check(_svc.Parent.ChildrenCalls == 0, "find_part_relation scanned parent.Children unnecessarily");
                break;
            case "find-relation-child-query-absent":
                store.UseChildQuery = true;
                _svc.Child.IdentityNo = "04.CHILD";
                var relAbsent = CmdFindPartRelation(request);
                Check((bool)relAbsent["ok"] && !(bool)relAbsent["exists"] && relAbsent["reference"] == null, "absence was not clear");
                Check(_svc.Parent.ChildrenCalls == 0, "absence check scanned parent.Children unnecessarily");
                break;
            case "find-relation-parent-fallback":
                store.UseChildQuery = false;
                _svc.Parent.Links.Add(new IEAPPart2PartEntity {
                    ObjectID = 97, RefSubPart = _svc.Child, Reference = false
                });
                var relFallback = CmdFindPartRelation(request);
                Check((bool)relFallback["ok"] && (bool)relFallback["exists"] && !(bool)relFallback["reference"], "fallback relation read failed");
                Check((int)relFallback["link_id"] == 97 && Convert.ToString(relFallback["source"]) == "parent_fallback", "fallback metadata wrong");
                Check(_svc.Parent.ChildrenCalls == 1, "fallback did not use parent.Children exactly once");
                break;
            case "find-relation-unreadable-endpoint":
                store.UseChildQuery = true;
                _svc.Child.IdentityNo = "04.CHILD";
                store.ChildQueryLinks.Add(new ICaxLinkObject {
                    ObjectId = 99, RoleAObject = null, RoleBObject = _svc.Child
                });
                var relUnreadable = CmdFindPartRelation(request);
                Check(!(bool)relUnreadable["ok"] && _svc.Parent.ChildrenCalls == 0, "unreadable relation endpoint must fail closed");
                break;
            default:
                return 1;
        }
        return 0;
    }
}
"""


@unittest.skipUnless(os.name == "nt" and os.path.isfile(CSC), "Windows C# compiler required")
class HelperLinkReadbackTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = cls.enterClassContext(_support.temp_dir("helper_link_readback_"))
        source = Path(_support.APP_DIR, "caxa", "caxa_helper", "caxa_helper.cs").read_text(
            encoding="utf-8"
        )
        ok_and_error = source[source.index("    static Dictionary<string, object> Ok("):
                              source.index("    static Dictionary<string, object> AttrDict(")]
        unlink_begin = source.index("    static bool FolderHasProduct(")
        unlink_marker = source.index('{ "deleted_relation_only", true }', unlink_begin)
        unlink_end = source.index("    static ", unlink_marker)
        link_begin = source.index("    static Dictionary<string, object> CmdLinkPart(")
        link_end = source.index("    // CAXA's document import path", link_begin)
        cs = Path(cls.root, "LinkReadback.cs")
        cs.write_text(
            FAKE_CAXA + ok_and_error + source[unlink_begin:unlink_end] + source[link_begin:link_end] + DRIVER,
            encoding="utf-8",
        )
        cls.exe = str(Path(cls.root, "LinkReadback.exe"))
        result = subprocess.run(
            [CSC, "/nologo", "/platform:x86", "/out:" + cls.exe, str(cs)],
            capture_output=True, text=True, encoding="mbcs", errors="replace",
        )
        if result.returncode:
            raise AssertionError(result.stdout + result.stderr)

    def test_ownership_fallback_requires_confirmed_absence(self):
        self.check_cases(
            "null-after-write", "exception-after-write", "unknown-after-write",
            "unresolved-endpoint", "confirmed-absence",
        )

    def test_borrow_keeps_independent_low_level_write(self):
        self.check_cases("borrow", "borrow-reference-failed")

    def test_product_part_insert_failure_is_not_success(self):
        self.check_cases("product-insert-false")

    def test_hidden_unlink_requires_readback_and_exact_relation_identity(self):
        self.check_cases("unlink-folder-readback", "unlink-product-part-readback", "unlink-wrong-class")

    def test_child_query_avoids_parent_children_enumeration(self):
        self.check_cases(
            "child-query-confirmed-absence",
            "child-query-existing",
            "child-query-exception-recovery",
            "child-query-unreadable-endpoint",
        )

    def test_find_part_relation_uses_child_query_and_fail_safe_fallback(self):
        self.check_cases(
            "find-relation-child-query-existing",
            "find-relation-child-query-absent",
            "find-relation-parent-fallback",
            "find-relation-unreadable-endpoint",
        )

    def check_cases(self, *cases):
        for case in cases:
            with self.subTest(case=case):
                result = subprocess.run(
                    [self.exe, case], capture_output=True, text=True,
                    encoding="mbcs", errors="replace",
                )
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
