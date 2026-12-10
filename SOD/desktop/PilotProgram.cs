using System;
using System.ComponentModel;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Windows.Forms;

[assembly: AssemblyTitle("Piloto de Pedidos SOD")]
[assembly: AssemblyProduct("SOD Pedidos")]
[assembly: AssemblyVersion("1.7.89.0")]
[assembly: AssemblyFileVersion("1.7.89.0")]

internal static class PilotProgram
{
    [STAThread]
    private static int Main(string[] args)
    {
        string command = args.Length > 0 ? args[0] : "";
        if (command == "--robo-fundo") return PilotStartup.Run();
        if (command == "--robo-visivel") return PilotStartup.Run(visible: true);
        if (command == "--brbrand-automatico") return PilotStartup.Run(visible: true, brBrand: true);
        if (command == "--retomar-ao-entrar")
        {
            PilotStartup.ResumeAtLogon();
            return 0;
        }
        if (command == "--brbrand-remover-inicio")
        {
            try { PilotStartup.Disable(brBrand: true); return 0; }
            catch (Exception) { return 1; }
        }

        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        if (command == "--robo-remover-inicio") return RemovePilotStartup(args);
        if (command == "--robo-configurar-inicio" || command == "--robo-configurar-inicio-envio")
        {
            if (!PilotStartup.IsAdministrator() || !PilotStartup.IsExpectedUser(args))
            {
                MessageBox.Show("A configuração precisa ser feita na conta do Windows que vai executar o Piloto, com permissão administrativa.", "Piloto de Pedidos");
                return 1;
            }
            Application.Run(new RobotWindow(automaticSaveSelected: command == "--robo-configurar-inicio-envio"));
            return 0;
        }
        if (Array.IndexOf(args, "--brbrand") >= 0)
        {
            Application.Run(new RobotWindow(brBrand: true));
            return 0;
        }
        if (Array.IndexOf(args, "--robo") >= 0)
        {
            Application.Run(new RobotWindow());
            return 0;
        }
        return OpenPanel(Array.IndexOf(args, "--abrir-ao-entrar") >= 0);
    }

    private static int RemovePilotStartup(string[] args)
    {
        if (!PilotStartup.Enabled) return 0;
        try
        {
            bool visible = PilotStartup.Visible;
            if (args.Length == 1 && !visible && !PilotStartup.IsAdministrator())
            {
                using (var process = PilotStartup.StartElevated("--robo-remover-inicio"))
                {
                    process.WaitForExit();
                    return process.ExitCode;
                }
            }
            if ((!visible && !PilotStartup.IsAdministrator()) || (args.Length > 1 && !PilotStartup.IsExpectedUser(args)))
                return 1;
            PilotStartup.Disable();
            return 0;
        }
        catch (Exception) { return 1; }
    }

    private static int OpenPanel(bool openedAtStartup)
    {
        var path = Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "SOD Pedidos.exe");
        try
        {
            using (Process.Start(new ProcessStartInfo(path, openedAtStartup ? "--abrir-ao-entrar" : "") { UseShellExecute = false })) { }
            return 0;
        }
        catch (Win32Exception error)
        {
            Trace.TraceError(error.ToString());
            MessageBox.Show("Não foi possível abrir o painel. Confira a instalação do SOD Pedidos.", "SOD Pedidos");
            return 1;
        }
    }
}
