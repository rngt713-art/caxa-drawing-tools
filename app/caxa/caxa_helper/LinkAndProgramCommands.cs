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
                                    resp = CmdEnsurePlmComRegistered(req); break;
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
                                case "ensure_part_name":
                                    resp = CmdEnsurePartName(req); break;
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
}
