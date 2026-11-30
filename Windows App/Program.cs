using System;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Windows;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.Wpf;

internal static class Program
{
    [STAThread]
    public static void Main()
    {
        var origin = Assembly.GetExecutingAssembly().GetCustomAttributes<AssemblyMetadataAttribute>()
            .Single(a => a.Key == "StillframeSiteUrl").Value!;
        var dashboard = new Uri(new Uri(origin), "/admin");
        var window = new Window { Title = "Stillframe Admin", Width = 1100, Height = 800 };
        var browser = new WebView2();
        window.Content = browser;
        window.Loaded += async (_, _) =>
        {
            try
            {
                var profile = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                    "Stillframe Admin", dashboard.IdnHost + "-" + dashboard.Port);
                var environment = await CoreWebView2Environment.CreateAsync(null, profile);
                await browser.EnsureCoreWebView2Async(environment);
                bool Allowed(string url) => Uri.TryCreate(url, UriKind.Absolute, out var uri)
                    && uri.UserInfo.Length == 0 && uri.GetLeftPart(UriPartial.Authority) == dashboard.GetLeftPart(UriPartial.Authority);
                var core = browser.CoreWebView2;
                core.NavigationStarting += (_, e) => e.Cancel = !Allowed(e.Uri);
                core.NewWindowRequested += (_, e) =>
                {
                    e.Handled = true;
                    if (Allowed(e.Uri)) core.Navigate(e.Uri);
                };
                await core.AddScriptToExecuteOnDocumentCreatedAsync($$$"""
                    (() => {
                        if (window !== window.top || location.origin !== {{{System.Text.Json.JsonSerializer.Serialize(dashboard.GetLeftPart(UriPartial.Authority))}}} ||
                            !/^\/admin(?:\/|$)/.test(location.pathname)) return;

                        const key = "gallery-session";
                        const savedKey = "stillframe-admin-session";
                        const store = window.sessionStorage;
                        const saved = localStorage.getItem(savedKey);
                        if (saved) store.setItem(key, saved);

                        // The dashboard sets this key on login and removes it on logout or expiry.
                        const originalWrite = Storage.prototype.setItem;
                        const originalRemove = Storage.prototype.removeItem;
                        const write = store.setItem.bind(store);
                        const remove = store.removeItem.bind(store);
                        Object.defineProperties(store.constructor.prototype, {
                            setItem: { configurable: true, writable: true, value: function(name, value) {
                                if (this !== store) return originalWrite.call(this, name, value);
                                write(name, value);
                                if (name === key) originalWrite.call(localStorage, savedKey, value);
                            } },
                            removeItem: { configurable: true, writable: true, value: function(name) {
                                if (this !== store) return originalRemove.call(this, name);
                                remove(name);
                                if (name === key) originalRemove.call(localStorage, savedKey);
                            } }
                        });
                    })();
                    """);
                core.Navigate(dashboard.AbsoluteUri);
            }
            catch (Exception error)
            {
                MessageBox.Show(window, error.Message, "Could not open Stillframe Admin");
                window.Close();
            }
        };
        window.Closed += (_, _) => browser.Dispose();
        new Application().Run(window);
    }
}

