// Test-only desktop host. Has no proxy settings of its own.
using System;
using System.Windows.Forms;
using Microsoft.Web.WebView2.WinForms;
class Embedded {
    [STAThread]
    public static void Main() {
        using (var form = new Form { ShowInTaskbar = false, Opacity = 0 })
        using (var view = new WebView2 { Dock = DockStyle.Fill }) {
            form.Controls.Add(view);
            var timeout = new Timer { Interval = 25000 };
            timeout.Tick += (s,e) => form.Close();
            timeout.Start();
            view.NavigationCompleted += (s,e) => form.BeginInvoke(new Action(form.Close));
            form.Shown += (s,e) => view.Source = new Uri("http://appproxy-proof.invalid/web");
            Application.Run(form);
        }
    }
}
