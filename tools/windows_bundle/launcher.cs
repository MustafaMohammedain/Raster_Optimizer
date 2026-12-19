// Raster Optimizer.exe: starts the bundled Python with the app, without a console window.
// Built by tools/build_windows.ps1 with the C# compiler that ships with Windows (csc.exe, .NET
// Framework 4). Raster files or folders dropped on the exe are passed on to the app.
using System;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Text;
using System.Windows.Forms;

[assembly: AssemblyTitle("Raster Optimizer")]
[assembly: AssemblyProduct("Raster Optimizer")]
[assembly: AssemblyCompany("Mustafa Mohammedain")]
[assembly: AssemblyCopyright("GPL-3.0-or-later")]
[assembly: AssemblyVersion("0.0.0.0")]      // replaced by the build script
[assembly: AssemblyFileVersion("0.0.0.0")]

static class Launcher
{
    [STAThread]
    static int Main(string[] args)
    {
        string here = AppDomain.CurrentDomain.BaseDirectory;
        string python = Path.Combine(here, "python", "pythonw.exe");
        string app = Path.Combine(here, "app", "Raster Optimizer.pyw");
        if (!File.Exists(python) || !File.Exists(app))
        {
            MessageBox.Show("The \"python\" or \"app\" folder is missing next to Raster Optimizer.exe.\n\n" +
                            "Unzip the whole download and start the exe from the unzipped folder.",
                            "Raster Optimizer", MessageBoxButtons.OK, MessageBoxIcon.Error);
            return 1;
        }
        var cmd = new StringBuilder(Quote(app));
        foreach (string a in args)
            cmd.Append(' ').Append(Quote(a));
        var psi = new ProcessStartInfo(python, cmd.ToString());
        psi.UseShellExecute = false;
        psi.WorkingDirectory = here;
        try
        {
            Process.Start(psi);
        }
        catch (Exception e)
        {
            MessageBox.Show("Could not start the bundled Python:\n\n" + e.Message, "Raster Optimizer",
                            MessageBoxButtons.OK, MessageBoxIcon.Error);
            return 1;
        }
        return 0;
    }

    // Quote one argument the way CommandLineToArgvW reads it back.
    static string Quote(string s)
    {
        if (s.Length > 0 && s.IndexOfAny(new[] { ' ', '\t', '"' }) < 0)
            return s;
        var sb = new StringBuilder("\"");
        int slashes = 0;
        foreach (char c in s)
        {
            if (c == '\\') { slashes++; continue; }
            if (c == '"') sb.Append('\\', slashes * 2 + 1);
            else sb.Append('\\', slashes);
            slashes = 0;
            sb.Append(c);
        }
        sb.Append('\\', slashes * 2).Append('"');
        return sb.ToString();
    }
}
