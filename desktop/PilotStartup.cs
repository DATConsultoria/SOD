using System;
using System.Collections.Generic;
using System.ComponentModel;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Security.Principal;
using System.Text;
using System.Threading;
using System.Web.Script.Serialization;
using System.Windows.Forms;

internal static class PilotStartup
{
    private const string TaskName = "SOD Pedidos Novo - Piloto";
    private const string BrBrandTaskName = "SOD Pedidos Novo - Robo Br Brand";
    private const int TaskNotFound = unchecked((int)0x80070002);
    private const int TimeTrigger = 1;
    private const int BootTrigger = 8;
    private const int LogonTrigger = 9;
    private const int CreateOrUpdate = 6;
    private const int PasswordLogon = 1;
    private const int InteractiveLogon = 3;
    private const int IgnoreNewInstance = 2;
    private static readonly JavaScriptSerializer Json = new JavaScriptSerializer();
    internal static readonly string DataDirectory = Path.Combine(
        Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "SOD Pedidos Novo");
    internal static readonly string ProfilePath = Path.Combine(DataDirectory, "config", "selenium.json");
    internal static readonly string BrBrandDirectory = Path.Combine(DataDirectory, "Br Brand");
    internal static readonly string BrBrandProfile = Path.Combine(BrBrandDirectory, "selenium.json");
    private static readonly string CredentialsPath = Path.Combine(DataDirectory, "config", "inicio-automatico.dat");
    private static readonly string StatusPath = Path.Combine(DataDirectory, "dados", "piloto-automatico.txt");
    internal static bool Enabled { get { return File.Exists(CredentialsPath); } }
    private static string AutomaticFile(bool brBrand)
    {
        return brBrand ? Path.Combine(BrBrandDirectory, "inicio-automatico.dat") : CredentialsPath;
    }
    private static string AutomaticStatusFile(bool brBrand)
    {
        return brBrand ? Path.Combine(BrBrandDirectory, "dados", "piloto-automatico.txt") : StatusPath;
    }
    internal static bool IsEnabled(bool brBrand)
    {
        return File.Exists(AutomaticFile(brBrand));
    }

    internal static bool Visible
    {
        get
        {
            try { return Enabled && ShowsBrowser(AutomaticAccess()); }
            catch (IOException) { return false; }
            catch (UnauthorizedAccessException) { return false; }
            catch (CryptographicException) { return false; }
            catch (ArgumentException) { return false; }
            catch (InvalidOperationException) { return false; }
        }
    }

    private static bool ShowsBrowser(Dictionary<string, object> credentials)
    {
        object visible;
        return credentials != null && credentials.TryGetValue("show_browser", out visible) && visible is bool && (bool)visible;
    }

    internal static bool IsAdministrator()
    {
        using (var identity = WindowsIdentity.GetCurrent())
            return new WindowsPrincipal(identity).IsInRole(WindowsBuiltInRole.Administrator);
    }

    internal static Process StartElevated(string command)
    {
        using (var identity = WindowsIdentity.GetCurrent())
            return Process.Start(new ProcessStartInfo(Application.ExecutablePath, command + " " + identity.User.Value) {
                UseShellExecute = true, Verb = "runas"
            });
    }

    internal static bool IsExpectedUser(string[] args)
    {
        using (var identity = WindowsIdentity.GetCurrent())
            return args.Length == 2 && args[1] == identity.User.Value;
    }

    private static dynamic TaskService()
    {
        dynamic service = Activator.CreateInstance(Type.GetTypeFromProgID("Schedule.Service", true));
        service.Connect();
        return service;
    }

    internal static void ConfigureTask(dynamic task, string account, bool visible, bool brBrand = false)
    {
        task.RegistrationInfo.Description = brBrand ? "Conecta o robô Br Brand ao entrar no Windows." : visible ?
            "Conecta o Piloto e exibe o navegador ao entrar no Windows." :
            "Conecta o Piloto em segundo plano ao iniciar o Windows.";
        task.Principal.UserId = account;
        task.Principal.LogonType = visible ? InteractiveLogon : PasswordLogon;
        task.Principal.RunLevel = 0;
        if (!visible) task.Triggers.Create(BootTrigger).Delay = "PT30S";
        dynamic logon = task.Triggers.Create(LogonTrigger);
        logon.UserId = account;
        logon.Delay = "PT30S";
        dynamic retry = task.Triggers.Create(TimeTrigger);
        retry.StartBoundary = DateTime.Now.AddMinutes(1).ToString("s", CultureInfo.InvariantCulture);
        retry.Repetition.Interval = "PT1M";
        task.Settings.StartWhenAvailable = true;
        task.Settings.ExecutionTimeLimit = "PT0S";
        task.Settings.DisallowStartIfOnBatteries = false;
        task.Settings.StopIfGoingOnBatteries = false;
        task.Settings.MultipleInstances = IgnoreNewInstance;
        task.Settings.RestartInterval = "PT1M";
        task.Settings.RestartCount = 3;
        dynamic action = task.Actions.Create(0);
        action.Path = Application.ExecutablePath;
        action.Arguments = brBrand ? "--brbrand-automatico" : visible ? "--robo-visivel" : "--robo-fundo";
        action.WorkingDirectory = AppDomain.CurrentDomain.BaseDirectory;
    }

    internal static void Enable(Dictionary<string, object> credentials, string windowsPassword, bool visible, bool brBrand = false)
    {
        string account;
        using (var identity = WindowsIdentity.GetCurrent()) account = identity.Name;
        dynamic service = TaskService();
        dynamic folder = service.GetFolder("\\");
        dynamic task = service.NewTask(0);
        ConfigureTask(task, account, visible, brBrand);
        string taskName = brBrand ? BrBrandTaskName : TaskName;
        string file = AutomaticFile(brBrand);
        credentials["command"] = "automatic";
        credentials["show_browser"] = visible;
        SaveCredentials(file, credentials, false);

        try
        {
            dynamic registered = folder.RegisterTaskDefinition(taskName, task, CreateOrUpdate, account,
                windowsPassword, visible ? InteractiveLogon : PasswordLogon, null);
            if ((int)registered.State == 1)
                throw new InvalidOperationException("O Agendador de Tarefas manteve o Piloto desabilitado.");
            registered.Run(null);
        }
        catch
        {
            File.Delete(file);
            try { folder.DeleteTask(taskName, 0); }
            catch (COMException) {}
            throw;
        }
    }

    internal static void SaveCredentials(string path, Dictionary<string, object> credentials, bool replace)
    {
        string temporary = path + "." + Guid.NewGuid().ToString("N") + ".tmp";
        var serialized = Encoding.UTF8.GetBytes(Json.Serialize(credentials));
        try
        {
            File.WriteAllBytes(temporary, ProtectedData.Protect(serialized, null, DataProtectionScope.CurrentUser));
            if (replace) File.Replace(temporary, path, null);
            else File.Move(temporary, path);
        }
        finally
        {
            Array.Clear(serialized, 0, serialized.Length);
            if (File.Exists(temporary)) File.Delete(temporary);
        }
    }

    internal static Dictionary<string, object> ReadCredentials(string path)
    {
        var bytes = ProtectedData.Unprotect(File.ReadAllBytes(path), null, DataProtectionScope.CurrentUser);
        try { return Json.Deserialize<Dictionary<string, object>>(Encoding.UTF8.GetString(bytes)); }
        finally { Array.Clear(bytes, 0, bytes.Length); }
    }

    internal static Dictionary<string, object> AutomaticAccess()
    {
        return ReadCredentials(CredentialsPath);
    }

    internal static void UpdateErpAccess(string path, Dictionary<string, object> access)
    {
        var credentials = ReadCredentials(path);
        foreach (string field in new[] { "username", "totvs_password", "seller_username", "seller_password", "erp_url" })
            credentials[field] = PilotAccess.Value(access, field);
        SaveCredentials(path, credentials, true);
    }

    internal static bool UpdateErpAccess(Dictionary<string, object> access)
    {
        UpdateErpAccess(CredentialsPath, access);
        return StartRegisteredTask();
    }

    private static bool StartRegisteredTask()
    {
        try
        {
            dynamic task = TaskService().GetFolder("\\").GetTask(TaskName);
            int state = (int)task.State;
            if (state == 1) return false;
            if (state == 3) task.Run(null);
            return state >= 2;
        }
        catch (COMException) { return false; }
        catch (UnauthorizedAccessException) { return false; }
    }

    internal static void ResumeAtLogon()
    {
        if (IsEnabled(true))
        {
            try { StartVisible("--brbrand-automatico"); }
            catch (Win32Exception) { Status("O Windows vai verificar a tarefa do robô Br Brand.", true); }
        }
        if (!Enabled) return;
        if (!Visible)
        {
            if (!StartRegisteredTask())
                Status("O Windows não iniciou a tarefa do Piloto. Confira o início automático na conta configurada.");
            return;
        }
        try
        {
            StartVisible("--robo-visivel");
        }
        catch (Win32Exception)
        {
            if (!StartRegisteredTask())
                Status("O Windows não conseguiu abrir o Piloto ao entrar nesta conta.");
        }
    }

    private static void StartVisible(string command)
    {
        using (Process.Start(new ProcessStartInfo(Application.ExecutablePath, command) {
            UseShellExecute = false, CreateNoWindow = true
        })) {}
    }

    internal static void Disable(bool brBrand = false)
    {
        if (!IsEnabled(brBrand)) return;
        try { TaskService().GetFolder("\\").DeleteTask(brBrand ? BrBrandTaskName : TaskName, 0); }
        catch (COMException ex) { if (ex.ErrorCode != TaskNotFound) throw; }
        File.Delete(AutomaticFile(brBrand));
    }

    internal static ProcessStartInfo WorkerInfo(bool brBrand = false)
    {
        var executable = Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "Nexo-Robo", "Nexo-Robo.exe");
        var info = new ProcessStartInfo(executable, "--desktop" + (brBrand ? " --brbrand" : "") +
            " --profile " + Quote(brBrand ? BrBrandProfile : ProfilePath) +
            " --data-dir " + Quote(Path.Combine(brBrand ? BrBrandDirectory : DataDirectory, "dados")))
        {
            UseShellExecute = false, CreateNoWindow = true,
            RedirectStandardInput = true, RedirectStandardOutput = true, RedirectStandardError = true,
            StandardOutputEncoding = Encoding.UTF8, StandardErrorEncoding = Encoding.UTF8
        };
        info.EnvironmentVariables["PYTHONIOENCODING"] = "utf-8";
        info.EnvironmentVariables["PYTHONUTF8"] = "1";
        return info;
    }

    private static string Quote(string value) { return "\"" + value.Replace("\"", "") + "\""; }

    internal static string ReadStatus(bool brBrand = false)
    {
        string path = AutomaticStatusFile(brBrand);
        try { return File.Exists(path) ? File.ReadAllText(path) : ""; }
        catch (IOException) { return ""; }
    }

    private static void Status(string message, bool brBrand = false)
    {
        string path = AutomaticStatusFile(brBrand);
        try
        {
            Directory.CreateDirectory(Path.GetDirectoryName(path));
            File.WriteAllText(path, DateTime.Now.ToString("dd/MM HH:mm") + "  " + message, Encoding.UTF8);
        }
        catch (IOException) {}
    }

    private static void Receive(string line, ref bool ready, bool brBrand)
    {
        if (String.IsNullOrEmpty(line)) return;
        try
        {
            var record = Json.Deserialize<Dictionary<string, object>>(line);
            switch (Convert.ToString(record["event"]))
            {
                case "connected":
                    ready = Convert.ToBoolean(record["ready"]);
                    var issues = record["issues"] as System.Collections.IEnumerable;
                    var messages = new List<string>();
                    if (issues != null) foreach (object issue in issues) messages.Add(Convert.ToString(issue));
                    Status(ready ? "Piloto conectado à fila." :
                        "Configuração pendente. " + String.Join(" ", messages.ToArray()), brBrand);
                    break;
                case "paused":
                case "resumed":
                case "review_error":
                    goto case "disconnected";
                case "error":
                    Status(record.ContainsKey("message") ? Convert.ToString(record["message"]) :
                        "Falha na conexão automática. Confira a conta do SOD e o perfil do ERP.", brBrand);
                    break;
                case "log":
                    if (!ready) break;
                    goto case "disconnected";
                case "disconnected":
                    object message;
                    if (record.TryGetValue("message", out message) && message is string)
                        Status((string)message, brBrand);
                    break;
            }
        }
        catch (Exception) {}
    }

    internal static int Run(bool visible = false, bool brBrand = false)
    {
        if (!IsEnabled(brBrand)) return 0;
        string user;
        using (var identity = WindowsIdentity.GetCurrent()) user = identity.User.Value;
        using (var singleInstance = new Mutex(false, @"Global\SOD.Novo." + (brBrand ? "BrBrand." : "Piloto.") + user))
        {
            try { if (!singleInstance.WaitOne(0)) return 0; }
            catch (AbandonedMutexException) {}
            try { return RunWorker(visible, brBrand); }
            finally { singleInstance.ReleaseMutex(); }
        }
    }

    private static int RunWorker(bool visible, bool brBrand)
    {
        string credentialsFile = AutomaticFile(brBrand);
        string profileFile = brBrand ? BrBrandProfile : ProfilePath;
        if (visible && (!Environment.UserInteractive || Process.GetCurrentProcess().SessionId == 0))
        {
            Status("O navegador ficará disponível ao entrar no Windows com a conta do Piloto.", brBrand);
            return 1;
        }
        while (File.Exists(credentialsFile))
        {
            DateTime credentialsVersion = File.GetLastWriteTimeUtc(credentialsFile);
            try
            {
                var bytes = ProtectedData.Unprotect(File.ReadAllBytes(credentialsFile), null, DataProtectionScope.CurrentUser);
                try
                {
                    string payload = Encoding.UTF8.GetString(bytes);
                    var credentials = Json.Deserialize<Dictionary<string, object>>(payload);
                    if (ShowsBrowser(credentials) != visible) return 0;
                    Status(visible ? "Conectando à fila com o navegador visível…" :
                        "Conectando à fila em segundo plano…", brBrand);
                    string url = PilotAccess.Value(credentials, "erp_url");
                    var profile = Json.Deserialize<Dictionary<string, object>>(File.ReadAllText(profileFile, Encoding.UTF8));
                    if (url.Length > 0 && url != PilotAccess.Value(profile, "url"))
                    {
                        Status("O endereço do ERP mudou. Abra o Piloto e atualize os acessos do ERP.", brBrand);
                        return 1;
                    }
                    string configuredUrl = PilotAccess.Value(profile, "url");
                    new PilotAccess(Path.GetDirectoryName(credentialsFile)).Reuse(credentials, configuredUrl);
                    payload = Json.Serialize(credentials);
                    using (var process = new Process { StartInfo = WorkerInfo(brBrand) })
                    {
                        bool ready = true;
                        process.OutputDataReceived += delegate(object sender, DataReceivedEventArgs args) { Receive(args.Data, ref ready, brBrand); };
                        process.ErrorDataReceived += delegate {};
                        process.Start();
                        process.BeginOutputReadLine();
                        process.BeginErrorReadLine();
                        try
                        {
                            process.StandardInput.WriteLine(payload);
                            process.StandardInput.Flush();
                        }
                        finally { Array.Clear(bytes, 0, bytes.Length); }
                        while (!process.WaitForExit(2000))
                        {
                            if (File.Exists(credentialsFile) && File.GetLastWriteTimeUtc(credentialsFile) == credentialsVersion) continue;
                            try { process.StandardInput.WriteLine("{\"command\":\"stop\"}"); process.StandardInput.Flush(); }
                            catch (IOException) {}
                            process.WaitForExit();
                            break;
                        }
                        process.WaitForExit();
                    }
                }
                finally { Array.Clear(bytes, 0, bytes.Length); }
            }
            catch (CryptographicException)
            {
                Status("O Windows não liberou os acessos protegidos desta conta. O Piloto tentará novamente.", brBrand);
            }
            catch (FileNotFoundException)
            {
                if (File.Exists(credentialsFile)) Status("O arquivo do perfil ou do Piloto não foi encontrado nesta instalação.", brBrand);
            }
            catch (Win32Exception ex)
            {
                if (File.Exists(credentialsFile)) Status("O Windows não conseguiu iniciar o Piloto (código " + ex.NativeErrorCode + ").", brBrand);
            }
            catch (Exception)
            {
                if (File.Exists(credentialsFile)) Status("O Piloto tentará se conectar novamente.", brBrand);
            }
            for (int i = 0; i < 30 && File.Exists(credentialsFile) && File.GetLastWriteTimeUtc(credentialsFile) == credentialsVersion; i++)
                Thread.Sleep(2000);
        }
        return 0;
    }
}
