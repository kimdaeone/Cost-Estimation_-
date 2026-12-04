using System;
using System.IO;
using System.Linq;
using System.Runtime.InteropServices;
using System.Text;
using System.Windows.Forms;

// The GUI entry runs the private Python runtime inside this process. Windows
// therefore releases the project lock when the desktop app exits.
internal static class TakeoffApp
{
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern IntPtr LoadLibraryEx(string path, IntPtr file, uint flags);

    [DllImport("python313.dll", CallingConvention = CallingConvention.Cdecl)]
    private static extern int Py_Main(int argc, IntPtr argv);

    [STAThread]
    private static int Main(string[] args)
    {
        bool quiet = args.Contains("--probe") || args.Contains("--no-browser");
        string dir = AppDomain.CurrentDomain.BaseDirectory;
        string runtime = Path.Combine(dir, "runtime", "python313.dll");
        try
        {
            if (args.Length == 2 && args[0] == "--pick-work-folder")
            {
                using (var picker = new FolderBrowserDialog())
                using (var owner = new Form { TopMost = true, ShowInTaskbar = false, Opacity = 0 })
                {
                    picker.Description = "도면과 승인 기록을 저장할 작업 폴더를 선택하세요.";
                    if (Directory.Exists(args[1])) picker.SelectedPath = args[1];
                    owner.Show();
                    if (picker.ShowDialog(owner) == DialogResult.OK)
                    {
                        byte[] path = Encoding.UTF8.GetBytes(picker.SelectedPath);
                        using (Stream output = Console.OpenStandardOutput()) output.Write(path, 0, path.Length);
                    }
                    return 0;
                }
            }
            if (LoadLibraryEx(runtime, IntPtr.Zero, 0x100 | 0x1000) == IntPtr.Zero)
                throw new IOException("Could not load the bundled Python runtime.", Marshal.GetLastWin32Error());
            string[] command = new[] {Path.Combine(dir, "TakeoffApp.exe"), "-I", "-B",
                Path.Combine(dir, "app", "desktop.py")}.Concat(args).ToArray();
            IntPtr[] strings = command.Select(Marshal.StringToHGlobalUni).ToArray();
            IntPtr vector = Marshal.AllocHGlobal((strings.Length + 1) * IntPtr.Size);
            try
            {
                Marshal.Copy(strings, 0, vector, strings.Length);
                Marshal.WriteIntPtr(vector, strings.Length * IntPtr.Size, IntPtr.Zero);
                return Py_Main(strings.Length, vector);
            }
            finally
            {
                foreach (IntPtr value in strings) Marshal.FreeHGlobal(value);
                Marshal.FreeHGlobal(vector);
            }
        }
        catch (Exception error)
        {
            if (!quiet) MessageBox.Show(error.Message, "Takeoff", MessageBoxButtons.OK, MessageBoxIcon.Error);
            return 1;
        }
    }
}
