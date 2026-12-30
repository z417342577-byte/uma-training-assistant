using System;
using System.Collections;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.IO.Compression;
using System.Net;
using System.Security.Cryptography;
using System.Text;
using System.Threading;
using System.Web.Script.Serialization;

namespace UmaAssistant.Bootstrap
{
    internal sealed class LaunchSpec
    {
        public string Executable;
        public List<string> Arguments = new List<string>();
    }

    internal sealed class ComponentSpec
    {
        public string Id;
        public string Version;
        public string Url;
        public string Sha256;
        public long Size;
        public List<string> SelftestFiles = new List<string>();
        public LaunchSpec Launch;
    }

    internal sealed class ReleaseManifest
    {
        public int Schema;
        public string AppVersion;
        public List<ComponentSpec> Components = new List<ComponentSpec>();
        public Uri SourceUri;
    }

    internal static class Program
    {
        private const string DefaultManifestUrl = "https://github.com/z417342577-byte/uma-training-assistant/releases/download/v0.1.1/release-manifest.json";

        private static int Main(string[] args)
        {
            try
            {
                Console.OutputEncoding = new UTF8Encoding(false);
                Dictionary<string, string> options = ParseOptions(args);
                string manifestSource = GetOption(options, "--manifest", FindDefaultManifestSource());
                string installRoot = GetOption(options, "--install-root", GetDefaultInstallRoot());
                bool checkOnly = options.ContainsKey("--check-only");
                bool noLaunch = options.ContainsKey("--no-launch");

                Console.WriteLine("正在读取发布清单：" + manifestSource);
                ReleaseManifest manifest = LoadManifest(manifestSource);
                Installer installer = new Installer(installRoot);
                ComponentSpec active = null;
                foreach (ComponentSpec component in manifest.Components)
                {
                    Console.WriteLine("正在准备 " + component.Id + " " + component.Version);
                    active = installer.Install(component, manifest.SourceUri);
                }
                if (active == null)
                {
                    throw new InvalidOperationException("发布清单没有可安装组件");
                }
                Console.WriteLine("运行环境 " + active.Version + " 已就绪");
                if (!checkOnly && !noLaunch)
                {
                    installer.Launch(manifest, active);
                }
                return 0;
            }
            catch (Exception ex)
            {
                Console.Error.WriteLine("安装失败：" + ex.Message);
                return 1;
            }
        }

        private static Dictionary<string, string> ParseOptions(string[] args)
        {
            Dictionary<string, string> result = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
            for (int index = 0; index < args.Length; index++)
            {
                string key = args[index];
                if (!key.StartsWith("--", StringComparison.Ordinal))
                {
                    continue;
                }
                if (index + 1 < args.Length && !args[index + 1].StartsWith("--", StringComparison.Ordinal))
                {
                    result[key] = args[++index];
                }
                else
                {
                    result[key] = "true";
                }
            }
            return result;
        }

        private static string GetOption(Dictionary<string, string> options, string key, string fallback)
        {
            string value;
            return options.TryGetValue(key, out value) && !String.IsNullOrWhiteSpace(value) ? value : fallback;
        }

        private static string FindDefaultManifestSource()
        {
            string local = Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "release-manifest.json");
            return File.Exists(local) ? local : DefaultManifestUrl;
        }

        private static string GetDefaultInstallRoot()
        {
            string local = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
            return Path.Combine(local, "Programs", "UmaTrainingAssistant");
        }

        private static string ReadText(Uri uri)
        {
            if (uri.IsFile)
            {
                return File.ReadAllText(uri.LocalPath, Encoding.UTF8);
            }
            using (WebClient client = new WebClient())
            {
                client.Encoding = Encoding.UTF8;
                client.Headers["User-Agent"] = "UmaTrainingAssistantBootstrap/0.1";
                return client.DownloadString(uri);
            }
        }

        private static ReleaseManifest LoadManifest(string source)
        {
            Uri sourceUri = new Uri(Path.GetFullPath(source));
            JavaScriptSerializer serializer = new JavaScriptSerializer();
            Dictionary<string, object> root = serializer.Deserialize<Dictionary<string, object>>(ReadText(sourceUri));
            object schemaObject;
            if (!root.TryGetValue("schema", out schemaObject) || Convert.ToInt32(schemaObject) != 1)
            {
                throw new InvalidOperationException("不支持的发布清单 schema");
            }
            ReleaseManifest manifest = new ReleaseManifest();
            manifest.Schema = 1;
            manifest.SourceUri = sourceUri;
            object appVersion;
            manifest.AppVersion = root.TryGetValue("app_version", out appVersion) ? Convert.ToString(appVersion) : "";
            object[] components = ToObjectArray(root["components"]);
            foreach (object item in components)
            {
                Dictionary<string, object> entry = (Dictionary<string, object>)item;
                ComponentSpec component = new ComponentSpec();
                component.Id = Convert.ToString(entry["id"]);
                component.Version = Convert.ToString(entry["version"]);
                component.Url = Convert.ToString(entry["url"]);
                component.Sha256 = Convert.ToString(entry["sha256"]).ToLowerInvariant();
                component.Size = Convert.ToInt64(entry["size"]);
                object selftestObject;
                if (entry.TryGetValue("selftest_files", out selftestObject))
                {
                    object[] files = ToObjectArray(selftestObject);
                    foreach (object file in files)
                    {
                        component.SelftestFiles.Add(Convert.ToString(file));
                    }
                }
                object launchObject;
                if (entry.TryGetValue("launch", out launchObject) && launchObject is Dictionary<string, object>)
                {
                    Dictionary<string, object> launchEntry = (Dictionary<string, object>)launchObject;
                    component.Launch = new LaunchSpec();
                    component.Launch.Executable = Convert.ToString(launchEntry["executable"]);
                    object argumentsObject;
                    if (launchEntry.TryGetValue("arguments", out argumentsObject))
                    {
                        foreach (object argument in ToObjectArray(argumentsObject))
                        {
                            component.Launch.Arguments.Add(Convert.ToString(argument));
                        }
                    }
                }
                manifest.Components.Add(component);
            }
            if (manifest.Components.Count == 0)
            {
                throw new InvalidOperationException("发布清单没有可安装组件");
            }
            return manifest;
        }

        private static object[] ToObjectArray(object value)
        {
            if (value is object[]) return (object[])value;
            ArrayList list = value as ArrayList;
            if (list != null) return list.ToArray();
            throw new InvalidOperationException("发布清单字段必须为数组");
        }
    }

    internal sealed class Installer
    {
        public readonly string InstallRoot;
        public readonly string RuntimeRoot;
        public readonly string CacheRoot;

        public Installer(string installRoot)
        {
            InstallRoot = Path.GetFullPath(installRoot);
            RuntimeRoot = Path.Combine(InstallRoot, "runtime");
            CacheRoot = Path.Combine(InstallRoot, "cache", "components");
            Directory.CreateDirectory(RuntimeRoot);
            Directory.CreateDirectory(CacheRoot);
        }

        public ComponentSpec Install(ComponentSpec component, Uri manifestUri)
        {
            string currentJson = Path.Combine(RuntimeRoot, "current.json");
            string currentVersion = ReadCurrentVersion(currentJson);
            string finalDirectory = Path.Combine(RuntimeRoot, component.Version);
            if (String.Equals(currentVersion, component.Version, StringComparison.Ordinal) && SelfTest(finalDirectory, component))
            {
                Console.WriteLine("复用已安装运行环境 " + component.Version);
                return component;
            }

            Uri componentUri = ResolveComponentUri(manifestUri, component.Url);
            string archive = Download(componentUri, component);
            string staging = Path.Combine(RuntimeRoot, "staging-" + component.Id + "-" + component.Version + "-" + Process.GetCurrentProcess().Id);
            if (Directory.Exists(staging))
            {
                Directory.Delete(staging, true);
            }
            Directory.CreateDirectory(staging);
            Console.WriteLine("正在解压 " + component.Version);
            ExtractZipSafely(archive, staging);
            if (!SelfTest(staging, component))
            {
                throw new InvalidOperationException("解压后的运行环境自检失败");
            }

            string pending = Path.Combine(RuntimeRoot, "upgrade.pending.json");
            File.WriteAllText(pending, "{\"version\":\"" + JsonEscape(component.Version) + "\",\"staging\":\"" + JsonEscape(Path.GetFileName(staging)) + "\"}", new UTF8Encoding(false));
            try
            {
                if (Directory.Exists(finalDirectory))
                {
                    EnsureRuntimeNotInUse(finalDirectory);
                    Directory.Delete(finalDirectory, true);
                }
                Console.WriteLine("正在切换运行环境 " + component.Version);
                Directory.Move(staging, finalDirectory);
                if (!SelfTest(finalDirectory, component))
                {
                    throw new InvalidOperationException("新运行环境自检失败");
                }
                string current = "{\"version\":\"" + JsonEscape(component.Version) + "\",\"directory\":\"" + JsonEscape(component.Version) + "\",\"activated_at\":\"" + DateTime.UtcNow.ToString("o") + "\"}";
                string temporary = currentJson + ".tmp";
                File.WriteAllText(temporary, current, new UTF8Encoding(false));
                if (File.Exists(currentJson))
                {
                    File.Delete(currentJson);
                }
                File.Move(temporary, currentJson);
                File.Delete(pending);
            }
            catch
            {
                if (File.Exists(pending))
                {
                    File.Delete(pending);
                }
                if (Directory.Exists(finalDirectory) && !String.Equals(currentVersion, component.Version, StringComparison.Ordinal))
                {
                    string failed = Path.Combine(RuntimeRoot, "failed-" + component.Version);
                    if (Directory.Exists(failed))
                    {
                        Directory.Delete(failed, true);
                    }
                    try { Directory.Move(finalDirectory, failed); } catch { }
                }
                throw;
            }
            return component;
        }

        private static void EnsureRuntimeNotInUse(string directory)
        {
            string prefix = Path.GetFullPath(directory).TrimEnd(Path.DirectorySeparatorChar) + Path.DirectorySeparatorChar;
            string owner = null;
            foreach (Process process in Process.GetProcesses())
            {
                try
                {
                    string path = process.MainModule.FileName;
                    if (!String.IsNullOrEmpty(path) && path.StartsWith(prefix, StringComparison.OrdinalIgnoreCase))
                    {
                        owner = process.ProcessName + " (" + process.Id + ")";
                    }
                }
                catch
                {
                    // Protected system processes are not owned by this application.
                }
                finally
                {
                    process.Dispose();
                }
            }
            if (owner != null)
            {
                throw new InvalidOperationException("运行环境仍被进程占用：" + owner);
            }
        }

        private static Uri ResolveComponentUri(Uri manifestUri, string componentUrl)
        {
            Uri absolute;
            if (Uri.TryCreate(componentUrl, UriKind.Absolute, out absolute))
            {
                return absolute;
            }
            return new Uri(manifestUri, componentUrl);
        }

        private static string ReadCurrentVersion(string path)
        {
            if (!File.Exists(path)) return null;
            try
            {
                string text = File.ReadAllText(path, Encoding.UTF8);
                int index = text.IndexOf("\"version\"", StringComparison.Ordinal);
                if (index < 0) return null;
                int colon = text.IndexOf(':', index);
                int firstQuote = text.IndexOf('"', colon + 1);
                int secondQuote = text.IndexOf('"', firstQuote + 1);
                return firstQuote >= 0 && secondQuote > firstQuote ? text.Substring(firstQuote + 1, secondQuote - firstQuote - 1) : null;
            }
            catch
            {
                return null;
            }
        }

        private string Download(Uri uri, ComponentSpec component)
        {
            string archive = Path.Combine(CacheRoot, component.Id + "-" + component.Version + "-" + component.Sha256.Substring(0, 12) + ".zip");
            if (File.Exists(archive) && Verify(archive, component))
            {
                Console.WriteLine("使用已校验缓存 " + component.Id + " " + component.Version);
                return archive;
            }
            string part = archive + ".part";
            for (int attempt = 1; attempt <= 3; attempt++)
            {
                try
                {
                    if (uri.IsFile)
                    {
                        File.Copy(uri.LocalPath, part, true);
                    }
                    else
                    {
                        DownloadHttp(uri, part, component.Size);
                    }
                    if (!Verify(part, component))
                    {
                        throw new InvalidOperationException("组件大小或 SHA-256 校验失败");
                    }
                    if (File.Exists(archive)) File.Delete(archive);
                    File.Move(part, archive);
                    Console.WriteLine("已下载并校验 " + component.Id + " " + component.Version);
                    return archive;
                }
                catch
                {
                    if (attempt == 3) throw;
                    Thread.Sleep(attempt * 1000);
                }
            }
            throw new InvalidOperationException("组件下载失败");
        }

        private static void DownloadHttp(Uri uri, string part, long expectedSize)
        {
            long existing = File.Exists(part) ? new FileInfo(part).Length : 0;
            if (existing > expectedSize) existing = 0;
            HttpWebRequest request = (HttpWebRequest)WebRequest.Create(uri);
            request.UserAgent = "UmaTrainingAssistantBootstrap/0.1";
            request.Timeout = 30000;
            if (existing > 0 && existing < expectedSize)
            {
                request.AddRange(existing);
            }
            using (HttpWebResponse response = (HttpWebResponse)request.GetResponse())
            {
                bool append = existing > 0 && response.StatusCode == HttpStatusCode.PartialContent;
                using (Stream input = response.GetResponseStream())
                using (FileStream output = new FileStream(part, append ? FileMode.Append : FileMode.Create, FileAccess.Write, FileShare.None))
                {
                    byte[] buffer = new byte[262144];
                    int read;
                    while ((read = input.Read(buffer, 0, buffer.Length)) > 0)
                    {
                        output.Write(buffer, 0, read);
                    }
                }
            }
        }

        private static bool Verify(string path, ComponentSpec component)
        {
            if (!File.Exists(path) || new FileInfo(path).Length != component.Size) return false;
            using (FileStream stream = File.OpenRead(path))
            using (SHA256 sha = SHA256.Create())
            {
                byte[] hash = sha.ComputeHash(stream);
                StringBuilder builder = new StringBuilder(hash.Length * 2);
                foreach (byte item in hash) builder.Append(item.ToString("x2"));
                return String.Equals(builder.ToString(), component.Sha256, StringComparison.OrdinalIgnoreCase);
            }
        }

        private static void ExtractZipSafely(string archive, string destination)
        {
            string root = Path.GetFullPath(destination).TrimEnd(Path.DirectorySeparatorChar) + Path.DirectorySeparatorChar;
            using (ZipArchive package = ZipFile.OpenRead(archive))
            {
                foreach (ZipArchiveEntry entry in package.Entries)
                {
                    string target = Path.GetFullPath(Path.Combine(destination, entry.FullName));
                    if (!target.StartsWith(root, StringComparison.OrdinalIgnoreCase))
                    {
                        throw new InvalidOperationException("压缩包包含非法路径：" + entry.FullName);
                    }
                    if (entry.FullName.EndsWith("/", StringComparison.Ordinal))
                    {
                        Directory.CreateDirectory(target);
                        continue;
                    }
                    Directory.CreateDirectory(Path.GetDirectoryName(target));
                    using (Stream source = entry.Open())
                    using (FileStream output = File.Create(target))
                    {
                        source.CopyTo(output);
                    }
                }
            }
        }

        private static bool SelfTest(string directory, ComponentSpec component)
        {
            foreach (string relative in component.SelftestFiles)
            {
                if (!File.Exists(Path.Combine(directory, relative.Replace('/', Path.DirectorySeparatorChar)))) return false;
            }
            return true;
        }

        public void Launch(ReleaseManifest manifest, ComponentSpec active)
        {
            if (active.Launch == null || String.IsNullOrWhiteSpace(active.Launch.Executable))
            {
                throw new InvalidOperationException("发布清单缺少启动配置");
            }
            string versionRoot = Path.Combine(RuntimeRoot, active.Version);
            string executable = Path.Combine(versionRoot, active.Launch.Executable.Replace('/', Path.DirectorySeparatorChar));
            if (!File.Exists(executable))
            {
                throw new InvalidOperationException("程序入口不存在：" + executable);
            }
            ProcessStartInfo start = new ProcessStartInfo();
            start.FileName = executable;
            start.WorkingDirectory = versionRoot;
            start.UseShellExecute = false;
            start.Arguments = JoinArguments(active.Launch.Arguments);
            start.EnvironmentVariables["PYTHONPATH"] = Path.Combine(versionRoot, "app");
            start.EnvironmentVariables["UMA_ASSISTANT_APP_ROOT"] = InstallRoot;
            start.EnvironmentVariables["UMA_ASSISTANT_DATA_DIR"] = Path.Combine(InstallRoot, "data");
            Process.Start(start);
        }

        private static string JoinArguments(List<string> arguments)
        {
            StringBuilder builder = new StringBuilder();
            foreach (string argument in arguments)
            {
                if (builder.Length > 0) builder.Append(' ');
                builder.Append('"').Append(argument.Replace("\"", "\\\"")).Append('"');
            }
            return builder.ToString();
        }

        private static string JsonEscape(string value)
        {
            return (value ?? "").Replace("\\", "\\\\").Replace("\"", "\\\"");
        }
    }
}
