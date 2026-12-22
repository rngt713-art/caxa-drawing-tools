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

    static Dictionary<string, object> CmdEnsurePartName(Dictionary<string, object> a)
    {
        if (_svc == null || !_svc.HasLogin) return Err("not logged in");
        int partId = Convert.ToInt32(a["part_id"]);
        string requested = (
            a.ContainsKey("name")
                ? Convert.ToString(a["name"])
                : ""
        ) ?? "";
        requested = requested.Trim();
        if (string.IsNullOrWhiteSpace(requested))
            return Err("part name is required");

        IEAPPartEntity part = _svc.GetPart(partId);
        if (part == null) return Err("part not found: " + partId);
        string before = ((part.Name ?? "")).Trim();
        if (!string.IsNullOrWhiteSpace(before))
        {
            return Ok(new Dictionary<string, object>
            {
                { "part_id", partId },
                { "name", before },
                { "requested_name", requested },
                { "changed", false },
                {
                    "preserved_existing",
                    !string.Equals(before, requested, StringComparison.Ordinal)
                }
            });
        }

        try
        {
            part.Name = requested;
            part.Update();
        }
        catch (Exception ex)
        {
            return WriteError(
                "part name update failed: " + ex.Message,
                "ensure_part_name:after_update",
                new Dictionary<string, object> { { "part", partId } },
                partId,
                ex.ToString());
        }

        string verified = "";
        try
        {
            IEAPPartEntity after = _svc.GetPart(partId);
            verified = ((after != null ? after.Name : null) ?? "").Trim();
        }
        catch (Exception ex)
        {
            return WriteError(
                "part name readback failed: " + ex.Message,
                "ensure_part_name:after_update",
                new Dictionary<string, object> { { "part", partId } },
                partId,
                ex.ToString());
        }
        if (!string.Equals(verified, requested, StringComparison.Ordinal))
        {
            return WriteError(
                "part name could not be verified: " + verified,
                "ensure_part_name:verify",
                new Dictionary<string, object> { { "part", partId } },
                partId);
        }
        return Ok(new Dictionary<string, object>
        {
            { "part_id", partId },
            { "name", verified },
            { "requested_name", requested },
            { "changed", true },
            { "preserved_existing", false }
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
}
