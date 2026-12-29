using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Text;
using Microsoft.Win32;

namespace UmaAssistant.Installer
{
    internal static class Program
    {
        private static readonly string Version = InstallerBuildInfo.Version;
        private static readonly string DefaultManifestUrl = InstallerBuildInfo.ManifestUrl;
        private const string BootstrapResource = "UmaBootstrap.exe";
        private const string UninstallerResource = "UmaUninstaller.exe";

        private static int Main(string[] args)
        {
            try
            {
                Console.OutputEncoding = new UTF8Encoding(false);
                Dictionary<string, string> options = ParseOptions(args);
                string installRoot = GetOption(options, "--install-root", GetDefaultInstallRoot());
                installRoot = Path.GetFullPath(installRoot);
                bool shortcuts = !options.ContainsKey("--no-shortcuts");
                bool registry = !options.ContainsKey("--no-registry");
                bool noLaunch = options.ContainsKey("--no-launch");
                string manifest = GetOption(options, "--manifest", DefaultManifestUrl);

                Directory.CreateDirectory(installRoot);
                WriteResource(BootstrapResource, Path.Combine(installRoot, "UmaBootstrap.exe"));
                WriteResource(UninstallerResource, Path.Combine(installRoot, "Uninstall.exe"));

                if (registry)
                {
                    WriteRegistry(installRoot);
                }
                if (shortcuts)
                {
                    CreateShortcuts(installRoot, manifest);
                }
                Console.WriteLine("已安装引导程序到 " + installRoot);
                if (!noLaunch)
                {
                    ProcessStartInfo start = new ProcessStartInfo();
                    start.FileName = Path.Combine(installRoot, "UmaBootstrap.exe");
                    start.Arguments = "--manifest " + Quote(manifest) + " --install-root " + Quote(installRoot);
                    start.UseShellExecute = true;
                    Process.Start(start);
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
                if (!key.StartsWith("--", StringComparison.Ordinal)) continue;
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

        private static string GetDefaultInstallRoot()
        {
            return Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "Programs", "UmaTrainingAssistant");
        }

        private static void WriteResource(string resourceName, string target)
        {
            using (Stream source = Assembly.GetExecutingAssembly().GetManifestResourceStream(resourceName))
            {
                if (source == null)
                {
                    throw new InvalidOperationException("缺少内嵌资源：" + resourceName);
                }
                using (FileStream output = File.Create(target))
                {
                    source.CopyTo(output);
                }
            }
        }

        private static void WriteRegistry(string installRoot)
        {
            using (RegistryKey app = Registry.CurrentUser.CreateSubKey("Software\\UmaTrainingAssistant"))
            {
                app.SetValue("InstallDir", installRoot);
                app.SetValue("Version", Version);
            }
            using (RegistryKey uninstall = Registry.CurrentUser.CreateSubKey("Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\UmaTrainingAssistant"))
            {
                uninstall.SetValue("DisplayName", "赛马娘育成助手");
                uninstall.SetValue("DisplayVersion", Version);
                uninstall.SetValue("Publisher", "Uma Training Assistant");
                uninstall.SetValue("InstallLocation", installRoot);
                uninstall.SetValue("DisplayIcon", Path.Combine(installRoot, "Uninstall.exe"));
                uninstall.SetValue("UninstallString", "\"" + Path.Combine(installRoot, "Uninstall.exe") + "\"");
                uninstall.SetValue("NoModify", 1, RegistryValueKind.DWord);
                uninstall.SetValue("NoRepair", 1, RegistryValueKind.DWord);
            }
        }

        private static void CreateShortcuts(string installRoot, string manifest)
        {
            string startMenuDir = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.Programs), "赛马娘育成助手");
            Directory.CreateDirectory(startMenuDir);
            string arguments = "--manifest " + Quote(manifest) + " --install-root " + Quote(installRoot);
            CreateShortcut(Path.Combine(startMenuDir, "赛马娘育成助手.lnk"), Path.Combine(installRoot, "UmaBootstrap.exe"), arguments, installRoot);
            string desktop = Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory);
            CreateShortcut(Path.Combine(desktop, "赛马娘育成助手.lnk"), Path.Combine(installRoot, "UmaBootstrap.exe"), arguments, installRoot);
        }

        private static void CreateShortcut(string shortcutPath, string targetPath, string arguments, string workingDirectory)
        {
            Type shellType = Type.GetTypeFromProgID("WScript.Shell");
            object shell = Activator.CreateInstance(shellType);
            object shortcut = shellType.InvokeMember("CreateShortcut", BindingFlags.InvokeMethod, null, shell, new object[] { shortcutPath });
            Type shortcutType = shortcut.GetType();
            shortcutType.InvokeMember("TargetPath", BindingFlags.SetProperty, null, shortcut, new object[] { targetPath });
            shortcutType.InvokeMember("Arguments", BindingFlags.SetProperty, null, shortcut, new object[] { arguments });
            shortcutType.InvokeMember("WorkingDirectory", BindingFlags.SetProperty, null, shortcut, new object[] { workingDirectory });
            shortcutType.InvokeMember("Description", BindingFlags.SetProperty, null, shortcut, new object[] { "启动赛马娘育成助手" });
            shortcutType.InvokeMember("Save", BindingFlags.InvokeMethod, null, shortcut, null);
        }

        private static string Quote(string value)
        {
            return "\"" + (value ?? "").Replace("\"", "\\\"") + "\"";
        }
    }
}
