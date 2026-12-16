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
}
