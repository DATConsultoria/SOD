using System;
using System.Collections.Generic;
using System.ComponentModel;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Reflection;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

[assembly: AssemblyTitle("SOD Pedidos")]
[assembly: AssemblyProduct("SOD Pedidos")]
[assembly: AssemblyVersion("1.7.88.0")]
[assembly: AssemblyFileVersion("1.7.88.0")]

internal sealed class NexoWindow : Form
{
    private static readonly Uri Home = new Uri("https://sod-pedidos-dd4a22ca.web.app/");
#if BUNDLED_PANEL
    private static readonly Dictionary<string, string> BundledFiles = new Dictionary<string, string>(StringComparer.Ordinal)
    {
        { "/index.html", "text/html; charset=utf-8" },
        { "/access.css", "text/css; charset=utf-8" },
        { "/administration.css", "text/css; charset=utf-8" },
        { "/responsive.css", "text/css; charset=utf-8" },
        { "/styles.css", "text/css; charset=utf-8" },
        { "/app.js", "text/javascript; charset=utf-8" },
        { "/cloud.js", "text/javascript; charset=utf-8" },
        { "/transformar.js", "text/javascript; charset=utf-8" },
        { "/pdf.worker.min.mjs", "text/javascript; charset=utf-8" },
        { "/modelo.csv", "text/csv; charset=utf-8" },
        { "/assets/sod-mark.png", "image/png" },
        { "/assets/fluxo-mark.png", "image/png" },
        { "/assets/geist.woff2", "font/woff2" },
        { "/assets/geist-mono.woff2", "font/woff2" },
    };
    private string bundledPanelHeaders;
#endif
    private const string RuntimePage = "https://developer.microsoft.com/microsoft-edge/webview2/";
    private const string PilotExecutable = "Fluxo Pedidos.exe";
    private readonly WebView2 browser = new WebView2 { Dock = DockStyle.Fill };
    private readonly Panel status = new Panel { Dock = DockStyle.Fill, BackColor = Color.FromArgb(246, 248, 243) };
    private readonly Label message = new Label { Dock = DockStyle.Fill, TextAlign = ContentAlignment.MiddleCenter };
    private readonly Button retry = new Button { Dock = DockStyle.Bottom, Height = 42, Text = "Tentar novamente", Visible = false };
    private readonly Button getRuntime = new Button { Dock = DockStyle.Bottom, Height = 42, Text = "Baixar Microsoft Edge WebView2", Visible = false };
    private readonly Timer startupRetry = new Timer { Interval = 5000 };
    private bool initializing;
    private bool waitingForStartupConnection;

    private NexoWindow(bool openedAtStartup)
    {
        waitingForStartupConnection = openedAtStartup;
        Text = "SOD PEDIDOS NOVO";
        Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath);
        ClientSize = new Size(1180, 760);
        MinimumSize = new Size(420, 420);
        StartPosition = FormStartPosition.CenterScreen;
        message.Font = new Font(Font.FontFamily, 12);
        status.Controls.Add(message);
        status.Controls.Add(retry);
        status.Controls.Add(getRuntime);
        Controls.Add(browser);
        Controls.Add(status);
        var menu = new MenuStrip();
        var robot = new ToolStripMenuItem("Piloto de Pedidos");
        robot.Click += delegate { OpenPilot("--robo", true); };
        menu.Items.Add(robot);
        var brBrand = new ToolStripMenuItem("Robô Br Brand");
        brBrand.Click += delegate { OpenPilot("--brbrand", true); };
        menu.Items.Add(brBrand);
        MainMenuStrip = menu;
        Controls.Add(menu);
        Shown += delegate {
            if (openedAtStartup) OpenPilot("--retomar-ao-entrar", false);
            OpenPanel();
        };
        retry.Click += delegate { OpenPanel(); };
        getRuntime.Click += delegate { OpenExternal(RuntimePage); };
        startupRetry.Tick += delegate { OpenPanel(); };
        FormClosed += delegate { startupRetry.Dispose(); };
    }

    private void ShowStatus(string text, bool canRetry, bool needsRuntime = false)
    {
        message.Text = text;
        retry.Visible = canRetry;
        getRuntime.Visible = needsRuntime;
        status.BringToFront();
    }

    private async void OpenPanel()
    {
        if (initializing) return;
        startupRetry.Stop();
        initializing = true;
        ShowStatus("Abrindo o salesorderdesk…", false);
        try
        {
            if (browser.CoreWebView2 == null)
            {
                string basePath = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
                string profile = Path.Combine(basePath, "SOD Pedidos Novo", "Painel");
                CoreWebView2Environment environment = await CoreWebView2Environment.CreateAsync(null, profile);
                if (IsDisposed) return;
                await browser.EnsureCoreWebView2Async(environment);
                if (IsDisposed) return;
#if BUNDLED_PANEL
                browser.CoreWebView2.AddWebResourceRequestedFilter(Home.AbsoluteUri + "*",
                    CoreWebView2WebResourceContext.All, CoreWebView2WebResourceRequestSourceKinds.All);
                browser.CoreWebView2.WebResourceRequested += ServeBundledPanel;
#endif
                browser.CoreWebView2.NavigationStarting += OnNavigationStarting;
                browser.CoreWebView2.NewWindowRequested += OnNewWindow;
                browser.CoreWebView2.NavigationCompleted += (_, args) => UpdateNavigation(args.IsSuccess, args.WebErrorStatus);
            }
            browser.CoreWebView2.Navigate(Home.AbsoluteUri);
        }
        catch (WebView2RuntimeNotFoundException)
        {
            if (!IsDisposed) ShowStatus("Instale o Microsoft Edge WebView2 para abrir o painel.", true, true);
        }
        catch (Exception ex)
        {
            Trace.TraceError(ex.ToString());
            if (!IsDisposed) ShowStatus("Não foi possível abrir o salesorderdesk.", true);
        }
        finally
        {
            initializing = false;
        }
    }

#if BUNDLED_PANEL
    private void ServeBundledPanel(object sender, CoreWebView2WebResourceRequestedEventArgs args)
    {
        Uri request;
        if (args.Request.Method != "GET" || !Uri.TryCreate(args.Request.Uri, UriKind.Absolute, out request) ||
            request.Scheme != Home.Scheme || request.Host != Home.Host || request.Port != Home.Port)
        {
            return;
        }
        string path = request.AbsolutePath == "/" ? "/index.html" : request.AbsolutePath;
        string mime;
        if (!BundledFiles.TryGetValue(path, out mime)) return;

        string folder = Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "PainelLocal");
        try
        {
            if (bundledPanelHeaders == null)
                bundledPanelHeaders = File.ReadAllText(Path.Combine(folder, "headers.txt"));
            string file = Path.Combine(folder, path.Substring(1).Replace('/', Path.DirectorySeparatorChar));
            string headers = "Content-Type: " + mime + "\r\nCache-Control: no-store\r\n" + bundledPanelHeaders;
            args.Response = browser.CoreWebView2.Environment.CreateWebResourceResponse(
                new MemoryStream(File.ReadAllBytes(file), false), 200, "OK", headers);
        }
        catch (IOException error)
        {
            Trace.TraceError(error.ToString());
            args.Response = browser.CoreWebView2.Environment.CreateWebResourceResponse(
                new MemoryStream(), 503, "Painel local indisponível", "Cache-Control: no-store");
            ShowStatus("O painel local está incompleto. Reinstale o SOD com o pacote atualizado.", true);
        }
    }
#endif

    private void OnNavigationStarting(object sender, CoreWebView2NavigationStartingEventArgs args)
    {
        Uri destination;
        if (Uri.TryCreate(args.Uri, UriKind.Absolute, out destination) &&
            destination.Scheme == Home.Scheme && destination.Host == Home.Host && destination.Port == Home.Port)
        {
            return;
        }
        args.Cancel = true;
        OpenExternal(args.Uri);
    }

    private void OnNewWindow(object sender, CoreWebView2NewWindowRequestedEventArgs args)
    {
        args.Handled = true;
        OpenExternal(args.Uri);
    }

    private void UpdateNavigation(bool opened, CoreWebView2WebErrorStatus error)
    {
        if (opened)
        {
            waitingForStartupConnection = false;
            startupRetry.Stop();
            browser.BringToFront();
            return;
        }
        if (error == CoreWebView2WebErrorStatus.OperationCanceled) return;
        if (waitingForStartupConnection && IsConnectionError(error))
        {
            ShowStatus("Aguardando conexão para abrir o painel…", true);
            startupRetry.Start();
            return;
        }
        ShowStatus("O painel está indisponível. Confira sua conexão com a internet e tente novamente.", true);
    }

    private static bool IsConnectionError(CoreWebView2WebErrorStatus error)
    {
        switch (error)
        {
            case CoreWebView2WebErrorStatus.ServerUnreachable:
            case CoreWebView2WebErrorStatus.Timeout:
            case CoreWebView2WebErrorStatus.ConnectionReset:
            case CoreWebView2WebErrorStatus.Disconnected:
            case CoreWebView2WebErrorStatus.CannotConnect:
            case CoreWebView2WebErrorStatus.HostNameNotResolved:
                return true;
            default:
                return false;
        }
    }

    private void OpenExternal(string url)
    {
        Uri uri;
        if (!Uri.TryCreate(url, UriKind.Absolute, out uri) ||
            (uri.Scheme != Uri.UriSchemeHttps && uri.Scheme != Uri.UriSchemeHttp)) return;
        try
        {
            Process.Start(new ProcessStartInfo(uri.AbsoluteUri) { UseShellExecute = true });
        }
        catch (Win32Exception)
        {
            MessageBox.Show(this, "Não foi possível abrir o link no navegador padrão.", Text);
        }
    }

    private void OpenPilot(string command, bool showError)
    {
        var pilot = Path.Combine(AppDomain.CurrentDomain.BaseDirectory, PilotExecutable);
        try
        {
            using (Process.Start(new ProcessStartInfo(pilot, command) { UseShellExecute = false })) { }
        }
        catch (Win32Exception error)
        {
            Trace.TraceError(error.ToString());
            if (showError) MessageBox.Show(this, "Não foi possível abrir o Piloto de Pedidos. Confira o componente do Piloto na instalação do SOD.", Text);
        }
    }

    [STAThread]
    private static void Main(string[] args)
    {
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        Application.Run(new NexoWindow(Array.IndexOf(args, "--abrir-ao-entrar") >= 0));
    }
}
