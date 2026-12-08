using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Text;
using System.Web.Script.Serialization;
using System.Windows.Forms;

internal sealed class RobotWindow : Form
{
    private readonly bool brBrand;
    private readonly string profilePath;
    private readonly PilotAccess savedAccess;
    private readonly JavaScriptSerializer json = new JavaScriptSerializer();
    private readonly TextBox email = new TextBox();
    private readonly TextBox password = new TextBox { UseSystemPasswordChar = true };
    private readonly TextBox empresa = new TextBox { MaxLength = 128 };
    private readonly TextBox username = new TextBox();
    private readonly TextBox totvsPassword = new TextBox { UseSystemPasswordChar = true };
    private readonly TextBox sellerUsername = new TextBox();
    private readonly TextBox sellerPassword = new TextBox { UseSystemPasswordChar = true };
    private readonly TextBox address = new TextBox();
    private readonly ComboBox browser = new ComboBox { DropDownStyle = ComboBoxStyle.DropDownList };
    private static readonly string[] BrowserIds = { "auto", "edge", "chrome", "firefox" };
    private readonly NumericUpDown windows = new NumericUpDown { Minimum = 1, Maximum = 3, Value = 1 };
    private readonly CheckBox ownCertificate = new CheckBox {
        Text = "Aceitar o certificado próprio deste ambiente ERP", AutoSize = true
    };
    private readonly CheckBox automaticSave = new CheckBox {
        Text = "Salvar pedidos automaticamente no Protheus", AutoSize = true
    };
    private readonly CheckBox showBrowser = new CheckBox {
        Text = "Exibir navegador no início automático (ao entrar no Windows)", AutoSize = true
    };
    private readonly Button connect = new Button { Text = "Conectar robô", AutoSize = true };
    private readonly Button disconnect = new Button { Text = "Desconectar", AutoSize = true, Enabled = false };
    private readonly Button finishReview = new Button { Text = "Fechar ficha e voltar à fila", AutoSize = true, Visible = false };
    private readonly Button test = new Button { Text = "Testar acesso ao ERP", AutoSize = true };
    private readonly Button import = new Button { Text = "Importar perfil", AutoSize = true };
    private readonly Button edit = new Button { Text = "Editar perfil", AutoSize = true };
    private readonly Button enableAutomatic = new Button { Text = "Ativar início automático", AutoSize = true };
    private readonly Button disableAutomatic = new Button { Text = "Desativar início automático", AutoSize = true };
    private readonly Button updateErp = new Button { Text = "Atualizar acessos do ERP", AutoSize = true, Visible = false };
    private readonly Timer automaticStatus = new Timer { Interval = 3000 };
    private string lastAutomaticStatus;
    private readonly Button forgetAccess = new Button { Text = "Esquecer acessos salvos", AutoSize = true, Visible = false };
    private readonly Label state = new Label { Text = "Desconectado", AutoSize = true };
    private readonly TextBox log = new TextBox {
        Multiline = true, ReadOnly = true, ScrollBars = ScrollBars.Vertical, Dock = DockStyle.Fill
    };
    private Process worker;
    private bool closeWhenStopped;
    private bool failed;
    private bool accessChecked;
    private Dictionary<string, object> workerCredentials;
    private string workerErpAddress;
    internal RobotWindow(bool automaticSaveSelected = false, bool brBrand = false)
    {
        this.brBrand = brBrand;
        profilePath = brBrand ? PilotStartup.BrBrandProfile : PilotStartup.ProfilePath;
        savedAccess = new PilotAccess(Path.GetDirectoryName(profilePath));
        Text = brBrand ? "Robô Br Brand — SOD" : "Piloto de Pedidos — SOD";
        Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath);
        ClientSize = new Size(690, 670);
        MinimumSize = new Size(430, 600);
        StartPosition = FormStartPosition.CenterScreen;
        Font = new Font("Segoe UI", 10);
        InitializeProfile();

        var layout = new TableLayoutPanel {
            Dock = DockStyle.Fill, ColumnCount = 1, RowCount = 9, Padding = new Padding(18)
        };
        for (int index = 0; index < 8; index++)
            layout.RowStyles.Add(new RowStyle(SizeType.AutoSize));
        layout.RowStyles.Add(new RowStyle(SizeType.Percent, 100));
        var title = new Label {
            Text = brBrand ? "Robô Br Brand" : "Piloto de Pedidos", AutoSize = true, Font = new Font(Font.FontFamily, 19, FontStyle.Bold)
        };
        layout.Controls.Add(title, 0, 0);
        layout.Controls.Add(new Label {
            Text = brBrand ? "Conecte a fila Br Brand e prepare pedidos no Mobagile para conferência." :
                "Configure o acesso ao Protheus e como o Piloto processa a fila.",
            AutoSize = true, MaximumSize = new Size(640, 0), Margin = new Padding(0, 5, 0, 10)
        }, 0, 1);
        if (brBrand)
        {
            layout.Controls.Add(Fields(
                new[] { "E-mail do SOD", "Senha do SOD", "Código da empresa", "E-mail da Br Brand", "Senha da Br Brand" },
                new Control[] { email, password, empresa, username, totvsPassword }), 0, 2);
            layout.Controls.Add(Fields(new[] { "Navegador", "Janelas simultâneas" }, new Control[] { browser, windows }), 0, 3);
            test.Text = "Testar acesso ao Mobagile";
        }
        else
        {
            layout.Controls.Add(Fields(
            new[] { "E-mail do SOD", "Senha do SOD", "Código da empresa", "Usuário do Protheus", "Senha do Protheus",
                "Usuário do vendedor", "Senha do vendedor" },
            new Control[] { email, password, empresa, username, totvsPassword, sellerUsername, sellerPassword }), 0, 2);
        layout.Controls.Add(Fields(
            new[] { "Endereço do ERP", "Navegador", "Janelas simultâneas" },
            new Control[] { address, browser, windows }), 0, 3);
        }
        var options = new FlowLayoutPanel {
            FlowDirection = FlowDirection.TopDown, WrapContents = false, AutoSize = true, Dock = DockStyle.Fill
        };
        options.Controls.AddRange(new Control[] { ownCertificate, automaticSave, showBrowser });
        if (!brBrand) layout.Controls.Add(options, 0, 4);
        var actions = new FlowLayoutPanel { AutoSize = true, Dock = DockStyle.Fill, Margin = new Padding(0, 10, 0, 7) };
        actions.Controls.AddRange(brBrand ? new Control[] { connect, disconnect, test, finishReview } :
            new Control[] { connect, disconnect, test, import, edit, finishReview });
        layout.Controls.Add(actions, 0, 5);
        var automaticActions = new FlowLayoutPanel { AutoSize = true, Dock = DockStyle.Fill, Margin = new Padding(0, 0, 0, 7) };
        automaticActions.Controls.AddRange(brBrand ? new Control[] { enableAutomatic, disableAutomatic, forgetAccess } :
            new Control[] { enableAutomatic, disableAutomatic, updateErp, forgetAccess });
        layout.Controls.Add(automaticActions, 0, 6);
        state.Margin = new Padding(0, 5, 0, 8);
        layout.Controls.Add(state, 0, 7);
        layout.Controls.Add(log, 0, 8);
        Controls.Add(layout);
        browser.Items.AddRange(new object[] { "Automático", "Microsoft Edge", "Google Chrome", "Mozilla Firefox" });
        LoadProfile();
        if (automaticSaveSelected) automaticSave.Checked = true;
        LoadSavedAccess();
        connect.Click += delegate { StartWorker(false); };
        test.Click += delegate { StartWorker(true); };
        disconnect.Click += delegate { StopWorker(); };
        finishReview.Click += delegate { FinishReview(); };
        import.Click += delegate { ImportProfile(); };
        edit.Click += delegate { Process.Start(new ProcessStartInfo("notepad.exe", Quote(profilePath)) { UseShellExecute = true }); };
        enableAutomatic.Click += delegate { EnableAutomatic(); };
        disableAutomatic.Click += delegate { DisableAutomatic(); };
        updateErp.Click += delegate { SaveAutomaticErpAccess(); };
        forgetAccess.Click += delegate { ForgetSavedAccess(); };
        RefreshStartup();
        automaticStatus.Tick += delegate {
            if (disableAutomatic.Enabled != (worker == null && PilotStartup.IsEnabled(brBrand))) RefreshStartup();
            else ReadAutomaticStatus();
        };
        automaticStatus.Start();
        FormClosed += delegate { automaticStatus.Dispose(); };
        Activated += delegate { RefreshStartup(); };
        FormClosing += OnClosing;
    }

    private TableLayoutPanel Fields(string[] labels, Control[] fields)
    {
        var table = new TableLayoutPanel { Dock = DockStyle.Fill, AutoSize = true, ColumnCount = 2 };
        table.ColumnStyles.Add(new ColumnStyle(SizeType.AutoSize));
        table.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100));
        for (int index = 0; index < labels.Length; index++)
        {
            table.RowStyles.Add(new RowStyle(SizeType.AutoSize));
            table.Controls.Add(new Label {
                Text = labels[index], AutoSize = true, Anchor = AnchorStyles.Left, Margin = new Padding(0, 6, 12, 6)
            }, 0, index);
            fields[index].Dock = DockStyle.Fill;
            fields[index].Margin = new Padding(0, 4, 0, 4);
            table.Controls.Add(fields[index], 1, index);
        }
        return table;
    }

    private static string Quote(string value)
    {
        return "\"" + value.Replace("\"", "") + "\"";
    }

    private void InitializeProfile()
    {
        Directory.CreateDirectory(Path.GetDirectoryName(profilePath));
        if (File.Exists(profilePath)) return;
        if (brBrand)
        {
            File.WriteAllText(profilePath, "{\"url\":\"https://mobagilebrbrand.vercel.app/\",\"browser\":\"auto\"}", new UTF8Encoding(false));
            return;
        }
        string template = Path.Combine(AppDomain.CurrentDomain.BaseDirectory,
            "Nexo-Robo", "_internal", "config", "selenium.json");
        File.Copy(template, profilePath);
    }

    private Dictionary<string, object> ReadProfile()
    {
        return json.Deserialize<Dictionary<string, object>>(File.ReadAllText(profilePath, Encoding.UTF8));
    }

    private void LoadProfile()
    {
        try
        {
            var profile = ReadProfile();
            address.Text = profile.ContainsKey("url") ? Convert.ToString(profile["url"]) : "";
            string selected = profile.ContainsKey("browser") ? Convert.ToString(profile["browser"]) : "auto";
            browser.SelectedIndex = Math.Max(0, Array.IndexOf(BrowserIds, selected));
            object enabled;
            automaticSave.Checked = profile.TryGetValue("allow_submit", out enabled) && enabled is bool && (bool)enabled;
            object windowCount;
            if (!profile.TryGetValue("parallel_windows", out windowCount)) windowCount = brBrand ? (int)windows.Maximum : 1;
            windows.Value = windowCount is int && (int)windowCount >= windows.Minimum
                && (int)windowCount <= windows.Maximum ? (int)windowCount : windows.Minimum;
            ownCertificate.Checked = profile.ContainsKey("accept_insecure_certs") && profile["accept_insecure_certs"] is bool && (bool)profile["accept_insecure_certs"];
        }
        catch (Exception)
        {
            state.Text = "Confira o arquivo do perfil.";
            browser.SelectedIndex = 0;
        }
    }

    private bool ConfirmAutomaticSave()
    {
        if (brBrand || !automaticSave.Checked) return true;
        object enabled;
        if (ReadProfile().TryGetValue("allow_submit", out enabled) && enabled is bool && (bool)enabled) return true;
        return MessageBox.Show(this,
            "O Piloto poderá gravar pedidos válidos da fila no Protheus. Deseja ativar a gravação automática nesta máquina?",
            "Ativar gravação automática", MessageBoxButtons.YesNo, MessageBoxIcon.Warning,
            MessageBoxDefaultButton.Button2) == DialogResult.Yes;
    }

    private string SaveProfile(bool saveMode = false)
    {
        Uri uri;
        if (!Uri.TryCreate(address.Text.Trim(), UriKind.Absolute, out uri) ||
            (uri.Scheme != Uri.UriSchemeHttps && uri.Scheme != Uri.UriSchemeHttp) ||
            !String.IsNullOrEmpty(uri.UserInfo))
            throw new InvalidOperationException("Informe o endereço HTTP ou HTTPS do ERP.");
        var profile = ReadProfile();
        profile["url"] = uri.AbsoluteUri;
        profile["browser"] = BrowserIds[browser.SelectedIndex];
        profile["accept_insecure_certs"] = ownCertificate.Checked;
        if (saveMode)
        {
            profile["allow_submit"] = !brBrand && automaticSave.Checked;
            profile["parallel_windows"] = Decimal.ToInt32(windows.Value);
        }
        profile["headless"] = false;
        string temporary = profilePath + "." + Guid.NewGuid().ToString("N") + ".tmp";
        File.WriteAllText(temporary, json.Serialize(profile), new UTF8Encoding(false));
        try { File.Replace(temporary, profilePath, null); }
        finally { if (File.Exists(temporary)) File.Delete(temporary); }
        return uri.AbsoluteUri;
    }

    private void ImportProfile()
    {
        using (var picker = new OpenFileDialog { Filter = "Perfil Selenium (*.json)|*.json" })
        {
            if (picker.ShowDialog(this) != DialogResult.OK) return;
            try
            {
                if (new FileInfo(picker.FileName).Length > 1024 * 1024)
                    throw new InvalidOperationException("O perfil excede o limite de tamanho.");
                string contents = File.ReadAllText(picker.FileName, Encoding.UTF8);
                var profile = json.Deserialize<Dictionary<string, object>>(contents);
                if (profile == null || !profile.ContainsKey("prepare_steps") || !profile.ContainsKey("item_steps"))
                    throw new InvalidOperationException("Selecione um perfil do salesorderdesk.");
                profile["allow_submit"] = false;
                profile["headless"] = false;
                File.WriteAllText(profilePath, json.Serialize(profile), new UTF8Encoding(false));
                LoadProfile();
                Append("Perfil importado. Teste o navegador e conecte para verificar a configuração.");
            }
            catch (Exception)
            {
                MessageBox.Show(this, "Não foi possível importar o perfil. Confira o arquivo JSON.", Text);
            }
        }
    }

    private void SetBusy(bool busy)
    {
        connect.Enabled = test.Enabled = import.Enabled = edit.Enabled = !busy;
        email.Enabled = password.Enabled = empresa.Enabled = username.Enabled = totvsPassword.Enabled =
            sellerUsername.Enabled = sellerPassword.Enabled = !busy;
        address.Enabled = browser.Enabled = ownCertificate.Enabled = !busy;
        disconnect.Enabled = busy;
        finishReview.Visible = false;
        RefreshStartup();
    }

    private void RefreshStartup()
    {
        bool enabled = PilotStartup.IsEnabled(brBrand);
        enableAutomatic.Enabled = worker == null && !enabled;
        disableAutomatic.Enabled = worker == null && enabled;
        updateErp.Visible = enabled && !brBrand;
        updateErp.Enabled = worker == null && enabled;
        forgetAccess.Visible = !enabled && savedAccess.HasSavedAccess;
        forgetAccess.Enabled = worker == null;
        connect.Enabled = worker == null && !enabled;
        if (brBrand) test.Enabled = worker == null && !enabled;
        automaticSave.Enabled = worker == null && !enabled;
        showBrowser.Enabled = worker == null && !enabled;
        windows.Enabled = worker == null && !enabled;
        if (worker == null && enabled)
        {
            showBrowser.Checked = brBrand || PilotStartup.Visible;
            state.Text = showBrowser.Checked ? "Início automático configurado · navegador visível" :
                "Início automático configurado · segundo plano";
            ReadAutomaticStatus();
        }
        else if (worker == null && state.Text.StartsWith("Início automático configurado", StringComparison.Ordinal))
            state.Text = DisconnectedText();
    }

    private void ReadAutomaticStatus()
    {
        if (worker != null || !PilotStartup.IsEnabled(brBrand)) return;
        string latest = PilotStartup.ReadStatus(brBrand);
        if (String.IsNullOrWhiteSpace(latest) || latest == lastAutomaticStatus) return;
        lastAutomaticStatus = latest;
        Append(latest);
    }

    private string DisconnectedText()
    {
        return savedAccess.HasSavedAccess ? "Desconectado — acessos salvos neste Windows" : "Desconectado";
    }

    private void LoadSavedAccess()
    {
        var flow = savedAccess.Flow();
        email.Text = PilotAccess.Value(flow, "email");
        empresa.Text = PilotAccess.Value(flow, "empresa");
        Uri uri;
        if (Uri.TryCreate(address.Text.Trim(), UriKind.Absolute, out uri))
        {
            var erp = savedAccess.Erp(uri.AbsoluteUri);
            username.Text = PilotAccess.Value(erp, "username");
            sellerUsername.Text = PilotAccess.Value(erp, "seller_username");
        }
        if (savedAccess.HasSavedAccess && state.Text == "Desconectado") state.Text = DisconnectedText();
    }

    private void ForgetSavedAccess()
    {
        try
        {
            savedAccess.Forget();
            email.Clear(); empresa.Clear(); username.Clear(); sellerUsername.Clear();
            password.Clear(); totvsPassword.Clear(); sellerPassword.Clear();
            state.Text = DisconnectedText();
            RefreshStartup();
        }
        catch (Exception)
        {
            Append("Não foi possível remover os acessos salvos neste Windows.");
        }
    }

    private Dictionary<string, object> Credentials(string erpAddress)
    {
        var credentials = new Dictionary<string, object> {
            { "email", email.Text.Trim() }, { "empresa", empresa.Text.Trim() }, { "password", password.Text },
            { "username", username.Text.Trim() }, { "totvs_password", totvsPassword.Text },
            { "seller_username", sellerUsername.Text.Trim() }, { "seller_password", sellerPassword.Text }
        };
        savedAccess.Reuse(credentials, erpAddress);
        return credentials;
    }

    private void EnableAutomatic()
    {
        bool visible = brBrand || showBrowser.Checked;
        try
        {
            if (!visible && !PilotStartup.IsAdministrator())
            {
                MessageBox.Show(this, "Na janela de administrador, preencha os dados do Piloto e clique em Ativar início automático.", Text);
                using (PilotStartup.StartElevated(automaticSave.Checked ?
                    "--robo-configurar-inicio-envio" : "--robo-configurar-inicio")) {}
                return;
            }
            if (!ConfirmAutomaticSave()) return;
            string url = SaveProfile(saveMode: true);
            var credentials = Credentials(url);
            if (String.IsNullOrWhiteSpace(email.Text) || PilotAccess.Value(credentials, "password").Length == 0 ||
                !System.Text.RegularExpressions.Regex.IsMatch(empresa.Text.Trim(), @"^[1-9][0-9]{9}$"))
                throw new InvalidOperationException("Informe o e-mail, a senha e os 10 dígitos do código da empresa.");
            if (brBrand)
            {
                if (PilotAccess.Value(credentials, "username").Length == 0 || PilotAccess.Value(credentials, "totvs_password").Length == 0)
                    throw new InvalidOperationException("Informe o e-mail e a senha do portal Br Brand.");
            }
            else RequireErpAccess(credentials);
            credentials["erp_url"] = url;
            string windowsPassword = visible ? null : AskWindowsPassword();
            if (!visible && windowsPassword == null) return;
            PilotStartup.Enable(credentials, windowsPassword, visible, brBrand);
            password.Clear();
            totvsPassword.Clear();
            sellerPassword.Clear();
            Append(brBrand ? "O robô Br Brand conecta automaticamente ao entrar nesta conta do Windows." : visible ? "Início automático agendado. O navegador vai abrir nesta conta do Windows." :
                "Início automático agendado. O Piloto inicia em segundo plano quando o Windows ligar.");
        }
        catch (Exception ex)
        {
            MessageBox.Show(this, ex is InvalidOperationException ? ex.Message :
                (visible ? "O Agendador não conseguiu iniciar o Piloto nesta sessão. Confira as permissões da conta do Windows." :
                    "O Agendador não conseguiu iniciar o Piloto. Confira a senha da conta do Windows e as permissões da máquina."), Text);
        }
        RefreshStartup();
    }

    private string AskWindowsPassword()
    {
        using (var dialog = new Form {
            Text = "Autorizar inicialização automática", Width = 470, Height = 210,
            FormBorderStyle = FormBorderStyle.FixedDialog, StartPosition = FormStartPosition.CenterParent,
            MinimizeBox = false, MaximizeBox = false
        })
        using (var input = new TextBox { UseSystemPasswordChar = true, Dock = DockStyle.Top })
        {
            var content = new Panel { Dock = DockStyle.Fill, Padding = new Padding(14) };
            var instructions = new Label { Text = "Senha da conta do Windows (" + Environment.UserName + ")\nUse a senha da conta para iniciar sem login.", Dock = DockStyle.Top, Height = 55 };
            var confirm = new Button { Text = "Ativar", AutoSize = true, DialogResult = DialogResult.OK, Enabled = false };
            var cancel = new Button { Text = "Cancelar", AutoSize = true, DialogResult = DialogResult.Cancel };
            var buttons = new FlowLayoutPanel { Dock = DockStyle.Bottom, FlowDirection = FlowDirection.RightToLeft, Height = 40 };
            buttons.Controls.AddRange(new Control[] { confirm, cancel });
            content.Controls.Add(buttons);
            content.Controls.Add(input);
            content.Controls.Add(instructions);
            dialog.Controls.Add(content);
            dialog.AcceptButton = confirm;
            dialog.CancelButton = cancel;
            input.TextChanged += delegate { confirm.Enabled = input.Text.Length > 0; };
            dialog.Shown += delegate { input.Focus(); };
            return dialog.ShowDialog(this) == DialogResult.OK ? input.Text : null;
        }
    }

    private void RequireErpAccess(Dictionary<string, object> access)
    {
        var profile = ReadProfile();
        object enabled, login;
        if (!profile.TryGetValue("enabled", out enabled) || !(enabled is bool) || !(bool)enabled ||
            !profile.TryGetValue("login_steps", out login) || !(login is System.Collections.IEnumerable))
            throw new InvalidOperationException("Importe o perfil do Protheus antes de configurar o início automático.");
        var required = new Dictionary<string, string> {
            { "{{username}}", "username" }, { "{{password}}", "totvs_password" },
            { "{{seller_username}}", "seller_username" }, { "{{seller_password}}", "seller_password" }
        };
        foreach (object entry in (System.Collections.IEnumerable)login)
        {
            var step = entry as Dictionary<string, object>;
            string field;
            if (step != null && required.TryGetValue(PilotAccess.Value(step, "value"), out field) &&
                PilotAccess.Value(access, field).Length == 0)
                throw new InvalidOperationException(field.StartsWith("seller_", StringComparison.Ordinal) ?
                    "Informe o usuário e a senha da Identificação do Vendedor." : "Informe o usuário e a senha do Protheus.");
        }
    }

    private void SaveAutomaticErpAccess()
    {
        try
        {
            var scheduled = PilotStartup.AutomaticAccess();
            string previousUrl = PilotAccess.Value(scheduled, "erp_url");
            var profile = ReadProfile();
            Uri url;
            if (!Uri.TryCreate(address.Text.Trim(), UriKind.Absolute, out url) ||
                url.AbsoluteUri != PilotAccess.Value(profile, "url"))
                throw new InvalidOperationException("Use o mesmo endereço do perfil instalado antes de atualizar os acessos.");
            var access = Credentials(url.AbsoluteUri);
            if (previousUrl == "" || previousUrl == url.AbsoluteUri)
            {
                ReuseScheduledLogin(access, scheduled, "username", "totvs_password");
                ReuseScheduledLogin(access, scheduled, "seller_username", "seller_password");
            }
            RequireErpAccess(access);
            access["erp_url"] = url.AbsoluteUri;
            SaveProfile();
            bool scheduledToRun = PilotStartup.UpdateErpAccess(access);
            username.Text = PilotAccess.Value(access, "username");
            sellerUsername.Text = PilotAccess.Value(access, "seller_username");
            totvsPassword.Clear();
            sellerPassword.Clear();
            Append(scheduledToRun ? "Acessos do ERP atualizados. Acompanhe a conexão do Piloto abaixo." :
                "Acessos guardados. O Agendador do Windows não confirmou o início do Piloto.");
        }
        catch (Exception ex)
        {
            MessageBox.Show(this, ex is InvalidOperationException ? ex.Message :
                "Não foi possível atualizar os acessos nesta conta do Windows.", Text);
        }
    }

    private static void ReuseScheduledLogin(Dictionary<string, object> access, Dictionary<string, object> saved,
        string user, string secret)
    {
        string currentUser = PilotAccess.Value(access, user);
        string scheduledUser = PilotAccess.Value(saved, user);
        if (PilotAccess.Value(access, secret).Length == 0 && (currentUser.Length == 0 || currentUser == scheduledUser))
        {
            access[user] = scheduledUser;
            access[secret] = PilotAccess.Value(saved, secret);
        }
    }

    private void DisableAutomatic()
    {
        try
        {
            if (brBrand || PilotStartup.Visible || PilotStartup.IsAdministrator()) PilotStartup.Disable(brBrand);
            else using (PilotStartup.StartElevated("--robo-remover-inicio")) {}
        }
        catch (Exception) { MessageBox.Show(this, "Não foi possível desativar o início automático.", Text); }
        RefreshStartup();
    }

    private void StartWorker(bool diagnose)
    {
        if (worker != null) return;
        try
        {
            if (!diagnose && PilotStartup.IsEnabled(brBrand))
                throw new InvalidOperationException("Desative o início automático para conectar o Piloto manualmente.");
            if (!diagnose && !ConfirmAutomaticSave()) return;
            workerErpAddress = SaveProfile(saveMode: !diagnose);
            var credentials = Credentials(workerErpAddress);
            if (!diagnose && (String.IsNullOrWhiteSpace(email.Text) || PilotAccess.Value(credentials, "password").Length == 0))
                throw new InvalidOperationException("Informe o e-mail e a senha da conta salesorderdesk.");
            credentials["command"] = diagnose ? "diagnose" : "connect";
            credentials["verify_erp_access"] = !diagnose && savedAccess.NeedsErpCheck(credentials, workerErpAddress);
            var process = new Process { StartInfo = PilotStartup.WorkerInfo(brBrand), EnableRaisingEvents = true };
            process.OutputDataReceived += delegate(object sender, DataReceivedEventArgs args)
            {
                if (!String.IsNullOrEmpty(args.Data)) Post(delegate { Receive(process, args.Data); });
            };
            process.ErrorDataReceived += delegate(object sender, DataReceivedEventArgs args)
            {
                if (!String.IsNullOrEmpty(args.Data)) Trace.TraceError("O robô registrou uma mensagem técnica.");
            };
            process.Exited += delegate
            {
                process.WaitForExit();
                Post(delegate { Ended(process); });
            };
            worker = process;
            workerCredentials = credentials;
            failed = false;
            accessChecked = false;
            SetBusy(true);
            state.Text = diagnose ? (brBrand ? "Testando acesso ao Mobagile…" : "Testando acesso ao ERP…") : "Conectando…";
            process.Start();
            process.BeginOutputReadLine();
            process.BeginErrorReadLine();
            process.StandardInput.WriteLine(json.Serialize(credentials));
            process.StandardInput.Flush();
        }
        catch (Exception ex)
        {
            if (worker != null)
            {
                worker.Dispose();
                worker = null;
            }
            workerCredentials = null;
            SetBusy(false);
            state.Text = DisconnectedText();
            MessageBox.Show(this, ex is InvalidOperationException ? ex.Message : "Não foi possível iniciar o robô. Confira a instalação e o perfil.", Text);
        }
    }

    private void Receive(Process process, string line)
    {
        if (worker != process) return;
        try
        {
            var message = json.Deserialize<Dictionary<string, object>>(line);
            string kind = Convert.ToString(message["event"]);
            if (message.ContainsKey("message")) Append(Convert.ToString(message["message"]));
            if (kind == "flow_access_checked" || kind == "access_checked") RememberVerifiedAccess(kind, message);
            if (kind == "connected")
            {
                bool ready = Convert.ToBoolean(message["ready"]);
                bool saving = message.ContainsKey("automatic_save") && Convert.ToBoolean(message["automatic_save"]);
                int activeWindows = message.ContainsKey("parallel_windows") ? Convert.ToInt32(message["parallel_windows"]) : 1;
                state.Text = !ready ? "Conectado — configuração pendente" :
                    activeWindows > 1 ? String.Format("Conectado — até {0} janelas{1}", activeWindows,
                        saving ? " · gravação automática" : "") :
                    saving ? "Conectado — gravação automática ativa" : "Conectado — aguardando um pedido";
                password.Clear();
                totvsPassword.Clear();
                sellerPassword.Clear();
                workerCredentials = null;
                var issues = message["issues"] as System.Collections.IEnumerable;
                if (issues != null) foreach (object issue in issues) Append(Convert.ToString(issue));
            }
            if (kind == "diagnosis" || kind == "access_checked")
            {
                accessChecked = workerCredentials != null && PilotAccess.Value(workerCredentials, "command") == "diagnose";
                state.Text = brBrand ? "Acesso ao Mobagile verificado" :
                    kind == "access_checked" ? "Acesso ao ERP verificado" : "Endereço do ERP verificado";
            }
            if (kind == "paused")
            {
                if (windows.Value == 1)
                {
                    state.Text = brBrand ? "Conectado — pedido em conferência no Mobagile" : "Conectado — pedido em conferência no Protheus";
                    finishReview.Visible = finishReview.Enabled = disconnect.Enabled;
                }
            }
            if (kind == "resumed")
            {
                if (windows.Value == 1) state.Text = "Conectado — aguardando um pedido";
                finishReview.Visible = false;
            }
            if (kind == "review_error")
            {
                state.Text = brBrand ? "Conectado — pedido em conferência no Mobagile" : "Conectado — pedido em conferência no Protheus";
                finishReview.Enabled = disconnect.Enabled;
            }
            if (kind == "error") { state.Text = "Confira a mensagem do robô"; failed = true; }
            if (kind == "disconnected") state.Text = DisconnectedText();
        }
        catch (Exception) { Trace.TraceError("Resposta técnica inválida do robô."); }
    }

    private void RememberVerifiedAccess(string kind, Dictionary<string, object> message)
    {
        if (workerCredentials == null) return;
        try
        {
            bool saved = kind == "flow_access_checked" ? savedAccess.RememberFlow(workerCredentials) :
                savedAccess.RememberErp(workerCredentials, workerErpAddress,
                    message.ContainsKey("protheus") && Convert.ToBoolean(message["protheus"]),
                    message.ContainsKey("seller") && Convert.ToBoolean(message["seller"]));
            if (saved) Append(kind == "flow_access_checked" ? "Acesso do SOD protegido neste Windows." :
                "Acessos verificados do ERP protegidos neste Windows.");
        }
        catch (Exception)
        {
            Append("O acesso foi confirmado, mas não foi possível guardá-lo neste Windows.");
        }
    }

    private void Append(string text)
    {
        if (log.Lines.Length > 150) log.Clear();
        log.AppendText(DateTime.Now.ToString("HH:mm:ss") + "  " + text + Environment.NewLine);
    }

    private void Post(Action action)
    {
        if (!IsDisposed && IsHandleCreated)
        {
            try { BeginInvoke(action); }
            catch (InvalidOperationException) {}
        }
    }

    private void StopWorker()
    {
        if (worker == null) return;
        disconnect.Enabled = false;
        finishReview.Enabled = false;
        state.Text = "Encerrando após a operação em andamento…";
        try
        {
            worker.StandardInput.WriteLine("{\"command\":\"stop\"}");
            worker.StandardInput.Flush();
        }
        catch (IOException) {}
    }

    private void FinishReview()
    {
        if (worker == null) return;
        try
        {
            worker.StandardInput.WriteLine("{\"command\":\"finish_review\"}");
            worker.StandardInput.Flush();
            finishReview.Enabled = false;
            state.Text = "Conectado — fechando a ficha sem salvar…";
        }
        catch (IOException)
        {
            Append("Não foi possível solicitar o encerramento da conferência.");
        }
    }

    private void Ended(Process process)
    {
        if (worker != process) return;
        if (process.ExitCode != 0 && !failed) Append("O robô encerrou com falha. Confira o perfil e a conexão.");
        worker = null;
        workerCredentials = null;
        SetBusy(false);
        if (!failed && !accessChecked) state.Text = DisconnectedText();
        process.Dispose();
        if (closeWhenStopped) Close();
    }

    private void OnClosing(object sender, FormClosingEventArgs args)
    {
        if (worker == null || args.CloseReason == CloseReason.WindowsShutDown) return;
        args.Cancel = true;
        closeWhenStopped = true;
        StopWorker();
    }
}
