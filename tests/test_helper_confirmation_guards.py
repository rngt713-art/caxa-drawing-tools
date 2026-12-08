"""Run the helper's confirmation and linking guards with offline doubles."""

from pathlib import Path
import subprocess
import unittest

import _support
from test_helper_upload_context import CSC


@unittest.skipUnless(Path(CSC).is_file(), "Windows C# compiler required")
class HelperConfirmationGuardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        directory = _support.temp_dir("helper_guards_")
        root = cls.enterClassContext(directory)
        cls.exe = str(Path(root, "HelperGuards.exe"))
        source = Path(
            _support.APP_DIR, "caxa", "caxa_helper", "caxa_helper.cs"
        ).read_text(encoding="utf-8")
        confirmation_start = source.index("                    int uploadSequence =")
        confirmation_end = source.index("                    // 2)", confirmation_start)
        linking_start = source.index('            stage = "link_documents";')
        linking_end = source.index("            // A successful start call", linking_start)
        source_file = Path(root, "HelperGuards.cs")
        source_file.write_text(
            HARNESS.replace("__CONFIRMATION__", source[confirmation_start:confirmation_end])
            .replace("__LINKING__", source[linking_start:linking_end]),
            encoding="utf-8",
        )
        result = subprocess.run(
            [CSC, "/nologo", "/platform:x86", "/out:" + cls.exe, str(source_file)],
            capture_output=True,
        )
        if result.returncode:
            raise AssertionError(
                (result.stdout + result.stderr).decode("gbk", errors="replace")
            )

    def test_repeated_window_always_verifies_before_click(self):
        result = subprocess.run([self.exe, "dialog"], capture_output=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_incomplete_links_stop_workflow_with_document_evidence(self):
        for outcome in ("false", "null", "success"):
            with self.subTest(outcome=outcome):
                result = subprocess.run([self.exe, outcome], capture_output=True)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_helper_win32_entrypoint_button_guard_and_max_json_length(self):
        source = Path(
            _support.APP_DIR, "caxa", "caxa_helper", "caxa_helper.cs"
        ).read_text(encoding="utf-8")
        self.assertIn('EntryPoint = "SendMessageTimeoutW"', source)
        self.assertIn("MaxJsonLength = int.MaxValue", source)
        self.assertIn("ShowWindowAsync", source)
        self.assertIn("SetForegroundWindow", source)
        confirmation_start = source.index("if (dup != lastDup)")
        confirmation_end = source.index("// 2)", confirmation_start)
        confirmation = source[confirmation_start:confirmation_end]
        self.assertIn("ActivateAutoDialog(dup)", confirmation)
        click_start = source.index("static bool ClickChildContaining(")
        click_end = source.index("static readonly object _logLock", click_start)
        self.assertIn("IsButtonControl(h)", source[click_start:click_end])

    def test_low_level_import_uses_only_one_expected_class(self):
        source = Path(
            _support.APP_DIR, "caxa", "caxa_helper", "caxa_helper.cs"
        ).read_text(encoding="utf-8")
        start = source.index("string[] classes = new[] { targetClass };")
        end = source.index("if (dr == null && lowMaster != null)", start)
        low_import = source[start:end]
        self.assertIn("low_attempt_count", low_import)
        self.assertNotIn('classList.Add("Document")', low_import)
        self.assertNotIn('classList.Add("Drawing")', low_import)
        self.assertNotIn('classList.Add("CappDocument")', low_import)

    def test_2d_upload_reads_back_instead_of_blind_multi_path_fallback(self):
        source = Path(
            _support.APP_DIR, "caxa", "caxa_helper", "caxa_helper.cs"
        ).read_text(encoding="utf-8")
        start = source.index("bool skipLowImport = false;")
        end = source.index("CAXA.A5.EAP.CommonLibrary.Session.ObjectStore.ICaxObjectBase lowMaster", start)
        section = source[start:end]
        self.assertIn("skip_low_on_existing_duplicate", section)
        self.assertIn("attach_readback", section)
        self.assertNotIn("AttachFileAsChild", section)
        self.assertNotIn("DrawingType.Document", section)

    def test_find_dup_dialog_checks_visibility_case_and_skip_logging(self):
        source = Path(
            _support.APP_DIR, "caxa", "caxa_helper", "caxa_helper.cs"
        ).read_text(encoding="utf-8")
        start = source.index("static bool MatchesAutoTargetName(")
        end = source.index("static IntPtr FindSameUserLoginDialog(", start)
        section = source[start:end]
        self.assertIn("StringComparison.OrdinalIgnoreCase", section)
        self.assertIn("IsWindowVisible", section)
        self.assertIn("IsWindowEnabled", section)
        self.assertIn("IsDuplicateAppendAllowed", section)
        self.assertIn("skipReason", section)
        conf_start = source.index("int uploadSequence =")
        conf_end = source.index("// 2)", conf_start)
        self.assertNotIn('SetCheckBoxChecked(dup, "应用到所有")', source[conf_start:conf_end])

    def test_helper_unlink_enforces_require_reference_and_link_returns_class_id(self):
        source = Path(
            _support.APP_DIR, "caxa", "caxa_helper", "caxa_helper.cs"
        ).read_text(encoding="utf-8")
        unlink_start = source.index("static Dictionary<string, object> CmdUnlinkPartRelation(")
        unlink_end = source.index("static List<IEAPProductEntity> GetAllProductsList()", unlink_start)
        unlink_body = source[unlink_start:unlink_end]
        self.assertIn("require_reference", unlink_body)
        self.assertIn("!match.Reference", unlink_body)
        link_start = source.index("static Dictionary<string, object> CmdLinkPartCore(")
        link_end = source.index("static int Main(", link_start)
        self.assertIn('"link_class_id"', source[link_start:link_end])

    def test_select_option_and_click_primary_button_guards(self):
        source = Path(
            _support.APP_DIR, "caxa", "caxa_helper", "caxa_helper.cs"
        ).read_text(encoding="utf-8")
        sel_start = source.index("static bool SelectOptionAndVerify(")
        sel_end = source.index("static bool ClickUniqueChild(", sel_start)
        sel_body = source[sel_start:sel_end]
        self.assertIn("IsButtonControl(h)", sel_body)
        self.assertIn("BM_GETCHECK", sel_body)
        self.assertIn("WM_LBUTTONDOWN", sel_body)
        self.assertIn("WM_LBUTTONUP", sel_body)
        self.assertNotIn("BM_SETCHECK", sel_body)

        btn_start = source.index("static bool ClickDialogPrimaryButton(")
        btn_end = source.index("static bool ClickChildContaining(", btn_start)
        btn_body = source[btn_start:btn_end]
        self.assertIn("PostMessageW", btn_body)
        self.assertNotIn("SendMessageTimeoutPtr", btn_body)

        imp_start = source.index("// 2) “导入文件确认对话框”")
        imp_end = source.index("static AutomationElement FindAutomationElement(", imp_start)
        imp_body = source[imp_start:imp_end]
        self.assertIn("importClickedSeq != uploadSequence", imp_body)
        self.assertIn("IsWindowEnabled(dlg)", imp_body)
        self.assertIn("importClickedSeq = uploadSequence;", imp_body)


HARNESS = """
using System;
using System.Collections.Generic;
using CAXA.A5.EAP.CommonLibrary.Session.ObjectStore;

namespace CAXA.A5.EAP.CommonLibrary.Session.ObjectStore {
    class ICaxObject { public int ObjectId; }
}

class Harness {
    static int _uploadSequence = 1;
    static bool _autoEnabled = true;
    static bool nextSelection;
    static int selectionChecks, checkboxes, clicks;
    static void ConfirmLog(string message) { }
    static string SafeWindowTitle(IntPtr window) { return "duplicate"; }
    static string ActivateAutoDialog(IntPtr window) { return "activated"; }
    static bool IsDuplicateAppendAllowed(uint pid) { return _autoEnabled && pid == 1; }
    static IntPtr FindDupDialog(out string text, out uint pid, out string skipReason) {
        text = "dup";
        pid = 1;
        skipReason = "";
        return new IntPtr(77);
    }
    static bool SelectOptionAndVerify(IntPtr window, string label) {
        selectionChecks++;
        return nextSelection;
    }
    static bool ClickButton(IntPtr window, string label) {
        clicks++;
        return true;
    }

    static int CheckDialog() {
        int lastUploadSequence = -1;
        var lastDup = IntPtr.Zero;
        var dupOkClickedHwnd = IntPtr.Zero;
        int dupOkClickedSeq = -1;
        int dupClickFailCount = 0;
        var dupNextRetryAt = DateTime.MinValue;
        string lastDupSkip = "";
        bool beat = false;
        for (int ticks = 0; ticks < 7; ticks++) {
            nextSelection = ticks >= 2;
            if (ticks == 4) _uploadSequence++;
            __CONFIRMATION__
        }
        return selectionChecks == 4 && clicks == 2 ? 0 : 1;
    }

    class Link {
        public int ObjectId;
        public bool Accepted;
        public bool Insert() { return Accepted; }
    }

    class Store {
        readonly string outcome;
        public Store(string outcome) { this.outcome = outcome; }
        public ICaxObject RetrieveObject(short cls, int id) {
            return new ICaxObject { ObjectId = id };
        }
        public Link NewOneLevelLink(short cls, ICaxObject parent, ICaxObject child, object data) {
            if (child.ObjectId == 22 && outcome == "null") return null;
            return new Link {
                ObjectId = child.ObjectId + 100,
                Accepted = child.ObjectId != 22 || outcome == "success"
            };
        }
    }

    class Process {
        public bool Started, PerformerDesignated;
        public void designate_dynamic_performer(uint id, string def, string activity, int version, string performer) {
            PerformerDesignated = true;
        }
        public void start(uint id) { Started = true; }
    }

    static Dictionary<string, object> CheckLinks(string outcome, Process process) {
        var result = new Dictionary<string, object>();
        var store = new Store(outcome);
        var processObject = new ICaxObject();
        uint processId = 100, performerId = 66;
        string stage = "", processDefId = "2", activityDefId = "4";
        var uniqueDrawingIds = new List<int> { 11, 22 };
        var classIdByDocumentId = new Dictionary<int, int> { { 11, 1002 }, { 22, 1003 } };
        Func<string, Dictionary<string, object>> fail = message => {
            result["error"] = message;
            result["stage"] = stage;
            return result;
        };
        __LINKING__
        return result;
    }

    static int Main(string[] args) {
        if (args[0] == "dialog") return CheckDialog();
        var process = new Process();
        var result = CheckLinks(args[0], process);
        var links = (List<int>)result["document_link_ids"];
        if (args[0] == "success") {
            return process.Started && process.PerformerDesignated && links.Count == 2
                && !result.ContainsKey("failed_drawing_id") ? 0 : 2;
        }
        return !process.Started && !process.PerformerDesignated
            && links.Count == 1 && links[0] == 111
            && (string)result["stage"] == "link_documents"
            && (int)result["failed_drawing_id"] == 22
            && (int)result["failed_document_class_id"] == 1003 ? 0 : 3;
    }
}
"""
