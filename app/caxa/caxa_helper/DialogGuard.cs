using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Text;
using System.Web.Script.Serialization;
using System.Windows.Automation;
using CAXA.A5.EAP.Common;
using CAXA.A5.EAP.Service;
using Microsoft.Win32;

partial class CaxaHelper
{
    // ---------- 自动确认“导入文件确认对话框” ----------
    [System.Runtime.InteropServices.DllImport("user32.dll", CharSet = System.Runtime.InteropServices.CharSet.Unicode)]
    static extern IntPtr FindWindowW(string lpClassName, string lpWindowName);
    [System.Runtime.InteropServices.DllImport("user32.dll")]
    static extern bool EnumChildWindows(IntPtr hWndParent, EnumWindowsProc lpEnumFunc, IntPtr lParam);
    [System.Runtime.InteropServices.DllImport("user32.dll")]
    static extern bool EnumWindows(EnumWindowsProc lpEnumFunc, IntPtr lParam);
    delegate bool EnumWindowsProc(IntPtr hWnd, IntPtr lParam);
    [System.Runtime.InteropServices.DllImport("user32.dll", CharSet = System.Runtime.InteropServices.CharSet.Unicode)]
    static extern IntPtr SendMessageTimeoutW(IntPtr hWnd, uint Msg, IntPtr wParam,
                                             System.Text.StringBuilder lParam, uint fuFlags,
                                             uint uTimeout, out IntPtr lpdwResult);
    [System.Runtime.InteropServices.DllImport("user32.dll", EntryPoint = "SendMessageTimeoutW", CharSet = System.Runtime.InteropServices.CharSet.Unicode)]
    static extern IntPtr SendMessageTimeoutPtr(IntPtr hWnd, uint Msg, IntPtr wParam,
                                               IntPtr lParam, uint fuFlags,
                                               uint uTimeout, out IntPtr lpdwResult);
    const uint WM_GETTEXT = 0x000D;
    const uint WM_GETTEXTLENGTH = 0x000E;
    const uint SMTO_ABORTIFHUNG = 0x0002;

    // 带超时地读窗口文本，避免目标线程不响应时卡死（同步 GetWindowText 会挂住）
    static string SafeWindowText(IntPtr h, int maxLen = 300)
    {
        try
        {
            IntPtr len;
            if (SendMessageTimeoutW(h, WM_GETTEXTLENGTH, IntPtr.Zero, null,
                                    SMTO_ABORTIFHUNG, 80, out len) == IntPtr.Zero)
                return "";
            int n = len.ToInt32();
            if (n <= 0) return "";
            if (n > maxLen) n = maxLen;
            var sb = new System.Text.StringBuilder(n + 2);
            IntPtr res;
            if (SendMessageTimeoutW(h, WM_GETTEXT, (IntPtr)(n + 1), sb,
                                    SMTO_ABORTIFHUNG, 80, out res) == IntPtr.Zero)
                return "";
            return sb.ToString();
        }
        catch { return ""; }
    }
    [System.Runtime.InteropServices.DllImport("user32.dll", CharSet = System.Runtime.InteropServices.CharSet.Unicode)]
    static extern int GetWindowTextW(IntPtr hWnd, System.Text.StringBuilder lpString, int nMaxCount);
    [System.Runtime.InteropServices.DllImport("user32.dll")]
    static extern IntPtr SendMessageW(IntPtr hWnd, uint Msg, IntPtr wParam, IntPtr lParam);
    [System.Runtime.InteropServices.DllImport("user32.dll")]
    static extern bool PostMessageW(IntPtr hWnd, uint Msg, IntPtr wParam, IntPtr lParam);
    [System.Runtime.InteropServices.DllImport("user32.dll", CharSet = System.Runtime.InteropServices.CharSet.Unicode)]
    static extern int GetClassNameW(IntPtr hWnd, System.Text.StringBuilder lpClassName, int nMaxCount);
    [System.Runtime.InteropServices.DllImport("user32.dll")]
    static extern IntPtr GetDlgItem(IntPtr hDlg, int nIDDlgItem);
    const uint BM_CLICK = 0x00F5;
    const uint WM_COMMAND = 0x0111;

    // 诊断用：列出所有顶层窗口及其子控件文本
    static Dictionary<string, object> CmdDumpWindows(Dictionary<string, object> a)
    {
        var list = new List<object>();
        EnumWindows(delegate(IntPtr h, IntPtr l)
        {
            var d = new Dictionary<string, object>();
            var tb = new System.Text.StringBuilder(300);
            GetWindowTextW(h, tb, 300);
            d["hwnd"] = h.ToInt64();
            d["title"] = tb.ToString();
            var kids = new List<string>();
            EnumChildWindows(h, delegate(IntPtr c, IntPtr l2)
            {
                var sb = new System.Text.StringBuilder(200);
                GetWindowTextW(c, sb, 200);
                if (sb.Length > 0) kids.Add(sb.ToString().Trim());
                return true;
            }, IntPtr.Zero);
            d["child_count"] = kids.Count;
            d["children"] = kids.Count > 25 ? kids.GetRange(0, 25) : kids;
            list.Add(d);
            return true;
        }, IntPtr.Zero);
        return Ok(new Dictionary<string, object> { { "count", list.Count }, { "windows", list } });
    }

    // 助手自己发起删除时置 true，用于自动点“是(Y)”，人手删除不受影响
    static volatile bool _deleteDialogAutoConfirm = false;

    // 自动确认的作用域：仅限“本次上传命令执行期间 + 精确匹配的重复对象框”。
    // CAXA 的重复对象对话框通常属于 CAXA 主进程，而不是 helper 本身；因此
    // 不能再用 helper PID 限制，必须依赖标题、正文、目标文件名和上传作用域
    // 四重约束，避免点击其他 CAXA 窗口。
    [System.Runtime.InteropServices.DllImport("user32.dll")]
    static extern uint GetWindowThreadProcessId(IntPtr hWnd, out uint lpdwProcessId);
    [System.Runtime.InteropServices.DllImport("user32.dll")]
    static extern bool ShowWindowAsync(IntPtr hWnd, int nCmdShow);
    [System.Runtime.InteropServices.DllImport("user32.dll")]
    static extern bool BringWindowToTop(IntPtr hWnd);
    [System.Runtime.InteropServices.DllImport("user32.dll")]
    static extern bool SetForegroundWindow(IntPtr hWnd);
    [System.Runtime.InteropServices.DllImport("user32.dll")]
    static extern IntPtr SetFocus(IntPtr hWnd);
    [System.Runtime.InteropServices.DllImport("user32.dll")]
    static extern bool IsWindowVisible(IntPtr hWnd);
    [System.Runtime.InteropServices.DllImport("user32.dll")]
    static extern bool IsWindowEnabled(IntPtr hWnd);
    [System.Runtime.InteropServices.DllImport("user32.dll")]
    static extern IntPtr GetForegroundWindow();
    [System.Runtime.InteropServices.DllImport("user32.dll")]
    static extern int GetDlgCtrlID(IntPtr hWnd);
    const uint BM_GETCHECK = 0x00F0;
    const uint WM_LBUTTONDOWN = 0x0201;
    const uint WM_LBUTTONUP = 0x0202;
    const int MK_LBUTTON = 0x0001;
    const int SW_RESTORE = 9;

    static readonly object _autoLock = new object();
    static volatile bool _autoEnabled = false;
    static string _autoMode = "";
    static string _autoRequestId = "";
    static string _autoTargetName = "";
    static bool _autoAllowDuplicateAppend = false;
    static DateTime _autoDeadline = DateTime.MinValue;

    static string GetAutoTargetName()
    {
        lock (_autoLock)
        {
            return _autoTargetName ?? "";
        }
    }

    static uint CurrentProcessId()
    {
        try { return (uint)System.Diagnostics.Process.GetCurrentProcess().Id; }
        catch { return 0; }
    }

    static Dictionary<string, object> CmdSetAutoConfirm(Dictionary<string, object> a)
    {
        bool enabled = a.ContainsKey("enabled") && Convert.ToBoolean(a["enabled"]);
        if (!enabled)
        {
            lock (_autoLock)
            {
                _autoEnabled = false;
                _autoMode = "";
                _autoRequestId = "";
                _autoTargetName = "";
                _autoAllowDuplicateAppend = false;
                _autoDeadline = DateTime.MinValue;
            }
            ConfirmLog("auto-confirm disabled");
            return Ok(new Dictionary<string, object> { { "enabled", false } });
        }
        string mode = a.ContainsKey("mode") ? Convert.ToString(a["mode"]) : "";
        if (mode != "append_iteration")
        {
            var resp = Err("unsupported auto-confirm mode: " + mode);
            resp["stage"] = "auto_confirm";
            return resp;
        }
        string reqId = a.ContainsKey("request_id") ? Convert.ToString(a["request_id"]) : "";
        string targetName = a.ContainsKey("target_name")
            ? Convert.ToString(a["target_name"]).Trim()
            : "";
        bool allowDuplicateAppend =
            !a.ContainsKey("allow_duplicate_append")
            || a["allow_duplicate_append"] == null
            || Convert.ToBoolean(a["allow_duplicate_append"]);
        lock (_autoLock)
        {
            _autoMode = mode;
            _autoRequestId = reqId;
            _autoTargetName = targetName;
            _autoAllowDuplicateAppend = allowDuplicateAppend;
            _autoDeadline = DateTime.Now.AddSeconds(120);
            _autoEnabled = true;
        }
        ConfirmLog("auto-confirm enable request=" + reqId
                   + " target=" + targetName
                   + " allow_dup=" + allowDuplicateAppend
                   + " pid=" + CurrentProcessId());
        return Ok(new Dictionary<string, object>
        {
            { "enabled", true },
            { "mode", mode },
            { "request_id", reqId },
            { "target_name", targetName },
            { "allow_duplicate_append", allowDuplicateAppend },
            { "process_id", CurrentProcessId() },
            { "dialog_fingerprint_scoped", true }
        });
    }

    static bool IsAutoTargetAllowed(uint pid)
    {
        // 只允许本 helper 自己的窗口；2011 现场日志确认重复框 PID 与 helper
        // 相同。即使文本指纹一致，也绝不跨进程点击用户手动发起的对话框。
        if (!_uploadInProgress) return false;
        lock (_autoLock)
        {
            if (!_autoEnabled) return false;
            if (DateTime.Now > _autoDeadline) return false;
            if (_autoMode != "append_iteration") return false;
        }
        return pid != 0 && pid == CurrentProcessId();
    }

    static bool IsDuplicateAppendAllowed(uint pid)
    {
        if (!IsAutoTargetAllowed(pid)) return false;
        lock (_autoLock)
        {
            return _autoAllowDuplicateAppend;
        }
    }

    static string SafeWindowTitle(IntPtr hWnd)
    {
        return SafeWindowText(hWnd, 300);
    }

    // 唯一命中且通过上传作用域校验后，先恢复并激活对话框。CAXA 在某些机器
    // 上会让模态框留在后台或最小化；未渲染的 UIA 子树可能读取不到控件。
    static string ActivateAutoDialog(IntPtr hWnd)
    {
        bool visibleBefore = false;
        bool foregroundBefore = false;
        try { visibleBefore = IsWindowVisible(hWnd); } catch { }
        try { foregroundBefore = GetForegroundWindow() == hWnd; } catch { }

        if (visibleBefore && foregroundBefore)
        {
            System.Threading.Thread.Sleep(30);
            bool visibleNow = false;
            bool foregroundNow = false;
            try { visibleNow = IsWindowVisible(hWnd); } catch { }
            try { foregroundNow = GetForegroundWindow() == hWnd; } catch { }
            return "visible_before=" + visibleBefore
                + " restored=False"
                + " raised=False"
                + " foreground_call=True"
                + " visible_after=" + visibleNow
                + " is_foreground=" + foregroundNow;
        }

        bool restored = ShowWindowAsync(hWnd, SW_RESTORE);
        bool raised = BringWindowToTop(hWnd);
        bool foreground = SetForegroundWindow(hWnd);
        try { SetFocus(hWnd); } catch { }
        System.Threading.Thread.Sleep(120);

        bool visibleAfter = false;
        bool isForeground = false;
        try { visibleAfter = IsWindowVisible(hWnd); } catch { }
        try { isForeground = GetForegroundWindow() == hWnd; } catch { }
        return "visible_before=" + visibleBefore
            + " restored=" + restored
            + " raised=" + raised
            + " foreground_call=" + foreground
            + " visible_after=" + visibleAfter
            + " is_foreground=" + isForeground;
    }

    static IntPtr FindOwnedWindowByTitle(string title)
    {
        IntPtr found = IntPtr.Zero;
        uint selfPid = CurrentProcessId();
        if (selfPid == 0) return IntPtr.Zero;
        EnumWindows(delegate(IntPtr h, IntPtr l)
        {
            uint pid;
            GetWindowThreadProcessId(h, out pid);
            if (pid != selfPid) return true;
            if (string.Equals(SafeWindowTitle(h).Trim(), title, StringComparison.Ordinal))
            {
                found = h;
                return false;
            }
            return true;
        }, IntPtr.Zero);
        return found;
    }

    static bool MatchesAutoTargetName(string joined, string targetName)
    {
        string target = (targetName ?? "").Trim();
        if (target.Length == 0) return true;
        if (string.IsNullOrEmpty(joined)) return false;
        if (joined.IndexOf(target, StringComparison.OrdinalIgnoreCase) >= 0)
            return true;
        if (target.EndsWith(".pdf", StringComparison.OrdinalIgnoreCase))
        {
            string stem = target.Substring(0, target.Length - 4).Trim();
            if (stem.Length > 0 &&
                joined.IndexOf(stem, StringComparison.OrdinalIgnoreCase) >= 0)
                return true;
        }
        return false;
    }

    // 按子控件文本找“对象已经存在提示框”；多处命中或进程不符时一律不点。
    static IntPtr FindDupDialog(
        out string childTexts,
        out uint ownerPid,
        out string skipReason)
    {
        IntPtr found = IntPtr.Zero;
        string texts = "";
        uint pid = 0;
        int matches = 0;
        var skips = new List<string>();
        string targetName = GetAutoTargetName();
        uint selfPid = CurrentProcessId();
        EnumWindows(delegate(IntPtr h, IntPtr l)
        {
            if (SafeWindowTitle(h).Trim() != "对象已经存在提示框") return true;
            uint hpid = 0;
            GetWindowThreadProcessId(h, out hpid);
            bool visible = false;
            bool enabled = false;
            try { visible = IsWindowVisible(h); } catch { }
            try { enabled = IsWindowEnabled(h); } catch { }
            var parts = new List<string>();
            EnumChildWindows(h, delegate(IntPtr c, IntPtr l2)
            {
                string s = SafeWindowText(c, 1000);
                if (s.Length > 0) parts.Add(s.Trim());
                return true;
            }, IntPtr.Zero);
            string joined = string.Join(" | ", parts.ToArray());
            if (!visible || !enabled)
            {
                skips.Add("not_ready(hwnd=" + h + ",vis=" + visible
                          + ",en=" + enabled + ",pid=" + hpid + ")");
                return true;
            }
            if (!joined.Contains("在数据库中已经存在") ||
                !joined.Contains("追加新的版次"))
            {
                skips.Add("body_mismatch(hwnd=" + h + ",pid=" + hpid
                          + ",text=" + joined + ")");
                return true;
            }
            if (!MatchesAutoTargetName(joined, targetName))
            {
                skips.Add("target_mismatch(hwnd=" + h + ",target=" + targetName
                          + ",text=" + joined + ")");
                return true;
            }
            if (!IsDuplicateAppendAllowed(hpid))
            {
                bool allowDup;
                bool enabledFlag;
                lock (_autoLock)
                {
                    allowDup = _autoAllowDuplicateAppend;
                    enabledFlag = _autoEnabled;
                }
                skips.Add("scope_denied(hwnd=" + h + ",pid=" + hpid
                          + ",self=" + selfPid
                          + ",upload=" + _uploadInProgress
                          + ",auto=" + enabledFlag
                          + ",allow_dup=" + allowDup + ")");
                return true;
            }
            matches++;
            if (matches == 1)
            {
                found = h;
                texts = joined;
                pid = hpid;
            }
            return true;
        }, IntPtr.Zero);
        if (matches != 1)
        {
            if (matches > 1)
            {
                skips.Add("multiple_matches(" + matches + ")");
                texts = "";
            }
            found = IntPtr.Zero;
            pid = 0;
        }
        childTexts = texts;
        ownerPid = pid;
        skipReason = skips.Count > 0 ? string.Join("; ", skips.ToArray()) : "";
        return found;
    }

    // CAXA 客户端已登录同一账号时，helper 再以该账号登录会弹出固定提示：
    // “同一个用户已经登陆 / 错误号：0x83060607”。只匹配这两个文本同时存在
    // 且标题为“提示框”的唯一窗口，避免影响其他错误提示。
    static IntPtr FindSameUserLoginDialog(out string childTexts, out uint ownerPid)
    {
        IntPtr found = IntPtr.Zero;
        string texts = "";
        uint pid = 0;
        int matches = 0;
        uint selfPid = CurrentProcessId();
        EnumWindows(delegate(IntPtr h, IntPtr l)
        {
            uint hpid;
            GetWindowThreadProcessId(h, out hpid);
            if (selfPid == 0 || hpid != selfPid) return true;
            if (SafeWindowTitle(h).Trim() != "提示框") return true;
            var parts = new List<string>();
            EnumChildWindows(h, delegate(IntPtr c, IntPtr l2)
            {
                string s = SafeWindowText(c, 300);
                if (s.Length > 0) parts.Add(s.Trim());
                return true;
            }, IntPtr.Zero);
            string joined = string.Join(" | ", parts.ToArray());
            if (!joined.Contains("同一个用户已经登") ||
                !joined.ToUpperInvariant().Contains("0X83060607"))
                return true;
            matches++;
            if (matches == 1)
            {
                found = h;
                texts = joined;
                pid = hpid;
            }
            return true;
        }, IntPtr.Zero);
        if (matches != 1)
        {
            found = IntPtr.Zero;
            if (matches > 1) texts = "";
            pid = 0;
        }
        childTexts = texts;
        ownerPid = pid;
        return found;
    }

    static void StartDialogAutoConfirmer()
    {
        ConfirmLog("auto-confirmer thread starting");
        var t = new System.Threading.Thread(() =>
        {
            ConfirmLog("auto-confirmer thread started（默认空闲，等待 set_auto_confirm）");
            IntPtr lastDel = IntPtr.Zero;
            IntPtr lastDup = IntPtr.Zero;
            IntPtr dupOkClickedHwnd = IntPtr.Zero;
            int dupOkClickedSeq = -1;
            int dupClickFailCount = 0;
            DateTime dupNextRetryAt = DateTime.MinValue;
            string lastDupSkip = "";
            IntPtr lastImport = IntPtr.Zero;
            int importClickedSeq = -1;
            IntPtr lastSameUserLogin = IntPtr.Zero;
            int lastUploadSequence = -1;
            int ticks = 0;
            while (true)
            {
                ticks++;
                bool beat = (ticks % 40 == 0);
                try
                {
                    // 0) 删除确认框（仅助手自己发起删除时处理）
                    IntPtr del = FindOwnedWindowByTitle("协同管理");
                    if (del != IntPtr.Zero && del != lastDel)
                    {
                        if (_deleteDialogAutoConfirm)
                        {
                            lastDel = del;
                            ConfirmLog("发现删除确认框: " + DescribeChildren(del));
                            bool yes = ClickChildContaining(del, "是");
                            ConfirmLog("删除确认“是”点击=" + yes);
                        }
                    }
                    if (del == IntPtr.Zero) lastDel = IntPtr.Zero;

                    // 0.5) 同一账号已登录提示：精确匹配文本和错误码后点“确定”。
                    string sameUserTexts;
                    uint sameUserPid;
                    IntPtr sameUser = FindSameUserLoginDialog(
                        out sameUserTexts, out sameUserPid);
                    if (sameUser != IntPtr.Zero && sameUser != lastSameUserLogin)
                    {
                        if (_loginInProgress && sameUserPid == CurrentProcessId())
                        {
                            lastSameUserLogin = sameUser;
                            bool okBtn = ClickDialogPrimaryButton(sameUser, "确定");
                            ConfirmLog("同一账号已登录提示框 控件=" + sameUserTexts
                                       + " 确定点击=" + okBtn);
                        }
                        else
                        {
                            ConfirmLog("忽略非当前 login 作用域的同一账号提示 pid="
                                       + sameUserPid + " 控件=" + sameUserTexts);
                        }
                    }
                    if (sameUser == IntPtr.Zero) lastSameUserLogin = IntPtr.Zero;

                    // 1) 重复对象对话框：只在本次请求窗口内、且属于已锁定进程时处理，
                    // 每次上传对同一重复框最多只触发一次“确定”，防止后台轮询连点刷出多版次。
                    int uploadSequence = _uploadSequence;
                    if (uploadSequence != lastUploadSequence)
                    {
                        lastUploadSequence = uploadSequence;
                        lastDup = IntPtr.Zero;
                        dupOkClickedHwnd = IntPtr.Zero;
                        dupOkClickedSeq = -1;
                        dupClickFailCount = 0;
                        dupNextRetryAt = DateTime.MinValue;
                        lastDupSkip = "";
                    }
                    string dupTexts;
                    uint dupPid;
                    string dupSkip;
                    IntPtr dup = FindDupDialog(out dupTexts, out dupPid, out dupSkip);
                    if (beat)
                    {
                        ConfirmLog("heartbeat ticks=" + ticks + " auto=" + _autoEnabled
                                   + " dup=" + dup
                                   + (dup != IntPtr.Zero ? " pid=" + dupPid + " 控件=" + dupTexts : "")
                                   + (!string.IsNullOrEmpty(dupSkip) ? " skip=" + dupSkip : ""));
                    }
                    if (dup == IntPtr.Zero && !string.IsNullOrEmpty(dupSkip) && dupSkip != lastDupSkip)
                    {
                        lastDupSkip = dupSkip;
                        ConfirmLog("跳过重复对象对话框 " + dupSkip);
                    }
                    if (dup != IntPtr.Zero)
                    {
                        lastDupSkip = "";
                        if (dupOkClickedSeq == uploadSequence || dup == dupOkClickedHwnd)
                        {
                            if (beat)
                            {
                                ConfirmLog("重复对象对话框已点击过确定，等待关闭 hwnd=" + dup
                                           + " seq=" + uploadSequence);
                            }
                            System.Threading.Thread.Sleep(120);
                            continue;
                        }
                        if (dup != lastDup)
                        {
                            lastDup = dup;
                            dupClickFailCount = 0;
                            dupNextRetryAt = DateTime.MinValue;
                            ConfirmLog("激活重复对象对话框 hwnd=" + dup
                                       + " " + ActivateAutoDialog(dup));
                            ConfirmLog("发现重复对象对话框 hwnd=" + dup + " pid=" + dupPid
                                       + " 标题=" + SafeWindowTitle(dup) + " 控件=" + dupTexts);
                        }
                        // 每次点击“确定”前都回读选项；单文件上传不勾选“应用到所有”，
                        // 避免在同会话后续上传中静默跳过弹窗判定。
                        bool selected = SelectOptionAndVerify(dup, "追加新的版次");
                        ConfirmLog("“在现有版本上追加新的版次”选中=" + selected);
                        if (!selected)
                        {
                            System.Threading.Thread.Sleep(150);
                            continue;
                        }
                        if (DateTime.Now < dupNextRetryAt)
                        {
                            System.Threading.Thread.Sleep(120);
                            continue;
                        }
                        if (uploadSequence == _uploadSequence && IsDuplicateAppendAllowed(dupPid))
                        {
                            bool okBtn = ClickButton(dup, "确定");
                            ConfirmLog("重复对象对话框“确定”点击=" + okBtn
                                       + " hwnd=" + dup + " seq=" + uploadSequence);
                            if (okBtn)
                            {
                                dupOkClickedHwnd = dup;
                                dupOkClickedSeq = uploadSequence;
                            }
                            else
                            {
                                dupClickFailCount++;
                                if (dupClickFailCount >= 3)
                                {
                                    dupOkClickedHwnd = dup;
                                    dupOkClickedSeq = uploadSequence;
                                    ConfirmLog("重复对象对话框“确定”连续点击失败 3 次，停止重试 hwnd=" + dup);
                                }
                                else
                                {
                                    dupNextRetryAt = DateTime.Now.AddMilliseconds(1500);
                                }
                            }
                        }
                    }
                    else
                    {
                        lastDup = IntPtr.Zero;
                    }

                    // 2) “导入文件确认对话框”：同样只在请求作用域内处理，且每次上传最多触发一次“确定”，
                    // 防止窗口句柄重建或禁用态时重复投递造成 CAXA OnOK 重入写入多版次。
                    IntPtr dlg = FindOwnedWindowByTitle("导入文件确认对话框");
                    if (dlg != IntPtr.Zero && dlg != lastImport && importClickedSeq != uploadSequence)
                    {
                        uint dlgPid;
                        GetWindowThreadProcessId(dlg, out dlgPid);
                        bool dlgEnabled = false;
                        try { dlgEnabled = IsWindowEnabled(dlg); } catch { }
                        if (IsAutoTargetAllowed(dlgPid) && dlgEnabled)
                        {
                            lastImport = dlg;
                            string importChildren = DescribeChildren(dlg);
                            bool okBtn = ClickDialogPrimaryButton(dlg, "确定");
                            if (okBtn)
                            {
                                importClickedSeq = uploadSequence;
                            }
                            ConfirmLog("“导入文件确认对话框” hwnd=" + dlg
                                       + " pid=" + dlgPid
                                       + " seq=" + uploadSequence
                                       + " 控件=" + importChildren
                                       + " 确定点击=" + okBtn);
                        }
                    }
                    if (dlg == IntPtr.Zero) lastImport = IntPtr.Zero;
                }
                catch { }
                System.Threading.Thread.Sleep(_autoEnabled ? 80 : 250);
            }
        });
        t.IsBackground = true;
        t.Start();
    }

    static AutomationElement FindAutomationElement(
        IntPtr parent, ControlType controlType, string fragment)
    {
        try
        {
            AutomationElement root = AutomationElement.FromHandle(parent);
            var byType = new PropertyCondition(
                AutomationElement.ControlTypeProperty, controlType);
            AutomationElementCollection matches = root.FindAll(
                TreeScope.Descendants, byType);
            AutomationElement found = null;
            foreach (AutomationElement item in matches)
            {
                string name = "";
                try { name = item.Current.Name ?? ""; } catch { }
                if (!name.Contains(fragment)) continue;
                if (found != null) return null;
                found = item;
            }
            return found;
        }
        catch { return null; }
    }

    static bool SetCheckBoxChecked(IntPtr parent, string fragment)
    {
        AutomationElement item = FindAutomationElement(
            parent, ControlType.CheckBox, fragment);
        if (item == null) return ClickUniqueChild(parent, fragment);
        try
        {
            var toggle = item.GetCurrentPattern(TogglePattern.Pattern)
                as TogglePattern;
            if (toggle == null) return false;
            if (toggle.Current.ToggleState != ToggleState.On)
                toggle.Toggle();
            System.Threading.Thread.Sleep(100);
            return toggle.Current.ToggleState == ToggleState.On;
        }
        catch { return false; }
    }

    static bool ClickButton(IntPtr parent, string fragment)
    {
        AutomationElement item = FindAutomationElement(
            parent, ControlType.Button, fragment);
        if (item == null) return ClickUniqueChild(parent, fragment);
        try
        {
            var invoke = item.GetCurrentPattern(InvokePattern.Pattern)
                as InvokePattern;
            if (invoke == null) return false;
            invoke.Invoke();
            return true;
        }
        catch { return false; }
    }

    static bool IsButtonChecked(IntPtr target)
    {
        try
        {
            IntPtr state;
            if (SendMessageTimeoutPtr(target, BM_GETCHECK, IntPtr.Zero, IntPtr.Zero,
                                      SMTO_ABORTIFHUNG, 300, out state) == IntPtr.Zero)
                return false;
            return state.ToInt64() == 1;
        }
        catch { return false; }
    }

    // 选中选项并回读勾选状态；返回 false 时调用方不得点“确定”。
    static bool SelectOptionAndVerify(IntPtr parent, string fragment)
    {
        string uiaStatus = "not_found";
        AutomationElement radio = FindAutomationElement(
            parent, ControlType.RadioButton, fragment);
        if (radio != null)
        {
            try
            {
                var selection = radio.GetCurrentPattern(
                    SelectionItemPattern.Pattern) as SelectionItemPattern;
                if (selection == null)
                {
                    uiaStatus = "no_selection_pattern";
                }
                else
                {
                    if (selection.Current.IsSelected) return true;
                    try { radio.SetFocus(); } catch { }
                    selection.Select();
                    System.Threading.Thread.Sleep(80);
                    if (selection.Current.IsSelected) return true;
                    uiaStatus = "still_unselected";
                }
            }
            catch (Exception ex)
            {
                uiaStatus = "uia_ex:" + ex.GetType().Name;
            }
        }

        var matches = new List<IntPtr>();
        EnumChildWindows(parent, (h, l) =>
        {
            if (!IsButtonControl(h)) return true;
            string s = SafeWindowText(h, 300);
            if (!string.IsNullOrEmpty(s) && s.Contains(fragment)) matches.Add(h);
            return true;
        }, IntPtr.Zero);
        if (matches.Count != 1)
        {
            ConfirmLog("SelectOptionAndVerify failed fragment=" + fragment
                       + " uia=" + uiaStatus
                       + " btn_matches=" + matches.Count);
            return false;
        }

        IntPtr target = matches[0];
        if (IsButtonChecked(target)) return true;

        try
        {
            IntPtr res;
            SendMessageTimeoutPtr(target, BM_CLICK, IntPtr.Zero, IntPtr.Zero,
                                  SMTO_ABORTIFHUNG, 500, out res);
        }
        catch { }
        System.Threading.Thread.Sleep(80);
        if (IsButtonChecked(target)) return true;

        // 后台线程上部分 MFC 单选框忽略 BM_CLICK，改为向唯一 Button 发送左键点击。
        // 绝不强行置位选中态；仍严格依赖 BM_GETCHECK == 1 回读验真。
        try
        {
            IntPtr pt = (IntPtr)((5 << 16) | 5);
            PostMessageW(target, WM_LBUTTONDOWN, (IntPtr)MK_LBUTTON, pt);
            PostMessageW(target, WM_LBUTTONUP, IntPtr.Zero, pt);
        }
        catch { }
        System.Threading.Thread.Sleep(80);
        if (IsButtonChecked(target)) return true;

        bool vis = false;
        bool en = false;
        int ctrlId = 0;
        try { vis = IsWindowVisible(target); } catch { }
        try { en = IsWindowEnabled(target); } catch { }
        try { ctrlId = GetDlgCtrlID(target); } catch { }
        ConfirmLog("SelectOptionAndVerify readback false fragment=" + fragment
                   + " uia=" + uiaStatus
                   + " target=" + target
                   + " ctrl_id=" + ctrlId
                   + " vis=" + vis
                   + " en=" + en);
        return false;
    }

    // 只在唯一命中时点击（“确定/应用到所有”）。
    static bool ClickUniqueChild(IntPtr parent, string fragment)
    {
        var matches = new List<IntPtr>();
        EnumChildWindows(parent, (h, l) =>
        {
            string s = SafeWindowText(h, 300);
            if (!string.IsNullOrEmpty(s) && s.Contains(fragment)) matches.Add(h);
            return true;
        }, IntPtr.Zero);
        if (matches.Count != 1) return false;
        try
        {
            IntPtr res;
            return SendMessageTimeoutPtr(matches[0], BM_CLICK, IntPtr.Zero, IntPtr.Zero,
                                         SMTO_ABORTIFHUNG, 500, out res) != IntPtr.Zero;
        }
        catch { return false; }
    }

    static string NormalizeControlText(string text)
    {
        return (text ?? "")
            .Replace("&", "")
            .Replace("（", "(")
            .Replace("）", ")")
            .Replace(" ", "")
            .Trim();
    }

    static bool IsButtonControl(IntPtr h)
    {
        try
        {
            var sb = new System.Text.StringBuilder(80);
            if (GetClassNameW(h, sb, sb.Capacity) <= 0) return false;
            return string.Equals(
                sb.ToString().Trim(), "Button", StringComparison.OrdinalIgnoreCase
            );
        }
        catch { return false; }
    }

    // 导入确认框的确定按钮可能显示为“确定(O)”或由默认按钮处理。
    // 先按 Button 类 + 归一化文本唯一命中；改用异步 PostMessageW 避免 OnOK 同步导入阻塞 1 秒。
    static bool ClickDialogPrimaryButton(IntPtr dialog, string fragment)
    {
        var matches = new List<IntPtr>();
        string target = NormalizeControlText(fragment);
        EnumChildWindows(dialog, (h, l) =>
        {
            if (!IsButtonControl(h)) return true;
            string text = NormalizeControlText(SafeWindowText(h, 300));
            if (text.StartsWith(target, StringComparison.OrdinalIgnoreCase))
                matches.Add(h);
            return true;
        }, IntPtr.Zero);

        if (matches.Count == 1)
        {
            try
            {
                int ctrlId = GetDlgCtrlID(matches[0]);
                if (ctrlId > 0)
                {
                    if (PostMessageW(
                        dialog, WM_COMMAND, (IntPtr)(ctrlId & 0xFFFF), matches[0]
                    ))
                        return true;
                }
                if (PostMessageW(
                    matches[0], BM_CLICK, IntPtr.Zero, IntPtr.Zero
                ))
                    return true;
            }
            catch { }
        }

        IntPtr defaultButton = GetDlgItem(dialog, 1); // IDOK
        if (defaultButton != IntPtr.Zero && IsButtonControl(defaultButton))
        {
            try
            {
                if (PostMessageW(
                    dialog, WM_COMMAND, (IntPtr)1, defaultButton
                ))
                    return true;
            }
            catch { }
        }
        try
        {
            return PostMessageW(
                dialog, WM_COMMAND, (IntPtr)1, IntPtr.Zero
            );
        }
        catch { return false; }
    }

    // 找到按钮子控件（文本包含指定片段）并点击，返回是否点中
    static bool ClickChildContaining(IntPtr parent, string fragment)
    {
        IntPtr target = IntPtr.Zero;
        EnumChildWindows(parent, (h, l) =>
        {
            if (!IsButtonControl(h)) return true;
            string s = SafeWindowText(h, 300);
            if (!string.IsNullOrEmpty(s) && s.Contains(fragment))
            {
                target = h;
                return false;
            }
            return true;
        }, IntPtr.Zero);
        if (target != IntPtr.Zero)
        {
            try
            {
                IntPtr res;
                return SendMessageTimeoutPtr(target, BM_CLICK, IntPtr.Zero, IntPtr.Zero,
                                             SMTO_ABORTIFHUNG, 500, out res) != IntPtr.Zero;
            }
            catch { return false; }
        }
        return false;
    }

    // 自动确认线程的简单日志（排查用）
    static readonly object _logLock = new object();
    // 枚举对话框里的可见子控件文本（写日志用）
    static string DescribeChildren(IntPtr parent)
    {
        var parts = new List<string>();
        EnumChildWindows(parent, (h, l) =>
        {
            string s = SafeWindowText(h, 300);
            if (!string.IsNullOrEmpty(s))
            {
                var cls = new System.Text.StringBuilder(80);
                try { GetClassNameW(h, cls, cls.Capacity); } catch { }
                parts.Add(
                    "[" + cls.ToString() + "#" + GetDlgCtrlID(h) + "] " +
                    s.Trim()
                );
            }
            return true;
        }, IntPtr.Zero);
        return string.Join(" | ", parts.ToArray());
    }

    static void ConfirmLog(string line)
    {
        try
        {
            lock (_logLock)
            {
                File.AppendAllText(
                    Path.Combine(Path.GetTempPath(), "caxa_autoconfirmer.log"),
                    DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss.fff") + " " + line + Environment.NewLine,
                    new UTF8Encoding(false));
            }
        }
        catch { }
    }
}
