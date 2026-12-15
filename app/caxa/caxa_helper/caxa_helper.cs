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

class CaxaHelper
{
    static readonly string[] ProbeDirs =
    {
        @"C:\Program Files (x86)\Common Files\CAXA Shared\CAXA Integration\EAPInterface\1.0\EAP 2011r3",
        @"D:\Program Files (x86)\Common Files\CAXA Shared\CAXA Integration\EAPInterface\1.0\EAP 2011r3",
        @"E:\Program Files (x86)\Common Files\CAXA Shared\CAXA Integration\EAPInterface\1.0\EAP 2011r3",
        @"C:\Program Files\Common Files\CAXA Shared\CAXA Integration\EAPInterface\1.0\EAP 2011r3",
        @"D:\Program Files\Common Files\CAXA Shared\CAXA Integration\EAPInterface\1.0\EAP 2011r3",
        @"C:\Windows\Microsoft.NET\assembly\GAC_32",
        @"C:\Windows\Microsoft.NET\assembly\GAC_MSIL"
    };

    static CaxaHelper()
    {
        AppDomain.CurrentDomain.AssemblyResolve += (s, e) => Resolve(e.Name);
    }

    static Assembly Resolve(string nameText)
    {
        try
        {
            AssemblyName name = new AssemblyName(nameText);
            foreach (string dir in ProbeDirs)
            {
                string path = Path.Combine(dir, name.Name + ".dll");
                if (File.Exists(path)) return Assembly.LoadFrom(path);
                if (dir.EndsWith("GAC_32") || dir.EndsWith("GAC_MSIL"))
                {
                    string gacDir = Path.Combine(dir, name.Name);
                    if (Directory.Exists(gacDir))
                    {
                        foreach (string dll in Directory.GetFiles(gacDir, "*.dll", SearchOption.AllDirectories))
                        {
                            try
                            {
                                Assembly a = Assembly.LoadFrom(dll);
                                if (a.GetName().Name == name.Name) return a;
                            }
                            catch { }
                        }
                    }
                }
            }
        }
        catch { }
        return null;
    }

    static JavaScriptSerializer _json = new JavaScriptSerializer { MaxJsonLength = int.MaxValue };
    static EAPService _svc;
    static int _helperSessionGeneration = 0;
    static List<object> _productFolderIndexRows;
    static List<object> _productFolderIndexErrors;
    static Dictionary<int, string> _productFolderPathById;
    static Dictionary<string, int> _productFolderIdByPath;
    static Dictionary<int, IEAPProductFolderEntity> _productFolderEntityById;
    static double _productFolderIndexBuiltAt = 0;
    static int _productFolderIndexSessionGeneration = 0;
    static readonly Dictionary<int, PartChildrenCursor> _partChildrenCursors =
        new Dictionary<int, PartChildrenCursor>();
    static Interop.EAPLib.ICxDalDatabase _designTreeDatabase;
    static string _designTreeDatabaseConfig;

    class PartChildrenCursor
    {
        public object Query;
        public object Result;
        public System.Collections.IEnumerator Enumerator;
        public object Pending;
        public List<Dictionary<string, object>> Rows;
        public List<string> Warnings;
        public int NextOffset;
        public int TotalCount;
        public string ParentIdentity;
        public long LastUsedTicks;
    }

    static void DisposeCursor(PartChildrenCursor cursor)
    {
        if (cursor == null) return;
        var disp = cursor.Enumerator as IDisposable;
        if (disp != null)
        {
            try { disp.Dispose(); } catch { }
        }
        cursor.Enumerator = null;
        cursor.Pending = null;
        cursor.Rows = null;
        cursor.Result = null;
        cursor.Query = null;
    }

    static void RemovePartChildrenCursor(int partId)
    {
        PartChildrenCursor cursor;
        if (_partChildrenCursors.TryGetValue(partId, out cursor))
        {
            DisposeCursor(cursor);
            _partChildrenCursors.Remove(partId);
        }
    }

    static void EvictOldestCursorIfNeeded(int maxCursors)
    {
        while (_partChildrenCursors.Count >= maxCursors)
        {
            int oldestKey = 0;
            long oldestTicks = long.MaxValue;
            bool found = false;
            foreach (var kv in _partChildrenCursors)
            {
                if (!found || kv.Value.LastUsedTicks < oldestTicks)
                {
                    oldestKey = kv.Key;
                    oldestTicks = kv.Value.LastUsedTicks;
                    found = true;
                }
            }
            if (!found) break;
            RemovePartChildrenCursor(oldestKey);
        }
    }

    static void ClearPartChildrenCursors()
    {
        foreach (var cursor in _partChildrenCursors.Values)
        {
            DisposeCursor(cursor);
        }
        _partChildrenCursors.Clear();
    }

    static void CloseDesignTreeDatabase()
    {
        if (_designTreeDatabase != null)
        {
            try { _designTreeDatabase.close(); } catch { }
        }
        _designTreeDatabase = null;
        _designTreeDatabaseConfig = null;
    }

    static double UnixNowSeconds()
    {
        return (DateTime.UtcNow - new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc)).TotalSeconds;
    }

    static bool TryParseReferenceFlag(object raw, out bool value)
    {
        value = false;
        if (raw == null || raw == DBNull.Value) return false;
        if (raw is bool)
        {
            value = (bool)raw;
            return true;
        }
        if (raw is sbyte || raw is byte || raw is short || raw is ushort ||
            raw is int || raw is uint || raw is long)
        {
            long num = Convert.ToInt64(raw);
            if (num == 0L) { value = false; return true; }
            if (num == 1L) { value = true; return true; }
            return false;
        }
        if (raw is ulong)
        {
            ulong num = (ulong)raw;
            if (num == 0UL) { value = false; return true; }
            if (num == 1UL) { value = true; return true; }
            return false;
        }
        if (raw is decimal)
        {
            decimal num = (decimal)raw;
            if (num == 0m) { value = false; return true; }
            if (num == 1m) { value = true; return true; }
            return false;
        }
        if (raw is float || raw is double)
        {
            double num = Convert.ToDouble(raw);
            if (double.IsNaN(num) || double.IsInfinity(num)) return false;
            if (num == 0.0) { value = false; return true; }
            if (num == 1.0) { value = true; return true; }
            return false;
        }
        string text = raw as string;
        if (text == null) return false;
        text = text.Trim();
        if (text.Length == 0) return false;
        if (text == "1" || text == "是" ||
            string.Equals(text, "true", StringComparison.OrdinalIgnoreCase) ||
            string.Equals(text, "yes", StringComparison.OrdinalIgnoreCase) ||
            string.Equals(text, "y", StringComparison.OrdinalIgnoreCase))
        {
            value = true;
            return true;
        }
        if (text == "0" || text == "否" ||
            string.Equals(text, "false", StringComparison.OrdinalIgnoreCase) ||
            string.Equals(text, "no", StringComparison.OrdinalIgnoreCase) ||
            string.Equals(text, "n", StringComparison.OrdinalIgnoreCase))
        {
            value = false;
            return true;
        }
        return false;
    }

    static string SanitizeSqlKeyword(string raw)
    {
        if (string.IsNullOrEmpty(raw)) return "";
        var sb = new StringBuilder(raw.Length);
        foreach (char ch in raw)
        {
            if (ch == '\0' || ch < 32) continue;
            sb.Append(ch);
        }
        string cleaned = sb.ToString().Trim();
        if (cleaned.Length <= 200) return cleaned;
        int cut = 200;
        if (char.IsHighSurrogate(cleaned[cut - 1])) cut--;
        return cut > 0 ? cleaned.Substring(0, cut) : "";
    }

    static string EscapeLikeLiteral(string text)
    {
        if (string.IsNullOrEmpty(text)) return "";
        return text
            .Replace("\\", "\\\\")
            .Replace("%", "\\%")
            .Replace("_", "\\_")
            .Replace("[", "\\[");
    }

    static Dictionary<string, object> Ok(object extra = null)
    {
        var d = new Dictionary<string, object> { { "ok", true } };
        if (extra != null)
        {
            foreach (var kv in (Dictionary<string, object>)extra) d[kv.Key] = kv.Value;
        }
        return d;
    }

    static Dictionary<string, object> Err(string msg)
    {
        return new Dictionary<string, object> { { "ok", false }, { "error", msg } };
    }

    static Dictionary<string, object> WriteError(
        string message,
        string stage,
        Dictionary<string, object> createdIds = null,
        int objectId = 0,
        string detail = "")
    {
        var result = Err(message);
        result["stage"] = stage;
        result["partial"] = true;
        result["uncertain"] = true;
        if (objectId > 0) result["object_id"] = objectId;
        if (createdIds != null && createdIds.Count > 0)
            result["created_ids"] = createdIds;
        if (!string.IsNullOrEmpty(detail)) result["detail"] = detail;
        return result;
    }

    static Dictionary<string, object> AttrDict(IEAPEntityBase e)
    {
        var d = new Dictionary<string, object>
        {
            { "class", e.GetType().Name },
            { "class_id", e.ClassID },
            { "object_id", e.ObjectID }
        };
        try { d["primary"] = e.GetPrimaryAttributesAsString("|"); } catch { }
        foreach (string attr in new[] { "图号", "名称", "成品代码", "整机代码", "上级图号", "物料代码", "规格型号" })
        {
            try
            {
                string v = e.GetValueAsString(attr);
                if (!string.IsNullOrEmpty(v)) d[attr] = v;
            }
            catch { }
        }
        IEAPProductEntity p = e as IEAPProductEntity;
        if (p != null)
        {
            d["identity"] = p.IdentityNo;
            d["name"] = p.Name;
        }
        else
        {
            IEAPPartEntity pt = e as IEAPPartEntity;
            if (pt != null)
            {
                d["identity"] = pt.IdentityNo;
                d["name"] = pt.Name;
                d["is_borrowed"] = pt.IsBorrowed;
            }
            else
            {
                IEAPDrawingEntity dr = e as IEAPDrawingEntity;
                if (dr != null)
                {
                    d["identity"] = dr.DrawNo;
                    d["name"] = dr.Name;
                    d["file_name"] = dr.FileName;
                    d["file_type"] = dr.FileType;
                }
                else
                {
                    IEAPFolderEntity f = e as IEAPFolderEntity;
                    if (f != null)
                    {
                        d["name"] = f.Name;
                        d["description"] = f.Description;
                    }
                    else
                    {
                        IEAPProductFolderEntity pf = e as IEAPProductFolderEntity;
                        if (pf != null)
                        {
                            d["identity"] = pf.IdentityNo;
                            d["name"] = pf.Name;
                        }
                    }
                }
            }
        }
        return d;
    }

    static Dictionary<string, object> DumpFolder(IEAPFolderEntity f, int depth, int maxDepth, HashSet<string> visited)
    {
        var d = AttrDict(f);
        d["kind"] = "folder";
        if (depth >= maxDepth) return d;
        string key = "F" + f.ClassID + ":" + f.ObjectID;
        if (!visited.Add(key)) { d["loop"] = true; return d; }
        var children = new List<object>();
        try
        {
            foreach (var sub in f.Children ?? new IEAPFolderEntity[0]) children.Add(DumpFolder(sub, depth + 1, maxDepth, visited));
        }
        catch { }
        try
        {
            foreach (var dr in f.GetAllMaterDrawing() ?? new IEAPDrawingEntity[0]) children.Add(DumpDrawing(dr, depth + 1, maxDepth));
        }
        catch { }
        d["children"] = children;
        return d;
    }

    static Dictionary<string, object> DumpDrawing(IEAPDrawingEntity dr, int depth, int maxDepth)
    {
        var d = AttrDict(dr);
        d["kind"] = "drawing";
        return d;
    }

    static Dictionary<string, object> DumpPart(IEAPPartEntity pt, int depth, int maxDepth, HashSet<string> visited)
    {
        var d = AttrDict(pt);
        d["kind"] = "part";
        if (depth >= maxDepth) return d;
        string key = "P" + pt.ClassID + ":" + pt.ObjectID;
        if (!visited.Add(key)) { d["loop"] = true; return d; }
        var children = new List<object>();
        try
        {
            foreach (var sub in pt.Children(null) ?? new IEAPPart2PartEntity[0])
            {
                IEAPPartEntity sp = null;
                try { sp = sub.RefSubPart; } catch { }
                if (sp != null) children.Add(DumpPart(sp, depth + 1, maxDepth, visited));
            }
        }
        catch { }
        try
        {
            foreach (var comp in pt.GetAllMaterDrawing() ?? new CompositeEntity[0])
            {
                IEAPDrawingEntity de = comp.Entity as IEAPDrawingEntity;
                if (de != null) children.Add(DumpDrawing(de, depth + 1, maxDepth));
            }
        }
        catch { }
        d["children"] = children;
        return d;
    }

    static Dictionary<string, object> DumpProduct(IEAPProductEntity p, int depth, int maxDepth, HashSet<string> visited)
    {
        var d = AttrDict(p);
        d["kind"] = "product";
        if (depth >= maxDepth) return d;
        string key = "PR" + p.ClassID + ":" + p.ObjectID;
        if (!visited.Add(key)) { d["loop"] = true; return d; }
        var children = new List<object>();
        try
        {
            foreach (var f in p.RelatedFolders() ?? new IEAPFolderEntity[0]) children.Add(DumpFolder(f, depth + 1, maxDepth, visited));
        }
        catch { }
        try
        {
            foreach (var pf in p.RelatedProductFolders() ?? new IEAPProductFolderEntity[0])
            {
                var pd = AttrDict(pf);
                pd["kind"] = "product_folder";
                children.Add(pd);
            }
        }
        catch { }
        try
        {
            foreach (var dr in p.RelatedDrawings() ?? new IEAPDrawingEntity[0]) children.Add(DumpDrawing(dr, depth + 1, maxDepth));
        }
        catch { }
        try
        {
            foreach (var link in p.RelatedRootParts((IEAPPrd2PartEntity)null) ?? new IEAPPrd2PartEntity[0])
            {
                IEAPPartEntity pt = null;
                try { pt = link.RefPart; } catch { }
                if (pt != null)
                {
                    var pd = DumpPart(pt, depth + 1, maxDepth, visited);
                    try { pd["link_reference"] = link.Reference; } catch { }
                    children.Add(pd);
                }
            }
        }
        catch { }
        d["children"] = children;
        return d;
    }

    static IEAPFolderEntity FindFolderById(IEAPFolderEntity root, int id, HashSet<string> visited)
    {
        if (root == null) return null;
        if (root.ObjectID == id) return root;
        string key = "F" + root.ClassID + ":" + root.ObjectID;
        if (!visited.Add(key)) return null;
        try
        {
            foreach (var sub in root.Children ?? new IEAPFolderEntity[0])
            {
                IEAPFolderEntity f = FindFolderById(sub, id, visited);
                if (f != null) return f;
            }
        }
        catch { }
        return null;
    }

    static IEAPFolderEntity FindFolderById(int id)
    {
        foreach (var root in _svc.GetAllRootFolders() ?? new IEAPFolderEntity[0])
        {
            IEAPFolderEntity f = FindFolderById(root, id, new HashSet<string>());
            if (f != null) return f;
        }
        return null;
    }

    static IEAPDrawingEntity FindDrawingInFolder(IEAPFolderEntity f, int id, HashSet<string> visited)
    {
        if (f == null) return null;
        string key = "F" + f.ClassID + ":" + f.ObjectID;
        if (!visited.Add(key)) return null;
        try
        {
            foreach (var de in f.GetAllMaterDrawing() ?? new IEAPDrawingEntity[0])
                if (de != null && de.ObjectID == id) return de;
            foreach (var sub in f.Children ?? new IEAPFolderEntity[0])
            {
                IEAPDrawingEntity de = FindDrawingInFolder(sub, id, visited);
                if (de != null) return de;
            }
        }
        catch { }
        return null;
    }

    static IEAPDrawingEntity FindDrawingById(int id)
    {
        foreach (var prod in _svc.GetAllRootProducts() ?? new IEAPProductEntity[0])
        {
            try
            {
                foreach (var dr in prod.RelatedDrawings() ?? new IEAPDrawingEntity[0])
                    if (dr.ObjectID == id) return dr;
                foreach (var f in prod.RelatedFolders() ?? new IEAPFolderEntity[0])
                {
                    IEAPDrawingEntity de = FindDrawingInFolder(f, id, new HashSet<string>());
                    if (de != null) return de;
                }
            }
            catch { }
        }
        foreach (var f in _svc.GetAllRootFolders() ?? new IEAPFolderEntity[0])
        {
            IEAPDrawingEntity de = FindDrawingInFolder(f, id, new HashSet<string>());
            if (de != null) return de;
        }
        return null;
    }

    static readonly Guid PlmComProductStructureClsid =
        new Guid("F7950E30-7112-4D20-8610-2196CBDE2511");

    static string FindPlmComApiDll()
    {
        try
        {
            using (var baseKey = RegistryKey.OpenBaseKey(
                RegistryHive.LocalMachine,
                RegistryView.Registry32))
            using (var key = baseKey.OpenSubKey(
                @"SOFTWARE\Classes\CLSID\{" +
                PlmComProductStructureClsid.ToString("D") +
                @"}\InprocServer32"))
            {
                string registered = key != null
                    ? Convert.ToString(key.GetValue(null))
                    : "";
                if (!string.IsNullOrWhiteSpace(registered) && File.Exists(registered))
                    return registered;
            }
        }
        catch { }
        var roots = new[]
        {
            Environment.GetEnvironmentVariable("CommonProgramFiles(x86)"),
            Environment.GetEnvironmentVariable("CommonProgramFiles"),
            @"C:\Program Files (x86)\Common Files",
            @"D:\Program Files (x86)\Common Files",
            @"E:\Program Files (x86)\Common Files",
            @"C:\Program Files\Common Files",
            @"D:\Program Files\Common Files"
        };
        foreach (string root in roots)
        {
            if (string.IsNullOrWhiteSpace(root)) continue;
            string path = Path.Combine(
                root,
                "CAXA Shared",
                "CAXA EAP",
                "1.0",
                "template",
                "script",
                "PlmComApi.dll");
            if (File.Exists(path)) return path;
        }
        return "";
    }

    static List<string> GetCaxaDependencyDirectories(string dllPath)
    {
        var directories = new List<string>();
        try
        {
            if (string.IsNullOrWhiteSpace(dllPath) || !File.Exists(dllPath))
                return directories;
            string scriptDir = Path.GetDirectoryName(Path.GetFullPath(dllPath));
            if (!string.IsNullOrWhiteSpace(scriptDir))
            {
                directories.Add(scriptDir);
                var templateDir = Directory.GetParent(scriptDir);
                var eap10Dir = templateDir != null
                    ? Directory.GetParent(templateDir.FullName)
                    : null;
                if (eap10Dir != null)
                    directories.Add(Path.Combine(eap10Dir.FullName, "bin"));
            }

            string programFilesX86 =
                Environment.GetEnvironmentVariable("ProgramFiles(x86)");
            if (!string.IsNullOrWhiteSpace(programFilesX86))
            {
                string caxaPlm = Path.Combine(
                    programFilesX86, "CAXA", "CAXA PLM", "2011");
                directories.Add(Path.Combine(caxaPlm, "CAXABOM", "bin"));
                directories.Add(Path.Combine(caxaPlm, "CAXAEDM", "bin"));
            }
        }
        catch
        {
            // Return the directories collected before the failure.
        }
        return directories;
    }

    static void EnsureCaxaDependencyPath(string dllPath)
    {
        try
        {
            var directories = GetCaxaDependencyDirectories(dllPath);
            string current = Environment.GetEnvironmentVariable("PATH") ?? "";
            var currentKeys = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            foreach (string item in current.Split(new[] { ';' }, StringSplitOptions.RemoveEmptyEntries))
                currentKeys.Add(item.TrimEnd('\\'));

            var prefix = new List<string>();
            foreach (string directory in directories)
            {
                if (string.IsNullOrWhiteSpace(directory) ||
                    !Directory.Exists(directory))
                    continue;
                string full = Path.GetFullPath(directory).TrimEnd('\\');
                if (currentKeys.Add(full))
                    prefix.Add(full);
            }
            if (prefix.Count == 0)
                return;
            Environment.SetEnvironmentVariable(
                "PATH",
                string.Join(";", prefix.ToArray()) +
                    (string.IsNullOrWhiteSpace(current) ? "" : ";" + current),
                EnvironmentVariableTarget.Process);
        }
        catch
        {
            // A malformed PATH must not prevent the normal login error path.
        }
    }

    static bool TryActivateExistingPlmCom()
    {
        object instance = null;
        try
        {
            Type type = Type.GetTypeFromCLSID(
                PlmComProductStructureClsid,
                true);
            instance = Activator.CreateInstance(type);
            return instance != null;
        }
        catch
        {
            return false;
        }
        finally
        {
            if (instance != null)
            {
                try { Marshal.FinalReleaseComObject(instance); }
                catch { }
            }
        }
    }

    static Dictionary<string, object> RegisterPlmCom()
    {
        string dllPath = FindPlmComApiDll();
        EnsureCaxaDependencyPath(dllPath);
        var status = new Dictionary<string, object>
        {
            { "registered", false },
            { "dll", dllPath ?? "" },
            { "error", "" },
            { "exit_code", null },
            { "elevated", false }
        };
        if (TryActivateExistingPlmCom())
        {
            status["registered"] = true;
            status["registration_attempted"] = false;
            status["existing_registration_verified"] = true;
            return status;
        }
        status["registration_attempted"] = true;
        if (string.IsNullOrWhiteSpace(dllPath) || !File.Exists(dllPath))
        {
            status["error"] = "PlmComApi.dll not found";
            return status;
        }

        string windowsDir = Environment.GetFolderPath(
            Environment.SpecialFolder.Windows);
        string regsvr = Path.Combine(windowsDir, "SysWOW64", "regsvr32.exe");
        string cmdExe = Path.Combine(windowsDir, "System32", "cmd.exe");
        if (!File.Exists(regsvr) || !File.Exists(cmdExe))
        {
            status["error"] = "32-bit regsvr32.exe or cmd.exe not found";
            return status;
        }

        string tempRoot = Path.GetTempPath();
        string token = Guid.NewGuid().ToString("N");
        string commandPath = Path.Combine(tempRoot, "caxa_register_" + token + ".cmd");
        string resultPath = Path.Combine(tempRoot, "caxa_register_" + token + ".txt");
        var dependencyDirs = GetCaxaDependencyDirectories(dllPath);
        string explicitPath = string.Join(";", dependencyDirs.ToArray());
        var lines = new List<string>
        {
            "@echo off",
            "set \"PATH=" + explicitPath + ";%PATH%\"",
            "\"" + regsvr + "\" /s \"" + dllPath + "\"",
            "set \"CAXA_REGISTER_RC=%ERRORLEVEL%\"",
            "> \"" + resultPath + "\" echo %CAXA_REGISTER_RC%",
            "exit /b %CAXA_REGISTER_RC%"
        };
        File.WriteAllLines(commandPath, lines.ToArray(), Encoding.Default);
        try
        {
            var start = new ProcessStartInfo
            {
                FileName = cmdExe,
                Arguments = "/d /c \"\"" + commandPath + "\"\"",
                UseShellExecute = true,
                Verb = "runas",
                WindowStyle = ProcessWindowStyle.Hidden
            };
            using (var process = Process.Start(start))
            {
                status["elevated"] = true;
                if (process == null || !process.WaitForExit(60000))
                {
                    status["error"] = "registration process timed out";
                    return status;
                }
            }
            if (!File.Exists(resultPath))
            {
                status["error"] = "elevated registration returned no exit code";
                return status;
            }
            string resultText = File.ReadAllText(resultPath, Encoding.Default).Trim();
            int exitCode;
            if (!Int32.TryParse(resultText, out exitCode))
            {
                status["error"] = "invalid registration exit code: " + resultText;
                return status;
            }
            status["exit_code"] = exitCode;
            status["registration_method"] = "elevated_cmd_explicit_path";
            status["dependency_dirs"] = dependencyDirs.ToArray();
            if (exitCode != 0)
            {
                status["error"] =
                    "regsvr32 returned exit code " +
                    exitCode.ToString();
                return status;
            }
        }
        catch (Exception ex)
        {
            status["error"] = "elevation or registration failed: " + ex.Message;
            return status;
        }
        finally
        {
            try { File.Delete(commandPath); } catch { }
            try { File.Delete(resultPath); } catch { }
        }

        status["registered"] = true;
        return status;
    }

    static Dictionary<string, object> CmdEnsurePlmComRegistered()
    {
        var status = RegisterPlmCom();
        if (!Convert.ToBoolean(status["registered"]))
        {
            var failed = Err(
                "CAXA PlmComApi.dll 注册失败：" +
                Convert.ToString(status["error"]));
            failed["stage"] = "plm_com_registration";
            failed["plm_com"] = status;
            return failed;
        }
        var ok = Ok();
        ok["plm_com"] = status;
        return ok;
    }

    static Dictionary<string, object> CmdLogin(Dictionary<string, object> a)
    {
        string ip = (string)a["server_ip"];
        int port = Convert.ToInt32(a["server_port"]);
        string user = (string)a["user"];
        string pass = (string)a["password"];
        EnsureCaxaDependencyPath(FindPlmComApiDll());
        ClearPartChildrenCursors();
        CloseDesignTreeDatabase();
        if (_svc == null) _svc = new EAPService();
        // 新进程/换账号都要重新登录；旧会话先结束，避免残留身份。
        try
        {
            if (_svc.HasLogin) _svc.Logout();
        }
        catch { }
        _svc.ApplicationName = "CAXAVAULT";
        bool ok = false;
        _loginInProgress = true;
        try
        {
            ok = _svc.Login(ref user, ref pass, ip, port);
        }
        catch (Exception ex)
        {
            var failed = Err("login failed: " + ex.Message);
            failed["stage"] = "login";
            failed["detail"] = ex.ToString();
            failed["logged_in"] = false;
            return failed;
        }
        finally
        {
            _loginInProgress = false;
        }
        if (!ok || !_svc.HasLogin)
        {
            var failed = Err("login returned false");
            failed["stage"] = "login";
            failed["logged_in"] = false;
            return failed;
        }
        _helperSessionGeneration++;
        _productFolderIndexRows = null;
        _productFolderIndexErrors = null;
        _productFolderPathById = null;
        _productFolderIdByPath = null;
        _productFolderEntityById = null;
        _productFolderIndexBuiltAt = 0;
        _productFolderIndexSessionGeneration = 0;
        try
        {
            var engine = CAXA.A5.EAP.CommonLibrary.EAPLibEngine.Instance;
            var session = engine != null ? engine.CurSession : null;
            if (session != null) session.IsSilentMode = true;
        }
        catch { }
        try { _svc.SetWindowVisible(false); } catch { }
        var loggedIn = Ok(new Dictionary<string, object>
        {
            { "version", _svc.Version },
            { "user", user },
            { "logged_in", true },
            { "server_ip", ip },
            { "server_port", port },
            { "session_generation", _helperSessionGeneration }
        });
        loggedIn["plm_com"] = new Dictionary<string, object>
        {
            { "managed_by_device_registration", true }
        };
        return loggedIn;
    }

    static Dictionary<string, object> CmdLogout()
    {
        if (_svc != null && _svc.HasLogin) _svc.Logout();
        _productFolderIndexRows = null;
        _productFolderIndexErrors = null;
        _productFolderPathById = null;
        _productFolderIdByPath = null;
        _productFolderEntityById = null;
        _productFolderIndexBuiltAt = 0;
        _productFolderIndexSessionGeneration = 0;
        ClearPartChildrenCursors();
        CloseDesignTreeDatabase();
        return Ok();
    }

    static Dictionary<string, object> CmdDumpTree(Dictionary<string, object> a)
    {
        if (_svc == null || !_svc.HasLogin) return Err("not logged in");
        int maxDepth = a.ContainsKey("max_depth") ? Convert.ToInt32(a["max_depth"]) : 4;
        var visited = new HashSet<string>();
        var roots = new List<object>();
        foreach (var p in _svc.GetAllRootProducts() ?? new IEAPProductEntity[0]) roots.Add(DumpProduct(p, 0, maxDepth, visited));
        foreach (var pf in _svc.GetAllRootProductFolders() ?? new IEAPProductFolderEntity[0])
        {
            var pd = AttrDict(pf);
            pd["kind"] = "product_folder";
            roots.Add(pd);
        }
        foreach (var f in _svc.GetAllRootFolders() ?? new IEAPFolderEntity[0]) roots.Add(DumpFolder(f, 0, maxDepth, visited));
        foreach (var dr in _svc.GetAllRootDrawings() ?? new IEAPDrawingEntity[0]) roots.Add(DumpDrawing(dr, 0, maxDepth));
        return Ok(new Dictionary<string, object> { { "roots", roots }, { "user", _svc.CurSysUser != null ? _svc.CurSysUser.UserName : null } });
    }

    static Dictionary<string, object> CmdFind(Dictionary<string, object> a)
    {
        if (_svc == null || !_svc.HasLogin) return Err("not logged in");
        string identity = Convert.ToString(a["identity"]);
        string kind = a.ContainsKey("kind") ? Convert.ToString(a["kind"]) : "all";
        var found = new List<object>();
        var visited = new HashSet<string>();
        if (kind == "product" || kind == "all")
        {
            foreach (var p in _svc.GetAllRootProducts() ?? new IEAPProductEntity[0])
            {
                if (string.Equals(p.IdentityNo, identity, StringComparison.OrdinalIgnoreCase)) found.Add(AttrDict(p));
            }
        }
        return Ok(new Dictionary<string, object> { { "found", found } });
    }

    static Dictionary<string, object> CmdListProducts(Dictionary<string, object> a)
    {
        if (_svc == null || !_svc.HasLogin) return Err("not logged in");
        bool includeRootParts = a.ContainsKey("include_root_parts") &&
            Convert.ToBoolean(a["include_root_parts"]);
        var list = new List<object>();
        var indexes = new Dictionary<int, int>();
        var productErrors = new List<object>();
        var partErrors = new List<object>();
        Action<IEAPProductEntity, string> addProduct = (p, folderPath) =>
        {
            if (p == null) return;
            string path = NormalizeProductFolderPath(folderPath);
            int index;
            if (!indexes.TryGetValue(p.ObjectID, out index))
            {
                index = list.Count;
                indexes[p.ObjectID] = index;
                var row = new Dictionary<string, object>
                {
                    { "object_id", p.ObjectID },
                    { "class_id", p.ClassID },
                    { "identity", p.IdentityNo },
                    { "name", p.Name },
                    { "folder_path", path },
                    { "folder_paths", new List<object>() }
                };
                if (path.Length > 0)
                {
                    ((List<object>)row["folder_paths"]).Add(path);
                }
                if (includeRootParts)
                    AddProductRootParts(p, row, partErrors);
                list.Add(row);
                return;
            }

            var existing = (Dictionary<string, object>)list[index];
            string current = Convert.ToString(existing["folder_path"]);
            if (current.Length == 0 && path.Length > 0)
            {
                existing["folder_path"] = path;
            }
            var paths = (List<object>)existing["folder_paths"];
            if (path.Length > 0 &&
                !paths.Any(value => string.Equals(
                    Convert.ToString(value), path,
                    StringComparison.OrdinalIgnoreCase)))
            {
                paths.Add(path);
            }
        };
        foreach (var p in _svc.GetAllRootProducts() ?? new IEAPProductEntity[0])
            addProduct(p, "");
        foreach (var pf in _svc.GetAllRootProductFolders() ?? new IEAPProductFolderEntity[0])
            CollectProductsWithPath(pf, "", addProduct, productErrors);
        var errors = new List<object>();
        errors.AddRange(productErrors);
        errors.AddRange(partErrors);
        return Ok(new Dictionary<string, object>
        {
            { "products", list },
            { "complete", errors.Count == 0 },
            { "products_complete", productErrors.Count == 0 },
            { "parts_complete", !includeRootParts || partErrors.Count == 0 },
            { "root_parts_included", includeRootParts },
            { "errors", errors }
        });
    }

    static Dictionary<string, object> CmdProductsInFolder(Dictionary<string, object> a)
    {
        if (_svc == null || !_svc.HasLogin) return Err("not logged in");
        string requestedPath = (a.ContainsKey("folder_path") && a["folder_path"] != null)
            ? Convert.ToString(a["folder_path"]).Trim()
            : "";
        if (string.IsNullOrEmpty(requestedPath))
        {
            return Err("folder_path is required");
        }
        string normalizedRequestedPath = NormalizeProductFolderPath(
            requestedPath);
        string matchedPath = null;
        IEAPProductFolderEntity folder = null;
        if (_productFolderIdByPath == null ||
            _productFolderEntityById == null)
            EnsureSeriesFolderIndex();
        int cachedFolderId;
        IEAPProductFolderEntity cachedFolder = null;
        if (_productFolderIdByPath != null &&
            _productFolderEntityById != null &&
            _productFolderIdByPath.TryGetValue(
                normalizedRequestedPath, out cachedFolderId))
        {
            _productFolderEntityById.TryGetValue(
                cachedFolderId, out cachedFolder);
        }
        if (cachedFolder != null)
        {
            folder = cachedFolder;
            matchedPath = normalizedRequestedPath;
        }
        else
        {
            folder = FindProductFolderRecursive(
                requestedPath, out matchedPath);
        }
        if (folder == null)
        {
            return Err("product folder not found: " + requestedPath);
        }
        string path = NormalizeProductFolderPath(
            string.IsNullOrEmpty(matchedPath) ? requestedPath : matchedPath);
        var products = new List<object>();
        var errors = new List<object>();
        try
        {
            foreach (var product in folder.RelatedProducts ??
                     new IEAPProductEntity[0])
            {
                if (product == null) continue;
                products.Add(new Dictionary<string, object>
                {
                    { "object_id", product.ObjectID },
                    { "class_id", product.ClassID },
                    { "identity", product.IdentityNo },
                    { "name", product.Name },
                    { "folder_path", path },
                    { "folder_paths", new List<object> { path } }
                });
            }
        }
        catch (Exception ex)
        {
            errors.Add(ex.Message);
        }
        return Ok(new Dictionary<string, object>
        {
            { "folder_path", path },
            { "products", products },
            { "complete", errors.Count == 0 },
            { "errors", errors }
        });
    }

    static Dictionary<string, object> CmdProductRootParts(Dictionary<string, object> a)
    {
        if (_svc == null || !_svc.HasLogin) return Err("not logged in");
        var ids = new List<int>();
        if (a.ContainsKey("product_ids") && a["product_ids"] != null)
        {
            var values = a["product_ids"] as System.Collections.IEnumerable;
            if (values != null)
            {
                foreach (object value in values)
                    ids.Add(Convert.ToInt32(value));
            }
        }
        if (a.ContainsKey("product_id"))
            ids.Add(Convert.ToInt32(a["product_id"]));
        var items = new List<object>();
        var warnings = new List<string>();
        foreach (int productId in ids.Distinct())
        {
            IEAPProductEntity product = _svc.GetProduct(productId);
            if (product == null)
            {
                items.Add(new Dictionary<string, object>
                {
                    { "product_id", productId },
                    { "root_parts", new List<object>() },
                    { "root_parts_error", "product not found" }
                });
                continue;
            }
            var errors = new List<object>();
            var row = new Dictionary<string, object>
            {
                { "folder_path", "" },
                { "root_parts", new List<object>() }
            };
            AddProductRootParts(product, row, errors);
            if (row.ContainsKey("root_parts_warnings"))
            {
                var rw = row["root_parts_warnings"] as List<string>;
                if (rw != null) warnings.AddRange(rw);
            }
            items.Add(new Dictionary<string, object>
            {
                { "product_id", productId },
                { "root_parts", row["root_parts"] },
                { "root_parts_error", errors.Count > 0 ? errors[0] : null }
            });
        }
        return Ok(new Dictionary<string, object>
        {
            { "items", items },
            { "warnings", warnings }
        });
    }

    static Dictionary<string, object> CmdProductFolderPaths(Dictionary<string, object> a)
    {
        if (_svc == null || !_svc.HasLogin) return Err("not logged in");
        int productId = Convert.ToInt32(a["product_id"]);
        bool forceRefresh = a.ContainsKey("force_refresh") && a["force_refresh"] != null &&
            Convert.ToBoolean(a["force_refresh"]);
        var timer = Stopwatch.StartNew();
        List<object> folderErrors;
        double builtAt;
        if (forceRefresh)
        {
            EnsureSeriesFolderIndex(true, out folderErrors, out builtAt);
        }
        else
        {
            if (_productFolderPathById == null)
                EnsureSeriesFolderIndex();
            folderErrors = _productFolderIndexErrors ?? new List<object>();
            builtAt = _productFolderIndexBuiltAt;
        }
        IEAPProductEntity product = _svc.GetProduct(productId);
        var paths = new List<string>();
        var pathErrors = new List<string>();
        if (product != null)
        {
            // Resolve only the target Product's own folder links. Building a
            // reverse map for every Product in every ProductFolder is O(F+P)
            // and is not required to prove this Product's membership.
            paths = CanonicalProductFolderPaths(product, pathErrors);
        }
        var errors = pathErrors.Cast<object>().ToList();
        if (product == null)
            errors.AddRange(folderErrors);
        timer.Stop();
        return Ok(new Dictionary<string, object>
        {
            { "product_id", productId },
            { "paths", paths.Cast<object>().ToList() },
            { "complete", errors.Count == 0 },
            { "errors", errors },
            { "built_at", builtAt },
            { "elapsed_ms", timer.ElapsedMilliseconds },
            { "session_generation", _helperSessionGeneration },
            { "protocol_version", 2 }
        });
    }

    static Dictionary<string, object> CmdProductFolderIndex()
    {
        if (_svc == null || !_svc.HasLogin) return Err("not logged in");
        EnsureSeriesFolderIndex();
        return Ok(new Dictionary<string, object>
        {
            { "items", _productFolderIndexRows },
            { "complete", _productFolderIndexErrors.Count == 0 },
            { "errors", _productFolderIndexErrors }
        });
    }

    static Dictionary<string, object> CmdProductFolderIndex(Dictionary<string, object> a)
    {
        if (_svc == null || !_svc.HasLogin) return Err("not logged in");
        bool forceRefresh = a != null && a.ContainsKey("force_refresh") &&
            a["force_refresh"] != null && Convert.ToBoolean(a["force_refresh"]);
        var timer = Stopwatch.StartNew();
        List<object> errors;
        double builtAt;
        var rows = EnsureSeriesFolderIndex(forceRefresh, out errors, out builtAt);
        timer.Stop();
        return Ok(new Dictionary<string, object>
        {
            { "items", rows },
            { "complete", errors.Count == 0 },
            { "errors", errors },
            { "built_at", builtAt },
            { "elapsed_ms", timer.ElapsedMilliseconds },
            { "session_generation", _helperSessionGeneration },
            { "protocol_version", 2 }
        });
    }

    static void EnsureSeriesFolderIndex()
    {
        if (_productFolderIndexRows != null &&
            (_productFolderIndexErrors == null || _productFolderIndexErrors.Count == 0))
            return;
        _productFolderIndexRows = new List<object>();
        _productFolderIndexErrors = new List<object>();
        _productFolderPathById = new Dictionary<int, string>();
        _productFolderIdByPath = new Dictionary<string, int>(
            StringComparer.OrdinalIgnoreCase);
        _productFolderEntityById =
            new Dictionary<int, IEAPProductFolderEntity>();
        foreach (var root in _svc.GetAllRootProductFolders() ??
                 new IEAPProductFolderEntity[0])
        {
            IndexSeriesFolder(
                root, "", new List<string>(), _productFolderIndexRows,
                _productFolderIndexErrors, _productFolderPathById,
                _productFolderIdByPath, _productFolderEntityById);
        }
    }

    static List<object> EnsureSeriesFolderIndex(
        bool forceRefresh,
        out List<object> errors,
        out double builtAt)
    {
        if (!forceRefresh &&
            _productFolderIndexRows != null &&
            _productFolderIndexSessionGeneration == _helperSessionGeneration &&
            _productFolderIndexErrors != null &&
            _productFolderIndexErrors.Count == 0)
        {
            errors = _productFolderIndexErrors;
            builtAt = _productFolderIndexBuiltAt;
            return _productFolderIndexRows;
        }
        var rows = new List<object>();
        errors = new List<object>();
        var pathById = new Dictionary<int, string>();
        var idByPath = new Dictionary<string, int>(
            StringComparer.OrdinalIgnoreCase);
        var entityById =
            new Dictionary<int, IEAPProductFolderEntity>();
        try
        {
            foreach (var root in _svc.GetAllRootProductFolders() ??
                     new IEAPProductFolderEntity[0])
            {
                IndexSeriesFolder(
                    root, "", new List<string>(), rows, errors, pathById,
                    idByPath, entityById);
            }
        }
        catch (Exception ex)
        {
            errors.Add(new Dictionary<string, object>
            {
                { "folder_path", "" },
                { "area", "roots" },
                { "detail", ex.Message }
            });
        }
        builtAt = UnixNowSeconds();
        _productFolderIndexErrors = errors;
        _productFolderIndexBuiltAt = builtAt;
        _productFolderIndexSessionGeneration = _helperSessionGeneration;
        _productFolderIndexRows = errors.Count == 0 ? rows : null;
        _productFolderPathById = errors.Count == 0 ? pathById : null;
        _productFolderIdByPath = errors.Count == 0 ? idByPath : null;
        _productFolderEntityById = errors.Count == 0 ? entityById : null;
        return rows;
    }

    static void IndexSeriesFolder(
        IEAPProductFolderEntity folder,
        string parentPath,
        List<string> parentNames,
        List<object> rows,
        List<object> errors,
        Dictionary<int, string> pathById = null,
        Dictionary<string, int> idByPath = null,
        Dictionary<int, IEAPProductFolderEntity> entityById = null)
    {
        if (folder == null) return;
        string path = NormalizeProductFolderPath(parentPath + "/" + folder.Name);
        if (pathById != null && folder.ObjectID > 0)
            pathById[folder.ObjectID] = path;
        if (idByPath != null && !string.IsNullOrEmpty(path))
            idByPath[path] = folder.ObjectID;
        if (entityById != null && folder.ObjectID > 0)
            entityById[folder.ObjectID] = folder;
        var names = new List<string>(parentNames);
        names.Add(Convert.ToString(folder.Name));
        rows.Add(new Dictionary<string, object>
        {
            { "object_id", folder.ObjectID },
            { "class_id", folder.ClassID },
            { "identity", folder.IdentityNo },
            { "name", folder.Name },
            { "path", path },
            { "path_parts", names.Cast<object>().ToList() },
            { "depth", names.Count }
        });
        try
        {
            foreach (var child in folder.Children ??
                     new IEAPProductFolderEntity[0])
            {
                IndexSeriesFolder(
                    child, path, names, rows, errors, pathById,
                    idByPath, entityById);
            }
        }
        catch (Exception ex)
        {
            errors.Add(new Dictionary<string, object>
            {
                { "folder_path", path },
                { "area", "children" },
                { "detail", ex.Message }
            });
        }
    }

    static void AddProductRootParts(
        IEAPProductEntity product,
        Dictionary<string, object> row,
        List<object> errors)
    {
        var rootParts = new List<object>();
        var warnings = new List<string>();
        string folderPath = Convert.ToString(row["folder_path"]);
        System.Reflection.PropertyInfo objIdProp = typeof(IEAPPrd2PartEntity).GetProperty("ObjectID");
        System.Reflection.PropertyInfo clsIdProp = typeof(IEAPPrd2PartEntity).GetProperty("ClassID");
        if (objIdProp == null || clsIdProp == null)
        {
            foreach (var iface in typeof(IEAPPrd2PartEntity).GetInterfaces())
            {
                if (objIdProp == null) objIdProp = iface.GetProperty("ObjectID");
                if (clsIdProp == null) clsIdProp = iface.GetProperty("ClassID");
            }
        }
        try
        {
            foreach (var link in product.RelatedRootParts(
                         (IEAPPrd2PartEntity)null) ??
                     new IEAPPrd2PartEntity[0])
            {
                if (link == null || link.RefPart == null) continue;
                int linkId = 0;
                int linkClassId = 1036;
                if (objIdProp != null)
                {
                    try { linkId = Convert.ToInt32(objIdProp.GetValue(link, null)); }
                    catch { }
                }
                if (clsIdProp != null)
                {
                    try
                    {
                        int parsedCls = Convert.ToInt32(clsIdProp.GetValue(link, null));
                        if (parsedCls > 0) linkClassId = parsedCls;
                    }
                    catch { }
                }
                object referenceVal = null;
                try
                {
                    referenceVal = link.Reference;
                }
                catch (Exception ex)
                {
                    warnings.Add("产品根零件关系(link_id=" + linkId + ") reference 读取失败: " + ex.Message);
                }
                rootParts.Add(new Dictionary<string, object>
                {
                    { "object_id", link.RefPart.ObjectID },
                    { "identity", link.RefPart.IdentityNo },
                    { "name", link.RefPart.Name },
                    { "reference", referenceVal },
                    { "link_id", linkId },
                    { "link_class_id", linkClassId }
                });
            }
        }
        catch (Exception ex)
        {
            errors.Add(new Dictionary<string, object>
            {
                { "folder_path", folderPath },
                { "product_id", product.ObjectID },
                { "area", "root_parts" },
                { "detail", ex.Message }
            });
        }
        row["root_parts"] = rootParts;
        if (warnings.Count > 0)
            row["root_parts_warnings"] = warnings;
    }

    static void CollectProductsWithPath(
        IEAPProductFolderEntity pf,
        string parentPath,
        Action<IEAPProductEntity, string> add,
        List<object> errors)
    {
        if (pf == null) return;
        string path = NormalizeProductFolderPath(parentPath + "/" + pf.Name);
        try
        {
            foreach (var prod in pf.RelatedProducts ?? new IEAPProductEntity[0])
                add(prod, path);
        }
        catch (Exception ex)
        {
            errors.Add(new Dictionary<string, object>
            {
                { "folder_path", path },
                { "area", "products" },
                { "detail", ex.Message }
            });
        }
        try
        {
            foreach (var sub in pf.Children ?? new IEAPProductFolderEntity[0])
                CollectProductsWithPath(sub, path, add, errors);
        }
        catch (Exception ex)
        {
            errors.Add(new Dictionary<string, object>
            {
                { "folder_path", path },
                { "area", "children" },
                { "detail", ex.Message }
            });
        }
    }

    static void CollectProducts(IEAPProductFolderEntity pf, Action<IEAPProductEntity> add)
    {
        if (pf == null) return;
        try
        {
            foreach (var prod in pf.RelatedProducts ?? new IEAPProductEntity[0]) add(prod);
            foreach (var sub in pf.Children ?? new IEAPProductFolderEntity[0]) CollectProducts(sub, add);
        }
        catch { }
    }

    static IEAPProductEntity FindProductRecursive(string keyword, out string path)
    {
        path = null;
        foreach (var p in _svc.GetAllRootProducts() ?? new IEAPProductEntity[0])
        {
            if (ProductMatches(p, keyword)) { path = "根"; return p; }
        }
        foreach (var pf in _svc.GetAllRootProductFolders() ?? new IEAPProductFolderEntity[0])
        {
            IEAPProductEntity found = null;
            string cur = FindInProductFolder(pf, keyword, out found);
            if (found != null) { path = cur; return found; }
        }
        return null;
    }

    static bool ProductMatches(IEAPProductEntity p, string keyword)
    {
        string kw = keyword.Trim();
        bool idOk = !string.IsNullOrEmpty(p.IdentityNo) &&
                    p.IdentityNo.IndexOf(kw, StringComparison.OrdinalIgnoreCase) >= 0;
        bool nameOk = !string.IsNullOrEmpty(p.Name) &&
                      p.Name.IndexOf(kw, StringComparison.OrdinalIgnoreCase) >= 0;
        return idOk || nameOk;
    }

    static string FindInProductFolder(IEAPProductFolderEntity pf, string keyword, out IEAPProductEntity found)
    {
        found = null;
        if (pf == null) return "";
        try
        {
            foreach (var prod in pf.RelatedProducts ?? new IEAPProductEntity[0])
            {
                if (ProductMatches(prod, keyword)) { found = prod; return pf.Name; }
            }
            foreach (var sub in pf.Children ?? new IEAPProductFolderEntity[0])
            {
                string subPath = FindInProductFolder(sub, keyword, out found);
                if (found != null) return (string.IsNullOrEmpty(pf.Name) ? "" : pf.Name + " / ") + subPath;
            }
        }
        catch { }
        return "";
    }

    static IEAPProductFolderEntity FindScopedProductFolder(
        IEAPProductFolderEntity folder,
        string targetPath,
        string parentPath,
        ref string readError)
    {
        if (folder == null) return null;
        try
        {
            string name = (folder.Name ?? "").Trim();
            string path = NormalizeProductFolderPath(parentPath + "/" + name);
            bool singleName = !targetPath.Contains("/");
            if (string.Equals(path, targetPath, StringComparison.OrdinalIgnoreCase) ||
                (singleName &&
                 (string.Equals(name, targetPath, StringComparison.OrdinalIgnoreCase) ||
                  string.Equals((folder.IdentityNo ?? "").Trim(), targetPath,
                                StringComparison.OrdinalIgnoreCase))))
            {
                return folder;
            }
            if (!singleName && path.Length > 0 &&
                !targetPath.StartsWith(path + "/", StringComparison.OrdinalIgnoreCase))
            {
                return null;
            }
            foreach (var child in folder.Children ?? new IEAPProductFolderEntity[0])
            {
                var found = FindScopedProductFolder(child, targetPath, path, ref readError);
                if (found != null) return found;
            }
        }
        catch (Exception ex)
        {
            if (readError == null) readError = ex.Message;
        }
        return null;
    }

    static Dictionary<string, object> FindProductInFolderRecursive(
        IEAPProductFolderEntity folder,
        string identity,
        string parentPath,
        ref string readError)
    {
        if (folder == null) return null;
        string path = parentPath;
        try
        {
            path = NormalizeProductFolderPath(parentPath + "/" + folder.Name);
            foreach (var product in folder.RelatedProducts ?? new IEAPProductEntity[0])
            {
                if (product == null) continue;
                try
                {
                    string productIdentity = (product.IdentityNo ?? "").Trim();
                    if (!string.Equals(productIdentity, identity, StringComparison.OrdinalIgnoreCase))
                    {
                        continue;
                    }
                    return new Dictionary<string, object>
                    {
                        { "object_id", product.ObjectID },
                        { "identity", productIdentity },
                        { "name", product.Name },
                        { "product_path", path }
                    };
                }
                catch (Exception ex)
                {
                    if (readError == null) readError = ex.Message;
                }
            }
        }
        catch (Exception ex)
        {
            if (readError == null) readError = ex.Message;
        }
        try
        {
            foreach (var child in folder.Children ?? new IEAPProductFolderEntity[0])
            {
                var found = FindProductInFolderRecursive(child, identity, path, ref readError);
                if (found != null) return found;
            }
        }
        catch (Exception ex)
        {
            if (readError == null) readError = ex.Message;
        }
        return null;
    }

    static string NormalizeProductFolderPath(string value)
    {
        return string.Join("/",
            (value ?? "").Replace('\\', '/')
            .Split(new[] { '/' }, StringSplitOptions.RemoveEmptyEntries)
            .Select(x => x.Trim())
            .Where(x => x.Length > 0));
    }

    static IEAPProductFolderEntity FindProductFolderRecursive(
        IEAPProductFolderEntity folder,
        string keyword,
        string parentPath,
        out string matchedPath)
    {
        matchedPath = null;
        if (folder == null) return null;
        string folderName = (folder.Name ?? "").Trim();
        string path = string.IsNullOrEmpty(parentPath)
            ? folderName
            : parentPath + "/" + folderName;
        string normalized = NormalizeProductFolderPath(keyword);
        bool exactPath = string.Equals(
            NormalizeProductFolderPath(path), normalized,
            StringComparison.OrdinalIgnoreCase);
        bool singleName = !normalized.Contains("/") &&
            (string.Equals(folderName, normalized, StringComparison.OrdinalIgnoreCase) ||
             string.Equals((folder.IdentityNo ?? "").Trim(), normalized,
                           StringComparison.OrdinalIgnoreCase));
        if (exactPath || singleName)
        {
            matchedPath = path;
            return folder;
        }
        try
        {
            foreach (var sub in folder.Children ?? new IEAPProductFolderEntity[0])
            {
                string hitPath = null;
                IEAPProductFolderEntity hit = FindProductFolderRecursive(
                    sub, keyword, path, out hitPath);
                if (hit != null)
                {
                    matchedPath = hitPath;
                    return hit;
                }
            }
        }
        catch { }
        return null;
    }

    static IEAPProductFolderEntity FindProductFolderRecursive(
        string keyword,
        out string matchedPath)
    {
        matchedPath = null;
        foreach (var root in _svc.GetAllRootProductFolders() ??
                 new IEAPProductFolderEntity[0])
        {
            string hitPath = null;
            IEAPProductFolderEntity hit = FindProductFolderRecursive(
                root, keyword, "", out hitPath);
            if (hit != null)
            {
                matchedPath = hitPath;
                return hit;
            }
        }
        return null;
    }

    static IEAPProductFolderEntity FindDirectChildProductFolder(
        IEAPProductFolderEntity parent,
        string nameOrIdentity)
    {
        if (parent == null) return null;
        try
        {
            foreach (var child in parent.Children ??
                     new IEAPProductFolderEntity[0])
            {
                if (child != null &&
                    (string.Equals((child.Name ?? "").Trim(),
                                   nameOrIdentity,
                                   StringComparison.OrdinalIgnoreCase) ||
                     string.Equals((child.IdentityNo ?? "").Trim(),
                                   nameOrIdentity,
                                   StringComparison.OrdinalIgnoreCase)))
                {
                    return child;
                }
            }
        }
        catch { }
        return null;
    }

    static IEAPProductFolderEntity FindRootProductFolder(
        string nameOrIdentity)
    {
        try
        {
            foreach (var folder in _svc.GetAllRootProductFolders() ??
                     new IEAPProductFolderEntity[0])
            {
                if (folder != null &&
                    (string.Equals((folder.Name ?? "").Trim(),
                                   nameOrIdentity,
                                   StringComparison.OrdinalIgnoreCase) ||
                     string.Equals((folder.IdentityNo ?? "").Trim(),
                                   nameOrIdentity,
                                   StringComparison.OrdinalIgnoreCase)))
                {
                    return folder;
                }
            }
        }
        catch { }
        return null;
    }

    static bool ProductFolderContainsChild(
        IEAPProductFolderEntity parent,
        int childId)
    {
        try
        {
            parent.Refresh();
            foreach (var child in parent.Children ??
                     new IEAPProductFolderEntity[0])
            {
                if (child != null && child.ObjectID == childId) return true;
            }
        }
        catch { }
        return false;
    }

    static IEAPProductFolderEntity EnsureProductFolderPath(
        string value,
        bool create,
        out bool createdAny,
        out List<string> createdPaths)
    {
        createdAny = false;
        createdPaths = new List<string>();
        string normalized = NormalizeProductFolderPath(value);
        if (string.IsNullOrEmpty(normalized)) return null;
        string[] parts = normalized.Split('/');
        IEAPProductFolderEntity parent = null;
        var resolved = new List<string>();
        foreach (string part in parts)
        {
            IEAPProductFolderEntity current = parent == null
                ? FindRootProductFolder(part)
                : FindDirectChildProductFolder(parent, part);
            if (current == null)
            {
                if (!create) return null;
                current = _svc.NewProductFolder();
                if (current == null) return null;
                try { current.Name = part; } catch { }
                try { current.IdentityNo = part; } catch { }
                try { current.Description = "由图纸上传助手创建"; } catch { }
                bool inserted = false;
                try { inserted = current.Insert(); } catch { }
                if (!inserted || current.ObjectID <= 0) return null;
                if (parent != null)
                {
                    bool linked = false;
                    try { linked = parent.LinkSubProductFolder(current); } catch { }
                    if (!linked ||
                        !ProductFolderContainsChild(parent, current.ObjectID))
                    {
                        return null;
                    }
                }
                createdAny = true;
                resolved.Add(part);
                createdPaths.Add(string.Join("/", resolved));
            }
            else
            {
                resolved.Add((current.Name ?? part).Trim());
            }
            parent = current;
        }
        return parent;
    }

    static Dictionary<string, object> ProductFolderResult(
        IEAPProductFolderEntity folder,
        string path,
        bool createdAny,
        List<string> createdPaths)
    {
        if (folder == null) return Err("product folder not found: " + path);
        return Ok(new Dictionary<string, object>
        {
            { "class_id", folder.ClassID },
            { "object_id", folder.ObjectID },
            { "identity", folder.IdentityNo },
            { "name", folder.Name },
            { "path", path },
            { "existing", !createdAny },
            { "created", createdAny },
            { "created_paths", createdPaths }
        });
    }

    static Dictionary<string, object> CmdEnsureProductFolder(
        Dictionary<string, object> a)
    {
        if (_svc == null || !_svc.HasLogin) return Err("not logged in");
        string path = NormalizeProductFolderPath(
            Convert.ToString(a["keyword"]));
        if (string.IsNullOrEmpty(path)) return Err("product folder is required");
        bool create = !a.ContainsKey("create") ||
                      Convert.ToBoolean(a["create"]);
        if (create)
        {
            return Err(
                "creating product folders is disabled; create the series folder in CAXA first: " +
                path);
        }
        bool createdAny = false;
        List<string> createdPaths = new List<string>();
        IEAPProductFolderEntity folder = EnsureProductFolderPath(
            path, create, out createdAny, out createdPaths);
        if (folder == null)
        {
            return Err("product folder not found: " + path);
        }
        string matchedPath = null;
        IEAPProductFolderEntity verified = FindProductFolderRecursive(
            path, out matchedPath);
        if (verified == null)
        {
            return Err("product folder could not be read back: " + path);
        }
        return ProductFolderResult(
            verified,
            string.IsNullOrEmpty(matchedPath) ? path : matchedPath,
            createdAny,
            createdPaths);
    }

    static Dictionary<string, object> CmdFindProductFolder(Dictionary<string, object> a)
    {
        if (_svc == null || !_svc.HasLogin) return Err("not logged in");
        string keyword = Convert.ToString(a["keyword"]);
        string normalized = NormalizeProductFolderPath(keyword);
        string matchedPath = null;
        IEAPProductFolderEntity folder = null;
        if (_productFolderIdByPath == null ||
            _productFolderEntityById == null ||
            _productFolderPathById == null)
            EnsureSeriesFolderIndex();
        int cachedFolderId;
        IEAPProductFolderEntity cachedFolder;
        if (normalized.Length > 0 &&
            _productFolderIdByPath != null &&
            _productFolderEntityById != null &&
            _productFolderIdByPath.TryGetValue(
                normalized, out cachedFolderId) &&
            _productFolderEntityById.TryGetValue(
                cachedFolderId, out cachedFolder))
        {
            folder = cachedFolder;
            if (_productFolderPathById == null ||
                !_productFolderPathById.TryGetValue(
                    cachedFolderId, out matchedPath) ||
                string.IsNullOrEmpty(matchedPath))
                matchedPath = normalized;
        }
        else
        {
            // Short names and non-canonical hints keep the scoped recursive
            // compatibility fallback. Canonical cached paths use the folder
            // object map above instead of walking the whole tree again.
            folder = FindProductFolderRecursive(keyword, out matchedPath);
        }
        var found = new List<object>();
        if (folder != null)
        {
            found.Add(new Dictionary<string, object>
            {
                { "class_id", folder.ClassID },
                { "object_id", folder.ObjectID },
                { "identity", folder.IdentityNo },
                { "name", folder.Name },
                { "path", matchedPath }
            });
        }
        return Ok(new Dictionary<string, object> { { "found", found } });
    }

    static Dictionary<string, object> CmdFindProductInFolder(Dictionary<string, object> a)
    {
        if (_svc == null || !_svc.HasLogin) return Err("not logged in");
        string identity = Convert.ToString(a["identity"]).Trim();
        string folderPath = NormalizeProductFolderPath(Convert.ToString(a["folder_path"]));
        var found = new List<object>();
        if (identity.Length == 0 || folderPath.Length == 0)
        {
            return Ok(new Dictionary<string, object> { { "found", found } });
        }

        string readError = null;
        try
        {
            foreach (var root in _svc.GetAllRootProductFolders() ?? new IEAPProductFolderEntity[0])
            {
                var folder = FindScopedProductFolder(root, folderPath, "", ref readError);
                if (folder == null) continue;
                var product = FindProductInFolderRecursive(folder, identity, "", ref readError);
                if (product != null)
                {
                    product["folder_path"] = folderPath;
                    found.Add(product);
                }
                break;
            }
        }
        catch (Exception ex)
        {
            if (readError == null) readError = ex.Message;
        }
        if (found.Count == 0 && readError != null)
        {
            var failure = Err("读取系列目录产品失败，无法确认该产品是否存在：" + folderPath);
            failure["stage"] = "product_folder_read";
            failure["detail"] = readError;
            return failure;
        }
        return Ok(new Dictionary<string, object> { { "found", found } });
    }

    static Dictionary<string, object> CmdLinkProductToFolder(Dictionary<string, object> a)
    {
        if (_svc == null || !_svc.HasLogin) return Err("not logged in");
        int productId = Convert.ToInt32(a["product_id"]);
        string folderPath = Convert.ToString(a["product_folder"]);
        IEAPProductEntity product = _svc.GetProduct(productId);
        if (product == null) return Err("product not found: " + productId);
        string matchedPath = null;
        IEAPProductFolderEntity folder = FindProductFolderRecursive(
            folderPath, out matchedPath);
        if (folder == null)
        {
            return Err("product folder not found: " + folderPath);
        }
        bool alreadyLinked = false;
        try
        {
            foreach (var linkedProduct in folder.RelatedProducts ??
                     new IEAPProductEntity[0])
            {
                if (linkedProduct != null &&
                    linkedProduct.ObjectID == product.ObjectID)
                {
                    alreadyLinked = true;
                    break;
                }
            }
        }
        catch { }
        if (!alreadyLinked)
        {
            bool ok = folder.LinkProduct(product);
            if (!ok)
            {
                return WriteError(
                    "LinkProduct returned false: " +
                    product.ObjectID + " -> " + folder.ObjectID,
                    "link_product_to_folder:link",
                    new Dictionary<string, object>
                    {
                        { "product", product.ObjectID },
                        { "product_folder", folder.ObjectID }
                    },
                    product.ObjectID);
            }
        }
        bool verified = false;
        try
        {
            foreach (var linkedProduct in folder.RelatedProducts ??
                     new IEAPProductEntity[0])
            {
                if (linkedProduct != null &&
                    linkedProduct.ObjectID == product.ObjectID)
                {
                    verified = true;
                    break;
                }
            }
        }
        catch { }
        if (!verified)
        {
            return WriteError(
                "product-folder link could not be read back: " +
                product.ObjectID + " -> " + folder.ObjectID,
                "link_product_to_folder:verify",
                new Dictionary<string, object>
                {
                    { "product", product.ObjectID },
                    { "product_folder", folder.ObjectID }
                },
                product.ObjectID);
        }
        try
        {
            return Ok(new Dictionary<string, object>
            {
                { "product_id", product.ObjectID },
                { "product_identity", product.IdentityNo },
                { "product_folder", matchedPath },
                { "product_folder_id", folder.ObjectID },
                { "already_linked", alreadyLinked }
            });
        }
        catch (Exception ex)
        {
            return WriteError(
                "product-folder link created but result readback failed: " +
                ex.Message,
                "link_product_to_folder:verify_result",
                new Dictionary<string, object>
                {
                    { "product", product.ObjectID },
                    { "product_folder", folder.ObjectID }
                },
                product.ObjectID,
                ex.ToString());
        }
    }

    static bool FolderHasProduct(IEAPProductFolderEntity folder, int productId)
    {
        folder.Refresh();
        foreach (var item in folder.RelatedProducts ?? new IEAPProductEntity[0])
        {
            if (item == null) throw new InvalidOperationException("unreadable folder product");
            if (item.ObjectID == productId) return true;
        }
        return false;
    }

    static Dictionary<string, object> CmdUnlinkProductFromFolder(Dictionary<string, object> a)
    {
        if (_svc == null || !_svc.HasLogin) return Err("not logged in");
        int productId = Convert.ToInt32(a["product_id"]);
        string folderPath = Convert.ToString(a["product_folder"]);
        IEAPProductEntity product = _svc.GetProduct(productId);
        if (product == null) return Err("product not found: " + productId);
        string matchedPath = null;
        IEAPProductFolderEntity folder = FindProductFolderRecursive(
            folderPath, out matchedPath);
        if (folder == null)
        {
            return Err("product folder not found: " + folderPath);
        }
        bool linked = FolderHasProduct(folder, productId);
        if (linked)
        {
            var ids = new Dictionary<string, object>
            {
                { "product", productId },
                { "product_folder", folder.ObjectID }
            };
            string stage = "unlink_product_from_folder:unlink";
            try
            {
                bool removed = folder.UnLinkProduct(product);
                stage = "unlink_product_from_folder:verify";
                if (FolderHasProduct(folder, productId))
                {
                    return WriteError(removed
                        ? "product-folder link still exists after unlink"
                        : "UnLinkProduct returned false and the link still exists",
                        stage, ids, productId);
                }
            }
            catch (Exception ex)
            {
                return WriteError("product-folder unlink could not be confirmed: " + ex.Message,
                    stage, ids, productId, ex.ToString());
            }
        }
        return Ok(new Dictionary<string, object>
        {
            { "product_id", productId },
            { "product_folder", matchedPath },
            { "was_linked", linked }
        });
    }

    static IEAPPrd2PartEntity FindProductRootLink(IEAPProductEntity product, int partId)
    {
        product.Refresh();
        bool incomplete = false;
        foreach (var link in product.RelatedRootParts((IEAPPrd2PartEntity)null) ??
                 new IEAPPrd2PartEntity[0])
        {
            IEAPPartEntity part = link == null ? null : link.RefPart;
            if (part == null || part.ObjectID <= 0)
            {
                incomplete = true;
                continue;
            }
            if (part.ObjectID == partId) return link;
        }
        if (incomplete) throw new InvalidOperationException("unreadable product-part endpoint");
        return null;
    }

    static Dictionary<string, object> CmdUnlinkProductPart(Dictionary<string, object> a)
    {
        if (_svc == null || !_svc.HasLogin) return Err("not logged in");
        int productId = Convert.ToInt32(a["product_id"]);
        int partId = Convert.ToInt32(a["part_id"]);
        IEAPProductEntity product = _svc.GetProduct(productId);
        IEAPPartEntity part = _svc.GetPart(partId);
        if (product == null || part == null) return Err("product/part not found");
        IEAPPrd2PartEntity match = FindProductRootLink(product, partId);
        if (match != null)
        {
            var ids = new Dictionary<string, object>
            {
                { "product", productId },
                { "part", partId },
                { "relation", match.ObjectID }
            };
            bool ok = false;
            try { ok = product.UnLinkPart(part, match); } catch { }
            if (!ok)
            {
                try { ok = product.UnLinkPart(part, null); } catch { }
            }
            if (!ok)
            {
                // Some CAXA 2011 builds expose the relation but return
                // “not implemented” for UnLinkPart. Delete only the verified
                // product-part relation object; never delete Product or Part.
                try
                {
                    _deleteDialogAutoConfirm = true;
                    try { match.Delete(); }
                    finally { _deleteDialogAutoConfirm = false; }
                    ok = true;
                }
                catch { }
            }

            const string stage = "unlink_product_part:verify";
            try
            {
                if (FindProductRootLink(product, partId) != null)
                {
                    return WriteError(ok
                        ? "product-part link still exists after unlink"
                        : "product-part relation could not be removed", stage, ids, partId);
                }
            }
            catch (Exception ex)
            {
                return WriteError("product-part unlink could not be confirmed: " + ex.Message,
                    stage, ids, partId, ex.ToString());
            }
        }
        return Ok(new Dictionary<string, object>
        {
            { "product_id", productId },
            { "part_id", partId },
            { "was_linked", match != null }
        });
    }

    static Dictionary<string, object> CmdUnlinkPartRelation(Dictionary<string, object> a)
    {
        if (_svc == null || !_svc.HasLogin) return Err("not logged in");
        short linkClassId = Convert.ToInt16(a["link_class_id"]);
        int linkId = Convert.ToInt32(a["link_id"]);
        int parentId = Convert.ToInt32(a["parent_id"]);
        int childId = Convert.ToInt32(a["child_id"]);
        bool requireReference = a.ContainsKey("require_reference") && Convert.ToBoolean(a["require_reference"]);
        IEAPPartEntity parent = _svc.GetPart(parentId);
        if (parent == null) return Err("parent part not found: " + parentId);
        parent.Refresh();
        IEAPPart2PartEntity match = null;
        foreach (var link in parent.Children(null) ?? new IEAPPart2PartEntity[0])
        {
            if (link != null && link.ClassID == linkClassId &&
                link.ObjectID == linkId && ReadPart2PartChildId(link, parentId) == childId)
            {
                match = link;
                break;
            }
        }
        if (match == null)
        {
            return Err("part relation not found under parent: " + linkId);
        }
        if (requireReference && !match.Reference)
        {
            return Err("refusing to unlink non-borrow ownership relation: " + linkId);
        }
        var ids = new Dictionary<string, object>
        {
            { "parent", parentId },
            { "child", childId },
            { "relation", linkId }
        };
        _deleteDialogAutoConfirm = true;
        try { match.Delete(); }
        catch (Exception ex)
        {
            return WriteError("part relation delete failed: " + ex.Message,
                "unlink_part_relation:after_delete", ids, linkId, ex.ToString());
        }
        finally { _deleteDialogAutoConfirm = false; }

        const string stage = "unlink_part_relation:verify";
        try
        {
            parent.Refresh();
            foreach (var link in parent.Children(null) ?? new IEAPPart2PartEntity[0])
            {
                if (link == null)
                {
                    throw new InvalidOperationException("unreadable Part2Part relation");
                }
                if (link.ClassID == linkClassId && link.ObjectID == linkId)
                {
                    return WriteError("part relation still exists after delete", stage, ids, linkId);
                }
            }
        }
        catch (Exception ex)
        {
            return WriteError("part relation delete could not be confirmed: " + ex.Message,
                stage, ids, linkId, ex.ToString());
        }
        return Ok(new Dictionary<string, object>
        {
            { "link_class_id", linkClassId },
            { "link_id", linkId },
            { "parent_id", parentId },
            { "child_id", childId },
            { "deleted_relation_only", true }
        });
    }

    static List<IEAPProductEntity> GetAllProductsList()
    {
        var all = new List<IEAPProductEntity>();
        var seen = new HashSet<int>();
        Action<IEAPProductEntity> add = p =>
        {
            if (seen.Add(p.ObjectID)) all.Add(p);
        };
        foreach (var p in _svc.GetAllRootProducts() ?? new IEAPProductEntity[0]) add(p);
        foreach (var pf in _svc.GetAllRootProductFolders() ?? new IEAPProductFolderEntity[0]) CollectProducts(pf, add);
        return all;
    }

    static bool PartMatches(IEAPPartEntity pt, string keyword)
    {
        string kw = keyword.Trim();
        bool idOk = !string.IsNullOrEmpty(pt.IdentityNo) &&
                    pt.IdentityNo.IndexOf(kw, StringComparison.OrdinalIgnoreCase) >= 0;
        bool nameOk = !string.IsNullOrEmpty(pt.Name) &&
                      pt.Name.IndexOf(kw, StringComparison.OrdinalIgnoreCase) >= 0;
        return idOk || nameOk;
    }

    static void SearchPartRecursive(IEAPPartEntity pt, string keyword, List<Dictionary<string, object>> found,
                                    HashSet<string> visited, string path, int limit)
    {
        if (pt == null || found.Count >= limit) return;
        string key = "P" + pt.ClassID + ":" + pt.ObjectID;
        if (!visited.Add(key)) return;
        if (PartMatches(pt, keyword))
        {
            found.Add(new Dictionary<string, object>
            {
                { "part_id", pt.ObjectID },
                { "identity", pt.IdentityNo },
                { "name", pt.Name },
                { "is_borrowed", pt.IsBorrowed },
                { "path", path }
            });
            if (found.Count >= limit) return;
        }
        try
        {
            foreach (var l in pt.Children(null) ?? new IEAPPart2PartEntity[0])
            {
                if (l == null || l.RefSubPart == null) continue;
                SearchPartRecursive(l.RefSubPart, keyword, found, visited, path + " / " + pt.IdentityNo, limit);
            }
        }
        catch { }
    }

    static Dictionary<string, object> CmdFindPart(Dictionary<string, object> a)
    {
        if (_svc == null || !_svc.HasLogin) return Err("not logged in");
        string keyword = Convert.ToString(a["keyword"]);
        int limit = a.ContainsKey("limit") ? Convert.ToInt32(a["limit"]) : 5;
        var found = new List<Dictionary<string, object>>();
        int productsScanned = 0;
        foreach (var prod in GetAllProductsList())
        {
            productsScanned++;
            try
            {
                foreach (var link in prod.RelatedRootParts((IEAPPrd2PartEntity)null) ?? new IEAPPrd2PartEntity[0])
                {
                    if (link == null || link.RefPart == null) continue;
                    SearchPartRecursive(link.RefPart, keyword, found, new HashSet<string>(),
                        "产品 " + (prod.IdentityNo ?? "") + " " + (prod.Name ?? ""), limit);
                    if (found.Count >= limit) break;
                }
            }
            catch { }
            if (found.Count >= limit) break;
        }
        return Ok(new Dictionary<string, object> { { "found", found }, { "products_scanned", productsScanned } });
    }

    static Dictionary<string, object> CmdPartBasicById(Dictionary<string, object> a)
    {
        if (_svc == null || !_svc.HasLogin) return Err("not logged in");
        if (a == null || !a.ContainsKey("part_id") || a["part_id"] == null)
            return Err("part_id is required");
        int partId;
        try { partId = Convert.ToInt32(a["part_id"]); }
        catch (Exception ex) { return Err("invalid part_id: " + ex.Message); }
        if (partId <= 0) return Err("part_id must be positive");

        var timer = Stopwatch.StartNew();
        var warnings = new List<string>();
        var errors = new List<string>();
        IEAPPartEntity part = _svc.GetPart(partId);
        if (part == null)
        {
            timer.Stop();
            return Err("part not found: " + partId);
        }

        string refreshErr = null;
        try
        {
            part.Refresh();
        }
        catch (Exception exRefresh)
        {
            refreshErr = exRefresh.Message;
            try
            {
                part.Retrieve();
                warnings.Add("part.Refresh() 失败，已回退 Retrieve(): " + refreshErr);
            }
            catch (Exception exRetrieve)
            {
                timer.Stop();
                return Err("part refresh/retrieve failed: " + exRetrieve.Message);
            }
        }

        int objectId = partId;
        int classId = 1019;
        string identity = "";
        string name = "";
        try { objectId = part.ObjectID; }
        catch (Exception ex) { warnings.Add("读取 ObjectID 失败: " + ex.Message); }
        try
        {
            int rawClassId = part.ClassID;
            if (rawClassId > 0) classId = rawClassId;
        }
        catch (Exception ex) { warnings.Add("读取 ClassID 失败: " + ex.Message); }
        try { identity = part.IdentityNo ?? ""; }
        catch (Exception ex) { warnings.Add("读取 IdentityNo 失败: " + ex.Message); }
        try { name = part.Name ?? ""; }
        catch (Exception ex) { warnings.Add("读取 Name 失败: " + ex.Message); }

        var partDict = new Dictionary<string, object>
        {
            { "object_id", objectId },
            { "class_id", classId },
            { "identity", identity },
            { "name", name }
        };
        foreach (string propName in new[]
        {
            "MaterialNo", "description", "creator", "creationdate",
            "lastmodifier", "lastmodifydate"
        })
        {
            try
            {
                partDict[propName] = part.GetValueAsString(propName) ?? "";
            }
            catch (Exception ex)
            {
                partDict[propName] = "";
                warnings.Add("读取字段 " + propName + " 失败: " + ex.Message);
            }
        }
        timer.Stop();
        return Ok(new Dictionary<string, object>
        {
            { "part_id", objectId },
            { "part", partDict },
            { "object_id", objectId },
            { "class_id", classId },
            { "identity", identity },
            { "name", name },
            { "source", "caxa_eap" },
            { "complete", errors.Count == 0 },
            { "warnings", warnings },
            { "errors", errors },
            { "elapsed_ms", timer.ElapsedMilliseconds },
            { "observed_at", UnixNowSeconds() },
            { "protocol_version", 2 },
            { "session_generation", _helperSessionGeneration }
        });
    }

    static Dictionary<string, object> CmdPartInfo(Dictionary<string, object> a)
    {
        if (_svc == null || !_svc.HasLogin) return Err("not logged in");
        int id = Convert.ToInt32(a["part_id"]);
        IEAPPartEntity pt = _svc.GetPart(id);
        if (pt == null) return Err("part not found: " + id);
        string refreshError = null;
        try { pt.Refresh(); }
        catch (Exception ex) { refreshError = ex.Message; }
        var res = new Dictionary<string, object>
        {
            { "part_id", pt.ObjectID },
            { "identity", pt.IdentityNo },
            { "name", pt.Name },
            { "is_borrowed", pt.IsBorrowed }
        };
        if (refreshError != null) res["refresh_error"] = refreshError;
        var children = new List<object>();
        try
        {
            foreach (var l in pt.Children(null) ?? new IEAPPart2PartEntity[0])
            {
                var d = new Dictionary<string, object>
                {
                    { "sub_identity", l.RefSubPart != null ? l.RefSubPart.IdentityNo : null },
                    { "sub_name", l.RefSubPart != null ? l.RefSubPart.Name : null },
                    { "sub_id", l.RefSubPart != null ? (object)l.RefSubPart.ObjectID : null },
                    { "reference", l.Reference },
                    { "quantity", l.AssemblyQuantity },
                    { "serial", l.SerialNo }
                };
                if (l.RefSubPart == null)
                {
                    try { l.Refresh(); } catch { }
                    try
                    {
                        d["sub_identity2"] = l.RefSubPart != null ? l.RefSubPart.IdentityNo : null;
                        d["sub_name2"] = l.RefSubPart != null ? l.RefSubPart.Name : null;
                    }
                    catch { }
                    try
                    {
                        var props = l.GetType().GetProperties();
                        foreach (var prop in props)
                        {
                            try
                            {
                                object val = prop.GetValue(l, null);
                                d["prop_" + prop.Name] = val == null ? null : val.ToString();
                            }
                            catch { }
                        }
                    }
                    catch { }
                }
                children.Add(d);
            }
            res["children_count"] = children.Count;
        }
        catch (Exception ex)
        {
            res["children_error"] = ex.Message;
        }
        res["children"] = children;
        try
        {
            var parents = new List<object>();
            foreach (var l in pt.ParentParts(null) ?? new IEAPPart2PartEntity[0])
            {
                parents.Add(new Dictionary<string, object>
                {
                    { "parent_identity", l.RefParentPart != null ? l.RefParentPart.IdentityNo : null },
                    { "parent_name", l.RefParentPart != null ? l.RefParentPart.Name : null },
                    { "parent_id", l.RefParentPart != null ? (object)l.RefParentPart.ObjectID : null },
                    { "reference", l.Reference }
                });
            }
            res["parents"] = parents;
        }
        catch (Exception ex)
        {
            res["parents_error"] = ex.Message;
        }
        try
        {
            var prods = new List<object>();
            foreach (var l in pt.ParentProducts(null) ?? new IEAPPrd2PartEntity[0])
            {
                int? productId = l.RefProduct != null
                    ? (int?)l.RefProduct.ObjectID
                    : null;
                prods.Add(new Dictionary<string, object>
                {
                    { "product_identity", l.RefProduct != null ? l.RefProduct.IdentityNo : null },
                    { "product_name", l.RefProduct != null ? l.RefProduct.Name : null },
                    { "product_id", productId },
                    { "reference", l.Reference }
                });
            }
            res["products"] = prods;
        }
        catch (Exception ex)
        {
            res["products_error"] = ex.Message;
        }
        try
        {
            var linked = new List<object>();
            foreach (var ent in _svc.RetrieveAllLinksOfObject((short)1019, id) ?? new IEAPEntityBase[0])
            {
                var d = new Dictionary<string, object> { { "class", ent.GetType().Name }, { "object_id", ent.ObjectID } };
                string ident = null, nm = null;
                try { ident = ent.GetValueAsString("IdentityNo"); } catch { }
                try { nm = ent.GetValueAsString("name"); } catch { }
                if (string.IsNullOrEmpty(ident))
                {
                    IEAPPartEntity lp = ent as IEAPPartEntity;
                    if (lp != null) ident = lp.IdentityNo;
                    IEAPDrawingEntity ld = ent as IEAPDrawingEntity;
                    if (ld != null) ident = ld.DrawNo;
                }
                d["identity"] = ident;
                d["name"] = nm;
                linked.Add(d);
            }
            res["all_linked_objects"] = linked;
        }
        catch (Exception ex)
        {
            res["all_linked_error"] = ex.Message;
        }
        var linkEndpoints = new List<object>();
        try
        {
            var engine = CAXA.A5.EAP.CommonLibrary.EAPLibEngine.Instance;
            var session = engine != null ? engine.CurSession : null;
            if (session != null)
            {
                var store = session.ObjectStore;
                foreach (var l in pt.Children(null) ?? new IEAPPart2PartEntity[0])
                {
                    var ep = new Dictionary<string, object> { { "reference", l.Reference }, { "quantity", l.AssemblyQuantity } };
                    try { ep["link_class"] = l.ClassID; } catch { }
                    try { ep["link_id"] = l.ObjectID; } catch { }
                    try
                    {
                        var lo = store.RetrieveObject((short)Convert.ToInt32(ep["link_class"]),
                                                      Convert.ToInt32(ep["link_id"]))
                                   as CAXA.A5.EAP.CommonLibrary.Session.ObjectStore.ICaxLinkObject;
                        if (lo != null)
                        {
                            AddEndpoint(ep, "A", lo.RoleAObject);
                            AddEndpoint(ep, "B", lo.RoleBObject);
                        }
                        else
                        {
                            ep["link_error"] = "not ICaxLinkObject";
                        }
                    }
                    catch (Exception ex)
                    {
                        ep["link_error"] = ex.Message;
                    }
                    linkEndpoints.Add(ep);
                }
            }
            else
            {
                res["link_endpoints_session"] = "unavailable";
            }
        }
        catch (Exception ex)
        {
            res["link_endpoints_error"] = ex.Message;
        }
        res["link_endpoints"] = linkEndpoints;
        try
        {
            var engine = CAXA.A5.EAP.CommonLibrary.EAPLibEngine.Instance;
            var session = engine != null ? engine.CurSession : null;
            if (session == null)
            {
                res["lowlevel"] = "session unavailable";
            }
            else
            {
                var store = session.ObjectStore;
                var obj = store.RetrieveObject((short)1019, id) as CAXA.A5.EAP.CommonLibrary.Session.ObjectStore.ICaxObject;
                res["lowlevel_obj"] = obj != null ? "ok" : "null";
                if (obj == null)
                {
                    res["lowlevel"] = "obj null";
                }
                else
                {
                    res["lowlevel_direct_children"] = SafeEnumerate("direct_children", () => TryEnumerate(obj.RetrieveDirectChildren("")));
                    res["lowlevel_relations"] = SafeEnumerate("relations", () => TryEnumerate(obj.RetrieveRelations(null)));
                    res["lowlevel_roleb_relations"] = SafeEnumerate("roleb", () => TryEnumerate(obj.RetrieveRoleBRelations(null)));
                    res["lowlevel_all_links"] = SafeEnumerate("all_links", () => TryEnumerate(obj.RetrieveAllLinks()));
                }
            }
        }
        catch (Exception ex)
        {
            res["lowlevel_error"] = ex.Message;
        }
        return Ok(res);
    }

    static Dictionary<string, object> CmdPartChildren(Dictionary<string, object> a)
    {
        if (_svc == null || !_svc.HasLogin) return Err("not logged in");
        int partId = Convert.ToInt32(a["part_id"]);
        IEAPPartEntity parent = _svc.GetPart(partId);
        if (parent == null) return Err("part not found: " + partId);
        var engine = CAXA.A5.EAP.CommonLibrary.EAPLibEngine.Instance;
        var session = engine != null ? engine.CurSession : null;
        if (session == null) return Err("session unavailable");
        try
        {
            var store = session.ObjectStore;
            var query = store.NewQuery();
            var condition = query.QueryCondition;
            condition.QueriedClassID = 1037;
            var where = store.NewQueryWhere();
            where.QueryRoleType =
                CAXA.A5.EAP.CommonLibrary.Session.ObjectStore.EnumQueryRoleTypes.QueryRoleA;
            where.ClassName = "Part";
            where.PropertyName = "IdentityNo";
            where.OperatorType =
                CAXA.A5.EAP.CommonLibrary.Session.ObjectStore.EnumWhereOperatorTypes.OP_Equal;
            where.OperatorValue = parent.IdentityNo ?? "";
            var rawProperty = where.GetType().GetProperty("RawQueryWhere");
            var rawWhere = rawProperty != null
                ? rawProperty.GetValue(where, null) as
                    Interop.EAPLib.CxDalWhereClause
                : null;
            if (rawWhere == null)
                return Err("query where conversion failed");
            rawWhere.queried_class_role_name = "SubAssemblyPart";
            rawWhere.class_name = "Part";
            rawWhere.role_name = "ParentAssemblyPart";
            rawWhere.property_name = "IdentityNo";
            condition.AddWhere(where);
            if (!query.Run())
                return Err("part children query returned false");
            var result = query.QueryResult;
            var values = result != null
                ? result.GetAllObjectBases() as System.Collections.IEnumerable
                : null;
            var rows = new List<object>();
            var warnings = new List<string>();
            foreach (object raw in values ?? new object[0])
            {
                var row = BuildPartChildRow(partId, raw, warnings);
                if (row != null) rows.Add(row);
            }
            return Ok(new Dictionary<string, object>
            {
                { "part_id", partId },
                { "identity", parent.IdentityNo ?? "" },
                { "children", rows },
                { "count", rows.Count },
                { "warnings", warnings },
                { "complete", true },
                { "protocol_version", 2 },
                { "session_generation", _helperSessionGeneration }
            });
        }
        catch (Exception ex)
        {
            return Err("part children query error: " + ex.Message);
        }
    }

    static Interop.EAPLib.ICxDalDatabase GetDesignTreeDatabase(
        CAXA.A5.EAP.CommonLibrary.Session.ICaxSession session)
    {
        if (_designTreeDatabase != null)
            return _designTreeDatabase;
        string configPath = null;
        try
        {
            string eapPath = Convert.ToString(session.EAPPath);
            if (!string.IsNullOrEmpty(eapPath))
                configPath = Path.Combine(eapPath, "template", "CommData");
        }
        catch { }
        if (string.IsNullOrEmpty(configPath) || !Directory.Exists(configPath))
        {
            configPath = Path.Combine(
                @"C:\Program Files (x86)\Common Files\CAXA Shared",
                @"CAXA EAP\1.0\template\CommData");
        }
        if (!Directory.Exists(configPath))
            throw new DirectoryNotFoundException(
                "CAXA CommData configuration directory not found: " +
                configPath);
        var manager = new Interop.EAPLib.CxDalDatabaseMgrClass();
        manager.config_path = configPath;
        _designTreeDatabase = manager.create_database();
        if (_designTreeDatabase == null)
            throw new InvalidOperationException(
                "CAXA database manager returned null");
        _designTreeDatabaseConfig = configPath;
        return _designTreeDatabase;
    }

    static Dictionary<string, object> CmdPartChildrenSql(
        Dictionary<string, object> a)
    {
        if (_svc == null || !_svc.HasLogin) return Err("not logged in");
        int partId = Convert.ToInt32(a["part_id"]);
        if (partId <= 0) return Err("part_id must be positive");
        int limit = (a.ContainsKey("limit") && a["limit"] != null)
            ? Math.Max(1, Math.Min(2000, Convert.ToInt32(a["limit"])))
            : 0;
        bool hasCursor = limit > 0 && a.ContainsKey("after_link_id") && a["after_link_id"] != null;
        int afterSerial = (a.ContainsKey("after_serial") && a["after_serial"] != null)
            ? Convert.ToInt32(a["after_serial"])
            : -1;
        int afterLinkId = hasCursor ? Convert.ToInt32(a["after_link_id"]) : 0;
        var engine = CAXA.A5.EAP.CommonLibrary.EAPLibEngine.Instance;
        var session = engine != null ? engine.CurSession : null;
        if (session == null) return Err("session unavailable");
        string topClause = limit > 0 ? ("TOP " + (limit + 1) + " ") : "";
        string cursorFilter = hasCursor
            ? (" AND (ISNULL(a.SerialNO,-1)>" + afterSerial +
               " OR (ISNULL(a.SerialNO,-1)=" + afterSerial +
               " AND a.OBJ_ID>" + afterLinkId + "))")
            : "";
        string sql =
            "SELECT " + topClause +
            "a.OBJ_ID AS LINK_ID,ISNULL(a.SerialNO,-1) AS SERIAL_NO," +
            "a.reference,a.AssemblyQuantity," +
            "b.OBJ_ID AS CHILD_ID,b.IdentityNo AS CHILD_IDENTITY," +
            "b.name AS CHILD_NAME," +
            "CASE WHEN EXISTS (SELECT 1 FROM T_PartPartLink c WITH (NOLOCK) " +
            "INNER JOIN T_Part d WITH (NOLOCK) ON c.ROLEB_ID=d.OBJ_ID AND c.ROLEB_CLASS_ID=d.CLASS_ID " +
            "WHERE c.ROLEA_ID=b.OBJ_ID AND c.ROLEA_CLASS_ID=1019 " +
            "AND c.Recycle_ID=0 AND c.Qualification_ID=0 AND d.Recycle_ID=0) THEN 1 ELSE 0 END AS HAS_CHILDREN " +
            "FROM T_PartPartLink a WITH (NOLOCK) INNER JOIN T_Part b WITH (NOLOCK) " +
            "ON a.ROLEB_ID=b.OBJ_ID AND a.ROLEB_CLASS_ID=b.CLASS_ID " +
            "WHERE a.ROLEA_ID=" + partId + " AND a.ROLEA_CLASS_ID=1019 " +
            "AND a.Recycle_ID=0 AND a.Qualification_ID=0 " +
            "AND b.Recycle_ID=0" + cursorFilter + " " +
            "ORDER BY ISNULL(a.SerialNO,-1),a.OBJ_ID";
        var timer = Stopwatch.StartNew();
        try
        {
            var database = GetDesignTreeDatabase(session);
            try
            {
                database.initialize_sql(sql);
                database.execute_sql();
            }
            catch
            {
                CloseDesignTreeDatabase();
                database = GetDesignTreeDatabase(session);
                database.initialize_sql(sql);
                database.execute_sql();
            }
            var rows = new List<Dictionary<string, object>>();
            var warnings = new List<string>();
            bool hasMore = false;
            while (!database.is_eof())
            {
                if (limit > 0 && rows.Count >= limit)
                {
                    hasMore = true;
                    break;
                }
                int childId = Convert.ToInt32(database.get_field("CHILD_ID"));
                int linkId = Convert.ToInt32(database.get_field("LINK_ID"));
                object referenceVal = null;
                try
                {
                    object rawRef = database.get_field("reference");
                    bool parsedRef;
                    if (TryParseReferenceFlag(rawRef, out parsedRef))
                    {
                        referenceVal = parsedRef;
                    }
                    else
                    {
                        warnings.Add(
                            "子项关系(link_id=" + linkId + ", child_id=" + childId +
                            ") reference 字段无法解析: " +
                            (rawRef == null || rawRef == DBNull.Value ? "null" : Convert.ToString(rawRef)));
                    }
                }
                catch (Exception ex)
                {
                    warnings.Add("读取子项关系(link_id=" + linkId + ") reference 失败: " + ex.Message);
                }
                bool hasChildren = false;
                try
                {
                    bool parsedHasChildren;
                    if (TryParseReferenceFlag(database.get_field("HAS_CHILDREN"), out parsedHasChildren))
                        hasChildren = parsedHasChildren;
                }
                catch { hasChildren = true; }
                int serialNo = -1;
                try { serialNo = Convert.ToInt32(database.get_field("SERIAL_NO")); }
                catch { }
                rows.Add(new Dictionary<string, object>
                {
                    { "child_id", childId },
                    { "child_identity",
                        Convert.ToString(
                            database.get_field("CHILD_IDENTITY")) ?? "" },
                    { "child_name",
                        Convert.ToString(database.get_field("CHILD_NAME")) ?? "" },
                    { "reference", referenceVal },
                    { "quantity",
                        Convert.ToString(
                            database.get_field("AssemblyQuantity")) ?? "" },
                    { "link_id", linkId },
                    { "link_class_id", 1037 },
                    { "serial_no", serialNo },
                    { "has_children", hasChildren }
                });
                database.move_next();
            }
            timer.Stop();
            var result = new Dictionary<string, object>
            {
                { "part_id", partId },
                { "children", rows.Cast<object>().ToList() },
                { "count", rows.Count },
                { "source", "caxa_dal_readonly" },
                { "complete", true },
                { "warnings", warnings },
                { "errors", new List<object>() },
                { "elapsed_ms", timer.ElapsedMilliseconds },
                { "observed_at", UnixNowSeconds() },
                { "protocol_version", 2 },
                { "session_generation", _helperSessionGeneration }
            };
            if (limit > 0)
            {
                result["has_more"] = hasMore;
                if (rows.Count > 0)
                {
                    var last = rows[rows.Count - 1];
                    result["next_serial"] = last["serial_no"];
                    result["next_link_id"] = last["link_id"];
                }
            }
            return Ok(result);
        }
        catch (Exception ex)
        {
            timer.Stop();
            CloseDesignTreeDatabase();
            return Err("read-only design tree SQL failed: " + ex.Message);
        }
    }

    static Dictionary<string, object> CmdPartParentsSql(
        Dictionary<string, object> a)
    {
        if (_svc == null || !_svc.HasLogin) return Err("not logged in");
        int partId = Convert.ToInt32(a["part_id"]);
        if (partId <= 0) return Err("part_id must be positive");
        var engine = CAXA.A5.EAP.CommonLibrary.EAPLibEngine.Instance;
        var session = engine != null ? engine.CurSession : null;
        if (session == null) return Err("session unavailable");
        string sql =
            "SELECT a.OBJ_ID AS LINK_ID,a.CLASS_ID AS LINK_CLASS_ID,ISNULL(a.SerialNO,-1) AS SERIAL_NO," +
            "a.reference," +
            "b.OBJ_ID AS PARENT_ID,b.IdentityNo AS PARENT_IDENTITY," +
            "b.name AS PARENT_NAME " +
            "FROM T_PartPartLink a WITH (NOLOCK) " +
            "INNER JOIN T_Part b WITH (NOLOCK) " +
            "ON a.ROLEA_ID=b.OBJ_ID AND a.ROLEA_CLASS_ID=b.CLASS_ID " +
            "WHERE a.ROLEB_ID=" + partId + " AND a.ROLEB_CLASS_ID=1019 " +
            "AND a.Recycle_ID=0 AND a.Qualification_ID=0 " +
            "AND b.Recycle_ID=0 " +
            "ORDER BY ISNULL(a.SerialNO,-1),a.OBJ_ID";
        var timer = Stopwatch.StartNew();
        try
        {
            var database = GetDesignTreeDatabase(session);
            try
            {
                database.initialize_sql(sql);
                database.execute_sql();
            }
            catch
            {
                CloseDesignTreeDatabase();
                database = GetDesignTreeDatabase(session);
                database.initialize_sql(sql);
                database.execute_sql();
            }
            var rows = new List<Dictionary<string, object>>();
            var warnings = new List<string>();
            while (!database.is_eof())
            {
                int parentId = Convert.ToInt32(database.get_field("PARENT_ID"));
                int linkId = Convert.ToInt32(database.get_field("LINK_ID"));
                int linkClassId = 1037;
                try
                {
                    object rawClassId = database.get_field("LINK_CLASS_ID");
                    if (rawClassId != null && rawClassId != DBNull.Value)
                    {
                        int parsedClassId = Convert.ToInt32(rawClassId);
                        if (parsedClassId > 0) linkClassId = parsedClassId;
                    }
                }
                catch { linkClassId = 1037; }
                object referenceVal = null;
                try
                {
                    object rawRef = database.get_field("reference");
                    bool parsedRef;
                    if (TryParseReferenceFlag(rawRef, out parsedRef))
                    {
                        referenceVal = parsedRef;
                    }
                    else
                    {
                        warnings.Add(
                            "父级关系(link_id=" + linkId + ", parent_id=" + parentId +
                            ") reference 字段无法解析: " +
                            (rawRef == null || rawRef == DBNull.Value ? "null" : Convert.ToString(rawRef)));
                    }
                }
                catch (Exception ex)
                {
                    warnings.Add("读取父级关系(link_id=" + linkId + ") reference 失败: " + ex.Message);
                }
                int serialNo = -1;
                try { serialNo = Convert.ToInt32(database.get_field("SERIAL_NO")); }
                catch { }
                rows.Add(new Dictionary<string, object>
                {
                    { "parent_id", parentId },
                    { "parent_identity",
                        Convert.ToString(
                            database.get_field("PARENT_IDENTITY")) ?? "" },
                    { "parent_name",
                        Convert.ToString(
                            database.get_field("PARENT_NAME")) ?? "" },
                    { "reference", referenceVal },
                    { "link_id", linkId },
                    { "link_class_id", linkClassId },
                    { "serial_no", serialNo }
                });
                database.move_next();
            }
            timer.Stop();
            return Ok(new Dictionary<string, object>
            {
                { "part_id", partId },
                { "parents", rows.Cast<object>().ToList() },
                { "count", rows.Count },
                { "source", "caxa_dal_readonly" },
                { "complete", true },
                { "warnings", warnings },
                { "errors", new List<object>() },
                { "elapsed_ms", timer.ElapsedMilliseconds },
                { "observed_at", UnixNowSeconds() },
                { "protocol_version", 2 },
                { "session_generation", _helperSessionGeneration }
            });
        }
        catch (Exception ex)
        {
            timer.Stop();
            CloseDesignTreeDatabase();
            return Err("part parents query error: " + ex.Message);
        }
    }

    static Dictionary<string, object> CmdProductRootPartsSql(
        Dictionary<string, object> a)
    {
        if (_svc == null || !_svc.HasLogin) return Err("not logged in");
        int productId = Convert.ToInt32(a["product_id"]);
        if (productId <= 0) return Err("product_id must be positive");
        var engine = CAXA.A5.EAP.CommonLibrary.EAPLibEngine.Instance;
        var session = engine != null ? engine.CurSession : null;
        if (session == null) return Err("session unavailable");
        string sql =
            "SELECT c.OBJ_ID AS link_id,c.CLASS_ID AS link_class_id,c.reference AS reference," +
            "b.OBJ_ID AS object_id,b.IdentityNo AS [identity]," +
            "b.name AS [name] " +
            "FROM T_ProductPartLink c WITH (NOLOCK) " +
            "INNER JOIN T_Part b WITH (NOLOCK) " +
            "ON c.ROLEB_ID=b.OBJ_ID AND c.ROLEB_CLASS_ID=b.CLASS_ID " +
            "WHERE c.ROLEA_ID=" + productId + " AND c.ROLEA_CLASS_ID=1012 " +
            "AND c.Recycle_ID=0 AND c.Qualification_ID=0 " +
            "AND b.Recycle_ID=0 " +
            "ORDER BY b.IdentityNo,b.OBJ_ID";
        var timer = Stopwatch.StartNew();
        try
        {
            var database = GetDesignTreeDatabase(session);
            try
            {
                database.initialize_sql(sql);
                database.execute_sql();
            }
            catch
            {
                CloseDesignTreeDatabase();
                database = GetDesignTreeDatabase(session);
                database.initialize_sql(sql);
                database.execute_sql();
            }
            var rows = new List<Dictionary<string, object>>();
            var warnings = new List<string>();
            while (!database.is_eof())
            {
                int linkId = 0;
                int linkClassId = 1036;
                try
                {
                    object rawLinkId = database.get_field("link_id");
                    if (rawLinkId != null && rawLinkId != DBNull.Value)
                        linkId = Convert.ToInt32(rawLinkId);
                }
                catch (Exception ex) { warnings.Add("读取根零件 link_id 失败: " + ex.Message); }
                try
                {
                    object rawLinkClassId = database.get_field("link_class_id");
                    if (rawLinkClassId != null && rawLinkClassId != DBNull.Value)
                    {
                        int parsedClassId = Convert.ToInt32(rawLinkClassId);
                        if (parsedClassId > 0) linkClassId = parsedClassId;
                    }
                }
                catch { linkClassId = 1036; }
                object referenceVal = null;
                try
                {
                    object rawRef = database.get_field("reference");
                    bool parsedRef;
                    if (TryParseReferenceFlag(rawRef, out parsedRef))
                    {
                        referenceVal = parsedRef;
                    }
                    else
                    {
                        warnings.Add(
                            "根零件关系(link_id=" + linkId + ") reference 字段无法解析: " +
                            (rawRef == null || rawRef == DBNull.Value ? "null" : Convert.ToString(rawRef)));
                    }
                }
                catch (Exception ex)
                {
                    warnings.Add("读取根零件关系(link_id=" + linkId + ") reference 失败: " + ex.Message);
                }
                rows.Add(new Dictionary<string, object>
                {
                    { "object_id",
                        Convert.ToInt32(database.get_field("object_id")) },
                    { "identity",
                        Convert.ToString(database.get_field("identity")) ?? "" },
                    { "name",
                        Convert.ToString(database.get_field("name")) ?? "" },
                    { "link_id", linkId },
                    { "link_class_id", linkClassId },
                    { "reference", referenceVal }
                });
                database.move_next();
            }
            timer.Stop();
            return Ok(new Dictionary<string, object>
            {
                { "product_id", productId },
                { "items", rows.Cast<object>().ToList() },
                { "count", rows.Count },
                { "source", "caxa_dal_readonly" },
                { "complete", true },
                { "warnings", warnings },
                { "errors", new List<object>() },
                { "elapsed_ms", timer.ElapsedMilliseconds },
                { "observed_at", UnixNowSeconds() },
                { "protocol_version", 2 },
                { "session_generation", _helperSessionGeneration }
            });
        }
        catch (Exception ex)
        {
            timer.Stop();
            CloseDesignTreeDatabase();
            return Err("product root parts query error: " + ex.Message);
        }
    }

    static Dictionary<string, object> BuildPartChildRow(int partId, object raw, List<string> warnings = null)
    {
        var link = raw as
            CAXA.A5.EAP.CommonLibrary.Session.ObjectStore.ICaxLinkObject;
        if (link == null || link.RoleBObject == null)
            return null;
        try
        {
            if (link.RoleAObject == null || link.RoleAObject.ObjectId != partId)
                return null;
        }
        catch
        {
            return null;
        }
        var child = link.RoleBObject;
        object referenceVal = null;
        string quantityText = "";
        try
        {
            string referenceText = link.GetValueAsString("reference");
            if (string.IsNullOrEmpty(referenceText))
                referenceText = link.GetValueAsString("Reference");
            bool parsedRef;
            if (TryParseReferenceFlag(referenceText, out parsedRef))
            {
                referenceVal = parsedRef;
            }
            else if (warnings != null)
            {
                warnings.Add("子项关系(link_id=" + link.ObjectId + ") reference 字段无法解析: " + (referenceText ?? "null"));
            }
        }
        catch (Exception ex)
        {
            if (warnings != null)
                warnings.Add("读取子项关系(link_id=" + link.ObjectId + ") reference 失败: " + ex.Message);
        }
        try { quantityText = link.GetValueAsString("AssemblyQuantity"); }
        catch { }
        return new Dictionary<string, object>
        {
            { "child_id", child.ObjectId },
            { "child_identity", child.GetValueAsString("IdentityNo") ?? "" },
            { "child_name", child.GetValueAsString("name") ?? "" },
            { "reference", referenceVal },
            { "quantity", quantityText },
            { "link_id", link.ObjectId },
            { "link_class_id", 1037 }
        };
    }

    static Dictionary<string, object> CmdPartChildrenPage(
        Dictionary<string, object> a)
    {
        if (_svc == null || !_svc.HasLogin) return Err("not logged in");
        int partId = Convert.ToInt32(a["part_id"]);
        int start = (a.ContainsKey("start") && a["start"] != null)
            ? Math.Max(0, Convert.ToInt32(a["start"]))
            : 0;
        int limit = (a.ContainsKey("limit") && a["limit"] != null)
            ? Math.Max(1, Math.Min(500, Convert.ToInt32(a["limit"])))
            : 100;
        var engine = CAXA.A5.EAP.CommonLibrary.EAPLibEngine.Instance;
        var session = engine != null ? engine.CurSession : null;
        if (session == null) return Err("session unavailable");
        var totalTimer = Stopwatch.StartNew();
        bool reused = false;
        long queryMilliseconds = 0;
        try
        {
            PartChildrenCursor cursor = null;
            bool hasCursor = _partChildrenCursors.TryGetValue(
                partId, out cursor);
            bool reset = start == 0 || !hasCursor || cursor.Rows == null;
            string parentIdentity = hasCursor ? (cursor.ParentIdentity ?? "") : "";
            if (reset)
            {
                RemovePartChildrenCursor(partId);
                IEAPPartEntity parent = _svc.GetPart(partId);
                if (parent == null) return Err("part not found: " + partId);
                parentIdentity = parent.IdentityNo ?? "";
                var store = session.ObjectStore;
                var query = store.NewQuery();
                var condition = query.QueryCondition;
                condition.QueriedClassID = 1037;
                var where = store.NewQueryWhere();
                where.QueryRoleType =
                    CAXA.A5.EAP.CommonLibrary.Session.ObjectStore.EnumQueryRoleTypes.QueryRoleA;
                where.ClassName = "Part";
                where.PropertyName = "IdentityNo";
                where.OperatorType =
                    CAXA.A5.EAP.CommonLibrary.Session.ObjectStore.EnumWhereOperatorTypes.OP_Equal;
                where.OperatorValue = parentIdentity;
                var rawProperty = where.GetType().GetProperty("RawQueryWhere");
                var rawWhere = rawProperty != null
                    ? rawProperty.GetValue(where, null) as
                        Interop.EAPLib.CxDalWhereClause
                    : null;
                if (rawWhere == null)
                    return Err("query where conversion failed");
                rawWhere.queried_class_role_name = "SubAssemblyPart";
                rawWhere.class_name = "Part";
                rawWhere.role_name = "ParentAssemblyPart";
                rawWhere.property_name = "IdentityNo";
                condition.AddWhere(where);
                var queryTimer = Stopwatch.StartNew();
                if (!query.Run())
                    return Err("part children query returned false");
                queryTimer.Stop();
                queryMilliseconds = queryTimer.ElapsedMilliseconds;
                var result = query.QueryResult;
                var values = result != null
                    ? result.GetAllObjectBases() as System.Collections.IEnumerable
                    : null;
                if (values == null)
                    return Err("part children result unavailable");
                var filteredRows = new List<Dictionary<string, object>>();
                var cursorWarnings = new List<string>();
                var enumerator = values.GetEnumerator();
                try
                {
                    while (enumerator.MoveNext())
                    {
                        var row = BuildPartChildRow(partId, enumerator.Current, cursorWarnings);
                        if (row != null) filteredRows.Add(row);
                    }
                }
                finally
                {
                    var disp = enumerator as IDisposable;
                    if (disp != null)
                    {
                        try { disp.Dispose(); } catch { }
                    }
                }
                filteredRows.Sort((left, right) =>
                    Convert.ToInt32(left["link_id"]).CompareTo(
                        Convert.ToInt32(right["link_id"])));
                EvictOldestCursorIfNeeded(32);
                cursor = new PartChildrenCursor
                {
                    Rows = filteredRows,
                    Warnings = cursorWarnings,
                    NextOffset = 0,
                    TotalCount = filteredRows.Count,
                    ParentIdentity = parentIdentity,
                    LastUsedTicks = Stopwatch.GetTimestamp()
                };
                _partChildrenCursors[partId] = cursor;
            }
            else
            {
                reused = true;
                cursor.LastUsedTicks = Stopwatch.GetTimestamp();
            }

            int clampedStart = Math.Min(start, cursor.Rows.Count);
            int take = Math.Min(limit, cursor.Rows.Count - clampedStart);
            var rows = new List<object>(take);
            for (int i = 0; i < take; i++)
                rows.Add(cursor.Rows[clampedStart + i]);
            int finalOffset = clampedStart + rows.Count;
            cursor.NextOffset = finalOffset;
            int totalCount = cursor.TotalCount;
            bool hasMore = finalOffset < totalCount;
            var pageWarnings = cursor.Warnings != null ? new List<string>(cursor.Warnings) : new List<string>();
            if (!hasMore)
                RemovePartChildrenCursor(partId);
            totalTimer.Stop();
            return Ok(new Dictionary<string, object>
            {
                { "part_id", partId },
                { "identity", parentIdentity },
                { "children", rows },
                { "start", clampedStart },
                { "next_offset", finalOffset },
                { "has_more", hasMore },
                { "total_count", totalCount },
                { "cursor_reused", reused },
                { "query_ms", queryMilliseconds },
                { "elapsed_ms", totalTimer.ElapsedMilliseconds },
                { "warnings", pageWarnings },
                { "complete", true },
                { "protocol_version", 2 },
                { "session_generation", _helperSessionGeneration }
            });
        }
        catch (Exception ex)
        {
            RemovePartChildrenCursor(partId);
            return Err("part children page error: " + ex.Message);
        }
    }

    static void AddEndpoint(Dictionary<string, object> ep, string tag,
                            CAXA.A5.EAP.CommonLibrary.Session.ObjectStore.ICaxObject obj)
    {
        var d = new Dictionary<string, object>();
        if (obj == null)
        {
            ep["role" + tag] = null;
            return;
        }
        var ob = obj as CAXA.A5.EAP.CommonLibrary.Session.ObjectStore.ICaxObjectBase;
        if (ob != null)
        {
            try { d["class"] = ob.ClassName; } catch { }
            try { d["object_id"] = ob.ObjectId; } catch { }
            try { d["identity"] = ob.GetValueAsString("IdentityNo"); } catch { }
            try { d["name"] = ob.GetValueAsString("name"); } catch { }
        }
        ep["role" + tag] = d;
    }

    static object SafeEnumerate(string label, Func<object> fn)
    {
        try
        {
            return fn();
        }
        catch (Exception ex)
        {
            return label + " error: " + ex.Message;
        }
    }

    static object TryEnumerate(System.Collections.IEnumerable en)
    {
        var list = new List<object>();
        try
        {
            if (en == null) return "null";
            foreach (object o in en)
            {
                if (o == null) { list.Add(null); continue; }
                var d = new Dictionary<string, object> { { "type", o.GetType().Name } };
                var ob = o as CAXA.A5.EAP.CommonLibrary.Session.ObjectStore.ICaxObjectBase;
                if (ob != null)
                {
                    d["class"] = ob.ClassName;
                    d["object_id"] = ob.ObjectId;
                    try { d["identity"] = ob.GetValueAsString("IdentityNo"); } catch { }
                    try { d["name"] = ob.GetValueAsString("name"); } catch { }
                }
                list.Add(d);
            }
            return list;
        }
        catch (Exception ex)
        {
            return "error: " + ex.Message;
        }
    }

    static Dictionary<string, object> CmdFindPartInProduct(Dictionary<string, object> a)
    {
        if (_svc == null || !_svc.HasLogin) return Err("not logged in");
        int productId = Convert.ToInt32(a["product_id"]);
        string keyword = Convert.ToString(a["keyword"]);
        int limit = a.ContainsKey("limit") ? Convert.ToInt32(a["limit"]) : 20;
        IEAPProductEntity prod = _svc.GetProduct(productId);
        if (prod == null) return Err("product not found: " + productId);
        var found = new List<Dictionary<string, object>>();
        try
        {
            foreach (var link in prod.RelatedRootParts((IEAPPrd2PartEntity)null) ?? new IEAPPrd2PartEntity[0])
            {
                if (link == null || link.RefPart == null) continue;
                SearchPartRecursive(link.RefPart, keyword, found, new HashSet<string>(),
                    "产品 " + (prod.IdentityNo ?? "") + " " + (prod.Name ?? ""), limit);
                if (found.Count >= limit) break;
            }
        }
        catch { }
        return Ok(new Dictionary<string, object> { { "found", found } });
    }

    static Dictionary<string, object> CmdQueryParts(Dictionary<string, object> a)
    {
        if (_svc == null || !_svc.HasLogin) return Err("not logged in");
        string keyword = Convert.ToString(a["keyword"]);
        int limit = a.ContainsKey("limit")
            ? Math.Max(1, Convert.ToInt32(a["limit"])) : 500;
        var engine = CAXA.A5.EAP.CommonLibrary.EAPLibEngine.Instance;
        var session = engine != null ? engine.CurSession : null;
        if (session == null) return Err("session unavailable");
        try
        {
            var store = session.ObjectStore;
            var q = store.NewQuery();
            var cond = q.QueryCondition;
            cond.QueriedClassID = 1019;
            var where = store.NewQueryWhere();
            where.PropertyName = "IdentityNo";
            where.OperatorType = CAXA.A5.EAP.CommonLibrary.Session.ObjectStore.EnumWhereOperatorTypes.OP_Contain;
            where.OperatorValue = keyword;
            cond.AddWhere(where);
            bool ok = q.Run();
            var qr = q.QueryResult;
            var items = new List<object>();
            var all = qr.GetAllObjectBases() as System.Collections.IEnumerable;
            foreach (object raw in all ?? new object[0])
            {
                if (items.Count >= limit) break;
                var single = TryEnumerate(new object[] { raw }) as List<object>;
                if (single != null && single.Count > 0)
                    items.Add(single[0]);
            }
            return Ok(new Dictionary<string, object> { { "run", ok }, { "count", qr.Count }, { "items", items } });
        }
        catch (Exception ex)
        {
            return Err("query error: " + ex.Message);
        }
    }

    static Dictionary<string, object> CmdSearchPartsSql(
        Dictionary<string, object> a)
    {
        if (_svc == null || !_svc.HasLogin) return Err("not logged in");
        string keyword = SanitizeSqlKeyword(
            a.ContainsKey("keyword") ? Convert.ToString(a["keyword"]) : "");
        if (keyword.Length == 0) return Err("keyword is required");
        int limit = (a.ContainsKey("limit") && a["limit"] != null)
            ? Math.Max(1, Math.Min(500, Convert.ToInt32(a["limit"])))
            : 100;
        string mode = a.ContainsKey("mode") && a["mode"] != null
            ? Convert.ToString(a["mode"]).Trim().ToLowerInvariant()
            : "all";
        string literal = keyword.Replace("'", "''");
        var engine = CAXA.A5.EAP.CommonLibrary.EAPLibEngine.Instance;
        var session = engine != null ? engine.CurSession : null;
        if (session == null) return Err("session unavailable");

        var timer = Stopwatch.StartNew();
        try
        {
            int fetchLimit = limit + 1;
            var items = new List<object>();
            var seenIds = new HashSet<int>();
            Action<string> runQuery = (querySql) =>
            {
                var database = GetDesignTreeDatabase(session);
                try
                {
                    database.initialize_sql(querySql);
                    database.execute_sql();
                }
                catch
                {
                    CloseDesignTreeDatabase();
                    database = GetDesignTreeDatabase(session);
                    database.initialize_sql(querySql);
                    database.execute_sql();
                }
                while (!database.is_eof() && items.Count < fetchLimit)
                {
                    int oid = Convert.ToInt32(database.get_field("object_id"));
                    if (oid > 0 && seenIds.Add(oid))
                    {
                        items.Add(new Dictionary<string, object>
                        {
                            { "object_id", oid },
                            { "class_id", 1019 },
                            { "identity",
                                Convert.ToString(database.get_field("identity")) ?? "" },
                            { "name",
                                Convert.ToString(database.get_field("name")) ?? "" }
                        });
                    }
                    database.move_next();
                }
            };

            if (mode == "code")
            {
                string likeLiteral = EscapeLikeLiteral(keyword).Replace("'", "''");
                string prefixSql =
                    "SELECT TOP (" + fetchLimit + ") OBJ_ID AS object_id," +
                    "IdentityNo AS [identity],[name] AS [name] " +
                    "FROM T_Part WITH (NOLOCK) WHERE Recycle_ID=0 " +
                    "AND IdentityNo LIKE N'" + likeLiteral + "%' ESCAPE '\\' " +
                    "ORDER BY CASE WHEN IdentityNo=N'" + literal + "' THEN 0 ELSE 1 END," +
                    "LEN(IdentityNo),IdentityNo,[name],OBJ_ID";
                runQuery(prefixSql);
                if (items.Count < fetchLimit)
                {
                    string containsSql =
                        "SELECT TOP (" + fetchLimit + ") OBJ_ID AS object_id," +
                        "IdentityNo AS [identity],[name] AS [name] " +
                        "FROM T_Part WITH (NOLOCK) WHERE Recycle_ID=0 " +
                        "AND CHARINDEX(N'" + literal + "',IdentityNo)>0 " +
                        "ORDER BY LEN(IdentityNo),IdentityNo,[name],OBJ_ID";
                    runQuery(containsSql);
                }
            }
            else
            {
                string sql =
                    "SELECT TOP (" + fetchLimit + ") OBJ_ID AS object_id," +
                    "IdentityNo AS [identity],[name] AS [name] " +
                    "FROM T_Part WITH (NOLOCK) WHERE Recycle_ID=0 " +
                    "AND (CHARINDEX(N'" + literal + "',IdentityNo)>0 " +
                    "OR CHARINDEX(N'" + literal + "',[name])>0) " +
                    "ORDER BY CASE " +
                    "WHEN IdentityNo=N'" + literal + "' THEN 0 " +
                    "WHEN LEFT(IdentityNo,LEN(N'" + literal + "'))=N'" +
                    literal + "' THEN 1 " +
                    "WHEN CHARINDEX(N'" + literal + "',IdentityNo)>0 THEN 2 " +
                    "WHEN [name]=N'" + literal + "' THEN 3 " +
                    "WHEN LEFT([name],LEN(N'" + literal + "'))=N'" +
                    literal + "' THEN 4 " +
                    "ELSE 5 END,LEN(IdentityNo),IdentityNo,[name],OBJ_ID";
                runQuery(sql);
            }

            bool hasMore = items.Count > limit;
            if (hasMore)
                items = items.GetRange(0, limit);
            timer.Stop();
            return Ok(new Dictionary<string, object>
            {
                { "keyword", keyword },
                { "items", items },
                { "count", items.Count },
                { "truncated", hasMore },
                { "has_more", hasMore },
                { "complete", true },
                { "elapsed_ms", timer.ElapsedMilliseconds },
                { "source", "caxa_dal_readonly" },
                { "observed_at", UnixNowSeconds() },
                { "protocol_version", 2 },
                { "session_generation", _helperSessionGeneration }
            });
        }
        catch (Exception ex)
        {
            timer.Stop();
            CloseDesignTreeDatabase();
            return Err("read-only part search failed: " + ex.Message);
        }
    }

    static Dictionary<string, object> CmdQueryProduct(Dictionary<string, object> a)
    {
        if (_svc == null || !_svc.HasLogin) return Err("not logged in");
        string keyword = SanitizeSqlKeyword(
            a.ContainsKey("keyword") ? Convert.ToString(a["keyword"]) : "");
        if (keyword.Length == 0) return Err("keyword is required");
        string literal = keyword.Replace("'", "''");
        var engine = CAXA.A5.EAP.CommonLibrary.EAPLibEngine.Instance;
        var session = engine != null ? engine.CurSession : null;
        if (session == null) return Err("session unavailable");
        string sql =
            "SELECT TOP 500 OBJ_ID AS object_id,IdentityNo AS [identity]," +
            "[name] AS [name] FROM T_Product WITH (NOLOCK) " +
            "WHERE Recycle_ID=0 AND CHARINDEX(N'" + literal + "',[name])>0 " +
            "ORDER BY CASE WHEN [name]=N'" + literal + "' THEN 0 ELSE 1 END," +
            "LEN([name]),[name],OBJ_ID";
        try
        {
            var database = GetDesignTreeDatabase(session);
            try
            {
                database.initialize_sql(sql);
                database.execute_sql();
            }
            catch
            {
                CloseDesignTreeDatabase();
                database = GetDesignTreeDatabase(session);
                database.initialize_sql(sql);
                database.execute_sql();
            }
            var items = new List<object>();
            while (!database.is_eof())
            {
                items.Add(new Dictionary<string, object>
                {
                    { "object_id",
                        Convert.ToInt32(database.get_field("object_id")) },
                    { "identity",
                        Convert.ToString(database.get_field("identity")) ?? "" },
                    { "name",
                        Convert.ToString(database.get_field("name")) ?? "" }
                });
                database.move_next();
            }
            return Ok(new Dictionary<string, object>
            {
                { "keyword", keyword },
                { "items", items },
                { "count", items.Count },
                { "source", "caxa_dal_readonly" }
            });
        }
        catch (Exception ex)
        {
            CloseDesignTreeDatabase();
            return Err("read-only product query failed: " + ex.Message);
        }
    }

    static Dictionary<string, object> CmdFindProductByPart(
        Dictionary<string, object> a)
    {
        if (_svc == null || !_svc.HasLogin) return Err("not logged in");
        string identity = Convert.ToString(a["identity"]).Trim().ToUpperInvariant();
        int limit = a.ContainsKey("limit") ? Convert.ToInt32(a["limit"]) : 20;
        if (identity.Length == 0) return Err("identity is required");
        string step = "init";
        try
        {
            var engine = CAXA.A5.EAP.CommonLibrary.EAPLibEngine.Instance;
            var session = engine != null ? engine.CurSession : null;
            if (session == null) return Err("session unavailable");
            var store = session.ObjectStore;
            step = "new_query";
            var query = store.NewQuery();
            var condition = query.QueryCondition;
            if (condition == null) return Err("query condition is null");
            condition.QueriedClassID = 1012;

            step = "start_object";
            var classifications = store.GetAllObjectsByClassName(
                "ProductClassification") as System.Collections.IEnumerable;
            foreach (object rawCandidate in classifications ?? new object[0])
            {
                var candidate = rawCandidate as
                    CAXA.A5.EAP.CommonLibrary.Session.ObjectStore.ICaxObject;
                if (candidate == null) continue;
                string candidateName = "";
                try { candidateName = candidate.GetValueAsString("name"); }
                catch { }
                if (!string.Equals(
                        candidateName, "HT合同特殊",
                        StringComparison.OrdinalIgnoreCase))
                    continue;
                condition.StartObject = candidate;
                break;
            }
            if (condition.StartObject == null)
                return Err("start ProductClassification HT合同特殊 not found");

            step = "new_where";
            var where = store.NewQueryWhere();
            if (where == null) return Err("query where is null");
            where.QueryRoleType =
                CAXA.A5.EAP.CommonLibrary.Session.ObjectStore.EnumQueryRoleTypes.QueryRoleB;
            where.ClassName = "Part";
            where.PropertyName = "IdentityNo";
            where.OperatorType =
                CAXA.A5.EAP.CommonLibrary.Session.ObjectStore.EnumWhereOperatorTypes.OP_Contain;
            where.OperatorValue = identity;
            var rawProperty = where.GetType().GetProperty("RawQueryWhere");
            var rawWhere = rawProperty != null
                ? rawProperty.GetValue(where, null) as
                    Interop.EAPLib.CxDalWhereClause
                : null;
            if (rawWhere == null)
                return Err("query where conversion failed");
            rawWhere.queried_class_role_name = "ProdWithTopAssembly";
            rawWhere.class_name = "Part";
            rawWhere.role_name = "TopAssemblyInProd";
            rawWhere.property_name = "IdentityNo";
            step = "add_where";
            condition.AddWhere(where);

            step = "run_query";
            bool ok = query.Run();
            if (!ok) return Err("advanced query returned false");
            var items = new List<object>();
            var result = query.QueryResult;
            if (result != null)
            {
                var rawResults = result.GetAllObjectBases() as
                    System.Collections.IEnumerable;
                foreach (object rawObject in rawResults ?? new object[0])
                {
                    if (items.Count >= limit) break;
                    var obj = rawObject as
                        CAXA.A5.EAP.CommonLibrary.Session.ObjectStore.ICaxObjectBase;
                    if (obj == null) continue;
                    var row = new Dictionary<string, object>
                    {
                        { "object_id", obj.ObjectId },
                        { "class_id", obj.ClassId },
                        { "class_name", obj.ClassName }
                    };
                    foreach (string propertyName in new[]
                    {
                        "IdentityNo", "name", "description"
                    })
                    {
                        try
                        {
                            row[propertyName] =
                                obj.GetValueAsString(propertyName);
                        }
                        catch { }
                    }
                    items.Add(row);
                }
            }
            return Ok(new Dictionary<string, object>
            {
                { "identity", identity },
                { "items", items }
            });
        }
        catch (Exception ex)
        {
            return Err(
                "advanced product query failed at " + step + ": " +
                ex.GetType().FullName + ": " + ex.Message);
        }
    }

    static Dictionary<string, object> CmdFindProductsByPart(
        Dictionary<string, object> a)
    {
        if (_svc == null || !_svc.HasLogin) return Err("not logged in");
        string identity = Convert.ToString(a["identity"]).Trim().ToUpperInvariant();
        int limit = a.ContainsKey("limit") ? Convert.ToInt32(a["limit"]) : 20;
        if (identity.Length == 0) return Err("identity is required");
        string step = "init";
        try
        {
            var engine = CAXA.A5.EAP.CommonLibrary.EAPLibEngine.Instance;
            var session = engine != null ? engine.CurSession : null;
            if (session == null) return Err("session unavailable");
            var store = session.ObjectStore;
            step = "new_query";
            var query = store.NewQuery();
            var condition = query.QueryCondition;
            if (condition == null) return Err("query condition is null");
            condition.QueriedClassID = 1012;
            step = "new_where";
            var where = store.NewQueryWhere();
            where.QueryRoleType =
                CAXA.A5.EAP.CommonLibrary.Session.ObjectStore.EnumQueryRoleTypes.QueryRoleB;
            where.ClassName = "Part";
            where.PropertyName = "IdentityNo";
            where.OperatorType =
                CAXA.A5.EAP.CommonLibrary.Session.ObjectStore.EnumWhereOperatorTypes.OP_Equal;
            where.OperatorValue = identity;
            var rawProperty = where.GetType().GetProperty("RawQueryWhere");
            var rawWhere = rawProperty != null
                ? rawProperty.GetValue(where, null) as
                    Interop.EAPLib.CxDalWhereClause
                : null;
            if (rawWhere == null)
                return Err("query where conversion failed");
            rawWhere.queried_class_role_name = "ProdWithTopAssembly";
            rawWhere.class_name = "Part";
            rawWhere.role_name = "TopAssemblyInProd";
            rawWhere.property_name = "IdentityNo";
            condition.AddWhere(where);
            step = "run_query";
            bool ok = query.Run();
            if (!ok) return Err("advanced product query returned false");
            var items = new List<object>();
            var result = query.QueryResult;
            if (result != null)
            {
                var rawResults = result.GetAllObjectBases() as
                    System.Collections.IEnumerable;
                foreach (object rawObject in rawResults ?? new object[0])
                {
                    if (items.Count >= limit) break;
                    var obj = rawObject as
                        CAXA.A5.EAP.CommonLibrary.Session.ObjectStore.ICaxObjectBase;
                    if (obj == null) continue;
                    var row = new Dictionary<string, object>
                    {
                        { "object_id", obj.ObjectId },
                        { "class_id", obj.ClassId },
                        { "class_name", obj.ClassName }
                    };
                    foreach (string propertyName in new[]
                    {
                        "IdentityNo", "name", "description"
                    })
                    {
                        try
                        {
                            row[propertyName] =
                                obj.GetValueAsString(propertyName);
                        }
                        catch { }
                    }
                    items.Add(row);
                }
            }
            return Ok(new Dictionary<string, object>
            {
                { "identity", identity },
                { "items", items }
            });
        }
        catch (Exception ex)
        {
            return Err(
                "global product query failed at " + step + ": " +
                ex.GetType().FullName + ": " + ex.Message);
        }
    }

    // Read-only generic object query for diagnostics and metadata inspection.
    static Dictionary<string, object> CmdQueryObjects(Dictionary<string, object> a)
    {
        if (_svc == null || !_svc.HasLogin) return Err("not logged in");
        short classId = Convert.ToInt16(a["class_id"]);
        int limit = a.ContainsKey("limit") ? Convert.ToInt32(a["limit"]) : 100;
        var propertyNames = new List<string>();
        if (a.ContainsKey("properties") && a["properties"] != null)
        {
            var values = a["properties"] as System.Collections.IEnumerable;
            if (values != null)
            {
                foreach (object value in values)
                {
                    if (value != null) propertyNames.Add(Convert.ToString(value));
                }
            }
        }
        var engine = CAXA.A5.EAP.CommonLibrary.EAPLibEngine.Instance;
        var session = engine != null ? engine.CurSession : null;
        if (session == null) return Err("session unavailable");
        try
        {
            var store = session.ObjectStore;
            var query = store.NewQuery();
            var condition = query.QueryCondition;
            condition.QueriedClassID = classId;
            if (a.ContainsKey("where_property") && a["where_property"] != null &&
                a.ContainsKey("where_value") && a["where_value"] != null)
            {
                var where = store.NewQueryWhere();
                where.PropertyName = Convert.ToString(a["where_property"]);
                string op = a.ContainsKey("where_operator")
                    ? Convert.ToString(a["where_operator"]).ToLowerInvariant()
                    : "contain";
                switch (op)
                {
                    case "equal":
                        where.OperatorType = CAXA.A5.EAP.CommonLibrary.Session.ObjectStore.EnumWhereOperatorTypes.OP_Equal;
                        break;
                    case "not_equal":
                        where.OperatorType = CAXA.A5.EAP.CommonLibrary.Session.ObjectStore.EnumWhereOperatorTypes.OP_NotEqual;
                        break;
                    case "prefix":
                        where.OperatorType = CAXA.A5.EAP.CommonLibrary.Session.ObjectStore.EnumWhereOperatorTypes.OP_PreContain;
                        break;
                    case "suffix":
                        where.OperatorType = CAXA.A5.EAP.CommonLibrary.Session.ObjectStore.EnumWhereOperatorTypes.OP_PostContain;
                        break;
                    default:
                        where.OperatorType = CAXA.A5.EAP.CommonLibrary.Session.ObjectStore.EnumWhereOperatorTypes.OP_Contain;
                        break;
                }
                where.OperatorValue = Convert.ToString(a["where_value"]);
                condition.AddWhere(where);
            }
            bool run = query.Run();
            var items = new List<object>();
            var allObjs = query.QueryResult != null
                ? query.QueryResult.GetAllObjectBases() as System.Collections.IEnumerable
                : null;
            if (allObjs != null)
            {
                foreach (object raw in allObjs)
                {
                    var obj = raw as CAXA.A5.EAP.CommonLibrary.Session.ObjectStore.ICaxObjectBase;
                    if (obj == null) continue;
                    var item = new Dictionary<string, object>
                    {
                        { "object_id", obj.ObjectId },
                        { "class_name", obj.ClassName }
                    };
                    foreach (string propertyName in propertyNames)
                    {
                        try
                        {
                            item[propertyName] = obj.GetValueAsString(propertyName);
                        }
                        catch (Exception ex)
                        {
                            item[propertyName] = "ERROR: " + ex.Message;
                        }
                    }
                    items.Add(item);
                    if (items.Count >= limit) break;
                }
            }
            return Ok(new Dictionary<string, object>
            {
                { "run", run },
                { "count", query.QueryResult != null ? query.QueryResult.Count : 0 },
                { "items", items }
            });
        }
        catch (Exception ex)
        {
            return Err("query_objects error: " + ex.Message);
        }
    }

    static Dictionary<string, object> CmdQueryLinks(Dictionary<string, object> a)
    {
        if (_svc == null || !_svc.HasLogin) return Err("not logged in");
        short classId = Convert.ToInt16(a["class_id"]);
        int limit = a.ContainsKey("limit") ? Convert.ToInt32(a["limit"]) : 100;
        var engine = CAXA.A5.EAP.CommonLibrary.EAPLibEngine.Instance;
        var session = engine != null ? engine.CurSession : null;
        if (session == null) return Err("session unavailable");
        try
        {
            var store = session.ObjectStore;
            var query = store.NewQuery();
            query.QueryCondition.QueriedClassID = classId;
            bool run = query.Run();
            var items = new List<object>();
            var allLinks = query.QueryResult != null
                ? query.QueryResult.GetAllObjectBases() as System.Collections.IEnumerable
                : null;
            if (allLinks != null)
            {
                foreach (object raw in allLinks)
                {
                    var link = raw as CAXA.A5.EAP.CommonLibrary.Session.ObjectStore.ICaxLinkObject;
                    if (link == null) continue;
                    var item = new Dictionary<string, object>
                    {
                        { "link_class_id", link.RefLinkClass != null ? link.RefLinkClass.ClassId : 0 },
                        { "link_object_id", link.ObjectId }
                    };
                    foreach (var pair in new[]
                    {
                        new { Name = "roleA", Obj = link.RoleAObject },
                        new { Name = "roleB", Obj = link.RoleBObject }
                    })
                    {
                        if (pair.Obj == null)
                        {
                            item[pair.Name] = null;
                            continue;
                        }
                        var endpoint = new Dictionary<string, object>
                        {
                            { "class_name", pair.Obj.ClassName },
                            { "object_id", pair.Obj.ObjectId }
                        };
                        try { endpoint["identity"] = pair.Obj.GetValueAsString("IdentityNo"); } catch { }
                        try { endpoint["name"] = pair.Obj.GetValueAsString("name"); } catch { }
                        item[pair.Name] = endpoint;
                    }
                    items.Add(item);
                    if (items.Count >= limit) break;
                }
            }
            return Ok(new Dictionary<string, object>
            {
                { "run", run },
                { "count", query.QueryResult != null ? query.QueryResult.Count : 0 },
                { "items", items }
            });
        }
        catch (Exception ex)
        {
            return Err("query_links error: " + ex.Message);
        }
    }

    static Dictionary<string, object> CmdWorkflowDalProbe(Dictionary<string, object> a)
    {
        var result = new Dictionary<string, object>();
        try
        {
            var process = new Interop.EAPLib.CxDalWfProcessClass();
            result["process_type"] = process.GetType().FullName;
            result["process_connection_id"] = process.connection_id;
            result["process_server_type"] = process.server_type;
            result["process_retry_connection_number"] = process.retry_connection_number;
            try
            {
                result["process_server_info"] = process.server_info != null
                    ? process.server_info.GetType().FullName
                    : null;
            }
            catch (Exception ex) { result["process_server_info_error"] = ex.Message; }
        }
        catch (Exception ex)
        {
            result["process_error"] = ex.ToString();
        }
        try
        {
            var connection = new Interop.EAPLib.CxDalWfConnectionClass();
            result["connection_type"] = connection.GetType().FullName;
            result["connection_connection_id"] = connection.connection_id;
            result["connection_server_type"] = connection.server_type;
            result["connection_retry_connection_number"] = connection.retry_connection_number;
        }
        catch (Exception ex)
        {
            result["connection_error"] = ex.ToString();
        }
        return Ok(result);
    }

    static Dictionary<string, object> CmdWorkflowConnectionProbe(Dictionary<string, object> a)
    {
        if (!a.ContainsKey("server_ip") || !a.ContainsKey("server_port") ||
            !a.ContainsKey("user_id"))
            return Err("server_ip, server_port, user_id are required");
        var result = new Dictionary<string, object>();
        Interop.EAPLib.CxDalWfConnectionClass connection = null;
        try
        {
            var serverInfo = new Interop.EAPLib.CxServerInfoClass
            {
                server_ip = Convert.ToString(a["server_ip"]),
                server_port = Convert.ToUInt32(a["server_port"]),
                server_name = a.ContainsKey("server_name")
                    ? Convert.ToString(a["server_name"])
                    : "Workflow"
            };
            connection = new Interop.EAPLib.CxDalWfConnectionClass();
            connection.server_type = (int)Interop.EAPLib.PLMSERVERTYPE.PLM_SERVERTYPE_WORKFLOWSERVER;
            connection.server_info = serverInfo;
            uint connectionId = connection.connect(Convert.ToUInt32(a["user_id"]));
            connection.connection_id = connectionId;
            result["server_ip"] = serverInfo.server_ip;
            result["server_port"] = serverInfo.server_port;
            result["connection_id"] = connectionId;
            result["server_type"] = connection.server_type;
            return Ok(result);
        }
        catch (Exception ex)
        {
            result["error"] = ex.ToString();
            return Ok(result);
        }
        finally
        {
            if (connection != null)
            {
                try
                {
                    if (connection.connection_id != 0)
                        connection.disconnect(connection.connection_id);
                }
                catch { }
            }
        }
    }

    static Dictionary<string, object> CmdRelatedObjects(Dictionary<string, object> a)
    {
        if (_svc == null || !_svc.HasLogin) return Err("not logged in");
        short classId = Convert.ToInt16(a["class_id"]);
        int objectId = Convert.ToInt32(a["object_id"]);
        string roleName = a.ContainsKey("role_name")
            ? Convert.ToString(a["role_name"])
            : "";
        var propertyNames = new List<string>();
        if (a.ContainsKey("properties") && a["properties"] != null)
        {
            var values = a["properties"] as System.Collections.IEnumerable;
            if (values != null)
            {
                foreach (object value in values)
                    if (value != null) propertyNames.Add(Convert.ToString(value));
            }
        }
        var engine = CAXA.A5.EAP.CommonLibrary.EAPLibEngine.Instance;
        var session = engine != null ? engine.CurSession : null;
        if (session == null) return Err("session unavailable");
        try
        {
            var store = session.ObjectStore;
            var obj = store.RetrieveObject(classId, objectId)
                as CAXA.A5.EAP.CommonLibrary.Session.ObjectStore.ICaxObject;
            if (obj == null) return Err("source object not found");
            var items = new List<object>();
            var related = obj.RetrieveDirectChildren(roleName) as System.Collections.IEnumerable;
            if (related != null)
            {
                foreach (object raw in related)
                {
                    var relObj = raw as CAXA.A5.EAP.CommonLibrary.Session.ObjectStore.ICaxObjectBase;
                    if (relObj == null) continue;
                    var item = new Dictionary<string, object>
                    {
                        { "class_name", relObj.ClassName },
                        { "object_id", relObj.ObjectId }
                    };
                    foreach (string propertyName in propertyNames)
                    {
                        try
                        {
                            if (propertyName == "folder_paths" &&
                                string.Equals(
                                    relObj.ClassName,
                                    "Product",
                                    StringComparison.OrdinalIgnoreCase))
                            {
                                IEAPProductEntity product =
                                    _svc.GetProduct(relObj.ObjectId);
                                item[propertyName] = CanonicalProductFolderPaths(
                                    product
                                ).Cast<object>().ToList();
                            }
                            else
                            {
                                item[propertyName] =
                                    relObj.GetValueAsString(propertyName);
                            }
                        }
                        catch (Exception ex) { item[propertyName] = "ERROR: " + ex.Message; }
                    }
                    items.Add(item);
                }
            }
            return Ok(new Dictionary<string, object>
            {
                { "source_class", obj.ClassName },
                { "source_id", obj.ObjectId },
                { "role_name", roleName },
                { "items", items }
            });
        }
        catch (Exception ex)
        {
            return Err("related_objects error: " + ex.ToString());
        }
    }

    static string GetClassNameByID(CAXA.A5.EAP.CommonLibrary.Session.ICaxSession session, short classId)
    {
        try
        {
            var cls = session.MetaInfo.GetClassByID(classId);
            return cls != null ? cls.ClassName : null;
        }
        catch
        {
            return null;
        }
    }

    static Dictionary<string, object> CmdClassInfo(Dictionary<string, object> a)
    {
        if (_svc == null || !_svc.HasLogin) return Err("not logged in");
        var engine = CAXA.A5.EAP.CommonLibrary.EAPLibEngine.Instance;
        var session = engine != null ? engine.CurSession : null;
        if (session == null) return Err("session unavailable");
        var ids = new List<short>();
        if (a.ContainsKey("class_ids") && a["class_ids"] != null)
        {
            var arr = a["class_ids"] as System.Collections.IEnumerable;
            if (arr != null)
            {
                foreach (object o in arr) ids.Add(Convert.ToInt16(o));
            }
        }
        if (ids.Count == 0) ids.AddRange(new short[] { 1002, 1003, 1001 });
        var list = new List<object>();
        foreach (var id in ids)
        {
            try
            {
                var cls = session.MetaInfo.GetClassByID(id);
                var row = new Dictionary<string, object>
                {
                    { "id", id },
                    { "name", cls != null ? cls.ClassName : null },
                    { "ext", cls != null ? cls.ExternalName : null }
                };
                var link = cls as CAXA.A5.EAP.CommonLibrary.MetaInfo.ICaxLinkClass;
                if (link != null)
                {
                    row["role_a_name"] = link.RoleAName;
                    row["role_a_ext_name"] = link.RoleAExtName;
                    row["role_b_name"] = link.RoleBName;
                    row["role_b_ext_name"] = link.RoleBExtName;
                }
                list.Add(row);
            }
            catch (Exception ex)
            {
                list.Add(new Dictionary<string, object> { { "id", id }, { "err", ex.Message } });
            }
        }
        return Ok(new Dictionary<string, object> { { "classes", list } });
    }

    static Dictionary<string, object> CmdClassAttributes(Dictionary<string, object> a)
    {
        if (_svc == null || !_svc.HasLogin) return Err("not logged in");
        short classId = Convert.ToInt16(a["class_id"]);
        try
        {
            var attributes = _svc.GetAttrsByClassID(classId);
            return Ok(new Dictionary<string, object>
            {
                { "class_id", classId },
                { "keys", attributes != null ? attributes.Keys : new string[0] }
            });
        }
        catch (Exception ex)
        {
            return Err("class attributes error: " + ex.Message);
        }
    }

    static Dictionary<string, object> CmdDumpProduct(Dictionary<string, object> a)
    {
        if (_svc == null || !_svc.HasLogin) return Err("not logged in");
        string identity = Convert.ToString(a["identity"]);
        int maxDepth = a.ContainsKey("max_depth") ? Convert.ToInt32(a["max_depth"]) : 6;
        string path;
        IEAPProductEntity target = FindProductRecursive(identity, out path);
        if (target != null)
        {
            var visited = new HashSet<string>();
            return Ok(new Dictionary<string, object> { { "product", DumpProduct(target, 0, maxDepth, visited) }, { "path", path } });
        }
        return Err("product not found: " + identity);
    }

    static Dictionary<string, object> CmdDumpProductById(Dictionary<string, object> a)
    {
        if (_svc == null || !_svc.HasLogin) return Err("not logged in");
        int productId = Convert.ToInt32(a["product_id"]);
        IEAPProductEntity product = _svc.GetProduct(productId);
        if (product == null) return Err("product not found: " + productId);
        return Ok(new Dictionary<string, object>
        {
            { "product", DumpProduct(product, 0, 1, new HashSet<string>()) }
        });
    }

    static Dictionary<string, object> CmdFindProduct(Dictionary<string, object> a)
    {
        if (_svc == null || !_svc.HasLogin) return Err("not logged in");
        string keyword = Convert.ToString(a["keyword"]);
        int limit = a.ContainsKey("limit") ? Convert.ToInt32(a["limit"]) : 20;
        var list = new List<object>();
        foreach (var p in GetAllProductsList())
        {
            if (!ProductMatches(p, keyword)) continue;
            list.Add(new Dictionary<string, object>
            {
                { "object_id", p.ObjectID },
                { "identity", p.IdentityNo },
                { "name", p.Name }
            });
            if (list.Count >= limit) break;
        }
        return Ok(new Dictionary<string, object> { { "found", list } });
    }

    static Dictionary<string, object> CmdProductRootPart(Dictionary<string, object> a)
    {
        if (_svc == null || !_svc.HasLogin) return Err("not logged in");
        int productId = Convert.ToInt32(a["product_id"]);
        string identity = Convert.ToString(a["identity"]);
        IEAPProductEntity prod = _svc.GetProduct(productId);
        if (prod == null) return Err("product not found");
        try
        {
            foreach (var link in prod.RelatedRootParts((IEAPPrd2PartEntity)null) ?? new IEAPPrd2PartEntity[0])
            {
                if (link == null || link.RefPart == null) continue;
                if (string.Equals(link.RefPart.IdentityNo, identity, StringComparison.OrdinalIgnoreCase))
                {
                    return Ok(new Dictionary<string, object>
                    {
                        { "part_id", link.RefPart.ObjectID },
                        { "identity", link.RefPart.IdentityNo },
                        { "name", link.RefPart.Name }
                    });
                }
            }
        }
        catch (Exception ex)
        {
            return Err("product root part error: " + ex.Message);
        }
        return Err("part not found under product");
    }

    static Dictionary<string, object> CmdCreatePart(Dictionary<string, object> a)
    {
        if (_svc == null || !_svc.HasLogin) return Err("not logged in");
        string identity = Convert.ToString(a["identity_no"]);
        string name = a.ContainsKey("name") ? Convert.ToString(a["name"]) : "";
        IEAPPartEntity pt = _svc.NewPart(identity);
        if (pt == null) return Err("NewPart returned null");
        if (!string.IsNullOrEmpty(name)) { try { pt.Name = name; } catch { } }
        try { pt.MaterialNo = identity; } catch { }
        bool inserted = false;
        try
        {
            bool ok = pt.Insert();
            inserted = ok;
            int objectId = pt.ObjectID;
            if (!ok || objectId <= 0)
            {
                var created = new Dictionary<string, object>();
                if (objectId > 0) created["part"] = objectId;
                return WriteError(
                    !ok ? "create_part Insert returned false" : "create_part returned invalid object_id: " + objectId,
                    inserted ? "create_part:after_insert" : "create_part:insert",
                    created,
                    objectId);
            }
            return Ok(new Dictionary<string, object>
            {
                { "object_id", objectId },
                { "identity", pt.IdentityNo }
            });
        }
        catch (Exception ex)
        {
            int objectId = 0;
            try { objectId = pt.ObjectID; } catch { }
            var created = new Dictionary<string, object>();
            if (objectId > 0) created["part"] = objectId;
            return WriteError(
                "create_part failed after NewPart/Insert: " + ex.Message,
                inserted ? "create_part:after_insert" : "create_part:insert",
                created,
                objectId,
                ex.ToString());
        }
    }

    static Dictionary<string, object> CmdEnsurePartMaterialCode(Dictionary<string, object> a)
    {
        if (_svc == null || !_svc.HasLogin) return Err("not logged in");
        int partId = Convert.ToInt32(a["part_id"]);
        string identity = Convert.ToString(a["identity"]).Trim();
        if (string.IsNullOrEmpty(identity)) return Err("identity is required");
        IEAPPartEntity part = _svc.GetPart(partId);
        if (part == null) return Err("part not found: " + partId);
        string before = (part.MaterialNo ?? "").Trim();
        bool changed = false;
        if (!string.Equals(before, identity, StringComparison.OrdinalIgnoreCase))
        {
            try
            {
                part.MaterialNo = identity;
                part.Update();
                changed = true;
            }
            catch (Exception ex)
            {
                return WriteError(
                    "part material code update failed: " + ex.Message,
                    "ensure_part_material_code:after_update",
                    new Dictionary<string, object> { { "part", partId } },
                    partId,
                    ex.ToString());
            }
        }
        string verified = "";
        try
        {
            IEAPPartEntity after = _svc.GetPart(partId);
            verified = ((after != null ? after.MaterialNo : null) ?? "").Trim();
        }
        catch (Exception ex)
        {
            if (changed)
            {
                return WriteError(
                    "part material code readback failed: " + ex.Message,
                    "ensure_part_material_code:after_update",
                    new Dictionary<string, object> { { "part", partId } },
                    partId,
                    ex.ToString());
            }
            return Err("part material code readback failed: " + ex.Message);
        }
        if (!string.Equals(verified, identity, StringComparison.OrdinalIgnoreCase))
        {
            if (changed)
            {
                return WriteError(
                    "part material code could not be verified: " + verified,
                    "ensure_part_material_code:verify",
                    new Dictionary<string, object> { { "part", partId } },
                    partId);
            }
            return Err("part material code could not be verified: " + verified);
        }
        return Ok(new Dictionary<string, object>
        {
            { "part_id", partId },
            { "identity", identity },
            { "material_no", verified },
            { "changed", changed }
        });
    }

    static Dictionary<string, object> CmdCreateProduct(Dictionary<string, object> a)
    {
        if (_svc == null || !_svc.HasLogin) return Err("not logged in");
        string identity = Convert.ToString(a["identity_no"]);
        string name = a.ContainsKey("name") ? Convert.ToString(a["name"]) : "";
        string productFolder = a.ContainsKey("product_folder")
            ? Convert.ToString(a["product_folder"])
            : "";
        if (string.IsNullOrWhiteSpace(productFolder))
        {
            return Err(
                "product folder is required; select an existing series folder in CAXA first");
        }
        IEAPProductFolderEntity folder = null;
        string folderPath = null;
        bool folderCreated = false;
        List<string> createdFolders = new List<string>();
        if (!string.IsNullOrWhiteSpace(productFolder))
        {
            folder = FindProductFolderRecursive(productFolder, out folderPath);
            if (folder == null)
            {
                return Err(
                    "product folder does not exist; create the series folder in CAXA first: " +
                    productFolder);
            }
        }
        IEAPProductEntity prod = _svc.NewProduct(identity);
        if (prod == null) return Err("NewProduct returned null");
        if (!string.IsNullOrEmpty(name)) { try { prod.Name = name; } catch { } }
        bool productInserted = false;
        int productId = 0;
        try
        {
            bool ok = prod.Insert();
            productInserted = ok;
            productId = prod.ObjectID;
            if (!ok || productId <= 0)
            {
                var created = new Dictionary<string, object>();
                if (productId > 0) created["product"] = productId;
                return WriteError(
                    !ok ? "create_product Insert returned false" : "create_product returned invalid object_id: " + productId,
                    productInserted ? "create_product:after_insert" : "create_product:insert",
                    created,
                    productId);
            }
        }
        catch (Exception ex)
        {
            try { productId = prod.ObjectID; } catch { }
            var created = new Dictionary<string, object>();
            if (productId > 0) created["product"] = productId;
            return WriteError(
                "create_product failed after NewProduct/Insert: " + ex.Message,
                productInserted
                    ? "create_product:after_insert"
                    : "create_product:insert",
                created,
                productId,
                ex.ToString());
        }
        bool linked = true;
        if (folder != null)
        {
            try
            {
                linked = folder.LinkProduct(prod);
            }
            catch (Exception ex)
            {
                return WriteError(
                    "product created but product-folder link failed: " + ex.Message,
                    "create_product:link_folder",
                    new Dictionary<string, object>
                    {
                        { "product", productId },
                        { "product_folder", folder.ObjectID }
                    },
                    productId,
                    ex.ToString());
            }
            if (!linked)
            {
                return WriteError(
                    "product created but product-folder link returned false: " +
                    productId + " -> " + folder.ObjectID,
                    "create_product:link_folder",
                    new Dictionary<string, object>
                    {
                        { "product", productId },
                        { "product_folder", folder.ObjectID }
                    },
                    productId);
            }
            bool verified = false;
            try
            {
                foreach (var linkedProduct in folder.RelatedProducts ??
                         new IEAPProductEntity[0])
                {
                    if (linkedProduct != null &&
                        linkedProduct.ObjectID == prod.ObjectID)
                    {
                        verified = true;
                        break;
                    }
                }
            }
            catch { }
            if (!verified)
            {
                return WriteError(
                    "product-folder link could not be read back: " +
                    productId + " -> " + folder.ObjectID,
                    "create_product:verify_folder_link",
                    new Dictionary<string, object>
                    {
                        { "product", productId },
                        { "product_folder", folder.ObjectID }
                    },
                    productId);
            }
        }
        try
        {
            return Ok(new Dictionary<string, object>
            {
                { "object_id", productId },
                { "identity", prod.IdentityNo },
                { "name", prod.Name },
                { "product_folder", folderPath ?? "" },
                { "product_folder_id", folder != null ? (object)folder.ObjectID : null },
                { "product_folder_created", folderCreated },
                { "created_product_folders", createdFolders },
                { "folder_linked", linked }
            });
        }
        catch (Exception ex)
        {
            return WriteError(
                "product created but result readback failed: " + ex.Message,
                "create_product:verify_result",
                new Dictionary<string, object> { { "product", productId } },
                productId,
                ex.ToString());
        }
    }

    static Dictionary<string, object> CmdReference(Dictionary<string, object> a)
    {
        if (_svc == null || !_svc.HasLogin) return Err("not logged in");
        int target = Convert.ToInt32(a["target_id"]);
        int source = Convert.ToInt32(a["source_id"]);
        string kind = Convert.ToString(a["kind"]);
        if (kind == "part_to_product")
        {
            IEAPProductEntity prod = _svc.GetProduct(target);
            IEAPPartEntity part = _svc.GetPart(source);
            if (prod == null || part == null) return Err("product or part not found");
            bool ok = prod.ReferenceToMe(part);
            return ok ? Ok() : Err("ReferenceToMe returned false");
        }
        return Err("unsupported reference kind: " + kind);
    }

    static short ClassIdByName(string name)
    {
        string n = (name ?? "").Trim().ToLowerInvariant();
        if (n == "drawing") return 1002;
        if (n == "cappdocument") return 1003;
        if (n == "document") return 1001;
        return 0;
    }

    // 上传期间只允许本 helper 进程自己的导入对话框被自动确认。
    static volatile bool _loginInProgress = false;
    static volatile bool _uploadInProgress = false;
    static volatile int _uploadSequence = 0;
    static volatile int _uploadCurrentObjectId = 0;

    static Dictionary<string, object> CmdUpload(Dictionary<string, object> a)
    {
        // Object evidence belongs to this command, never to the previous PDF.
        _uploadCurrentObjectId = 0;
        _uploadSequence++;
        _uploadInProgress = true;
        try
        {
            return CmdUploadCore(a);
        }
        catch (Exception ex)
        {
            // 无法证明没有写入：返回结构化“部分/待核实”，上层不得盲目重放。
            var failed = Err("upload failed: " + ex.Message);
            failed["stage"] = "upload_unhandled";
            failed["detail"] = ex.ToString();
            failed["partial"] = true;
            failed["uncertain"] = true;
            if (_uploadCurrentObjectId != 0) failed["object_id"] = _uploadCurrentObjectId;
            return failed;
        }
        finally
        {
            _uploadInProgress = false;
        }
    }

    static Dictionary<string, object> CmdUploadCore(Dictionary<string, object> a)
    {
        if (_svc == null || !_svc.HasLogin) return Err("not logged in");
        string parentKind = Convert.ToString(a["parent_kind"]); // product | part | folder
        int parentId = Convert.ToInt32(a["parent_id"]);
        int drawingType = a.ContainsKey("drawing_type") ? Convert.ToInt32(a["drawing_type"]) : (int)DrawingType.Document;
        string filePath = Convert.ToString(a["file_path"]);
        string drawNo = a.ContainsKey("draw_no") ? Convert.ToString(a["draw_no"]) : "";
        string name = a.ContainsKey("name") ? Convert.ToString(a["name"]) : "";
        string onDuplicate = a.ContainsKey("on_duplicate") ? Convert.ToString(a["on_duplicate"]) : "reuse";
        if (!File.Exists(filePath)) return Err("file not found: " + filePath);
        IEAPDrawingEntity dr = null;
        if (parentKind == "product")
        {
            IEAPProductEntity prod = _svc.GetProduct(parentId);
            if (prod == null) return Err("product not found");
            dr = prod.AttachFile((DrawingType)drawingType, filePath);
        }
        else if (parentKind == "folder")
        {
            IEAPFolderEntity folder = FindFolderById(parentId);
            if (folder == null) return Err("folder not found");
            dr = folder.AttachFile((DrawingType)drawingType, filePath, false);
        }
        else if (parentKind == "part")
        {
            IEAPPartEntity part = _svc.GetPart(parentId);
            if (part == null) return Err("part not found");
            var diag = new Dictionary<string, object>();
            CAXA.A5.EAP.CommonLibrary.Session.ICaxSession sess = null;
            try
            {
                var eng = CAXA.A5.EAP.CommonLibrary.EAPLibEngine.Instance;
                sess = eng != null ? eng.CurSession : null;
            }
            catch { }
            string attachMethod = null;
            IEAPDrawingEntity existingDuplicate = null;
            // 防重：零件下已有同名文档则复用（或按配置新增版本），不再重复挂接；
            // on_duplicate == "new_version" 时也按图号（DrawNo）命中，名称被识别变体也能命中。
            // append_iteration 则故意继续走导入，让 CAXA 的重复对象对话框出现，
            // 由后台自动确认线程选择“在现有版本上追加新的版次”。
            try
            {
                foreach (var comp in part.GetAllMaterDrawing() ?? new CompositeEntity[0])
                {
                    IEAPDrawingEntity de = comp.Entity as IEAPDrawingEntity;
                    if (de == null) continue;
                    bool nameHit = DrawingNameMatches(de, name);
                    bool drawNoHit = onDuplicate == "new_version" && !string.IsNullOrEmpty(drawNo) &&
                        string.Equals(
                            DrawingDrawNo(de), drawNo,
                            StringComparison.OrdinalIgnoreCase);
                    if (nameHit || drawNoHit)
                    {
                        diag["exists"] = de.ObjectID;
                        try { diag["class_name"] = GetClassNameByID(sess, de.ClassID); } catch { }
                        diag["match"] = nameHit ? "name" : "draw_no";
                        if (onDuplicate == "append_iteration")
                        {
                            string existingState = "";
                            try { existingState = de.StateExt ?? ""; } catch { }
                            diag["existing_state"] = existingState;
                            if (existingState.Contains("发布"))
                            {
                                return Err("失败：图纸已发布，无法追加版次（" + (de.Name ?? name) + "）");
                            }
                            existingDuplicate = de;
                            _uploadCurrentObjectId = de.ObjectID;
                            try { diag["before_iterator_no"] = de.IteratorNo; } catch { }
                            try { diag["before_history_count"] = (de.GetHistoryDrawings() ?? new IEAPDrawingIteratorEntity[0]).Length; } catch { }
                            diag["append_iteration_requested"] = true;
                            continue;
                        }
                        dr = de;
                        _uploadCurrentObjectId = de.ObjectID;
                        break;
                    }
                }
            }
            catch { }
            if (dr != null)
            {
                if (onDuplicate == "new_version")
                {
                    var nv = AddNewVersion(dr, filePath, diag);
                    if (nv != null)
                    {
                        return Ok(new Dictionary<string, object>
                        {
                            { "object_id", dr.ObjectID },
                            { "name", dr.Name },
                            { "file_name", dr.FileName },
                            { "draw_no", dr.DrawNo },
                            { "iterator_no", diag.ContainsKey("iterator_no") ? diag["iterator_no"] : null },
                            { "class_id", dr.ClassID }, { "class_name", GetClassNameByID(sess, dr.ClassID) },
                            { "attached", true },
                            { "new_version", true },
                            { "method", "new_version" },
                            { "diag", diag }
                        });
                    }
                    if (diag.ContainsKey("new_version_copy_failed"))
                    {
                        var failed = Err("新增版次失败：未能覆盖检出文件，已放弃检入（" + (dr.Name ?? "") + "）");
                        failed["stage"] = "new_version";
                        failed["object_id"] = dr.ObjectID;
                        failed["partial"] = true;
                        failed["detail"] = "copy_failed";
                        failed["diag"] = diag;
                        return failed;
                    }
                    diag["new_version_fallback"] = "reuse";
                }
                return Ok(new Dictionary<string, object>
                {
                    { "object_id", dr.ObjectID },
                    { "name", dr.Name },
                    { "file_name", dr.FileName },
                    { "class_name", diag.ContainsKey("class_name") ? diag["class_name"] : null },
                    { "attached", true },
                    { "reused", true },
                    { "method", "reuse" },
                    { "diag", diag }
                });
            }
            try { diag["allow_2d"] = part.AllowNew2DDrawing(); } catch { diag["allow_2d"] = "err"; }
            try { diag["allow_capp"] = part.AllowNewCAPPDrawing(); } catch { diag["allow_capp"] = "err"; }
            try { diag["has_children"] = (part.Children(null) ?? new IEAPPart2PartEntity[0]).Length; } catch { }
            try { diag["drawing_count"] = (part.GetAllMaterDrawing() ?? new CompositeEntity[0]).Length; } catch { }
            bool skipLowImport = false;
            if (drawingType != (int)DrawingType.DrawingCAPP)
            {
                try
                {
                    dr = part.AttachFile((DrawingType)drawingType, filePath, false, false);
                    diag["attach"] = dr != null ? "ok" : "null";
                    if (dr != null) { attachMethod = "attach"; _uploadCurrentObjectId = dr.ObjectID; }
                }
                catch (Exception ex)
                {
                    diag["attach_err"] = ex.Message;
                }
                if (dr == null)
                {
                    if (existingDuplicate != null)
                    {
                        // Duplicate upgrade path must never fall back to low-level
                        // InputFileToPart or AttachFile(Document), which can
                        // import a second document or append multiple times.
                        diag["skip_low_on_existing_duplicate"] = true;
                        skipLowImport = true;
                    }
                    else
                    {
                        // AttachFile can write the drawing and still return null.
                        // Read back the part's drawings before deciding whether a
                        // single low-level InputFileToPart fallback is safe.
                        try
                        {
                            try { part.Refresh(); }
                            catch { try { part.Retrieve(); } catch { } }
                            foreach (var comp in part.GetAllMaterDrawing() ?? new CompositeEntity[0])
                            {
                                IEAPDrawingEntity de = comp.Entity as IEAPDrawingEntity;
                                if (de == null) continue;
                                bool nameHit = DrawingNameMatches(de, name);
                                bool drawNoHit = !string.IsNullOrEmpty(drawNo) &&
                                    string.Equals(
                                        DrawingDrawNo(de), drawNo,
                                        StringComparison.OrdinalIgnoreCase);
                                if (nameHit || drawNoHit)
                                {
                                    dr = de;
                                    attachMethod = "attach_readback";
                                    _uploadCurrentObjectId = de.ObjectID;
                                    diag["attach_readback"] = "found";
                                    break;
                                }
                            }
                            if (dr == null) diag["attach_readback"] = "missing";
                        }
                        catch (Exception ex)
                        {
                            diag["attach_readback_err"] = ex.Message;
                            skipLowImport = true;
                        }
                    }
                }
            }
            CAXA.A5.EAP.CommonLibrary.Session.ObjectStore.ICaxObjectBase lowMaster = null;
            if (dr == null && !skipLowImport)
            {
                try
                {
                    var engine = CAXA.A5.EAP.CommonLibrary.EAPLibEngine.Instance;
                    var session = engine != null ? engine.CurSession : null;
                    if (session == null)
                    {
                        diag["low_session"] = "unavailable";
                    }
                    else
                    {
                        var store = session.ObjectStore;
                        var partObj = store.RetrieveObject((short)1019, parentId)
                                      as CAXA.A5.EAP.CommonLibrary.Session.ObjectStore.ICaxObject;
                        if (partObj == null)
                        {
                            diag["low_part"] = "null";
                        }
                        else
                        {
                            var dm = session.DocumentManager;
                            string targetClass = GetClassNameByID(session,
                                drawingType == (int)DrawingType.DrawingCAPP ? (short)1003 : (short)1002);
                            // InputFileToPart is a write.  A null/exception does
                            // not prove that the first class failed before
                            // creating an object.  Retrying other classes can
                            // therefore import the same PDF several times and
                            // create a, a.1, a.2, a.3 ... versions.  Low-level
                            // import must use exactly the expected class once;
                            // an ambiguous result is returned as uncertain.
                            if (string.IsNullOrEmpty(targetClass))
                            {
                                targetClass =
                                    drawingType == (int)DrawingType.DrawingCAPP
                                    ? "CappDocument" : "Drawing";
                            }
                            string[] classes = new[] { targetClass };
                            diag["low_import_classes"] = string.Join(",", classes);
                            foreach (var cls in classes)
                            {
                                try
                                {
                                    var master = dm.InputFileToPart(
                                        partObj, cls, filePath, false, false,
                                        CAXA.A5.EAP.CommonLibrary.Session.ObjectStore.EnumTransactionMode.RequireNew);
                                    if (master != null)
                                    {
                                        diag["low_ok_class"] = cls;
                                        diag["low_attempt_count"] = 1;
                                        attachMethod = "low:" + cls;
                                        lowMaster = master as CAXA.A5.EAP.CommonLibrary.Session.ObjectStore.ICaxObjectBase;
                                        if (lowMaster != null) _uploadCurrentObjectId = lowMaster.ObjectId;
                                        break;
                                    }
                                    diag["low_empty_class"] = cls;
                                    diag["low_attempt_count"] = 1;
                                }
                                catch (Exception ex)
                                {
                                    diag["low_" + cls + "_err"] = ex.Message;
                                    diag["low_error_class"] = cls;
                                    diag["low_attempt_count"] = 1;
                                }
                            }
                        }
                    }
                }
                catch (Exception ex)
                {
                    diag["low_err"] = ex.Message;
                }
            }
            if (dr == null && lowMaster != null)
            {
                try
                {
                    if (!string.IsNullOrEmpty(name))
                    {
                        lowMaster.SetValue("name", name);
                        lowMaster.Update();
                    }
                    if (!string.IsNullOrEmpty(drawNo))
                    {
                        try { lowMaster.SetValue("DrawNo", drawNo); lowMaster.Update(); } catch { }
                    }
                }
                catch { }
                return Ok(new Dictionary<string, object>
                {
                    { "object_id", lowMaster.ObjectId },
                    { "attached", true },
                    { "low_class", lowMaster.ClassName },
                    { "class_id", ClassIdByName(lowMaster.ClassName) },
                    { "class_name", lowMaster.ClassName },
                    { "method", attachMethod },
                    { "diag", diag }
                });
            }
            if (dr == null)
            {
                if (existingDuplicate != null)
                {
                    try { existingDuplicate.Retrieve(); } catch { }
                    int beforeCnt = diag.ContainsKey("before_history_count") ? Convert.ToInt32(diag["before_history_count"]) : 0;
                    string beforeItr = diag.ContainsKey("before_iterator_no") ? Convert.ToString(diag["before_iterator_no"]) : "";
                    int afterCnt = 0;
                    string afterItr = "";
                    try { afterCnt = (existingDuplicate.GetHistoryDrawings() ?? new IEAPDrawingIteratorEntity[0]).Length; } catch { }
                    try { afterItr = existingDuplicate.IteratorNo ?? ""; } catch { }
                    diag["after_history_count"] = afterCnt;
                    diag["after_iterator_no"] = afterItr;
                    if (afterCnt > beforeCnt || (!string.IsNullOrEmpty(afterItr) && afterItr != beforeItr))
                    {
                        return Ok(new Dictionary<string, object>
                        {
                            { "object_id", existingDuplicate.ObjectID },
                            { "name", existingDuplicate.Name },
                            { "file_name", existingDuplicate.FileName },
                            { "draw_no", existingDuplicate.DrawNo },
                            { "iterator_no", afterItr },
                            { "class_id", existingDuplicate.ClassID },
                            { "class_name", GetClassNameByID(sess, existingDuplicate.ClassID) },
                            { "attached", true },
                            { "new_version", true },
                            { "method", "append_iteration" },
                            { "diag", diag }
                        });
                    }
					// CAXA can expose the new history row before advancing the
					// current iterator. Return the known object so Python can
					// perform a fresh-session readback instead of replaying.
					var unverified = Ok(new Dictionary<string, object>
					{
						{ "object_id", existingDuplicate.ObjectID },
						{ "name", existingDuplicate.Name },
						{ "file_name", existingDuplicate.FileName },
						{ "draw_no", existingDuplicate.DrawNo },
						{ "iterator_no", afterItr },
						{ "class_id", existingDuplicate.ClassID },
						{ "class_name", GetClassNameByID(sess, existingDuplicate.ClassID) },
						{ "attached", false },
						{ "new_version", false },
						{ "method", "append_iteration_unverified" },
						{ "diag", diag }
					});
					unverified["stage"] = "upload_verify";
					unverified["partial"] = true;
					unverified["uncertain"] = true;
					unverified["error"] =
						"追加新版次失败：所有 AttachFile 路径均返回空";
					return unverified;
                }
                return Ok(new Dictionary<string, object> { { "diag", diag }, { "attached", false } });
            }
            if (diag.Count > 0)
            {
                if (!string.IsNullOrEmpty(drawNo)) { try { dr.DrawNo = drawNo; } catch { } }
                if (!string.IsNullOrEmpty(name)) { try { dr.Name = name; } catch { } }
                try { dr.Update(); } catch { }
                try { dr.Retrieve(); } catch { }
                try { diag["after_iterator_no"] = dr.IteratorNo; } catch { }
                try
                {
                    diag["after_history_count"] =
                        (dr.GetHistoryDrawings() ?? new IEAPDrawingIteratorEntity[0]).Length;
                }
                catch { }
                return Ok(new Dictionary<string, object>
                {
                    { "object_id", dr.ObjectID },
                    { "draw_no", dr.DrawNo },
                    { "name", dr.Name },
                    { "file_name", dr.FileName },
                    { "state_ext", dr.StateExt },
                    { "attached", true },
                    { "class_id", dr.ClassID },
                    { "class_name", GetClassNameByID(sess, dr.ClassID) },
                    { "method", attachMethod },
                    { "iterator_no", diag.ContainsKey("after_iterator_no") ? diag["after_iterator_no"] : null },
                    { "diag", diag }
                });
            }
        }
        else return Err("unsupported parent_kind: " + parentKind);
        if (dr == null) return Err("AttachFile returned null");
        if (!string.IsNullOrEmpty(drawNo)) { try { dr.DrawNo = drawNo; } catch { } }
        if (!string.IsNullOrEmpty(name)) { try { dr.Name = name; } catch { } }
        try { dr.Update(); } catch { }
        return Ok(new Dictionary<string, object>
        {
            { "object_id", dr.ObjectID },
            { "draw_no", dr.DrawNo },
            { "name", dr.Name },
            { "file_name", dr.FileName },
            { "state_ext", dr.StateExt },
            { "attached", true },
            { "class_id", dr.ClassID }
        });
    }

    // 重复图号 → 在当前文档上新增版本/版次。
    // 账号无“反审”（NewRelease）权限，且只处理未发布文件：
    // 流程 = CheckOut（未发布可直接检出）→ 用新 PDF 覆盖检出文件 → CheckIn（生成新版次/版本）。
    // 若文档已发布/被他人检出，CheckOut 会失败，上层回退“复用已有文档”。
    static Dictionary<string, object> AddNewVersion(IEAPDrawingEntity dr, string newFile, Dictionary<string, object> diag)
    {
        var steps = new Dictionary<string, object>();
        diag["new_version_steps"] = steps;
        string downloadTmp = null;
        try
        {
            try { diag["state_ext"] = dr.StateExt; } catch { }
            try { diag["iterator_before"] = dr.IteratorNo; } catch { }
            try { diag["history_before"] = (dr.GetHistoryDrawings() ?? new IEAPDrawingIteratorEntity[0]).Length; } catch { }

            string checkoutPath = null;
            try { checkoutPath = dr.CheckOut(); } catch (Exception ex) { steps["checkout_err"] = ex.Message; }
            if (string.IsNullOrEmpty(checkoutPath))
            {
                // 检出没给路径：尝试显式下载到临时目录
                try
                {
                    downloadTmp = Path.Combine(Path.GetTempPath(), "caxa_uploader_" + Guid.NewGuid().ToString("N"));
                    Directory.CreateDirectory(downloadTmp);
                    if (dr.DownLoadFile(downloadTmp, false))
                    {
                        string[] files = Directory.GetFiles(downloadTmp);
                        if (files.Length == 1)
                        {
                            checkoutPath = files[0];
                        }
                        else if (files.Length > 0)
                        {
                            string baseName = Path.GetFileName(newFile);
                            checkoutPath = Array.Find(files, f =>
                                string.Equals(Path.GetFileName(f), baseName, StringComparison.OrdinalIgnoreCase)) ?? files[0];
                        }
                    }
                }
                catch (Exception ex)
                {
                    steps["download_err"] = ex.Message;
                }
            }
            steps["checkout_path"] = checkoutPath ?? "";

            if (!string.IsNullOrEmpty(checkoutPath))
            {
                try
                {
                    File.Copy(newFile, checkoutPath, true);
                    steps["copy"] = true;
                }
                catch (Exception ex)
                {
                    steps["copy_err"] = ex.Message;
                    diag["new_version_copy_failed"] = true;
                }
            }
            else
            {
                diag["new_version_copy_failed"] = true;
            }

            bool ci = false;
            if (string.IsNullOrEmpty(checkoutPath) || diag.ContainsKey("new_version_copy_failed"))
            {
                // 没有可覆盖的检出文件或覆盖失败：绝不检入，避免把旧内容当新版次。
                steps["skip_checkin"] = "copy_failed";
                try { dr.UnDoCheckOut(); steps["undo_checkout"] = true; } catch { }
            }
            else
            {
                try { ci = dr.CheckIn(); } catch (Exception ex) { steps["checkin_err"] = ex.Message; }
                steps["checkin"] = ci;
                if (!ci)
                {
                    try { dr.UnDoCheckOut(); steps["undo_checkout"] = true; } catch { }
                }
            }
            try { diag["iterator_no"] = dr.IteratorNo; } catch { }
            try { diag["history_count"] = (dr.GetHistoryDrawings() ?? new IEAPDrawingIteratorEntity[0]).Length; } catch { }
            return ci ? steps : null;
        }
        catch (Exception ex)
        {
            steps["fatal"] = ex.Message;
            return null;
        }
        finally
        {
            if (!string.IsNullOrEmpty(downloadTmp))
            {
                try { Directory.Delete(downloadTmp, true); } catch { }
            }
        }
    }

    static Dictionary<string, object> AsDictionary(object value)
    {
        return value as Dictionary<string, object>;
    }

    static List<string> FastProductFolderPaths(IEAPProductEntity product)
    {
        var paths = new List<string>();
        if (product == null) return paths;
        try
        {
            foreach (var folder in product.RelatedProductFolders() ??
                     new IEAPProductFolderEntity[0])
            {
                if (folder == null) continue;
                var segments = new List<string>();
                IEAPProductFolderEntity current = folder;
                var visited = new HashSet<int>();
                while (current != null && visited.Add(current.ObjectID))
                {
                    segments.Insert(0, current.Name ?? "");
                    current = current.Parent;
                }
                string path = NormalizeProductFolderPath(
                    string.Join("/", segments));
                if (!string.IsNullOrEmpty(path) &&
                    !paths.Any(value => string.Equals(
                        value, path, StringComparison.OrdinalIgnoreCase)))
                    paths.Add(path);
            }
        }
        catch { }
        return paths;
    }

    static List<string> CanonicalProductFolderPaths(
        IEAPProductEntity product,
        List<string> errors = null)
    {
        var paths = new List<string>();
        if (product == null) return paths;
        var targetFolderIds = new HashSet<int>();
        try
        {
            foreach (var folder in product.RelatedProductFolders() ??
                     new IEAPProductFolderEntity[0])
            {
                if (folder != null && folder.ObjectID > 0)
                    targetFolderIds.Add(folder.ObjectID);
            }
        }
        catch (Exception ex)
        {
            if (errors != null)
                errors.Add("读取 Product 所属目录失败: " + ex.Message);
            return paths;
        }
        if (targetFolderIds.Count == 0) return paths;
        try
        {
            if (_productFolderPathById == null &&
                (_productFolderIndexErrors == null ||
                 _productFolderIndexErrors.Count == 0))
                EnsureSeriesFolderIndex();
            if (_productFolderPathById != null)
            {
                foreach (int folderId in targetFolderIds)
                {
                    string path;
                    if (_productFolderPathById.TryGetValue(folderId, out path) &&
                        !string.IsNullOrEmpty(path) &&
                        !paths.Any(value => string.Equals(
                            value, path, StringComparison.OrdinalIgnoreCase)))
                    {
                        paths.Add(path);
                    }
                }
            }
            if (paths.Count > 0) return paths;
            foreach (var root in _svc.GetAllRootProductFolders() ??
                     new IEAPProductFolderEntity[0])
            {
                CollectProductFolderPathsById(
                    root,
                    "",
                    targetFolderIds,
                    paths
                );
            }
        }
        catch (Exception ex)
        {
            if (errors != null)
                errors.Add("解析 ProductFolder 完整路径失败: " + ex.Message);
        }
        return paths;
    }

    static void CollectProductFolderPathsById(
        IEAPProductFolderEntity folder,
        string parentPath,
        HashSet<int> targetIds,
        List<string> paths)
    {
        if (folder == null) return;
        string path = NormalizeProductFolderPath(
            parentPath + "/" + (folder.Name ?? "")
        );
        if (targetIds.Contains(folder.ObjectID) &&
            !string.IsNullOrEmpty(path) &&
            !paths.Any(value => string.Equals(
                value, path, StringComparison.OrdinalIgnoreCase)))
        {
            paths.Add(path);
        }
        foreach (var child in folder.Children ??
                 new IEAPProductFolderEntity[0])
        {
            CollectProductFolderPathsById(
                child,
                path,
                targetIds,
                paths
            );
        }
    }

    static void AddNavigationProduct(
        List<Dictionary<string, object>> products,
        HashSet<int> seenProducts,
        IEAPProductEntity product,
        int contextPartId,
        string contextIdentity)
    {
        if (product == null) return;
        int productId = product.ObjectID;
        if (productId <= 0 || !seenProducts.Add(productId)) return;
        List<string> folderPaths = FastProductFolderPaths(product);
        if (folderPaths.Count == 0)
        {
            folderPaths = CanonicalProductFolderPaths(product);
        }
        products.Add(new Dictionary<string, object>
        {
            { "product_id", productId },
            { "product_identity", product.IdentityNo ?? "" },
            { "product_name", product.Name ?? "" },
            { "folder_paths", folderPaths.Cast<object>().ToList() },
            { "folder_path", folderPaths.Count > 0 ? folderPaths[0] : "" },
            { "context_part_id", contextPartId },
            { "context_part_identity", contextIdentity ?? "" }
        });
    }

    static List<Dictionary<string, object>> QueryParentPartRows(
        IEAPPartEntity part,
        List<string> warnings)
    {
        var rows = new List<Dictionary<string, object>>();
        if (part == null) return rows;
        try
        {
            var engine = CAXA.A5.EAP.CommonLibrary.EAPLibEngine.Instance;
            var session = engine != null ? engine.CurSession : null;
            if (session == null) return rows;
            var store = session.ObjectStore;
            var query = store.NewQuery();
            var condition = query.QueryCondition;
            condition.QueriedClassID = 1037;
            var where = store.NewQueryWhere();
            where.QueryRoleType =
                CAXA.A5.EAP.CommonLibrary.Session.ObjectStore.EnumQueryRoleTypes.QueryRoleB;
            where.ClassName = "Part";
            where.PropertyName = "IdentityNo";
            where.OperatorType =
                CAXA.A5.EAP.CommonLibrary.Session.ObjectStore.EnumWhereOperatorTypes.OP_Equal;
            where.OperatorValue = part.IdentityNo ?? "";
            var rawProperty = where.GetType().GetProperty("RawQueryWhere");
            var rawWhere = rawProperty != null
                ? rawProperty.GetValue(where, null) as
                    Interop.EAPLib.CxDalWhereClause
                : null;
            if (rawWhere == null)
                throw new InvalidOperationException("query where conversion failed");
            rawWhere.queried_class_role_name = "ParentAssemblyPart";
            rawWhere.class_name = "Part";
            rawWhere.role_name = "SubAssemblyPart";
            rawWhere.property_name = "IdentityNo";
            condition.AddWhere(where);
            if (!query.Run())
            {
                warnings.Add("零部件归属关系查询返回失败");
                return rows;
            }
            var result = query.QueryResult;
            var values = result != null
                ? result.GetAllObjectBases() as System.Collections.IEnumerable
                : null;
            foreach (object raw in values ?? new object[0])
            {
                var link = raw as
                    CAXA.A5.EAP.CommonLibrary.Session.ObjectStore.ICaxLinkObject;
                if (link == null || link.RoleAObject == null ||
                    link.RoleBObject == null)
                    continue;
                var parent = link.RoleAObject;
                var child = link.RoleBObject;
                if (string.Equals(
                        child.GetValueAsString("IdentityNo"),
                        part.IdentityNo,
                        StringComparison.OrdinalIgnoreCase) == false)
                    continue;
                object referenceVal = null;
                try
                {
                    string referenceText = link.GetValueAsString("reference");
                    if (string.IsNullOrEmpty(referenceText))
                        referenceText = link.GetValueAsString("Reference");
                    bool parsedRef;
                    if (TryParseReferenceFlag(referenceText, out parsedRef))
                    {
                        referenceVal = parsedRef;
                    }
                    else if (warnings != null)
                    {
                        warnings.Add("父级关系(link_id=" + link.ObjectId + ") reference 字段无法解析: " + (referenceText ?? "null"));
                    }
                }
                catch (Exception ex)
                {
                    if (warnings != null)
                        warnings.Add("读取父级关系(link_id=" + link.ObjectId + ") reference 失败: " + ex.Message);
                }
                rows.Add(new Dictionary<string, object>
                {
                    { "parent_id", parent.ObjectId },
                    { "parent_identity", parent.GetValueAsString("IdentityNo") ?? "" },
                    { "parent_name", parent.GetValueAsString("name") ?? "" },
                    { "reference", referenceVal },
                    { "link_id", link.ObjectId },
                    { "link_class_id", 1037 }
                });
            }
        }
        catch (Exception ex)
        {
            warnings.Add("读取零部件归属上级失败：" + ex.Message);
        }
        return rows;
    }

    static void AddProductsByPartRelation(
        IEAPPartEntity part,
        List<Dictionary<string, object>> products,
        HashSet<int> seenProducts,
        List<string> warnings)
    {
        if (part == null || string.IsNullOrEmpty(part.IdentityNo))
            return;
        string fixedProductIdentity =
            (part.IdentityNo.Split('.')[0] ?? "").Trim().ToUpperInvariant();
        if (fixedProductIdentity == "01" ||
            fixedProductIdentity == "02" ||
            fixedProductIdentity == "04")
        {
            try
            {
                foreach (var product in _svc.QueryProduct(fixedProductIdentity) ??
                         new IEAPProductEntity[0])
                {
                    if (product == null ||
                        !string.Equals(
                            product.IdentityNo, fixedProductIdentity,
                            StringComparison.OrdinalIgnoreCase))
                        continue;
                    AddNavigationProduct(
                        products, seenProducts, product,
                        part.ObjectID, part.IdentityNo);
                }
                if (products.Count > 0) return;
            }
            catch { }
            try
            {
                var quickResponse = CmdQueryObjects(
                    new Dictionary<string, object>
                    {
                        { "class_id", 1012 },
                        { "limit", 20 },
                        { "where_property", "IdentityNo" },
                        { "where_value", fixedProductIdentity },
                        { "where_operator", "equal" },
                        { "properties", new string[] { "IdentityNo", "name" } }
                    });
                if (Convert.ToBoolean(quickResponse["ok"]))
                {
                    var quickItems = quickResponse.ContainsKey("items")
                        ? quickResponse["items"] as System.Collections.IEnumerable
                        : null;
                    foreach (object raw in quickItems ?? new object[0])
                    {
                        var row = AsDictionary(raw);
                        if (row == null || !row.ContainsKey("object_id"))
                            continue;
                        string identityText = row.ContainsKey("IdentityNo")
                            ? Convert.ToString(row["IdentityNo"])
                            : "";
                        if (!string.Equals(
                                identityText, fixedProductIdentity,
                                StringComparison.OrdinalIgnoreCase))
                            continue;
                        AddNavigationProduct(
                            products, seenProducts,
                            _svc.GetProduct(Convert.ToInt32(row["object_id"])),
                            part.ObjectID, part.IdentityNo);
                    }
                    if (products.Count > 0) return;
                }
            }
            catch { }
        }
        var response = CmdFindProductsByPart(
            new Dictionary<string, object>
            {
                { "identity", part.IdentityNo },
                { "limit", 20 }
            });
        if (!Convert.ToBoolean(response["ok"]))
        {
            warnings.Add(Convert.ToString(response["error"]));
            return;
        }
        var items = response.ContainsKey("items")
            ? response["items"] as System.Collections.IEnumerable
            : null;
        foreach (object raw in items ?? new object[0])
        {
            var row = AsDictionary(raw);
            if (row == null || !row.ContainsKey("object_id")) continue;
            try
            {
                AddNavigationProduct(
                    products, seenProducts,
                    _svc.GetProduct(Convert.ToInt32(row["object_id"])),
                    part.ObjectID, part.IdentityNo);
            }
            catch (Exception ex)
            {
                warnings.Add("按总装关系读取产品失败：" + ex.Message);
            }
        }
    }

    static List<CAXA.A5.EAP.CommonLibrary.Session.ObjectStore.ICaxObjectBase>
        RelatedObjectsByRole(int objectId, string className, string roleName)
    {
        var rows =
            new List<CAXA.A5.EAP.CommonLibrary.Session.ObjectStore.ICaxObjectBase>();
        var engine = CAXA.A5.EAP.CommonLibrary.EAPLibEngine.Instance;
        var session = engine != null ? engine.CurSession : null;
        if (session == null) return rows;
        var source = session.ObjectStore.RetrieveObject((short)1019, objectId)
            as CAXA.A5.EAP.CommonLibrary.Session.ObjectStore.ICaxObject;
        if (source == null) return rows;
        var related = source.RetrieveDirectChildren(roleName)
            as System.Collections.IEnumerable;
        foreach (object raw in related ?? new object[0])
        {
            var item = raw as
                CAXA.A5.EAP.CommonLibrary.Session.ObjectStore.ICaxObjectBase;
            if (item != null && string.Equals(
                    item.ClassName, className,
                    StringComparison.OrdinalIgnoreCase))
                rows.Add(item);
        }
        return rows;
    }

    static List<Dictionary<string, object>> ReadPartChildrenLean(
        IEAPPartEntity part,
        List<string> warnings)
    {
        var children = new List<Dictionary<string, object>>();
        if (part == null) return children;
        var engine = CAXA.A5.EAP.CommonLibrary.EAPLibEngine.Instance;
        var session = engine != null ? engine.CurSession : null;
        var store = session != null ? session.ObjectStore : null;
        try
        {
            foreach (var link in part.Children(null) ??
                     new IEAPPart2PartEntity[0])
            {
                if (link == null) continue;
                IEAPPartEntity child = link.RefSubPart;
                int childId = child != null ? child.ObjectID : 0;
                string childIdentity = child != null ? child.IdentityNo : "";
                string childName = child != null ? child.Name : "";
                if (child == null && store != null)
                {
                    try
                    {
                        link.Refresh();
                        child = link.RefSubPart;
                    }
                    catch { }
                }
                if (child == null && store != null)
                {
                    try
                    {
                        var lowLink = store.RetrieveObject(
                            (short)1037, link.ObjectID)
                            as CAXA.A5.EAP.CommonLibrary.Session.ObjectStore.ICaxLinkObject;
                        if (lowLink != null)
                        {
                            var roleA = lowLink.RoleAObject;
                            var roleB = lowLink.RoleBObject;
                            var other = roleA != null &&
                                roleA.ObjectId == part.ObjectID
                                ? roleB : roleA;
                            if (other != null)
                            {
                                childId = other.ObjectId;
                                childIdentity =
                                    other.GetValueAsString("IdentityNo") ?? "";
                                childName =
                                    other.GetValueAsString("name") ?? "";
                            }
                        }
                    }
                    catch { }
                }
                if (child != null)
                {
                    childId = child.ObjectID;
                    childIdentity = child.IdentityNo ?? "";
                    childName = child.Name ?? "";
                }
                object referenceVal = null;
                try
                {
                    bool parsedRef;
                    if (TryParseReferenceFlag(link.Reference, out parsedRef))
                    {
                        referenceVal = parsedRef;
                    }
                    else if (warnings != null)
                    {
                        warnings.Add("子项关系(link_id=" + link.ObjectID + ") reference 字段无法解析");
                    }
                }
                catch (Exception ex)
                {
                    if (warnings != null)
                        warnings.Add("读取子项关系(link_id=" + link.ObjectID + ") reference 失败: " + ex.Message);
                }
                children.Add(new Dictionary<string, object>
                {
                    { "child_id", childId > 0 ? (object)childId : null },
                    { "child_identity", childIdentity ?? "" },
                    { "child_name", childName ?? "" },
                    { "reference", referenceVal },
                    { "quantity", link.AssemblyQuantity },
                    { "serial", link.SerialNo }
                });
            }
        }
        catch (Exception ex)
        {
            warnings.Add("读取直接子项失败：" + ex.Message);
        }
        return children;
    }

    static List<Dictionary<string, object>> CollectNavigationProducts(
        IEAPPartEntity part,
        List<string> warnings)
    {
        var products = new List<Dictionary<string, object>>();
        var seenProducts = new HashSet<int>();
        if (part == null) return products;
        var queue = new Queue<KeyValuePair<IEAPPartEntity, int>>();
        var visited = new HashSet<int>();
        queue.Enqueue(new KeyValuePair<IEAPPartEntity, int>(part, 0));
        while (queue.Count > 0)
        {
            var pair = queue.Dequeue();
            IEAPPartEntity current = pair.Key;
            int depth = pair.Value;
            if (current == null || !visited.Add(current.ObjectID)) continue;
            int before = products.Count;
            try
            {
                foreach (var relatedProduct in RelatedObjectsByRole(
                    current.ObjectID, "Product", "TopAssemblyInProd"))
                {
                    AddNavigationProduct(
                        products, seenProducts,
                        _svc.GetProduct(relatedProduct.ObjectId),
                        current.ObjectID, current.IdentityNo);
                }
            }
            catch (Exception ex)
            {
                warnings.Add(
                    string.Format(
                        "读取零件 {0} 的所属产品失败：{1}",
                        current.IdentityNo ?? current.ObjectID.ToString(),
                        ex.Message));
            }
            // The nearest Product context is the useful navigation context.
            if (products.Count > before || depth >= 12) continue;
            var nextParents = new List<IEAPPartEntity>();
            foreach (var relationParent in QueryParentPartRows(current, warnings))
            {
                if (!(relationParent["reference"] is bool) || (bool)relationParent["reference"]) continue;
                int parentId = Convert.ToInt32(relationParent["parent_id"]);
                IEAPPartEntity parent = _svc.GetPart(parentId);
                if (parent != null) nextParents.Add(parent);
            }
            if (nextParents.Count == 0)
            {
                AddProductsByPartRelation(
                    current, products, seenProducts, warnings);
                if (products.Count > before) continue;
            }
            foreach (var parent in nextParents)
            {
                if (parent == null) continue;
                queue.Enqueue(
                    new KeyValuePair<IEAPPartEntity, int>(
                        parent, depth + 1));
            }
        }
        return products;
    }

    static Dictionary<int, Dictionary<string, object>> PartLinkEndpoints(
        Dictionary<string, object> info)
    {
        var byOtherPart = new Dictionary<int, Dictionary<string, object>>();
        var values = info.ContainsKey("link_endpoints")
            ? info["link_endpoints"] as System.Collections.IEnumerable
            : null;
        if (values == null) return byOtherPart;
        int partId = Convert.ToInt32(info.ContainsKey("part_id") ? info["part_id"] : 0);
        foreach (object raw in values)
        {
            var endpoint = AsDictionary(raw);
            if (endpoint == null) continue;
            var roleA = AsDictionary(
                endpoint.ContainsKey("roleA") ? endpoint["roleA"] : null);
            var roleB = AsDictionary(
                endpoint.ContainsKey("roleB") ? endpoint["roleB"] : null);
            if (roleA == null || roleB == null) continue;
            int idA = Convert.ToInt32(
                roleA.ContainsKey("object_id") ? roleA["object_id"] : 0);
            int idB = Convert.ToInt32(
                roleB.ContainsKey("object_id") ? roleB["object_id"] : 0);
            if (idA == partId && idB > 0)
                byOtherPart[idB] = roleB;
            else if (idB == partId && idA > 0)
                byOtherPart[idA] = roleA;
        }
        return byOtherPart;
    }

    static Dictionary<string, object> CmdQueryPartNavigation(
        Dictionary<string, object> a)
    {
        if (_svc == null || !_svc.HasLogin) return Err("not logged in");
        string identity = Convert.ToString(a["identity"]).Trim().ToUpperInvariant();
        if (identity.Length == 0) return Err("identity is required");
        var timing = new Dictionary<string, object>();
        var watch = Stopwatch.StartNew();
        long marked = 0;
        Dictionary<string, object> candidatesResponse = null;
        try
        {
            candidatesResponse = CmdSearchPartsSql(
                new Dictionary<string, object>
                {
                    { "keyword", identity },
                    { "limit", 50 },
                    { "mode", "code" }
                });
        }
        catch
        {
            candidatesResponse = null;
        }
        if (candidatesResponse == null ||
            !Convert.ToBoolean(candidatesResponse["ok"]) ||
            !candidatesResponse.ContainsKey("items") ||
            candidatesResponse["items"] == null ||
            ((System.Collections.ICollection)candidatesResponse["items"]).Count == 0)
        {
            candidatesResponse = CmdQueryParts(new Dictionary<string, object>
            {
                { "keyword", identity }
            });
        }
        timing["query_candidates_ms"] = watch.ElapsedMilliseconds - marked;
        marked = watch.ElapsedMilliseconds;
        if (!Convert.ToBoolean(candidatesResponse["ok"]))
            return candidatesResponse;
        var exactCandidates = new List<Dictionary<string, object>>();
        var rawItems = candidatesResponse.ContainsKey("items")
            ? candidatesResponse["items"] as System.Collections.IEnumerable
            : null;
        foreach (object raw in rawItems ?? new object[0])
        {
            var item = AsDictionary(raw);
            if (item == null) continue;
            string candidateIdentity = item.ContainsKey("identity")
                ? Convert.ToString(item["identity"]).Trim().ToUpperInvariant()
                : "";
            if (string.Equals(
                    candidateIdentity, identity,
                    StringComparison.OrdinalIgnoreCase))
                exactCandidates.Add(item);
        }
        if (exactCandidates.Count == 0)
            return Err("未找到图号 " + identity + " 的原件");
        if (exactCandidates.Count > 1)
            return Err(
                "图号 " + identity + " 对应 " +
                exactCandidates.Count + " 个 Part，请先人工清理重复零件");
        int partId = Convert.ToInt32(exactCandidates[0]["object_id"]);
        IEAPPartEntity part = _svc.GetPart(partId);
        if (part == null) return Err("part not found: " + partId);
        try { part.Refresh(); }
        catch { try { part.Retrieve(); } catch { } }

        var warnings = new List<string>();
        var products = new List<Dictionary<string, object>>();
        var seenProducts = new HashSet<int>();
        foreach (var relatedProduct in RelatedObjectsByRole(
            part.ObjectID, "Product", "TopAssemblyInProd"))
        {
            try
            {
                AddNavigationProduct(
                    products, seenProducts,
                    _svc.GetProduct(relatedProduct.ObjectId),
                    partId, identity);
            }
            catch (Exception ex)
            {
                warnings.Add("读取零件所属产品失败：" + ex.Message);
            }
        }
        timing["direct_products_ms"] = watch.ElapsedMilliseconds - marked;
        marked = watch.ElapsedMilliseconds;
        if (products.Count == 0)
        {
            foreach (var product in CollectNavigationProducts(part, warnings))
            {
                if (seenProducts.Contains(Convert.ToInt32(product["product_id"])))
                    continue;
                products.Add(product);
                seenProducts.Add(Convert.ToInt32(product["product_id"]));
            }
        }
        timing["product_context_ms"] = watch.ElapsedMilliseconds - marked;
        marked = watch.ElapsedMilliseconds;
        if (products.Count == 0)
        {
            var productResponse = CmdFindProductsByPart(
                new Dictionary<string, object>
                {
                    { "identity", identity },
                    { "limit", 20 }
                });
            if (Convert.ToBoolean(productResponse["ok"]))
            {
                var productItems = productResponse.ContainsKey("items")
                    ? productResponse["items"] as System.Collections.IEnumerable
                    : null;
                foreach (object rawProduct in productItems ?? new object[0])
                {
                    var productRow = AsDictionary(rawProduct);
                    if (productRow == null || !productRow.ContainsKey("object_id"))
                        continue;
                    try
                    {
                        AddNavigationProduct(
                            products, seenProducts,
                            _svc.GetProduct(Convert.ToInt32(productRow["object_id"])),
                            partId, identity);
                    }
                    catch (Exception ex)
                    {
                        warnings.Add("按总装关系读取产品失败：" + ex.Message);
                    }
                }
            }
            else
            {
                warnings.Add(
                    Convert.ToString(productResponse["error"]));
            }
        }
        timing["product_fallback_ms"] = watch.ElapsedMilliseconds - marked;
        marked = watch.ElapsedMilliseconds;

        var parents = new List<object>();
        var seenParents = new HashSet<int>();
        foreach (var relationParent in QueryParentPartRows(part, warnings))
        {
            if (!(relationParent["reference"] is bool) || (bool)relationParent["reference"]) continue;
            int parentId = Convert.ToInt32(relationParent["parent_id"]);
            if (parentId <= 0 || !seenParents.Add(parentId)) continue;
            parents.Add(relationParent);
        }
        timing["parents_ms"] = watch.ElapsedMilliseconds - marked;
        marked = watch.ElapsedMilliseconds;
        if (parents.Count > 1)
            warnings.Add(
                "该零件存在 " + parents.Count +
                " 个非借用归属上级，请人工核实设计树");

        var children = ReadPartChildrenLean(part, warnings)
            .Cast<object>()
            .ToList();
        timing["children_ms"] = watch.ElapsedMilliseconds - marked;
        timing["total_ms"] = watch.ElapsedMilliseconds;
        var partRow = new Dictionary<string, object>
        {
            { "object_id", part.ObjectID },
            { "identity", part.IdentityNo ?? identity },
            { "name", part.Name ?? "" }
        };
        foreach (string propertyName in new[]
        {
            "MaterialNo", "description", "creator", "creationdate",
            "lastmodifier", "lastmodifydate"
        })
        {
            try
            {
                partRow[propertyName] =
                    part.GetValueAsString(propertyName) ?? "";
            }
            catch { partRow[propertyName] = ""; }
        }
        return Ok(new Dictionary<string, object>
        {
            { "part", partRow },
            { "own_parents", parents },
            { "children", children },
            { "products", products },
            { "warnings", warnings },
            { "timings", timing }
        });
    }

    static string DrawingProperty(IEAPDrawingEntity drawing, string name)
    {
        try
        {
            string value = drawing.GetValueAsString(name);
            return value ?? "";
        }
        catch { return ""; }
    }

    static string DrawingDrawNo(IEAPDrawingEntity drawing)
    {
        if (drawing == null) return "";
        try
        {
            string value = drawing.DrawNo;
            if (!string.IsNullOrWhiteSpace(value)) return value.Trim();
        }
        catch { }
        foreach (string propertyName in new[] { "drawno", "DrawNo" })
        {
            try
            {
                string value = drawing.GetValueAsString(propertyName);
                if (!string.IsNullOrWhiteSpace(value)) return value.Trim();
            }
            catch { }
        }
        return "";
    }

    static string DrawingNameMatchKey(string value)
    {
        string normalized = (value ?? "").Normalize(NormalizationForm.FormKC);
        var result = new StringBuilder(normalized.Length);
        foreach (char ch in normalized)
        {
            if (!char.IsWhiteSpace(ch))
                result.Append(char.ToUpperInvariant(ch));
        }
        return result.ToString();
    }

    static bool DrawingNameMatches(
        IEAPDrawingEntity drawing, string targetName)
    {
        if (drawing == null || string.IsNullOrEmpty(targetName)) return false;
        return string.Equals(
            DrawingNameMatchKey(drawing.Name),
            DrawingNameMatchKey(targetName),
            StringComparison.Ordinal);
    }

    static Dictionary<string, object> CmdQueryPartDocuments(
        Dictionary<string, object> a)
    {
        if (_svc == null || !_svc.HasLogin) return Err("not logged in");
        int partId = Convert.ToInt32(a["part_id"]);
        IEAPPartEntity part = _svc.GetPart(partId);
        if (part == null) return Err("part not found: " + partId);
        try { part.Refresh(); }
        catch { try { part.Retrieve(); } catch { } }
        var engine = CAXA.A5.EAP.CommonLibrary.EAPLibEngine.Instance;
        var session = engine != null ? engine.CurSession : null;
        if (session == null) return Err("session unavailable");
        var timer = Stopwatch.StartNew();
        var documents = new List<object>();
        var warnings = new List<string>();
        var errors = new List<object>();
        try
        {
            foreach (var comp in part.GetAllMaterDrawing() ?? new CompositeEntity[0])
            {
                IEAPDrawingEntity drawing = comp.Entity as IEAPDrawingEntity;
                if (drawing == null) continue;
                try { drawing.Refresh(); }
                catch { try { drawing.Retrieve(); } catch { } }
                string tempPath = "";
                long fileSize = 0;
                try
                {
                    tempPath = drawing.TempFilePath ?? "";
                    if (!string.IsNullOrEmpty(tempPath) && File.Exists(tempPath))
                        fileSize = new FileInfo(tempPath).Length;
                }
                catch { }
                var row = new Dictionary<string, object>
                {
                    { "object_id", drawing.ObjectID },
                    { "class_id", drawing.ClassID },
                    { "class_name", GetClassNameByID(session, drawing.ClassID) },
                    { "draw_no", DrawingDrawNo(drawing) },
                    { "name", drawing.Name ?? DrawingProperty(drawing, "name") },
                    { "file_name", drawing.FileName ?? "" },
                    { "iterator_no", drawing.IteratorNo ?? "" },
                    { "file_type", (drawing.FileType ?? DrawingProperty(drawing, "filetype")).Trim().ToUpperInvariant() },
                    { "file_state", (drawing.StateExt ?? DrawingProperty(drawing, "state")).Trim() },
                    { "wf_state", DrawingProperty(drawing, "WfState") },
                    { "creator", (drawing.Creator ?? DrawingProperty(drawing, "creator")).Trim() },
                    { "creation_date", (drawing.CreationDate ?? DrawingProperty(drawing, "creationdate")).Trim() },
                    { "description", (drawing.Description ?? DrawingProperty(drawing, "description")).Trim() },
                    { "checker", DrawingProperty(drawing, "checker") },
                    { "verifyman", DrawingProperty(drawing, "verifyman") },
                    { "redline", DrawingProperty(drawing, "redline") },
                    { "file_size", fileSize },
                    { "file_size_source", fileSize > 0 ? "caxa_temp_metadata" : "" },
                    { "temp_file_path", tempPath }
                };
                object docReference = null;
                try
                {
                    IEAPPart2DrawingEntity partLink =
                        comp.Link as IEAPPart2DrawingEntity;
                    if (partLink != null)
                    {
                        bool parsedRef;
                        if (TryParseReferenceFlag(partLink.Reference, out parsedRef))
                        {
                            docReference = parsedRef;
                        }
                        else
                        {
                            warnings.Add("文档(" + drawing.ObjectID + ") reference 字段无法解析");
                        }
                        row["link_object_id"] = partLink.ObjectID;
                        row["link_class_id"] = partLink.ClassID;
                    }
                    else
                    {
                        warnings.Add("文档(" + drawing.ObjectID + ") 缺少关联 link 对象，无法确认 reference");
                    }
                }
                catch (Exception ex)
                {
                    warnings.Add("读取文档(" + drawing.ObjectID + ") reference 失败: " + ex.Message);
                }
                row["reference"] = docReference;
                documents.Add(row);
            }
        }
        catch (Exception ex)
        {
            errors.Add(ex.Message);
        }
        timer.Stop();
        return Ok(new Dictionary<string, object>
        {
            { "part_id", partId },
            { "count", documents.Count },
            { "documents", documents },
            { "warnings", warnings },
            { "errors", errors },
            { "complete", errors.Count == 0 },
            { "elapsed_ms", timer.ElapsedMilliseconds },
            { "source", "caxa_eap" },
            { "observed_at", UnixNowSeconds() },
            { "protocol_version", 2 },
            { "session_generation", _helperSessionGeneration }
        });
    }

    static Dictionary<string, object> CmdBorrowProcessDocument(
        Dictionary<string, object> a)
    {
        if (_svc == null || !_svc.HasLogin) return Err("not logged in");
        int sourcePartId = Convert.ToInt32(a["source_part_id"]);
        int targetPartId = Convert.ToInt32(a["target_part_id"]);
        int documentId = Convert.ToInt32(a["document_id"]);
        short classId = a.ContainsKey("class_id")
            ? Convert.ToInt16(a["class_id"]) : (short)1003;
        if (classId != 1003)
            return Err("only CappDocument (1003) can be borrowed");

        IEAPPartEntity sourcePart = _svc.GetPart(sourcePartId);
        IEAPPartEntity targetPart = _svc.GetPart(targetPartId);
        if (sourcePart == null)
            return Err("source part not found: " + sourcePartId);
        if (targetPart == null)
            return Err("target part not found: " + targetPartId);
        string targetIdentity = (targetPart.IdentityNo ?? "").Trim();
        if (!targetIdentity.StartsWith(
                "02.", StringComparison.OrdinalIgnoreCase) &&
            !targetIdentity.StartsWith(
                "03.", StringComparison.OrdinalIgnoreCase))
        {
            return Err(
                "target must be a 02 half-product or 03 machine part: " +
                targetIdentity);
        }

        IEAPDrawingEntity document = null;
        try { sourcePart.Refresh(); }
        catch { try { sourcePart.Retrieve(); } catch { } }
        try
        {
            foreach (var comp in
                sourcePart.GetAllMaterDrawing() ?? new CompositeEntity[0])
            {
                IEAPDrawingEntity candidate =
                    comp.Entity as IEAPDrawingEntity;
                if (candidate != null &&
                    candidate.ObjectID == documentId &&
                    candidate.ClassID == classId)
                {
                    document = candidate;
                    break;
                }
            }
        }
        catch (Exception ex)
        {
            return Err(
                "source document binding could not be read: " +
                ex.Message);
        }
        if (document == null)
        {
            return Err(
                "CappDocument is not linked to source part: " +
                documentId);
        }

        IEAPPart2DrawingEntity before = null;
        try
        {
            document.Refresh();
            before = document.GetLink(targetPart);
        }
        catch
        {
            try { targetPart.Refresh(); } catch { }
            try { before = document.GetLink(targetPart); }
            catch (Exception ex)
            {
                return Err(
                    "existing document relation could not be checked: " +
                    ex.Message);
            }
        }
        if (before != null)
        {
            if (before.Reference)
            {
                return Ok(new Dictionary<string, object>
                {
                    { "source_part_id", sourcePartId },
                    { "target_part_id", targetPartId },
                    { "target_identity", targetIdentity },
                    { "document_id", documentId },
                    { "class_id", classId },
                    { "borrowed", true },
                    { "already_present", true },
                    { "link_id", before.ObjectID },
                    { "link_class_id", before.ClassID }
                });
            }
            return Err(
                "CappDocument is already owned by target machine: " +
                targetIdentity);
        }

        bool referenced = false;
        Exception writeError = null;
        try
        {
            referenced = targetPart.ReferenceToMe(document);
        }
        catch (Exception ex)
        {
            writeError = ex;
        }

        IEAPPart2DrawingEntity after = null;
        try
        {
            try { targetPart.Refresh(); }
            catch { try { targetPart.Retrieve(); } catch { } }
            try { document.Refresh(); }
            catch { try { document.Retrieve(); } catch { } }
            after = document.GetLink(targetPart);
        }
        catch (Exception ex)
        {
            return WriteError(
                "borrow relation could not be verified: " + ex.Message,
                "borrow_process_document:verify",
                new Dictionary<string, object>
                {
                    { "source_part", sourcePartId },
                    { "target_part", targetPartId },
                    { "document", documentId },
                    { "class_id", classId }
                },
                documentId,
                (writeError ?? ex).ToString());
        }
        if (after != null && after.Reference)
        {
            return Ok(new Dictionary<string, object>
            {
                { "source_part_id", sourcePartId },
                { "target_part_id", targetPartId },
                { "target_identity", targetIdentity },
                { "document_id", documentId },
                { "class_id", classId },
                { "borrowed", true },
                { "already_present", false },
                { "link_id", after.ObjectID },
                { "link_class_id", after.ClassID },
                { "reference_method", "ReferenceToMe" }
            });
        }

        return WriteError(
            referenced
                ? "CAXA reported success but the borrowed relation was not found"
                : "CAXA did not confirm the borrowed relation",
            "borrow_process_document:after_write",
            new Dictionary<string, object>
            {
                { "source_part", sourcePartId },
                { "target_part", targetPartId },
                { "document", documentId },
                { "class_id", classId },
                { "reference_returned", referenced },
                { "link_found", after != null },
                { "link_reference",
                    after == null ? (object)null : after.Reference }
            },
            documentId,
            writeError == null ? null : writeError.ToString());
    }

    static Dictionary<string, object> CmdDownloadDocumentVersion(
        Dictionary<string, object> a)
    {
        if (_svc == null || !_svc.HasLogin) return Err("not logged in");
        int drawingId = Convert.ToInt32(a["drawing_id"]);
        short classId = a.ContainsKey("class_id")
            ? Convert.ToInt16(a["class_id"]) : (short)1002;
        int versionObjectId = a.ContainsKey("version_object_id")
            ? Convert.ToInt32(a["version_object_id"]) : 0;
        string outputDir = Convert.ToString(a["output_dir"]).Trim();
        if (outputDir.Length == 0)
            return Err("output_dir is required");
        string fullOutput = Path.GetFullPath(outputDir);
        if (!Directory.Exists(fullOutput))
            return Err("output_dir does not exist");

        IEAPDrawingEntity drawing = _svc.GetDrawing(classId, drawingId);
        if (drawing == null) drawing = FindDrawingById(drawingId);
        if (drawing == null) return Err("drawing not found: " + drawingId);
        try { drawing.Refresh(); }
        catch { try { drawing.Retrieve(); } catch { } }

        bool downloaded = false;
        string downloadMethod = "sdk_download";
        string tempFilePath = "";
        string expectedName = drawing.FileName ?? drawing.Name ?? "";
        if (string.IsNullOrEmpty(expectedName))
        {
            string extension = (drawing.FileType ?? "").Trim().ToLowerInvariant();
            expectedName = "drawing-" + drawingId +
                (extension.Length > 0 ? "." + extension : "");
        }
        string targetFileName = Path.GetFileName(expectedName);
        if (string.IsNullOrEmpty(targetFileName))
            targetFileName = "drawing-" + drawingId;
        foreach (char invalid in Path.GetInvalidFileNameChars())
            targetFileName = targetFileName.Replace(invalid, '_');
        string targetFilePath = Path.Combine(fullOutput, targetFileName);
        string versionIterator = drawing.IteratorNo ?? "";
        try
        {
            if (versionObjectId > 0)
            {
                IEAPDrawingIteratorEntity target = null;
                foreach (var history in drawing.GetHistoryDrawings() ??
                         new IEAPDrawingIteratorEntity[0])
                {
                    if (history != null && history.ObjectID == versionObjectId)
                    {
                        target = history;
                        break;
                    }
                }
                if (target == null)
                    return Err("drawing version not found: " + versionObjectId);
                try { target.Refresh(); }
                catch { try { target.Retrieve(); } catch { } }
                try
                {
                    string versionFileName = target.GetValueAsString("FileName");
                    if (!string.IsNullOrEmpty(versionFileName))
                        expectedName = versionFileName;
                }
                catch { }
                if (string.IsNullOrEmpty(expectedName))
                    expectedName = target.Name ?? "";
                versionIterator = target.IteratorNo ?? versionIterator;
                try { tempFilePath = target.TempFilePath ?? ""; }
                catch { }
                downloaded = target.DownLoadFile(targetFilePath, false);
            }
            else
            {
                try { tempFilePath = drawing.TempFilePath ?? ""; }
                catch { }
                downloaded = drawing.DownLoadFile(targetFilePath, false);
            }
        }
        catch (Exception ex)
        {
            return Err("download failed: " + ex.Message);
        }

        string[] files;
        try
        {
            files = Directory.GetFiles(
                fullOutput, "*", SearchOption.AllDirectories);
        }
        catch (Exception ex)
        {
            return Err("download output read failed: " + ex.Message);
        }
        if (files.Length == 0)
        {
            if (!string.IsNullOrEmpty(tempFilePath) &&
                File.Exists(tempFilePath))
            {
                try
                {
                    string fileName = Path.GetFileName(tempFilePath);
                    if (string.IsNullOrEmpty(fileName))
                        fileName = Path.GetFileName(expectedName);
                    if (string.IsNullOrEmpty(fileName))
                        return Err("downloaded file has no name");
                    string targetPath = Path.Combine(fullOutput, fileName);
                    File.Copy(tempFilePath, targetPath, false);
                    files = new string[] { targetPath };
                    downloadMethod = "temp_file_copy";
                }
                catch (Exception ex)
                {
                    return Err("download temp file copy failed: " + ex.Message);
                }
            }
            else
            {
                return Err("CAXA did not write a downloadable file");
            }
        }
        string selected = files[0];
        if (!string.IsNullOrEmpty(expectedName))
        {
            foreach (string file in files)
            {
                if (string.Equals(
                        Path.GetFileName(file), expectedName,
                        StringComparison.OrdinalIgnoreCase))
                {
                    selected = file;
                    break;
                }
            }
        }
        long size = 0;
        try { size = new FileInfo(selected).Length; }
        catch { }
        return Ok(new Dictionary<string, object>
        {
            { "drawing_id", drawingId },
            { "class_id", classId },
            { "version_object_id", versionObjectId > 0 ? (object)versionObjectId : null },
            { "iterator_no", versionIterator },
            { "file_name", Path.GetFileName(selected) },
            { "file_path", Path.GetFullPath(selected) },
            { "file_size", size },
            { "download_returned", downloaded },
            { "download_method", downloadMethod }
        });
    }

    static Dictionary<string, object> CmdDrawingWorkflows(
        Dictionary<string, object> a)
    {
        if (_svc == null || !_svc.HasLogin) return Err("not logged in");
        short classId = Convert.ToInt16(a["class_id"]);
        int objectId = Convert.ToInt32(a["object_id"]);
        var engine = CAXA.A5.EAP.CommonLibrary.EAPLibEngine.Instance;
        var session = engine != null ? engine.CurSession : null;
        if (session == null) return Err("session unavailable");
        var source = session.ObjectStore.RetrieveObject(classId, objectId)
            as CAXA.A5.EAP.CommonLibrary.Session.ObjectStore.ICaxObject;
        if (source == null) return Err("document not found: " + objectId);
        var items = new List<object>();
        try
        {
            var related = source.RetrieveDirectChildren(
                "DocumentOfWFInstance") as System.Collections.IEnumerable;
            foreach (object raw in related ?? new object[0])
            {
                var workflow = raw as
                    CAXA.A5.EAP.CommonLibrary.Session.ObjectStore.ICaxObjectBase;
                if (workflow == null) continue;
                string className = workflow.ClassName ?? "";
                if (!string.Equals(
                        className, "WFProcessInst",
                        StringComparison.OrdinalIgnoreCase))
                    continue;
                var row = new Dictionary<string, object>
                {
                    { "class_name", className },
                    { "object_id", workflow.ObjectId },
                    { "process_instance_id", workflow.ObjectId }
                };
                foreach (string propertyName in new[]
                {
                    "name", "description", "state", "creator", "creationdate",
                    "creation_date", "start_time", "end_time", "template_id",
                    "process_def_id"
                })
                {
                    try
                    {
                        row[propertyName] = workflow.GetValueAsString(propertyName) ?? "";
                    }
                    catch { row[propertyName] = ""; }
                }
                items.Add(row);
            }
        }
        catch (Exception ex)
        {
            return Err("drawing workflows error: " + ex.Message);
        }
        return Ok(new Dictionary<string, object>
        {
            { "source_class_id", classId },
            { "source_object_id", objectId },
            { "count", items.Count },
            { "items", items }
        });
    }

    // 列出某零件“图纸”页里的所有文档
    static Dictionary<string, object> CmdPartDrawings(Dictionary<string, object> a)
    {
        if (_svc == null || !_svc.HasLogin) return Err("not logged in");
        int pid = Convert.ToInt32(a["part_id"]);
        bool refresh = a.ContainsKey("refresh") && Convert.ToBoolean(a["refresh"]);
        IEAPPartEntity part = _svc.GetPart(pid);
        if (part == null) return Err("part not found: " + pid);
        if (refresh)
        {
            try { part.Refresh(); }
            catch { try { part.Retrieve(); } catch { } }
        }
        var list = new List<object>();
        try
        {
            foreach (var comp in part.GetAllMaterDrawing() ?? new CompositeEntity[0])
            {
                IEAPDrawingEntity de = comp.Entity as IEAPDrawingEntity;
                if (de == null) continue;
                if (refresh)
                {
                    try { de.Refresh(); }
                    catch { try { de.Retrieve(); } catch { } }
                }
                var d = new Dictionary<string, object>();
                try { d["object_id"] = de.ObjectID; } catch { }
                try { d["class_id"] = de.ClassID; } catch { }
                try
                {
                    var engine = CAXA.A5.EAP.CommonLibrary.EAPLibEngine.Instance;
                    var session = engine != null ? engine.CurSession : null;
                    d["class_name"] = GetClassNameByID(session, de.ClassID);
                }
                catch { }
                try { d["name"] = de.Name; } catch { }
                try { d["draw_no"] = DrawingDrawNo(de); } catch { }
                try { d["state"] = de.StateExt; } catch { }
                try { d["file_name"] = de.FileName; } catch { }
                try { d["iterator_no"] = de.IteratorNo; } catch { }
                try { d["history_count"] = (de.GetHistoryDrawings() ?? new IEAPDrawingIteratorEntity[0]).Length; } catch { }
                list.Add(d);
            }
        }
        catch (Exception ex)
        {
            return Err("list drawings error: " + ex.Message);
        }
        return Ok(new Dictionary<string, object> { { "count", list.Count }, { "drawings", list } });
    }

    // 读取某张图纸的版次历史（只读诊断）。
    static Dictionary<string, object> CmdDrawingHistory(Dictionary<string, object> a)
    {
        if (_svc == null || !_svc.HasLogin) return Err("not logged in");
        int pid = Convert.ToInt32(a["part_id"]);
        int drawingId = Convert.ToInt32(a["drawing_id"]);
        IEAPPartEntity part = _svc.GetPart(pid);
        if (part == null) return Err("part not found: " + pid);
        IEAPDrawingEntity drawing = null;
        foreach (var comp in part.GetAllMaterDrawing() ?? new CompositeEntity[0])
        {
            IEAPDrawingEntity candidate = comp.Entity as IEAPDrawingEntity;
            if (candidate != null && candidate.ObjectID == drawingId)
            {
                drawing = candidate;
                break;
            }
        }
        if (drawing == null) return Err("drawing not found under part: " + drawingId);
        try { drawing.Refresh(); }
        catch { try { drawing.Retrieve(); } catch { } }
        var history = new List<object>();
        foreach (var item in drawing.GetHistoryDrawings() ?? new IEAPDrawingIteratorEntity[0])
        {
            var row = new Dictionary<string, object>
            {
                { "type", item.GetType().FullName }
            };
            foreach (var prop in item.GetType().GetProperties())
            {
                try
                {
                    object value = prop.GetValue(item, null);
                    row[prop.Name] = value == null ? null : value.ToString();
                }
                catch { }
            }
            history.Add(row);
        }
        var result = new Dictionary<string, object>
        {
            { "drawing_id", drawing.ObjectID },
            { "iterator_no", drawing.IteratorNo },
            { "history", history }
        };
        return Ok(result);
    }

    // 改零件：图号 / 名称（高层属性 + 低层 SetValue 兜底）
    static Dictionary<string, object> CmdSetPart(Dictionary<string, object> a)
    {
        if (_svc == null || !_svc.HasLogin) return Err("not logged in");
        int id = Convert.ToInt32(a["object_id"]);
        string identity = a.ContainsKey("identity") ? Convert.ToString(a["identity"]) : null;
        string name = a.ContainsKey("name") ? Convert.ToString(a["name"]) : null;
        IEAPPartEntity pt = _svc.GetPart(id);
        if (pt == null) return Err("part not found: " + id);
        var res = new Dictionary<string, object>();
        if (!string.IsNullOrEmpty(name))
        {
            try { pt.Name = name; res["name"] = name; }
            catch (Exception ex) { res["name_err"] = ex.Message; }
        }
        if (!string.IsNullOrEmpty(identity))
        {
            try
            {
                var prop = pt.GetType().GetProperty("IdentityNo");
                if (prop != null && prop.CanWrite)
                {
                    prop.SetValue(pt, identity, null);
                    res["identity_high"] = identity;
                }
                else
                {
                    res["identity_high"] = "not writable";
                }
            }
            catch (Exception ex) { res["identity_high_err"] = ex.Message; }
        }
        try { pt.Update(); res["updated"] = true; }
        catch (Exception ex) { res["update_err"] = ex.Message; }
        if (!string.IsNullOrEmpty(identity))
        {
            try
            {
                var engine = CAXA.A5.EAP.CommonLibrary.EAPLibEngine.Instance;
                var session = engine != null ? engine.CurSession : null;
                var store = session != null ? session.ObjectStore : null;
                var obj = store != null
                    ? store.RetrieveObject((short)1019, id)
                      as CAXA.A5.EAP.CommonLibrary.Session.ObjectStore.ICaxObjectBase
                    : null;
                if (obj != null)
                {
                    obj.SetValue("IdentityNo", identity);
                    obj.Update();
                    res["identity_low"] = identity;
                }
            }
            catch (Exception ex) { res["identity_low_err"] = ex.Message; }
        }
        var after = _svc.GetPart(id);
        if (after != null)
        {
            res["identity_now"] = after.IdentityNo;
            res["name_now"] = after.Name;
        }
        return Ok(res);
    }

    // 删除图纸（文档）：_svc.GetDrawing(class, id).Delete()
    static Dictionary<string, object> CmdDeleteDrawing(Dictionary<string, object> a)
    {
        if (_svc == null || !_svc.HasLogin) return Err("not logged in");
        int id = Convert.ToInt32(a["object_id"]);
        short cls = a.ContainsKey("class_id") ? Convert.ToInt16(a["class_id"]) : (short)1002;
        try
        {
            IEAPDrawingEntity dr = _svc.GetDrawing(cls, id);
            if (dr == null) return Err("drawing not found: " + id);
            var res = new Dictionary<string, object>();
            try { res["name"] = dr.Name; } catch { }
            try { res["iterator_no"] = dr.IteratorNo; } catch { }
            try { res["exists_before"] = dr.Exists(); } catch { }
            _deleteDialogAutoConfirm = true;
            try { dr.Delete(); }
            finally { _deleteDialogAutoConfirm = false; }
            try
            {
                var after = _svc.GetDrawing(cls, id);
                res["get_after"] = after != null;
                if (after != null)
                {
                    try { res["exists_after"] = after.Exists(); } catch { }
                }
                res["deleted"] = after == null;
            }
            catch (Exception ex2)
            {
                res["after_err"] = ex2.Message;
                res["deleted"] = true;
            }
            return Ok(res);
        }
        catch (Exception ex)
        {
            return Err("delete failed: " + ex.Message);
        }
    }

    // 改图纸（文档）的名称 / 图号：低层对象属性 + Update
    static Dictionary<string, object> CmdSetDrawing(Dictionary<string, object> a)
    {
        if (_svc == null || !_svc.HasLogin) return Err("not logged in");
        int id = Convert.ToInt32(a["object_id"]);
        short cls = a.ContainsKey("class_id") ? Convert.ToInt16(a["class_id"]) : (short)1002;
        string name = a.ContainsKey("name") ? Convert.ToString(a["name"]) : null;
        string drawNo = a.ContainsKey("draw_no") ? Convert.ToString(a["draw_no"]) : null;
        bool updated = false;
        try
        {
            var engine = CAXA.A5.EAP.CommonLibrary.EAPLibEngine.Instance;
            var session = engine != null ? engine.CurSession : null;
            if (session == null) return Err("session unavailable");
            var store = session.ObjectStore;
            var obj = store.RetrieveObject(cls, id)
                      as CAXA.A5.EAP.CommonLibrary.Session.ObjectStore.ICaxObjectBase;
            if (obj == null) return Err("drawing object not found: " + id);
            var res = new Dictionary<string, object>();
            if (!string.IsNullOrEmpty(name))
            {
                obj.SetValue("name", name);
                res["name"] = name;
            }
            if (!string.IsNullOrEmpty(drawNo))
            {
                try { obj.SetValue("DrawNo", drawNo); res["draw_no"] = drawNo; }
                catch (Exception ex) { res["draw_no_err"] = ex.Message; }
            }
            obj.Update();
            updated = true;
            res["class"] = obj.ClassName;
            res["updated"] = true;
            var after = _svc.GetDrawing(cls, id);
            if (after != null)
            {
                try { after.Retrieve(); } catch { }
                try { res["name_after"] = after.Name ?? ""; } catch { }
                try { res["draw_no_after"] = after.DrawNo ?? ""; } catch { }
            }
            if (!string.IsNullOrEmpty(name) &&
                !string.Equals(
                    Convert.ToString(res.ContainsKey("name_after") ? res["name_after"] : "").Trim(),
                    name.Trim(),
                    StringComparison.OrdinalIgnoreCase))
            {
                res["ok"] = false;
                res["partial"] = true;
                res["uncertain"] = true;
                res["stage"] = "set_drawing:verify";
                res["error"] = "set drawing name readback mismatch";
                return res;
            }
            return Ok(res);
        }
        catch (Exception ex)
        {
            if (updated)
            {
                return WriteError(
                    "set drawing failed after update: " + ex.Message,
                    "set_drawing:after_update",
                    new Dictionary<string, object> { { "drawing", id } },
                    id,
                    ex.ToString());
            }
            return Err("set drawing error: " + ex.Message);
        }
    }

    static Dictionary<string, object> CmdNewRelease(Dictionary<string, object> a)
    {
        if (_svc == null || !_svc.HasLogin) return Err("not logged in");
        int id = Convert.ToInt32(a["drawing_id"]);
        IEAPDrawingEntity dr = FindDrawingById(id);
        if (dr == null) return Err("drawing not found");
        bool ok = dr.NewRelease();
        return ok ? Ok() : Err("NewRelease returned false");
    }

    static Dictionary<string, object> CmdRelease(Dictionary<string, object> a)
    {
        if (_svc == null || !_svc.HasLogin) return Err("not logged in");
        int id = Convert.ToInt32(a["drawing_id"]);
        short cls = a.ContainsKey("class_id") ? Convert.ToInt16(a["class_id"]) : (short)1002;
        IEAPDrawingEntity dr = _svc.GetDrawing(cls, id);
        if (dr == null) dr = FindDrawingById(id);
        if (dr == null) return Err("drawing not found: " + id);
        var result = new Dictionary<string, object>();
        try { result["object_id"] = dr.ObjectID; } catch { }
        try { result["name"] = dr.Name; } catch { }
        try { result["iterator_no"] = dr.IteratorNo; } catch { }
        try { result["state_before"] = dr.StateExt; } catch { }
        bool ok = dr.Release();
        result["released"] = ok;
        try { dr.Retrieve(); } catch { }
        try { result["iterator_no_after"] = dr.IteratorNo; } catch { }
        try { result["state_after"] = dr.StateExt; } catch { }
        return ok ? Ok(result) : Err("Release returned false");
    }

    // Read-only workflow recovery evidence.  The UI supplies only the visible
    // process instance id; this command reads state and linked document ids.
    static Dictionary<string, object> CmdWorkflowInfo(Dictionary<string, object> a)
    {
        if (_svc == null || !_svc.HasLogin) return Err("not logged in");
        int processId = Convert.ToInt32(a["process_instance_id"]);
        if (processId <= 0) return Err("process_instance_id must be positive");
        var engine = CAXA.A5.EAP.CommonLibrary.EAPLibEngine.Instance;
        var session = engine != null ? engine.CurSession : null;
        if (session == null) return Err("session unavailable");
        try
        {
            var processObject = session.ObjectStore.RetrieveObject((short)2466, processId)
                as CAXA.A5.EAP.CommonLibrary.Session.ObjectStore.ICaxObject;
            if (processObject == null) return Err("workflow not found: " + processId);
            var result = new Dictionary<string, object>
            {
                { "process_instance_id", processId }
            };
            try { result["name"] = processObject.GetValueAsString("name") ?? ""; }
            catch { result["name"] = ""; }
            try { result["process_state"] = processObject.GetValueAsString("state") ?? ""; }
            catch { result["process_state"] = ""; }
            try { result["start_time"] = processObject.GetValueAsString("start_time") ?? ""; }
            catch { result["start_time"] = ""; }
            var linkedDocumentIds = new List<int>();
            var related = processObject.RetrieveDirectChildren("WFInstanceWithDocument")
                as System.Collections.IEnumerable;
            if (related != null)
            {
                foreach (object raw in related)
                {
                    var document = raw as CAXA.A5.EAP.CommonLibrary.Session.ObjectStore.ICaxObjectBase;
                    if (document != null) linkedDocumentIds.Add(document.ObjectId);
                }
            }
            result["linked_document_ids"] = linkedDocumentIds;
            result["document_count"] = linkedDocumentIds.Count;
            return Ok(result);
        }
        catch (Exception ex)
        {
            return Err("workflow_info error: " + ex.Message);
        }
    }

    static Dictionary<string, object> CmdStartWorkflow(Dictionary<string, object> a)
    {
        if (_svc == null || !_svc.HasLogin) return Err("not logged in");
        if (!a.ContainsKey("drawing_ids") || a["drawing_ids"] == null)
            return Err("drawing_ids is required");

        var drawingIds = new List<int>();
        var drawingClassIds = new List<int>();
        var values = a["drawing_ids"] as System.Collections.IEnumerable;
        if (values != null)
        {
            foreach (object value in values)
                drawingIds.Add(Convert.ToInt32(value));
        }
        if (a.ContainsKey("document_class_ids") &&
            a["document_class_ids"] is System.Collections.IEnumerable)
        {
            foreach (object value in (System.Collections.IEnumerable)a["document_class_ids"])
                drawingClassIds.Add(Convert.ToInt32(value));
        }
        if (drawingIds.Count == 0) return Err("drawing_ids is empty");
        var uniqueDrawingIds = new List<int>();
        var seenDrawingIds = new HashSet<int>();
        var classIdByDocumentId = new Dictionary<int, int>();
        for (int index = 0; index < drawingIds.Count; index++)
        {
            int drawingId = drawingIds[index];
            int classId = index < drawingClassIds.Count
                ? drawingClassIds[index]
                : 1002;
            if (seenDrawingIds.Add(drawingId))
            {
                uniqueDrawingIds.Add(drawingId);
                classIdByDocumentId[drawingId] = classId;
            }
        }

        uint templateId = a.ContainsKey("template_id")
            ? Convert.ToUInt32(a["template_id"]) : 1u;
        uint templateInstanceId = a.ContainsKey("template_instance_id")
            ? Convert.ToUInt32(a["template_instance_id"]) : 31u;
        string processDefId = a.ContainsKey("process_def_id")
            ? Convert.ToString(a["process_def_id"]) : "2";
        string activityDefId = a.ContainsKey("activity_def_id")
            ? Convert.ToString(a["activity_def_id"]) : "4";
        uint performerId = a.ContainsKey("performer_id")
            ? Convert.ToUInt32(a["performer_id"]) : 66u;
        string processName = a.ContainsKey("process_name")
            ? Convert.ToString(a["process_name"]) : "";
        string processDescription = a.ContainsKey("process_description")
            ? Convert.ToString(a["process_description"]) : "";
        string processNotify = a.ContainsKey("process_notify")
            ? Convert.ToString(a["process_notify"]) : "";
        bool execute = a.ContainsKey("execute") && Convert.ToBoolean(a["execute"]);

        var drawings = new List<Dictionary<string, object>>();
        foreach (int drawingId in uniqueDrawingIds)
        {
            int classId = classIdByDocumentId[drawingId];
            IEAPDrawingEntity drawing = _svc.GetDrawing((short)classId, drawingId);
            if (drawing == null)
            {
                drawing = FindDrawingById(drawingId);
                if (drawing != null && drawing.ClassID > 0)
                {
                    classId = drawing.ClassID;
                    classIdByDocumentId[drawingId] = classId;
                }
            }
            if (drawing == null)
                return Err("document not found: class=" + classId + ", id=" + drawingId);
            var item = new Dictionary<string, object>
            {
                { "object_id", drawing.ObjectID },
                { "class_id", classId }
            };
            try { item["name"] = drawing.Name; } catch { }
            try { item["state"] = drawing.StateExt; } catch { }
            try { item["iterator_no"] = drawing.IteratorNo; } catch { }
            drawings.Add(item);
        }

        var result = new Dictionary<string, object>
        {
            { "dry_run", !execute },
            { "template_object_id", templateId },
            { "template_instance_id", templateInstanceId },
            { "process_def_id", processDefId },
            { "activity_def_id", activityDefId },
            { "performer_id", performerId },
            { "document_link_class_id", 3305 },
            { "document_ids", uniqueDrawingIds },
            { "document_class_ids",
                uniqueDrawingIds.Select(id => classIdByDocumentId[id]).ToList() },
            { "drawings", drawings }
        };
        if (!execute) return Ok(result);

        if (!a.ContainsKey("server_ip") || !a.ContainsKey("server_port") || !a.ContainsKey("user_id"))
            return Err("server_ip, server_port, user_id are required when execute=true");

        Interop.EAPLib.CxDalWfConnectionClass connection = null;
        Interop.EAPLib.CxDalWfProcessClass process = null;
        uint connectionId = 0;
        uint processId = 0;
        string stage = "connect";
        // 流程 create 成功后的任何失败都必须带上已建流程 ID 与阶段，
        // 供上层保存为“待核实”，不能按普通失败重放。
        Func<string, Dictionary<string, object>> fail = msg =>
        {
            var resp = Err(msg);
            resp["stage"] = stage;
            resp["partial"] = processId != 0;
            if (processId != 0) resp["created_process_instance_id"] = processId;
            resp["process_instance_id"] = processId;
            resp["result"] = result;
            return resp;
        };
        try
        {
            var serverInfo = new Interop.EAPLib.CxServerInfoClass
            {
                server_ip = Convert.ToString(a["server_ip"]),
                server_port = Convert.ToUInt32(a["server_port"]),
                server_name = "Workflow"
            };
            connection = new Interop.EAPLib.CxDalWfConnectionClass();
            connection.server_type = (int)Interop.EAPLib.PLMSERVERTYPE.PLM_SERVERTYPE_WORKFLOWSERVER;
            connection.server_info = serverInfo;
            stage = "connect";
            connectionId = connection.connect(Convert.ToUInt32(a["user_id"]));
            connection.connection_id = connectionId;
            if (connectionId == 0) return fail("workflow connect returned 0");

            stage = "create";
            process = new Interop.EAPLib.CxDalWfProcessClass();
            process.server_type = (int)Interop.EAPLib.PLMSERVERTYPE.PLM_SERVERTYPE_WORKFLOWSERVER;
            process.server_info = serverInfo;
            process.connection_id = connectionId;
            processId = process.create(
                templateId,
                templateInstanceId,
                processDefId,
                processName,
                processDescription,
                processNotify);
            result["workflow_connection_id"] = connectionId;
            result["process_instance_id"] = processId;
            result["stage"] = stage;
            if (processId == 0) return fail("workflow create returned 0");

            stage = "retrieve_process";
            var engine = CAXA.A5.EAP.CommonLibrary.EAPLibEngine.Instance;
            var session = engine != null ? engine.CurSession : null;
            if (session == null) return fail("session unavailable");
            var store = session.ObjectStore;
            var processObject = store.RetrieveObject((short)2466, (int)processId)
                as CAXA.A5.EAP.CommonLibrary.Session.ObjectStore.ICaxObject;
            if (processObject == null) return fail("created workflow object not retrievable: " + processId);

            stage = "link_documents";
            var linkIds = new List<int>();
            result["document_link_ids"] = linkIds;
            foreach (int drawingId in uniqueDrawingIds)
            {
                int classId = classIdByDocumentId[drawingId];
                result["failed_drawing_id"] = drawingId;
                result["failed_document_class_id"] = classId;
                var drawingObject = store.RetrieveObject((short)classId, drawingId)
                    as CAXA.A5.EAP.CommonLibrary.Session.ObjectStore.ICaxObject;
                if (drawingObject == null)
                {
                    return fail(
                        "document object not retrievable: class=" + classId +
                        ", id=" + drawingId);
                }
                var link = store.NewOneLevelLink(3305, processObject, drawingObject, null);
                if (link == null)
                    return fail("document link creation returned null: drawing_id=" + drawingId);
                if (!link.Insert())
                    return fail("document link insert returned false: drawing_id=" + drawingId);
                try { linkIds.Add(link.ObjectId); } catch { }
            }
            result.Remove("failed_drawing_id");
            result.Remove("failed_document_class_id");

            stage = "designate_performer";
            process.designate_dynamic_performer(
                processId, processDefId, activityDefId, 1,
                performerId.ToString());
            stage = "start";
            process.start(processId);

            // A successful start call is not enough evidence: the process may
            // still be OPEN/NOT_STARTED, and document links may have been lost.
            // Read back the live WFProcessInst state and linked documents.
            stage = "verify_process";
            string processState = "";
            string processStartTime = "";
            var linkedDocumentIds = new List<int>();
            var expectedDocuments = new HashSet<int>(uniqueDrawingIds);
            string verifyError = "";
            bool verified = false;
            for (int attempt = 0; attempt < 10; attempt++)
            {
                if (attempt > 0) System.Threading.Thread.Sleep(200);
                linkedDocumentIds.Clear();
                try
                {
                    var verifiedObject = store.RetrieveObject((short)2466, (int)processId)
                        as CAXA.A5.EAP.CommonLibrary.Session.ObjectStore.ICaxObject;
                    if (verifiedObject == null)
                    {
                        verifyError = "created workflow object disappeared";
                        continue;
                    }
                    try { processState = verifiedObject.GetValueAsString("state") ?? ""; }
                    catch (Exception ex) { verifyError = "state read failed: " + ex.Message; }
                    try { processStartTime = verifiedObject.GetValueAsString("start_time") ?? ""; }
                    catch { processStartTime = ""; }
                    var related = verifiedObject.RetrieveDirectChildren("WFInstanceWithDocument")
                        as System.Collections.IEnumerable;
                    if (related != null)
                    {
                        foreach (object raw in related)
                        {
                            var doc = raw as CAXA.A5.EAP.CommonLibrary.Session.ObjectStore.ICaxObjectBase;
                            if (doc != null) linkedDocumentIds.Add(doc.ObjectId);
                        }
                    }
                    var actualDocuments = new HashSet<int>(linkedDocumentIds);
                    if (processState == "2" &&
                        actualDocuments.SetEquals(expectedDocuments))
                    {
                        verified = true;
                        verifyError = "";
                        break;
                    }
                    verifyError = "state=" + processState
                        + ", linked=" + linkedDocumentIds.Count
                        + "/" + uniqueDrawingIds.Count;
                }
                catch (Exception ex)
                {
                    verifyError = ex.Message;
                }
            }
            result["process_state"] = processState;
            result["process_start_time"] = processStartTime;
            result["linked_document_ids"] = linkedDocumentIds;
            result["state_verified"] = verified;
            result["documents_verified"] = verified;
            if (!verified)
            {
                return fail("流程启动后回读未通过（" + verifyError + "）");
            }
            result["started"] = true;
            result["stage"] = "started";
            return Ok(result);
        }
        catch (Exception ex)
        {
            var errResp = Err("start_workflow 失败: " + ex.Message);
            errResp["detail"] = ex.ToString();
            errResp["stage"] = stage;
            errResp["partial"] = processId != 0;
            if (processId != 0) errResp["created_process_instance_id"] = processId;
            errResp["process_instance_id"] = processId;
            errResp["result"] = result;
            return errResp;
        }
        finally
        {
            if (connection != null && connectionId != 0)
            {
                try { connection.disconnect(connectionId); } catch { }
            }
        }
    }

    static Dictionary<string, object> CmdLinkPart(Dictionary<string, object> a)
    {
        int parentId = 0;
        int childId = 0;
        try
        {
            parentId = Convert.ToInt32(a["parent_id"]);
            childId = Convert.ToInt32(a["child_id"]);
            return CmdLinkPartCore(a);
        }
        catch (Exception ex)
        {
            return WriteError(
                "link_part failed: " + ex.Message,
                "link_part:after_write",
                new Dictionary<string, object>
                {
                    { "parent", parentId },
                    { "child", childId }
                },
                0,
                ex.ToString());
        }
    }

    static IEAPPart2PartEntity FindPart2PartChild(
        IEAPPartEntity parent,
        int childId)
    {
        parent.Refresh();
        int parentId = parent.ObjectID;
        bool incomplete = false;
        foreach (var link in parent.Children(null) ?? new IEAPPart2PartEntity[0])
        {
            int? linkedChildId = ReadPart2PartChildId(link, parentId);
            if (!linkedChildId.HasValue)
            {
                incomplete = true;
                continue;
            }
            if (linkedChildId.Value == childId) return link;
        }
        if (incomplete) throw new InvalidOperationException("unreadable Part2Part endpoint");
        return null;
    }

    static bool SetMemberValue(object target, string memberName, object value)
    {
        if (target == null || string.IsNullOrEmpty(memberName)) return false;
        var type = target.GetType();
        var prop = type.GetProperty(memberName);
        if (prop != null && prop.CanWrite)
        {
            object coerced = value;
            if (value != null && prop.PropertyType.IsEnum && value is string)
                coerced = Enum.Parse(prop.PropertyType, (string)value);
            else if (value != null && prop.PropertyType != typeof(object) && !prop.PropertyType.IsInstanceOfType(value))
                coerced = Convert.ChangeType(value, prop.PropertyType);
            prop.SetValue(target, coerced, null);
            return true;
        }
        var field = type.GetField(memberName);
        if (field != null)
        {
            object coerced = value;
            if (value != null && field.FieldType.IsEnum && value is string)
                coerced = Enum.Parse(field.FieldType, (string)value);
            else if (value != null && field.FieldType != typeof(object) && !field.FieldType.IsInstanceOfType(value))
                coerced = Convert.ChangeType(value, field.FieldType);
            field.SetValue(target, coerced);
            return true;
        }
        return false;
    }

    static object GetMemberValue(object target, string memberName)
    {
        if (target == null || string.IsNullOrEmpty(memberName)) return null;
        var type = target.GetType();
        var prop = type.GetProperty(memberName);
        if (prop != null) return prop.GetValue(target, null);
        var field = type.GetField(memberName);
        if (field != null) return field.GetValue(target);
        return null;
    }

    static bool TryFindPart2PartLinkByChildQuery(
        int parentId,
        IEAPPartEntity child,
        out short linkClassId,
        out int linkId,
        out bool linkReference,
        out bool found)
    {
        linkClassId = 1037;
        linkId = 0;
        linkReference = false;
        found = false;
        if (child == null || parentId <= 0) return false;
        int childId = child.ObjectID;
        if (childId <= 0) return false;

        string childIdentity = "";
        try
        {
            child.Refresh();
            childIdentity = Convert.ToString(GetMemberValue(child, "IdentityNo")) ?? "";
        }
        catch
        {
            return false;
        }
        if (string.IsNullOrEmpty(childIdentity)) return false;

        System.Collections.IEnumerable values = null;
        try
        {
            var engine = CAXA.A5.EAP.CommonLibrary.EAPLibEngine.Instance;
            var session = engine != null ? engine.CurSession : null;
            object store = session != null ? GetMemberValue(session, "ObjectStore") : null;
            if (store == null) return false;

            var newQueryMethod = store.GetType().GetMethod("NewQuery");
            var newWhereMethod = store.GetType().GetMethod("NewQueryWhere");
            if (newQueryMethod == null || newWhereMethod == null) return false;

            object query = newQueryMethod.Invoke(store, null);
            object condition = query != null ? GetMemberValue(query, "QueryCondition") : null;
            object where = newWhereMethod.Invoke(store, null);
            if (query == null || condition == null || where == null) return false;

            if (!SetMemberValue(condition, "QueriedClassID", (short)1037)) return false;
            if (!SetMemberValue(where, "QueryRoleType", "QueryRoleB")) return false;
            if (!SetMemberValue(where, "ClassName", "Part")) return false;
            if (!SetMemberValue(where, "PropertyName", "IdentityNo")) return false;
            if (!SetMemberValue(where, "OperatorType", "OP_Equal")) return false;
            if (!SetMemberValue(where, "OperatorValue", childIdentity)) return false;

            object rawWhere = GetMemberValue(where, "RawQueryWhere");
            if (rawWhere != null)
            {
                SetMemberValue(rawWhere, "queried_class_role_name", "ParentAssemblyPart");
                SetMemberValue(rawWhere, "class_name", "Part");
                SetMemberValue(rawWhere, "role_name", "SubAssemblyPart");
                SetMemberValue(rawWhere, "property_name", "IdentityNo");
            }

            var addWhereMethod = condition.GetType().GetMethod("AddWhere");
            var runMethod = query.GetType().GetMethod("Run");
            if (addWhereMethod == null || runMethod == null) return false;
            addWhereMethod.Invoke(condition, new object[] { where });
            object ranObj = runMethod.Invoke(query, null);
            if (ranObj == null || !Convert.ToBoolean(ranObj)) return false;

            object queryResult = GetMemberValue(query, "QueryResult");
            if (queryResult == null) return false;
            var getAllMethod = queryResult.GetType().GetMethod("GetAllObjectBases");
            if (getAllMethod == null) return false;
            values = getAllMethod.Invoke(queryResult, null) as System.Collections.IEnumerable;
        }
        catch
        {
            return false;
        }

        if (values == null) return false;

        bool incomplete = false;
        foreach (object raw in values)
        {
            var link = raw as CAXA.A5.EAP.CommonLibrary.Session.ObjectStore.ICaxLinkObject;
            if (link == null || link.RoleAObject == null || link.RoleBObject == null)
            {
                incomplete = true;
                continue;
            }
            int roleAId = link.RoleAObject.ObjectId;
            int roleBId = link.RoleBObject.ObjectId;
            if (roleAId <= 0 || roleBId <= 0)
            {
                incomplete = true;
                continue;
            }
            if (roleAId == parentId && roleBId == childId)
            {
                short clsId = 1037;
                try
                {
                    object rlc = GetMemberValue(link, "RefLinkClass");
                    object cidObj = GetMemberValue(rlc, "ClassId");
                    if (cidObj != null)
                    {
                        short cval = Convert.ToInt16(cidObj);
                        if (cval > 0) clsId = cval;
                    }
                }
                catch { }

                string refText = null;
                try
                {
                    var gv = link.GetType().GetMethod("GetValueAsString", new[] { typeof(string) });
                    if (gv != null)
                    {
                        refText = Convert.ToString(gv.Invoke(link, new object[] { "reference" }));
                        if (string.IsNullOrEmpty(refText))
                            refText = Convert.ToString(gv.Invoke(link, new object[] { "Reference" }));
                    }
                    else
                    {
                        object refObj = GetMemberValue(link, "Reference");
                        if (refObj != null) refText = Convert.ToString(refObj);
                    }
                }
                catch
                {
                    return false;
                }
                if (string.IsNullOrEmpty(refText)) return false;
                string rt = refText.Trim().ToLowerInvariant();
                bool parsedRef;
                if (rt == "true" || rt == "1" || rt == "yes") parsedRef = true;
                else if (rt == "false" || rt == "0" || rt == "no") parsedRef = false;
                else return false;

                linkClassId = clsId;
                linkId = link.ObjectId;
                linkReference = parsedRef;
                found = true;
                return true;
            }
        }
        if (incomplete) throw new InvalidOperationException("unreadable Part2Part endpoint");
        found = false;
        return true;
    }

    static int? ReadPart2PartChildId(IEAPPart2PartEntity link, int parentId)
    {
        if (link == null) return null;
        try
        {
            IEAPPartEntity child = link.RefSubPart;
            if (child != null && child.ObjectID > 0) return child.ObjectID;
        }
        catch { }

        // Some CAXA 2011 clients cannot expose RefSubPart on an existing
        // relation. Read the exact relation's endpoints via the object store.
        try
        {
            var engine = CAXA.A5.EAP.CommonLibrary.EAPLibEngine.Instance;
            var session = engine != null ? engine.CurSession : null;
            if (session == null) return null;
            var rawLink = session.ObjectStore.RetrieveObject(link.ClassID, link.ObjectID)
                as CAXA.A5.EAP.CommonLibrary.Session.ObjectStore.ICaxLinkObject;
            if (rawLink == null) return null;
            var roleA = rawLink.RoleAObject;
            var roleB = rawLink.RoleBObject;
            if (roleA != null && roleA.ObjectId == parentId &&
                roleB != null && roleB.ObjectId > 0)
            {
                return roleB.ObjectId;
            }
        }
        catch { }
        return null;
    }

    static Dictionary<string, object> CmdFindPartRelation(Dictionary<string, object> a)
    {
        if (_svc == null || !_svc.HasLogin) return Err("not logged in");
        int parentId = 0;
        int childId = 0;
        try
        {
            parentId = Convert.ToInt32(a["parent_id"]);
            childId = Convert.ToInt32(a["child_id"]);
        }
        catch (Exception ex)
        {
            return Err("invalid part relation ids: " + ex.Message);
        }
        if (parentId <= 0 || childId <= 0)
            return Err("parent_id and child_id must be positive");
        IEAPPartEntity parent = _svc.GetPart(parentId);
        IEAPPartEntity child = _svc.GetPart(childId);
        if (parent == null || child == null) return Err("part not found");

        short linkClassId = 1037;
        int linkId = 0;
        bool linkReference = false;
        bool found = false;
        string source = "child_query";
        try
        {
            if (!TryFindPart2PartLinkByChildQuery(
                    parentId, child, out linkClassId, out linkId,
                    out linkReference, out found))
            {
                source = "parent_fallback";
                IEAPPart2PartEntity link = FindPart2PartChild(parent, childId);
                if (link != null)
                {
                    found = true;
                    linkClassId = link.ClassID;
                    linkId = link.ObjectID;
                    linkReference = link.Reference;
                }
            }
        }
        catch (Exception ex)
        {
            return Err("part relation readback failed: " + ex.Message);
        }
        return Ok(new Dictionary<string, object>
        {
            { "contract", "part_relation_v1" },
            { "parent_id", parentId },
            { "child_id", childId },
            { "exists", found },
            { "reference", found ? (object)linkReference : null },
            { "link_id", found ? linkId : 0 },
            { "link_class_id", found ? linkClassId : 0 },
            { "source", source },
            { "complete", true },
            { "warnings", new List<object>() },
            { "errors", new List<object>() }
        });
    }

    static Dictionary<string, object> CmdLinkPartCore(Dictionary<string, object> a)
    {
        if (_svc == null || !_svc.HasLogin) return Err("not logged in");
        int parentId = Convert.ToInt32(a["parent_id"]);
        int childId = Convert.ToInt32(a["child_id"]);
        bool reference = a.ContainsKey("reference") && Convert.ToBoolean(a["reference"]);
        bool productLink = a.ContainsKey("product_link") && Convert.ToBoolean(a["product_link"]);
        int quantity = a.ContainsKey("quantity") ? Convert.ToInt32(a["quantity"]) : 1;
        if (productLink)
        {
            IEAPProductEntity prod = _svc.GetProduct(parentId);
            IEAPPartEntity part = _svc.GetPart(childId);
            if (prod == null || part == null) return Err("product/part not found");
            IEAPPrd2PartEntity cond = _svc.NewPrd2Part();
            try { cond.Reference = reference; } catch { }
            IEAPPrd2PartEntity link = prod.LinkRelatedPart(part, cond);
            if (link != null)
            {
                return Ok(new Dictionary<string, object> { { "link", "product_part" }, { "link_id", link.ObjectID } });
            }
            // 高层失败：改用低层 NewOneLevelLink 建产品-零件链接
            try
            {
                var engine = CAXA.A5.EAP.CommonLibrary.EAPLibEngine.Instance;
                var session = engine != null ? engine.CurSession : null;
                if (session == null) return Err("LinkRelatedPart returned null（会话不可用）");
                short linkClassId = 0;
                try
                {
                    var lc = session.MetaInfo.GetLinkClass(1012, 1019);
                    var lb = lc as CAXA.A5.EAP.CommonLibrary.MetaInfo.ICaxClassBase;
                    if (lb != null) linkClassId = lb.ClassId;
                }
                catch { }
                if (linkClassId == 0)
                {
                    foreach (var p in GetAllProductsList())
                    {
                        try
                        {
                            var links = p.RelatedRootParts((IEAPPrd2PartEntity)null);
                            if (links != null && links.Length > 0)
                            {
                                linkClassId = links[0].ClassID;
                                break;
                            }
                        }
                        catch { }
                    }
                }
                if (linkClassId == 0) return Err("LinkRelatedPart returned null（无法确定产品-零件链接类）");
                var store = session.ObjectStore;
                var prodObj = store.RetrieveObject(1012, parentId)
                               as CAXA.A5.EAP.CommonLibrary.Session.ObjectStore.ICaxObject;
                var partObj = store.RetrieveObject(1019, childId)
                              as CAXA.A5.EAP.CommonLibrary.Session.ObjectStore.ICaxObject;
                if (prodObj == null || partObj == null) return Err("LinkRelatedPart returned null（对象不可用）");
                var newLink = store.NewOneLevelLink(linkClassId, prodObj, partObj, null);
                if (!newLink.Insert())
                {
                    return WriteError(
                        "product-part link insert returned false",
                        "link_part:product_low",
                        new Dictionary<string, object>
                        {
                            { "product", parentId },
                            { "part", childId }
                        },
                        childId);
                }
                return Ok(new Dictionary<string, object> { { "link", "product_part_low" }, { "link_class", linkClassId } });
            }
            catch (Exception ex)
            {
                return WriteError(
                    "LinkRelatedPart returned null（低层也失败：" +
                    ex.Message + "）",
                    "link_part:product_low",
                    new Dictionary<string, object>
                    {
                        { "product", parentId },
                        { "part", childId }
                    },
                    childId,
                    ex.ToString());
            }
        }
        IEAPPartEntity parent = _svc.GetPart(parentId);
        IEAPPartEntity child = _svc.GetPart(childId);
        if (parent == null || child == null) return Err("part not found");
        short existingLinkClassId = 1037;
        int existingLinkId = 0;
        bool existingReference = false;
        bool existingFound = false;
        if (TryFindPart2PartLinkByChildQuery(
                parentId, child, out existingLinkClassId, out existingLinkId,
                out existingReference, out existingFound))
        {
            if (existingFound)
            {
                return Ok(new Dictionary<string, object>
                {
                    { "link", "part_part_existing" },
                    { "link_class_id", existingLinkClassId },
                    { "link_id", existingLinkId },
                    { "reference", existingReference },
                    { "existing", true }
                });
            }
        }
        else
        {
            IEAPPart2PartEntity existingPartLink =
                FindPart2PartChild(parent, childId);
            if (existingPartLink != null)
            {
                return Ok(new Dictionary<string, object>
                {
                    { "link", "part_part_existing" },
                    { "link_class_id", existingPartLink.ClassID },
                    { "link_id", existingPartLink.ObjectID },
                    { "reference", existingPartLink.Reference },
                    { "existing", true }
                });
            }
        }
        // A borrow relation may legitimately exist for the same child under
        // several parents.  Use the object-store link insert directly so the
        // high-level LinkSubPart implementation cannot reuse or move the
        // relation that was previously attached to another parent.
        if (!reference)
        {
            IEAPPart2PartEntity cond2 = null;
            try { cond2 = _svc.NewPart2Part(); } catch { }
            if (cond2 != null)
            {
                try { cond2.Reference = false; } catch { }
                try { cond2.AssemblyQuantity = quantity; } catch { }
                string highError = null;
                try
                {
                    IEAPPart2PartEntity link2 = parent.LinkSubPart(child, cond2);
                    if (link2 != null)
                    {
                        return Ok(new Dictionary<string, object>
                        {
                            { "link", "part_part" },
                            { "link_class_id", link2.ClassID },
                            { "link_id", link2.ObjectID },
                            { "reference", link2.Reference }
                        });
                    }
                }
                catch (Exception ex)
                {
                    highError = ex.Message;
                }

                // A null return or an exception can follow a completed write.
                // Verify via O(1) child-side query first, falling back to
                // FindPart2PartChild if unavailable; throw on unreadable endpoints.
                short recLinkClassId = 1037;
                int recLinkId = 0;
                bool recReference = false;
                bool recFound = false;
                if (TryFindPart2PartLinkByChildQuery(
                        parentId, child, out recLinkClassId, out recLinkId,
                        out recReference, out recFound))
                {
                    if (recFound)
                    {
                        return Ok(new Dictionary<string, object>
                        {
                            { "link", highError == null ? "part_part_after_null" : "part_part_after_exception" },
                            { "link_class_id", recLinkClassId },
                            { "link_id", recLinkId },
                            { "reference", recReference },
                            { "recovered_after_exception", highError != null },
                            { "high_error", highError ?? "" }
                        });
                    }
                }
                else
                {
                    IEAPPart2PartEntity recoveredLink = FindPart2PartChild(parent, childId);
                    if (recoveredLink != null)
                    {
                        return Ok(new Dictionary<string, object>
                        {
                            { "link", highError == null ? "part_part_after_null" : "part_part_after_exception" },
                            { "link_class_id", recoveredLink.ClassID },
                            { "link_id", recoveredLink.ObjectID },
                            { "reference", recoveredLink.Reference },
                            { "recovered_after_exception", highError != null },
                            { "high_error", highError ?? "" }
                        });
                    }
                }
            }
        }
        // 低层建链：归属失败时后备，借用则始终直接插入独立关系。
        try
        {
            var engine = CAXA.A5.EAP.CommonLibrary.EAPLibEngine.Instance;
            var session = engine != null ? engine.CurSession : null;
            if (session == null) return Err("part link: 会话不可用");
            var store = session.ObjectStore;
            var parentObj = store.RetrieveObject((short)1019, parentId)
                            as CAXA.A5.EAP.CommonLibrary.Session.ObjectStore.ICaxObject;
            var childObj = store.RetrieveObject((short)1019, childId)
                           as CAXA.A5.EAP.CommonLibrary.Session.ObjectStore.ICaxObject;
            if (parentObj == null || childObj == null) return Err("part link: 对象不可用");
            var newLink = store.NewOneLevelLink(1037, parentObj, childObj, null);
            try { newLink.SetValue("Reference", reference); }
            catch (Exception ex)
            {
                // Borrowing must never fall through to the default ownership value.
                if (reference) return Err("cannot set borrow Reference=True: " + ex.Message);
            }
            try { newLink.SetValue("AssemblyQuantity", quantity); } catch { }
            bool inserted = newLink.Insert();
            if (!inserted) return Err("part link insert returned false");
            return Ok(new Dictionary<string, object>
            {
                { "link", "part_part_low" },
                { "link_class_id", (short)1037 },
                { "link_id", newLink.ObjectId },
                { "reference", reference },
                { "quantity", quantity }
            });
        }
        catch (Exception ex)
        {
            return WriteError(
                "part link 低层失败：" + ex.Message,
                "link_part:part_low",
                new Dictionary<string, object>
                {
                    { "parent", parentId },
                    { "child", childId }
                },
                0,
                ex.ToString());
        }
    }

    // CAXA's document import path is an interactive STA COM path.  A plain
    // console entry point defaults to MTA and can make AttachFile return null
    // before the import dialog is created.
    [System.STAThread]
    static int Main(string[] args)
    {
        try
        {
            StartDialogAutoConfirmer();
            Console.OutputEncoding = new UTF8Encoding(false);
            Console.InputEncoding = new UTF8Encoding(false);
            string line;
            try
            {
                while ((line = Console.ReadLine()) != null)
                {
                    if (string.IsNullOrWhiteSpace(line)) continue;
                    Dictionary<string, object> resp;
                    try
                    {
                        var req = _json.Deserialize<Dictionary<string, object>>(line);
                        if (req == null || !req.ContainsKey("cmd") || req["cmd"] == null)
                        {
                            resp = Err("invalid request: missing cmd");
                        }
                        else
                        {
                            string cmd = Convert.ToString(req["cmd"]);
                            switch (cmd)
                            {
                                case "login": resp = CmdLogin(req); break;
                                case "ensure_plm_com_registered":
                                    resp = CmdEnsurePlmComRegistered(); break;
                                case "logout": resp = CmdLogout(); break;
                                case "dump_tree": resp = CmdDumpTree(req); break;
                                case "find": resp = CmdFind(req); break;
                                case "list_products": resp = CmdListProducts(req); break;
                                case "products_in_folder":
                                    resp = CmdProductsInFolder(req); break;
                                case "product_root_parts":
                                    resp = CmdProductRootParts(req); break;
                                case "product_root_parts_sql":
                                    resp = CmdProductRootPartsSql(req); break;
                                case "dump_product": resp = CmdDumpProduct(req); break;
                                case "dump_product_by_id":
                                    resp = CmdDumpProductById(req); break;
                                case "find_product": resp = CmdFindProduct(req); break;
                                case "find_product_folder": resp = CmdFindProductFolder(req); break;
                                case "find_product_in_folder":
                                    resp = CmdFindProductInFolder(req); break;
                                case "ensure_product_folder":
                                    resp = CmdEnsureProductFolder(req); break;
                                case "link_product_to_folder":
                                    resp = CmdLinkProductToFolder(req); break;
                                case "unlink_product_from_folder":
                                    resp = CmdUnlinkProductFromFolder(req); break;
                                case "unlink_product_part":
                                    resp = CmdUnlinkProductPart(req); break;
                                case "unlink_part_relation":
                                    resp = CmdUnlinkPartRelation(req); break;
                                case "product_root_part": resp = CmdProductRootPart(req); break;
                                case "find_part": resp = CmdFindPart(req); break;
                                case "find_part_in_product": resp = CmdFindPartInProduct(req); break;
                                case "find_part_relation": resp = CmdFindPartRelation(req); break;
                                case "query_parts": resp = CmdQueryParts(req); break;
                                case "search_parts_sql":
                                    resp = CmdSearchPartsSql(req); break;
                                case "query_product": resp = CmdQueryProduct(req); break;
                                case "find_product_by_part":
                                    resp = CmdFindProductByPart(req); break;
                                case "find_products_by_part":
                                    resp = CmdFindProductsByPart(req); break;
                                case "product_folder_index":
                                    resp = CmdProductFolderIndex(req); break;
                                case "product_folder_paths":
                                    resp = CmdProductFolderPaths(req); break;
                                case "query_objects": resp = CmdQueryObjects(req); break;
                                case "query_links": resp = CmdQueryLinks(req); break;
                                case "wf_dal_probe": resp = CmdWorkflowDalProbe(req); break;
                                case "wf_connection_probe": resp = CmdWorkflowConnectionProbe(req); break;
                                case "related_objects": resp = CmdRelatedObjects(req); break;
                                case "query_part_navigation":
                                    resp = CmdQueryPartNavigation(req); break;
                                case "query_part_documents":
                                    resp = CmdQueryPartDocuments(req); break;
                                case "borrow_process_document":
                                    resp = CmdBorrowProcessDocument(req); break;
                                case "download_document_version":
                                    resp = CmdDownloadDocumentVersion(req); break;
                                case "drawing_workflows":
                                    resp = CmdDrawingWorkflows(req); break;
                                case "class_info": resp = CmdClassInfo(req); break;
                                case "class_attributes":
                                    resp = CmdClassAttributes(req); break;
                                case "part_basic_by_id":
                                    resp = CmdPartBasicById(req); break;
                                case "part_info": resp = CmdPartInfo(req); break;
                                case "part_children": resp = CmdPartChildren(req); break;
                                case "part_children_sql":
                                    resp = CmdPartChildrenSql(req); break;
                                case "part_parents_sql":
                                    resp = CmdPartParentsSql(req); break;
                                case "part_children_page":
                                    resp = CmdPartChildrenPage(req); break;
                                case "create_part": resp = CmdCreatePart(req); break;
                                case "ensure_part_material_code":
                                    resp = CmdEnsurePartMaterialCode(req); break;
                                case "create_product": resp = CmdCreateProduct(req); break;
                                case "reference": resp = CmdReference(req); break;
                                case "upload": resp = CmdUpload(req); break;
                                case "new_release": resp = CmdNewRelease(req); break;
                                case "release_drawing": resp = CmdRelease(req); break;
                                case "workflow_info": resp = CmdWorkflowInfo(req); break;
                                case "start_workflow": resp = CmdStartWorkflow(req); break;
                                case "link_part": resp = CmdLinkPart(req); break;
                                case "part_drawings": resp = CmdPartDrawings(req); break;
                                case "drawing_history": resp = CmdDrawingHistory(req); break;
                                case "set_drawing": resp = CmdSetDrawing(req); break;
                                case "set_part": resp = CmdSetPart(req); break;
                                case "delete_drawing": resp = CmdDeleteDrawing(req); break;
                                case "dump_windows": resp = CmdDumpWindows(req); break;
                                case "set_auto_confirm": resp = CmdSetAutoConfirm(req); break;
                                default: resp = Err("unknown cmd: " + cmd); break;
                            }
                        }
                    }
                    catch (Exception ex)
                    {
                        resp = Err(ex.Message);
                    }
                    string outJson;
                    try
                    {
                        outJson = _json.Serialize(resp);
                    }
                    catch (Exception serEx)
                    {
                        outJson = _json.Serialize(Err("response serialization failed: " + serEx.Message));
                    }
                    Console.WriteLine(outJson);
                    Console.Out.Flush();
                }
            }
            finally
            {
                try { ClearPartChildrenCursors(); } catch { }
                try { CloseDesignTreeDatabase(); } catch { }
                try { if (_svc != null && _svc.HasLogin) _svc.Logout(); } catch { }
            }
        }
        catch (Exception ex)
        {
            Console.WriteLine(_json.Serialize(Err(ex.ToString())));
            return 1;
        }
        return 0;
    }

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
