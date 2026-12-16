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
}
