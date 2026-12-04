"""Compile the real CappDocument borrow routine against an offline EAP double."""

from __future__ import annotations

import os
import shutil
import subprocess
import unittest
from pathlib import Path

import _support


CSC = shutil.which("csc") or os.path.join(
    os.environ.get("WINDIR", r"C:\Windows"),
    "Microsoft.NET",
    "Framework",
    "v4.0.30319",
    "csc.exe",
)


FAKE_CAXA = r"""
using System;
using System.Collections.Generic;
using CAXA.A5.EAP.Common;

namespace CAXA.A5.EAP.Common {
    class CompositeEntity {
        public IEAPEntityBase Entity;
    }

    class IEAPEntityBase {
        public int ObjectID;
        public short ClassID;
    }

    class IEAPPart2DrawingEntity {
        public int ObjectID;
        public short ClassID = 1068;
        public bool Reference;
        public IEAPPartEntity Part;
        public IEAPDrawingEntity Drawing;
    }

    class IEAPDrawingEntity : IEAPEntityBase {
        public bool RefreshFails;
        public Dictionary<int, IEAPPart2DrawingEntity> Links =
            new Dictionary<int, IEAPPart2DrawingEntity>();
        public void Refresh() {
            if (RefreshFails) throw new Exception("document refresh failed");
        }
        public void Retrieve() { }
        public IEAPPart2DrawingEntity GetLink(IEAPPartEntity parent) {
            IEAPPart2DrawingEntity link;
            return Links.TryGetValue(parent.ObjectID, out link) ? link : null;
        }
    }

    class IEAPPartEntity : IEAPEntityBase {
        public string IdentityNo;
        public bool RefreshFails;
        public CompositeEntity[] Drawings = new CompositeEntity[0];
        public IEAPDrawingEntity SourceDocument;
        public int ReferenceCalls;
        public string ReferenceMode = "success";

        public void Refresh() {
            if (RefreshFails) throw new Exception("part refresh failed");
        }
        public void Retrieve() { }
        public CompositeEntity[] GetAllMaterDrawing() { return Drawings; }
        public bool ReferenceToMe(IEAPEntityBase pasted) {
            ReferenceCalls++;
            var document = (IEAPDrawingEntity)pasted;
            if (ReferenceMode == "throw-before") {
                throw new Exception("injected before write");
            }
            if (ReferenceMode == "success" ||
                ReferenceMode == "throw-after") {
                document.Links[ObjectID] = new IEAPPart2DrawingEntity {
                    ObjectID = 900 + ObjectID,
                    Reference = true,
                    Part = this,
                    Drawing = document
                };
                if (ReferenceMode == "throw-after") {
                    throw new Exception("injected after write");
                }
                return true;
            }
            if (ReferenceMode == "wrong-reference") {
                document.Links[ObjectID] = new IEAPPart2DrawingEntity {
                    ObjectID = 900 + ObjectID,
                    Reference = false,
                    Part = this,
                    Drawing = document
                };
                return true;
            }
            return false;
        }
    }
}

class FakeService {
    public bool HasLogin = true;
    public IEAPPartEntity Source = new IEAPPartEntity {
        ObjectID = 1, ClassID = 1019, IdentityNo = "03.SOURCE.MACHINE"
    };
    public IEAPPartEntity Target = new IEAPPartEntity {
        ObjectID = 2, ClassID = 1019, IdentityNo = "03.TARGET.MACHINE"
    };
    public IEAPDrawingEntity Document = new IEAPDrawingEntity {
        ObjectID = 10, ClassID = 1003
    };
    public IEAPPartEntity GetPart(int id) {
        if (id == 1) return Source;
        if (id == 2) return Target;
        return null;
    }
}

class Harness {
    static FakeService _svc = new FakeService();
"""


DRIVER = r"""
    static void Check(bool value, string message) {
        if (!value) throw new Exception(message);
    }

    static Dictionary<string, object> Request() {
        return new Dictionary<string, object> {
            { "source_part_id", 1 },
            { "target_part_id", 2 },
            { "document_id", 10 },
            { "class_id", 1003 }
        };
    }

    static void BindDocument() {
        _svc.Source.SourceDocument = _svc.Document;
        _svc.Source.Drawings = new[] {
            new CompositeEntity { Entity = _svc.Document }
        };
    }

    static int Main(string[] args) {
        BindDocument();
        var request = Request();
        switch (args[0]) {
            case "success":
                _svc.Target.ReferenceMode = "success";
                var ok = CmdBorrowProcessDocument(request);
                Check((bool)ok["ok"] && (bool)ok["borrowed"],
                    "successful borrow was not confirmed");
                Check((int)ok["link_id"] == 902,
                    "borrow link id was not returned");
                Check(_svc.Target.ReferenceCalls == 1,
                    "ReferenceToMe was not used exactly once");
                break;
            case "success-half-product":
                _svc.Target.IdentityNo = "02.TARGET.HALF";
                _svc.Target.ReferenceMode = "success";
                var half = CmdBorrowProcessDocument(request);
                Check((bool)half["ok"] && (bool)half["borrowed"],
                    "02 half-product borrow was not accepted");
                break;
            case "throw-after-write":
                _svc.Target.ReferenceMode = "throw-after";
                var recovered = CmdBorrowProcessDocument(request);
                Check((bool)recovered["ok"] && (bool)recovered["borrowed"],
                    "post-write exception was not recovered by readback");
                break;
            case "duplicate":
                _svc.Document.Links[2] = new IEAPPart2DrawingEntity {
                    ObjectID = 802, Reference = true,
                    Part = _svc.Target, Drawing = _svc.Document
                };
                var duplicate = CmdBorrowProcessDocument(request);
                Check((bool)duplicate["ok"] &&
                    (bool)duplicate["already_present"],
                    "existing borrow was not treated as an idempotent no-op");
                Check(_svc.Target.ReferenceCalls == 0,
                    "existing borrow was written again");
                break;
            case "ownership-conflict":
                _svc.Document.Links[2] = new IEAPPart2DrawingEntity {
                    ObjectID = 803, Reference = false,
                    Part = _svc.Target, Drawing = _svc.Document
                };
                var conflict = CmdBorrowProcessDocument(request);
                Check(!(bool)conflict["ok"],
                    "ownership relation was silently converted");
                Check(_svc.Target.ReferenceCalls == 0,
                    "ownership conflict reached the write");
                break;
            case "wrong-class":
                request["class_id"] = 1002;
                var wrongClass = CmdBorrowProcessDocument(request);
                Check(!(bool)wrongClass["ok"] &&
                    !(bool)wrongClass.ContainsKey("uncertain"),
                    "non-CappDocument write was not rejected");
                break;
            case "wrong-target":
                _svc.Target.IdentityNo = "01.NOT.MACHINE";
                var wrongTarget = CmdBorrowProcessDocument(request);
                Check(!(bool)wrongTarget["ok"],
                    "non-03 target was not rejected");
                Check(_svc.Target.ReferenceCalls == 0,
                    "non-03 target reached the write");
                break;
            case "unbound-document":
                _svc.Source.Drawings = new CompositeEntity[0];
                var unbound = CmdBorrowProcessDocument(request);
                Check(!(bool)unbound["ok"],
                    "document outside the source part was accepted");
                break;
            case "returned-false":
                _svc.Target.ReferenceMode = "false";
                var failed = CmdBorrowProcessDocument(request);
                Check((bool)failed["uncertain"],
                    "unconfirmed write was not marked uncertain");
                break;
            case "wrong-reference":
                _svc.Target.ReferenceMode = "wrong-reference";
                var wrongReference = CmdBorrowProcessDocument(request);
                Check((bool)wrongReference["uncertain"],
                    "Reference=false readback was not marked uncertain");
                break;
            default:
                return 2;
        }
        return 0;
    }
}
"""


@unittest.skipUnless(
    os.name == "nt" and os.path.isfile(CSC),
    "Windows C# compiler required",
)
class HelperDocumentBorrowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = cls.enterClassContext(
            _support.temp_dir("helper_document_borrow_")
        )
        source = Path(
            _support.APP_DIR,
            "caxa",
            "caxa_helper",
            "caxa_helper.cs",
        ).read_text(encoding="utf-8")
        response_helpers = source[
            source.index(
                "    static Dictionary<string, object> Ok("
            ):
            source.index(
                "    static Dictionary<string, object> AttrDict("
            )
        ]
        borrow_begin = source.index(
            "    static Dictionary<string, object> CmdBorrowProcessDocument("
        )
        borrow_end = source.index(
            "    static Dictionary<string, object> CmdDownloadDocumentVersion(",
            borrow_begin,
        )
        cs = Path(cls.root, "DocumentBorrow.cs")
        cs.write_text(
            FAKE_CAXA
            + response_helpers
            + source[borrow_begin:borrow_end]
            + DRIVER,
            encoding="utf-8",
        )
        cls.exe = str(Path(cls.root, "DocumentBorrow.exe"))
        result = subprocess.run(
            [
                CSC,
                "/nologo",
                "/platform:x86",
                "/out:" + cls.exe,
                str(cs),
            ],
            capture_output=True,
            text=True,
            encoding="mbcs",
            errors="replace",
        )
        if result.returncode:
            raise AssertionError(result.stdout + result.stderr)

    def test_borrow_uses_caxa_reference_and_requires_readback(self):
        self.check_cases(
            "success",
            "success-half-product",
            "throw-after-write",
            "returned-false",
            "wrong-reference",
        )

    def test_borrow_rejects_wrong_scope_and_conflicts(self):
        self.check_cases(
            "duplicate",
            "ownership-conflict",
            "wrong-class",
            "wrong-target",
            "unbound-document",
        )

    def check_cases(self, *cases):
        for case in cases:
            with self.subTest(case=case):
                result = subprocess.run(
                    [self.exe, case],
                    capture_output=True,
                    text=True,
                    encoding="mbcs",
                    errors="replace",
                )
                self.assertEqual(
                    result.returncode,
                    0,
                    result.stdout + result.stderr,
                )


if __name__ == "__main__":
    unittest.main()
