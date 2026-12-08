using System;
using System.Collections.Generic;
using System.IO;
using System.Security.Cryptography;

internal sealed class PilotAccess
{
    private static readonly string[] FlowFields = { "email", "empresa", "password" };
    private readonly string flowPath;
    private readonly string erpPath;

    internal PilotAccess(string directory)
    {
        flowPath = Path.Combine(directory, "acesso-fluxo.dat");
        erpPath = Path.Combine(directory, "acesso-erp.dat");
    }

    internal bool HasSavedAccess { get { return File.Exists(flowPath) || File.Exists(erpPath); } }

    internal static string Value(Dictionary<string, object> values, string key)
    {
        object value;
        return values.TryGetValue(key, out value) ? Convert.ToString(value) : "";
    }

    private static Dictionary<string, object> Load(string path)
    {
        try
        {
            if (File.Exists(path)) return PilotStartup.ReadCredentials(path) ?? new Dictionary<string, object>();
        }
        catch (Exception ex)
        {
            if (!(ex is IOException || ex is UnauthorizedAccessException || ex is CryptographicException ||
                ex is ArgumentException || ex is InvalidOperationException)) throw;
        }
        return new Dictionary<string, object>();
    }

    internal Dictionary<string, object> Flow() { return Load(flowPath); }

    internal Dictionary<string, object> Erp(string address)
    {
        var saved = Load(erpPath);
        return address.Length > 0 && Value(saved, "url") == address ? saved : new Dictionary<string, object>();
    }

    internal void Reuse(Dictionary<string, object> credentials, string address)
    {
        var flow = Flow();
        if (String.Equals(Value(flow, "email"), Value(credentials, "email"), StringComparison.OrdinalIgnoreCase) &&
            Value(flow, "empresa") == Value(credentials, "empresa") && Value(credentials, "password").Length == 0)
            credentials["password"] = Value(flow, "password");
        var erp = Erp(address);
        ReuseErpPassword(credentials, erp, "username", "totvs_password");
        ReuseErpPassword(credentials, erp, "seller_username", "seller_password");
    }

    private static void ReuseErpPassword(Dictionary<string, object> current, Dictionary<string, object> saved,
        string username, string password)
    {
        if (Value(current, username) == Value(saved, username) && Value(current, password).Length == 0)
            current[password] = Value(saved, password);
    }

    internal bool NeedsErpCheck(Dictionary<string, object> credentials, string address)
    {
        var saved = Erp(address);
        return NewPassword(credentials, saved, "username", "totvs_password") ||
            NewPassword(credentials, saved, "seller_username", "seller_password");
    }

    private static bool NewPassword(Dictionary<string, object> current, Dictionary<string, object> saved,
        string username, string password)
    {
        return Value(current, password).Length > 0 &&
            (Value(current, username) != Value(saved, username) || Value(current, password) != Value(saved, password));
    }

    internal bool RememberFlow(Dictionary<string, object> credentials)
    {
        var verified = new Dictionary<string, object>();
        foreach (string field in FlowFields) verified[field] = Value(credentials, field);
        if (Value(verified, "email").Length == 0 || Value(verified, "password").Length == 0) return false;
        return Save(flowPath, verified);
    }

    internal bool RememberErp(Dictionary<string, object> credentials, string address, bool protheus, bool seller)
    {
        var verified = Erp(address);
        if (protheus)
        {
            verified["username"] = Value(credentials, "username");
            verified["totvs_password"] = Value(credentials, "totvs_password");
        }
        if (seller)
        {
            verified["seller_username"] = Value(credentials, "seller_username");
            verified["seller_password"] = Value(credentials, "seller_password");
        }
        if (!protheus && !seller) return false;
        verified["url"] = address;
        return Save(erpPath, verified);
    }

    private static bool Save(string path, Dictionary<string, object> verified)
    {
        var current = Load(path);
        bool changed = current.Count != verified.Count;
        foreach (var pair in verified) changed |= Value(current, pair.Key) != Convert.ToString(pair.Value);
        if (!changed) return false;
        PilotStartup.SaveCredentials(path, verified, File.Exists(path));
        return true;
    }

    internal void Forget()
    {
        File.Delete(flowPath);
        File.Delete(erpPath);
    }
}
