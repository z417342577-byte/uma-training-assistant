using System;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Text;
using Microsoft.Win32;

namespace UmaAssistant.Uninstaller
{
    internal static class Program
    {
        private static int Main(string[] args)
        {
            bool silent = Array.IndexOf(args, "--silent") >= 0;
            bool deleteData = Array.IndexOf(args, "--delete-data") >= 0;
            string installRoot = Path.GetDirectoryName(typeof(Program).Assembly.Location);
            if (!silent)
            {
                Console.WriteLine("将卸载赛马娘育成助手：" + installRoot);
                Console.WriteLine("默认保留用户账号数据。按 Enter 继续，输入 N 取消。");
                string input = Console.ReadLine();
                if (input != null && input.Trim().Equals("N", StringComparison.OrdinalIgnoreCase)) return 0;
            }
            try
            {
                DeleteShortcuts();
                DeleteRegistry();
                foreach (string directory in new[] { Path.Combine(installRoot, "cache"), Path.Combine(installRoot, "runtime") })
                {
                    if (Directory.Exists(directory)) Directory.Delete(directory, true);
                }
                foreach (string file in new[] { "UmaBootstrap.exe" })
                {
                    string target = Path.Combine(installRoot, file);
                    if (File.Exists(target)) File.Delete(target);
                }
                if (deleteData)
                {
                    string data = Path.Combine(installRoot, "data");
                    if (Directory.Exists(data)) Directory.Delete(data, true);
                }
                ScheduleSelfDelete(installRoot, deleteData);
                Console.WriteLine("卸载完成，正在清理卸载程序。");
                return 0;
            }
            catch (Exception ex)
            {
                Console.Error.WriteLine("卸载失败：" + ex.Message);
                return 1;
            }
        }

        private static void DeleteShortcuts()
        {
            string programDir = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.Programs), "赛马娘育成助手");
            if (Directory.Exists(programDir)) Directory.Delete(programDir, true);
            string desktop = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory), "赛马娘育成助手.lnk");
            if (File.Exists(desktop)) File.Delete(desktop);
        }

        private static void DeleteRegistry()
        {
            Registry.CurrentUser.DeleteSubKeyTree("Software\\UmaTrainingAssistant", false);
            Registry.CurrentUser.DeleteSubKeyTree("Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\UmaTrainingAssistant", false);
        }

        private static void ScheduleSelfDelete(string installRoot, bool removeDirectory)
        {
            string self = Assembly.GetExecutingAssembly().Location;
            string command = "/c ping -n 3 127.0.0.1 >nul & del /f /q " + Quote(self);
            if (removeDirectory)
            {
                command += " & rmdir /s /q " + Quote(installRoot);
            }
            else
            {
                // Remove the install directory only when it is empty; the sibling data
                // directory is intentionally preserved by default.
                command += " & rmdir /q " + Quote(installRoot);
            }
            ProcessStartInfo start = new ProcessStartInfo("cmd.exe", command);
            start.UseShellExecute = false;
            start.CreateNoWindow = true;
            start.WindowStyle = ProcessWindowStyle.Hidden;
            Process.Start(start);
        }

        private static string Quote(string value)
        {
            return "\"" + value.Replace("\"", "\\\"") + "\"";
        }
    }
}
