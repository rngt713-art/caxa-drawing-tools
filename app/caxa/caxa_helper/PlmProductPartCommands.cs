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
    static readonly Guid PlmComProductStructureClsid =
        new Guid("F7950E30-7112-4D20-8610-2196CBDE2511");

    static string NormalizePathText(string path)
    {
        if (string.IsNullOrWhiteSpace(path))
            return "";
        try
        {
            string cleaned = path.Trim().Trim('"');
            if (string.IsNullOrWhiteSpace(cleaned))
                return "";
            return Path.GetFullPath(cleaned).TrimEnd('\\', '/');
        }
        catch
        {
            return "";
        }
    }

    static void AddUniqueString(
        List<string> values,
        HashSet<string> seen,
        string value)
    {
        if (string.IsNullOrWhiteSpace(value))
            return;
        string trimmed = value.Trim();
        if (seen.Add(trimmed))
            values.Add(trimmed);
    }

    static bool IsX86PeFile(string path)
    {
        try
        {
            if (string.IsNullOrWhiteSpace(path) || !File.Exists(path))
                return false;
            using (var stream = new FileStream(
                path,
                FileMode.Open,
                FileAccess.Read,
                FileShare.ReadWrite))
            using (var reader = new BinaryReader(stream))
            {
                if (stream.Length < 0x40 || reader.ReadUInt16() != 0x5A4D)
                    return false;
                stream.Position = 0x3C;
                int peOffset = reader.ReadInt32();
                if (peOffset <= 0 || peOffset + 6 > stream.Length)
                    return false;
                stream.Position = peOffset;
                if (reader.ReadUInt32() != 0x00004550)
                    return false;
                return reader.ReadUInt16() == 0x014C;
            }
        }
        catch
        {
            return false;
        }
    }

    static List<string> GetCaxaRegistryInstallLocations()
    {
        var locations = new List<string>();
        var seen = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        RegistryHive[] hives = new[]
        {
            RegistryHive.LocalMachine,
            RegistryHive.CurrentUser
        };
        RegistryView[] views = new[]
        {
            RegistryView.Registry32,
            RegistryView.Registry64
        };
        foreach (RegistryHive hive in hives)
        {
            foreach (RegistryView view in views)
            {
                try
                {
                    using (var baseKey = RegistryKey.OpenBaseKey(hive, view))
                    using (var uninstall = baseKey.OpenSubKey(
                        @"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"))
                    {
                        if (uninstall == null)
                            continue;
                        foreach (string subName in uninstall.GetSubKeyNames())
                        {
                            try
                            {
                                using (var sub = uninstall.OpenSubKey(subName))
                                {
                                    if (sub == null)
                                        continue;
                                    string display = Convert.ToString(
                                        sub.GetValue("DisplayName")) ?? "";
                                    string publisher = Convert.ToString(
                                        sub.GetValue("Publisher")) ?? "";
                                    string location = Convert.ToString(
                                        sub.GetValue("InstallLocation")) ?? "";
                                    bool isCaxa =
                                        display.IndexOf(
                                            "CAXA",
                                            StringComparison.OrdinalIgnoreCase) >= 0 ||
                                        publisher.IndexOf(
                                            "CAXA",
                                            StringComparison.OrdinalIgnoreCase) >= 0 ||
                                        location.IndexOf(
                                            "CAXA",
                                            StringComparison.OrdinalIgnoreCase) >= 0;
                                    if (!isCaxa)
                                        continue;
                                    string normalized = NormalizePathText(location);
                                    if (!string.IsNullOrWhiteSpace(normalized))
                                        AddUniqueString(locations, seen, normalized);
                                }
                            }
                            catch
                            {
                            }
                        }
                    }
                }
                catch
                {
                }
            }
        }
        return locations;
    }

    static void AddPlmComApiCandidates(
        List<string> candidates,
        HashSet<string> seen,
        string root)
    {
        string normalized = NormalizePathText(root);
        if (string.IsNullOrWhiteSpace(normalized))
            return;
        AddUniqueString(
            candidates,
            seen,
            Path.Combine(normalized, "PlmComApi.dll"));
        AddUniqueString(
            candidates,
            seen,
            Path.Combine(
                normalized,
                "template",
                "script",
                "PlmComApi.dll"));
        AddUniqueString(
            candidates,
            seen,
            Path.Combine(
                normalized,
                "1.0",
                "template",
                "script",
                "PlmComApi.dll"));
        try
        {
            if (!Directory.Exists(normalized))
                return;
            foreach (string child in Directory.GetDirectories(normalized))
            {
                AddUniqueString(
                    candidates,
                    seen,
                    Path.Combine(
                        child,
                        "template",
                        "script",
                        "PlmComApi.dll"));
            }
        }
        catch
        {
        }
    }

    static void AddExistingDirectory(
        List<string> directories,
        HashSet<string> seen,
        string path)
    {
        string normalized = NormalizePathText(path);
        if (string.IsNullOrWhiteSpace(normalized) ||
            !Directory.Exists(normalized))
            return;
        AddUniqueString(directories, seen, normalized);
    }

    static string FindPlmComApiDll()
    {
        var registryCandidates = new List<string>();
        var registrySeen = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        RegistryHive[] hives = new[]
        {
            RegistryHive.LocalMachine,
            RegistryHive.CurrentUser
        };
        RegistryView[] views = new[]
        {
            RegistryView.Registry32,
            RegistryView.Registry64
        };
        foreach (RegistryHive hive in hives)
        {
            foreach (RegistryView view in views)
            {
                try
                {
                    using (var baseKey = RegistryKey.OpenBaseKey(hive, view))
                    using (var key = baseKey.OpenSubKey(
                        @"SOFTWARE\Classes\CLSID\{" +
                        PlmComProductStructureClsid.ToString("D") +
                        @"}\InprocServer32"))
                    {
                        if (key == null)
                            continue;
                        string registered = Convert.ToString(key.GetValue(null));
                        string normalized = NormalizePathText(registered);
                        if (!string.IsNullOrWhiteSpace(normalized))
                            AddUniqueString(
                                registryCandidates,
                                registrySeen,
                                normalized);
                    }
                }
                catch
                {
                }
            }
        }
        foreach (string candidate in registryCandidates)
        {
            if (IsX86PeFile(candidate))
                return candidate;
        }

        var candidates = new List<string>();
        var seen = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        string[] commonRoots = new[]
        {
            Environment.GetEnvironmentVariable("CommonProgramFiles(x86)"),
            Environment.GetEnvironmentVariable("CommonProgramFiles"),
            @"C:\Program Files (x86)\Common Files",
            @"D:\Program Files (x86)\Common Files",
            @"E:\Program Files (x86)\Common Files",
            @"C:\Program Files\Common Files",
            @"D:\Program Files\Common Files",
            @"E:\Program Files\Common Files"
        };
        foreach (string commonRoot in commonRoots)
        {
            if (string.IsNullOrWhiteSpace(commonRoot))
                continue;
            AddPlmComApiCandidates(
                candidates,
                seen,
                Path.Combine(commonRoot, "CAXA Shared", "CAXA EAP"));
        }
        foreach (string installLocation in GetCaxaRegistryInstallLocations())
            AddPlmComApiCandidates(candidates, seen, installLocation);

        foreach (string candidate in candidates)
        {
            if (IsX86PeFile(candidate))
                return candidate;
        }
        return "";
    }

    static List<string> GetCaxaDependencyDirectories(string dllPath)
    {
        var directories = new List<string>();
        var seen = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        try
        {
            if (!string.IsNullOrWhiteSpace(dllPath) && File.Exists(dllPath))
            {
                string scriptDir = Path.GetDirectoryName(Path.GetFullPath(dllPath));
                if (!string.IsNullOrWhiteSpace(scriptDir))
                {
                    AddExistingDirectory(directories, seen, scriptDir);
                    var templateDir = Directory.GetParent(scriptDir);
                    var eap10Dir = templateDir != null
                        ? Directory.GetParent(templateDir.FullName)
                        : null;
                    if (eap10Dir != null)
                        AddExistingDirectory(
                            directories,
                            seen,
                            Path.Combine(eap10Dir.FullName, "bin"));
                }
            }

            foreach (string installLocation in GetCaxaRegistryInstallLocations())
            {
                string leaf = Path.GetFileName(installLocation);
                if (string.Equals(
                    leaf,
                    "CAXA EAP",
                    StringComparison.OrdinalIgnoreCase))
                {
                    try
                    {
                        if (Directory.Exists(installLocation))
                        {
                            foreach (string versionDir in Directory.GetDirectories(
                                installLocation))
                            {
                                AddExistingDirectory(
                                    directories,
                                    seen,
                                    Path.Combine(versionDir, "bin"));
                                AddExistingDirectory(
                                    directories,
                                    seen,
                                    Path.Combine(
                                        versionDir,
                                        "template",
                                        "script"));
                            }
                        }
                    }
                    catch
                    {
                    }
                    AddExistingDirectory(
                        directories,
                        seen,
                        Path.Combine(installLocation, "1.0", "bin"));
                    AddExistingDirectory(
                        directories,
                        seen,
                        Path.Combine(
                            installLocation,
                            "1.0",
                            "template",
                            "script"));
                }
                else if (
                    string.Equals(
                        leaf,
                        "CAXABOM",
                        StringComparison.OrdinalIgnoreCase) ||
                    string.Equals(
                        leaf,
                        "CAXAEDM",
                        StringComparison.OrdinalIgnoreCase))
                {
                    AddExistingDirectory(
                        directories,
                        seen,
                        Path.Combine(installLocation, "bin"));
                }
            }

            string programFilesX86 =
                Environment.GetEnvironmentVariable("ProgramFiles(x86)");
            if (!string.IsNullOrWhiteSpace(programFilesX86))
            {
                string caxaPlm = Path.Combine(
                    programFilesX86, "CAXA", "CAXA PLM", "2011");
                AddExistingDirectory(
                    directories,
                    seen,
                    Path.Combine(caxaPlm, "CAXABOM", "bin"));
                AddExistingDirectory(
                    directories,
                    seen,
                    Path.Combine(caxaPlm, "CAXAEDM", "bin"));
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
            {
                string key = item.Trim().Trim('"').TrimEnd('\\', '/');
                if (!string.IsNullOrWhiteSpace(key))
                    currentKeys.Add(key);
            }

            var prefix = new List<string>();
            foreach (string directory in directories)
            {
                if (string.IsNullOrWhiteSpace(directory) ||
                    !Directory.Exists(directory))
                    continue;
                string full = Path.GetFullPath(directory).TrimEnd('\\', '/');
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

    static bool TryActivateExistingPlmCom(out string error)
    {
        error = "";
        object instance = null;
        try
        {
            Type type = Type.GetTypeFromCLSID(
                PlmComProductStructureClsid,
                true);
            instance = Activator.CreateInstance(type);
            if (instance == null)
            {
                error = "COM activation returned null";
                return false;
            }
            return true;
        }
        catch (Exception ex)
        {
            Exception baseError = ex.GetBaseException() ?? ex;
            error = baseError.GetType().Name + ": " + baseError.Message;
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

    static Dictionary<string, object> RegisterPlmCom(bool force)
    {
        string dllPath = FindPlmComApiDll();
        EnsureCaxaDependencyPath(dllPath);
        var status = new Dictionary<string, object>
        {
            { "registered", false },
            { "dll", dllPath ?? "" },
            { "error", "" },
            { "exit_code", null },
            { "elevated", false },
            { "forced", force },
            { "registration_attempted", false },
            { "existing_registration_verified", false },
            { "post_registration_verified", false },
            { "activation_verified", false }
        };
        string activationError = "";
        if (!force && TryActivateExistingPlmCom(out activationError))
        {
            status["registered"] = true;
            status["existing_registration_verified"] = true;
            status["activation_verified"] = true;
            return status;
        }
        if (!string.IsNullOrWhiteSpace(activationError))
            status["existing_activation_error"] = activationError;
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
        catch (System.ComponentModel.Win32Exception ex)
        {
            if (ex.NativeErrorCode == 1223)
            {
                status["uac_cancelled"] = true;
                status["error"] = "UAC registration was cancelled";
            }
            else
            {
                status["error"] =
                    "elevation or registration failed: " + ex.Message;
            }
            return status;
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

        EnsureCaxaDependencyPath(dllPath);
        string verifyError = "";
        if (!TryActivateExistingPlmCom(out verifyError))
        {
            status["error"] =
                "COM activation verification failed after registration: " +
                verifyError;
            return status;
        }
        status["registered"] = true;
        status["activation_verified"] = true;
        status["post_registration_verified"] = true;
        return status;
    }

    static Dictionary<string, object> CmdEnsurePlmComRegistered(
        Dictionary<string, object> a)
    {
        bool force = false;
        try
        {
            if (a != null && a.ContainsKey("force") && a["force"] != null)
                force = Convert.ToBoolean(a["force"]);
        }
        catch
        {
        }
        var status = RegisterPlmCom(force);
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
}
