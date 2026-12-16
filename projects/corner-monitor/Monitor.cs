using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Management;
using System.Runtime.InteropServices;
using System.Threading;
using System.Threading.Tasks;
using System.Windows.Forms;
using Microsoft.Win32;

namespace CornerMonitor
{
    public sealed class Gpu
    {
        public string Id, Name, Note;
        public uint Vendor;
        public double? Load, Temperature, Watts, UsedMb, TotalMb, SharedMb;
        public Gpu Copy() { return (Gpu)MemberwiseClone(); }
    }
    public sealed class Snapshot
    {
        public string CpuName = "Определение процессора…";
        public int Threads = Environment.ProcessorCount;
        public double? CpuLoad, RamUsed, RamTotal;
        public List<Gpu> Gpus = new List<Gpu>();
        public DateTime Time = DateTime.MinValue;
    }
    internal static class Native
    {
        [DllImport("kernel32.dll", SetLastError = true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        internal static extern bool GetSystemTimes(out long idle, out long kernel, out long user);
        [StructLayout(LayoutKind.Sequential)]
        internal sealed class Memory
        {
            public uint Length = (uint)Marshal.SizeOf(typeof(Memory));
            public uint Load;
            public ulong TotalPhysical, AvailablePhysical, TotalPage, AvailablePage, TotalVirtual, AvailableVirtual, Extended;
        }
        [DllImport("kernel32.dll", SetLastError = true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        internal static extern bool GlobalMemoryStatusEx([In, Out] Memory value);
        [DllImport("user32.dll")]
        internal static extern bool SetProcessDPIAware();
        [DllImport("dxgi.dll")]
        private static extern int CreateDXGIFactory1(ref Guid iid, out IntPtr factory);
        [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
        private struct Description
        {
            [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 128)] public string Name;
            public uint Vendor, Device, Subsystem, Revision;
            public UIntPtr DedicatedVideo, DedicatedSystem, SharedSystem;
            public uint LuidLow;
            public int LuidHigh;
            public uint Flags;
        }
        [UnmanagedFunctionPointer(CallingConvention.StdCall)]
        private delegate int EnumAdapters(IntPtr self, uint index, out IntPtr adapter);
        [UnmanagedFunctionPointer(CallingConvention.StdCall)]
        private delegate int GetDescription(IntPtr self, out Description desc);
        private static Delegate Slot(IntPtr obj, int slot, Type type)
        {
            return Marshal.GetDelegateForFunctionPointer(Marshal.ReadIntPtr(Marshal.ReadIntPtr(obj), slot * IntPtr.Size), type);
        }
        internal static List<Gpu> Adapters()
        {
            var result = new List<Gpu>();
            IntPtr factory = IntPtr.Zero;
            try
            {
                Guid iid = new Guid("770aae78-f26f-4dba-a829-253c83d1b387");
                if (CreateDXGIFactory1(ref iid, out factory) < 0) return result;
                var enumerate = (EnumAdapters)Slot(factory, 12, typeof(EnumAdapters));
                for (uint i = 0; i < 32; i++)
                {
                    IntPtr adapter;
                    if (enumerate(factory, i, out adapter) < 0) break;
                    try
                    {
                        Description desc;
                        if (((GetDescription)Slot(adapter, 10, typeof(GetDescription)))(adapter, out desc) < 0 || (desc.Flags & 2) != 0) continue;
                        result.Add(new Gpu {
                            Id = "luid_0x" + unchecked((uint)desc.LuidHigh).ToString("x8") + "_0x" + desc.LuidLow.ToString("x8"),
                            Name = desc.Name.Trim(), Vendor = desc.Vendor,
                            TotalMb = desc.DedicatedVideo.ToUInt64() / 1048576.0,
                            Note = "Windows / WDDM"
                        });
                    }
                    finally { Marshal.Release(adapter); }
                }
            }
            catch { }
            finally { if (factory != IntPtr.Zero) Marshal.Release(factory); }
            return result;
        }
    }
    internal sealed class Sampler
    {
        private long previousIdle, previousKernel, previousUser;
        private bool primed, initialized;
        private string cpuName = "Процессор", smi;
        private List<Gpu> adapters = new List<Gpu>();
        private List<Gpu> knownNvidia = new List<Gpu>();
        private DateTime retryWmi = DateTime.MinValue;
        private static readonly CultureInfo Invariant = CultureInfo.InvariantCulture;

        private static List<Dictionary<string, object>> Query(string query)
        {
            var result = new List<Dictionary<string, object>>();
            var options = new EnumerationOptions { ReturnImmediately = true, Rewindable = false, Timeout = TimeSpan.FromSeconds(2) };
            using (var search = new ManagementObjectSearcher(new ManagementScope(@"root\cimv2"), new ObjectQuery(query), options))
            using (var items = search.Get())
            {
                foreach (ManagementObject row in items)
                using (row)
                {
                    var values = new Dictionary<string, object>(StringComparer.OrdinalIgnoreCase);
                    foreach (PropertyData property in row.Properties) values[property.Name] = property.Value;
                    result.Add(values);
                }
            }
            return result;
        }
        private static string FindSmi()
        {
            var candidates = new List<string> {
                Path.Combine(Environment.SystemDirectory, "nvidia-smi.exe"),
                Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles), @"NVIDIA Corporation\NVSMI\nvidia-smi.exe")
            };
            foreach (string folder in (Environment.GetEnvironmentVariable("PATH") ?? "").Split(';'))
            {
                try { if (!String.IsNullOrWhiteSpace(folder)) candidates.Add(Path.Combine(folder.Trim().Trim('"'), "nvidia-smi.exe")); }
                catch { }
            }
            return candidates.FirstOrDefault(File.Exists);
        }
        private void Initialize()
        {
            smi = FindSmi();
            adapters = Native.Adapters();
            try
            {
                using (var key = Registry.LocalMachine.OpenSubKey(@"HARDWARE\DESCRIPTION\System\CentralProcessor\0"))
                    if (key != null) cpuName = Convert.ToString(key.GetValue("ProcessorNameString", "Процессор")).Trim();
            }
            catch { }
            // Metadata fallback only: never assign an adapter's counters to another card.
            if (adapters.Count == 0)
            {
                try
                {
                    foreach (var row in Query("SELECT Name, PNPDeviceID FROM Win32_VideoController"))
                    {
                        string pnp = Convert.ToString(row["PNPDeviceID"]);
                        if (!pnp.StartsWith("PCI", StringComparison.OrdinalIgnoreCase)) continue;
                        adapters.Add(new Gpu { Name = Convert.ToString(row["Name"]), Id = pnp,
                            Vendor = pnp.IndexOf("VEN_10DE", StringComparison.OrdinalIgnoreCase) >= 0 ? 0x10deU : 0U,
                            Note = "Счётчики недоступны" });
                    }
                }
                catch { }
            }
            initialized = true;
        }
        internal static double? Number(string text)
        {
            double value;
            return Double.TryParse(text.Trim(), NumberStyles.Float, Invariant, out value) && !Double.IsNaN(value) && !Double.IsInfinity(value) && value >= 0 ? (double?)value : null;
        }
        private List<Gpu> Nvidia()
        {
            if (smi == null) return null;
            try
            {
                using (var process = new Process())
                {
                    process.StartInfo = new ProcessStartInfo {
                        FileName = smi,
                        Arguments = "--query-gpu=uuid,name,utilization.gpu,temperature.gpu,memory.used,memory.total,power.draw --format=csv,noheader,nounits",
                        UseShellExecute = false, CreateNoWindow = true,
                        RedirectStandardOutput = true, RedirectStandardError = true
                    };
                    process.Start();
                    Task<string> output = process.StandardOutput.ReadToEndAsync();
                    Task<string> error = process.StandardError.ReadToEndAsync();
                    if (!process.WaitForExit(2500))
                    {
                        try { process.Kill(); } catch { }
                        return null;
                    }
                    if (process.ExitCode != 0 || !output.Wait(500)) return null;
                    var result = new List<Gpu>();
                    foreach (string line in output.Result.Split(new[] { '\r', '\n' }, StringSplitOptions.RemoveEmptyEntries))
                    {
                        string[] p = line.Split(',').Select(x => x.Trim()).ToArray();
                        if (p.Length != 7 || !p[0].StartsWith("GPU-", StringComparison.OrdinalIgnoreCase)) continue;
                        result.Add(new Gpu { Id = p[0], Name = p[1], Vendor = 0x10de,
                            Load = Number(p[2]), Temperature = Number(p[3]), UsedMb = Number(p[4]), TotalMb = Number(p[5]), Watts = Number(p[6]), Note = "NVIDIA" });
                    }
                    return result.Count > 0 ? result : null;
                }
            }
            catch { return null; }
        }
        private void WindowsGpu(List<Gpu> targets)
        {
            if (targets.Count == 0 || DateTime.UtcNow < retryWmi) return;
            bool success = false;
            try
            {
                var rows = Query("SELECT Name, UtilizationPercentage FROM Win32_PerfFormattedData_GPUPerformanceCounters_GPUEngine");
                foreach (Gpu gpu in targets)
                {
                    if (!gpu.Id.StartsWith("luid_")) continue;
                    var engines = new Dictionary<string, double>();
                    foreach (var row in rows)
                    {
                        string name = Convert.ToString(row["Name"]).ToLowerInvariant();
                        int start = name.IndexOf(gpu.Id, StringComparison.OrdinalIgnoreCase);
                        if (start < 0) continue;
                        string engine = name.Substring(start); // Sum processes per physical engine, then take the busiest engine.
                        double value = Convert.ToDouble(row["UtilizationPercentage"], Invariant);
                        if (!engines.ContainsKey(engine)) engines[engine] = 0;
                        engines[engine] += value;
                    }
                    if (engines.Count > 0) gpu.Load = Math.Max(0, Math.Min(100, engines.Values.Max()));
                }
                success = true;
            }
            catch { }
            try
            {
                var rows = Query("SELECT Name, DedicatedUsage, SharedUsage FROM Win32_PerfFormattedData_GPUPerformanceCounters_GPUAdapterMemory");
                foreach (Gpu gpu in targets)
                {
                    var matches = rows.Where(row => Convert.ToString(row["Name"]).IndexOf(gpu.Id, StringComparison.OrdinalIgnoreCase) >= 0).ToList();
                    if (matches.Count == 0) continue;
                    gpu.UsedMb = matches.Sum(row => Convert.ToDouble(row["DedicatedUsage"], Invariant)) / 1048576.0;
                    gpu.SharedMb = matches.Sum(row => Convert.ToDouble(row["SharedUsage"], Invariant)) / 1048576.0;
                }
                success = true;
            }
            catch { }
            if (!success) retryWmi = DateTime.UtcNow.AddSeconds(30);
        }
        public Snapshot Sample()
        {
            if (!initialized) Initialize();
            var result = new Snapshot { CpuName = cpuName };
            long idle, kernel, user;
            if (Native.GetSystemTimes(out idle, out kernel, out user))
            {
                long total = (kernel - previousKernel) + (user - previousUser);
                if (primed && total > 0) result.CpuLoad = Math.Max(0, Math.Min(100, 100.0 * (total - (idle - previousIdle)) / total));
                previousIdle = idle; previousKernel = kernel; previousUser = user; primed = true;
            }
            var memory = new Native.Memory();
            if (Native.GlobalMemoryStatusEx(memory))
            {
                result.RamTotal = memory.TotalPhysical / 1073741824.0;
                result.RamUsed = (memory.TotalPhysical - memory.AvailablePhysical) / 1073741824.0;
            }
            var nvidia = Nvidia();
            if (nvidia != null)
            {
                // Keep selection stable when the driver changes enumeration order.
                if (knownNvidia.Count > 0)
                    nvidia = nvidia.OrderBy(g => { int i = knownNvidia.FindIndex(k => k.Id == g.Id); return i < 0 ? Int32.MaxValue : i; }).ToList();
                knownNvidia = nvidia.Select(g => g.Copy()).ToList();
                result.Gpus.AddRange(nvidia);
            }
            else if (knownNvidia.Count > 0)
            {
                foreach (Gpu known in knownNvidia)
                    result.Gpus.Add(new Gpu { Id = known.Id, Name = known.Name, Vendor = known.Vendor, Note = "Нет свежих данных NVIDIA" });
            }
            var others = adapters.Where(g => (nvidia == null && knownNvidia.Count == 0) || g.Vendor != 0x10de).Select(g => g.Copy()).ToList();
            WindowsGpu(others);
            result.Gpus.AddRange(others);
            result.Time = DateTime.Now;
            return result;
        }
    }
    internal sealed class Widget : Form
    {
        private const int BaseWidth = 320, BaseHeight = 482;
        private readonly Sampler sampler = new Sampler();
        private Snapshot latest = new Snapshot();
        private Task<Snapshot> pending;
        private readonly System.Windows.Forms.Timer timer = new System.Windows.Forms.Timer();
        private readonly NotifyIcon tray = new NotifyIcon();
        private readonly ContextMenuStrip menu = new ContextMenuStrip();
        private readonly string settingsPath;
        private float scale = 1;
        private int screenIndex;
        private string screenName = "";
        private int interval = 2000;
        private bool closing;
        private DateTime nextSample = DateTime.MinValue;
        private readonly int[] slots = new[] { 0, 1 };
        private readonly Color foreground = ColorTranslator.FromHtml("#EBF1F8");
        private readonly Color muted = ColorTranslator.FromHtml("#91A1B5");
        private readonly Color cyan = ColorTranslator.FromHtml("#50D9ED");
        private readonly Color purple = ColorTranslator.FromHtml("#B697FC");
        private readonly Color green = ColorTranslator.FromHtml("#79DDA4");

        internal Widget()
        {
            Text = "Corner Monitor";
            FormBorderStyle = FormBorderStyle.None;
            StartPosition = FormStartPosition.Manual;
            ShowInTaskbar = false; TopMost = true;
            DoubleBuffered = true;
            BackColor = ColorTranslator.FromHtml("#101823");
            Opacity = 0.96;
            settingsPath = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "CornerMonitor", "settings.txt");
            ReadSettings();
            using (Graphics g = CreateGraphics()) scale = Math.Max(1, g.DpiX / 96f);
            ClientSize = new Size((int)(BaseWidth * scale), (int)(BaseHeight * scale));
            ContextMenuStrip = menu;
            menu.Opening += delegate { BuildMenu(); };
            tray.Icon = SystemIcons.Application;
            tray.Text = "CPU · GPU 1 · GPU 2 · RAM";
            tray.ContextMenuStrip = menu;
            tray.DoubleClick += delegate { Visible = !Visible; if (Visible) DockCorner(); };
            tray.Visible = true;
            timer.Interval = 200;
            timer.Tick += Tick;
            Shown += delegate { DockCorner(); timer.Start(); Tick(this, EventArgs.Empty); };
            SystemEvents.DisplaySettingsChanged += DisplayChanged;
            FormClosed += delegate {
                closing = true; timer.Stop(); timer.Dispose();
                SystemEvents.DisplaySettingsChanged -= DisplayChanged;
                tray.Visible = false; tray.Dispose(); menu.Dispose();
            };
        }
        private void DisplayChanged(object sender, EventArgs e)
        {
            if (!closing && IsHandleCreated) BeginInvoke((Action)DockCorner);
        }
        private void DockCorner()
        {
            var screens = Screen.AllScreens;
            int found = Array.FindIndex(screens, s => s.DeviceName == screenName);
            screenIndex = found >= 0 ? found : Array.FindIndex(screens, s => s.Primary);
            if (screenIndex < 0) screenIndex = 0;
            Rectangle area = screens[screenIndex].WorkingArea;
            Location = new Point(Math.Max(area.Left, area.Right - Width - 16), area.Top + 16);
        }
        private void Tick(object sender, EventArgs e)
        {
            if (pending != null && pending.IsCompleted)
            {
                if (pending.Status == TaskStatus.RanToCompletion) latest = pending.Result;
                else { var ignored = pending.Exception; }
                pending = null;
                nextSample = DateTime.UtcNow.AddMilliseconds(interval);
                Invalidate();
            }
            if (pending == null && DateTime.UtcNow >= nextSample) pending = Task.Run(() => sampler.Sample());
            // Redraw age indicator even if a driver call is slow; the window remains responsive.
            if (latest.Time != DateTime.MinValue && (DateTime.Now - latest.Time).TotalSeconds > 8) Invalidate();
        }
        private void ReadSettings()
        {
            try
            {
                if (!File.Exists(settingsPath)) return;
                foreach (string line in File.ReadAllLines(settingsPath))
                {
                    string[] pair = line.Split(new[] { '=' }, 2);
                    if (pair.Length != 2) continue;
                    int integer; double number;
                    if (pair[0] == "screen") screenName = pair[1];
                    if (pair[0] == "interval" && Int32.TryParse(pair[1], out integer)) interval = Math.Max(1000, Math.Min(10000, integer));
                    if (pair[0] == "opacity" && Double.TryParse(pair[1], NumberStyles.Float, CultureInfo.InvariantCulture, out number)) Opacity = Math.Max(.5, Math.Min(1, number));
                    if (pair[0] == "gpu1" && Int32.TryParse(pair[1], out integer)) slots[0] = Math.Max(0, integer);
                    if (pair[0] == "gpu2" && Int32.TryParse(pair[1], out integer)) slots[1] = Math.Max(0, integer);
                }
            }
            catch { }
        }
        private void SaveSettings()
        {
            try
            {
                Directory.CreateDirectory(Path.GetDirectoryName(settingsPath));
                File.WriteAllLines(settingsPath, new[] {
                    "screen=" + screenName, "interval=" + interval,
                    "opacity=" + Opacity.ToString(CultureInfo.InvariantCulture), "gpu1=" + slots[0], "gpu2=" + slots[1]
                });
            }
            catch { }
        }
        private ToolStripMenuItem Item(string title, Action action, bool selected)
        {
            var item = new ToolStripMenuItem(title) { Checked = selected };
            item.Click += delegate { action(); SaveSettings(); Invalidate(); };
            return item;
        }
        private void BuildMenu()
        {
            menu.Items.Clear();
            menu.Items.Add(Item(Visible ? "Скрыть виджет" : "Показать виджет", () => { Visible = !Visible; if (Visible) DockCorner(); }, false));
            menu.Items.Add(Item("Поверх окон", () => TopMost = !TopMost, TopMost));
            var displays = new ToolStripMenuItem("Монитор");
            var screens = Screen.AllScreens;
            for (int i = 0; i < screens.Length; i++)
            {
                int index = i;
                displays.DropDownItems.Add(Item("Монитор " + (i + 1) + (screens[i].Primary ? " · основной" : ""), () => { screenName = screens[index].DeviceName; DockCorner(); }, screenIndex == i));
            }
            menu.Items.Add(displays);
            var opacity = new ToolStripMenuItem("Непрозрачность");
            foreach (double value in new[] { 1.0, .96, .85, .7 })
            {
                double choice = value;
                opacity.DropDownItems.Add(Item((int)(value * 100) + "%", () => Opacity = choice, Math.Abs(Opacity - value) < .01));
            }
            menu.Items.Add(opacity);
            var refresh = new ToolStripMenuItem("Пауза между опросами");
            foreach (int value in new[] { 1000, 2000, 5000 })
            {
                int choice = value;
                refresh.DropDownItems.Add(Item(value / 1000 + " сек.", () => interval = choice, value == interval));
            }
            menu.Items.Add(refresh);
            for (int slot = 0; slot < 2; slot++)
            {
                int targetSlot = slot;
                var select = new ToolStripMenuItem("GPU " + (slot + 1) + " · выбрать карту");
                for (int i = 0; i < latest.Gpus.Count; i++)
                {
                    int index = i;
                    select.DropDownItems.Add(Item((i + 1) + ". " + latest.Gpus[i].Name, () => {
                        int old = slots[targetSlot];
                        if (slots[1 - targetSlot] == index) slots[1 - targetSlot] = old;
                        slots[targetSlot] = index;
                    }, slots[slot] == i));
                }
                menu.Items.Add(select);
            }
            menu.Items.Add(new ToolStripSeparator());
            menu.Items.Add(Item("Закрыть", Close, false));
        }
        private static GraphicsPath Rounded(float x, float y, float w, float h, float radius)
        {
            var path = new GraphicsPath(); float d = radius * 2;
            path.AddArc(x, y, d, d, 180, 90); path.AddArc(x + w - d, y, d, d, 270, 90);
            path.AddArc(x + w - d, y + h - d, d, d, 0, 90); path.AddArc(x, y + h - d, d, d, 90, 90); path.CloseFigure();
            return path;
        }
        private void Label(Graphics g, string text, float x, float y, float width, float size, Color color, bool bold, bool right)
        {
            using (var font = new Font("Segoe UI", size, bold ? FontStyle.Bold : FontStyle.Regular, GraphicsUnit.Pixel))
            using (var brush = new SolidBrush(color))
            using (var format = new StringFormat { Trimming = StringTrimming.EllipsisCharacter, FormatFlags = StringFormatFlags.NoWrap, Alignment = right ? StringAlignment.Far : StringAlignment.Near })
                g.DrawString(text, font, brush, new RectangleF(x, y, width, size + 8), format);
        }
        private void Card(Graphics g, int y, int height)
        {
            using (var path = Rounded(12, y, 296, height, 10))
            using (var brush = new SolidBrush(ColorTranslator.FromHtml("#1A2533"))) g.FillPath(brush, path);
        }
        private void Bar(Graphics g, float y, double? value, Color color)
        {
            using (var background = new SolidBrush(ColorTranslator.FromHtml("#2C394A"))) g.FillRectangle(background, 24, y, 272, 3);
            if (value.HasValue)
                using (var brush = new SolidBrush(color)) g.FillRectangle(brush, 24, y, (float)(272 * Math.Max(0, Math.Min(100, value.Value)) / 100), 3);
        }
        private static string Metric(double? value, string unit, string format)
        {
            return value.HasValue ? value.Value.ToString(format, CultureInfo.CurrentCulture) + unit : "—";
        }
        private void GpuCard(Graphics g, int slot, int y, Color color, bool stale)
        {
            Card(g, y, 113);
            Gpu gpu = slots[slot] < latest.Gpus.Count ? latest.Gpus[slots[slot]] : null;
            Label(g, "GPU " + (slot + 1), 24, y + 10, 120, 12, color, true, false);
            Label(g, Metric(gpu == null || stale ? null : gpu.Load, "%", "0"), 186, y + 6, 110, 22, foreground, true, true);
            Label(g, gpu == null ? (latest.Time == DateTime.MinValue ? "Определение видеокарты…" : "Видеокарта не обнаружена") : gpu.Name, 24, y + 34, 272, 13, foreground, false, false);
            Label(g, "TEMP  " + Metric(gpu == null || stale ? null : gpu.Temperature, " °C", "0"), 24, y + 55, 134, 12, muted, false, false);
            Label(g, "POWER  " + Metric(gpu == null || stale ? null : gpu.Watts, " Вт", "0"), 158, y + 55, 138, 12, muted, false, true);
            string memory = "VRAM  —";
            if (gpu != null && !stale)
            {
                if (gpu.TotalMb.HasValue && gpu.TotalMb > 256)
                    memory = "VRAM  " + Metric(gpu.UsedMb / 1024, "", "0.0") + " / " + Metric(gpu.TotalMb / 1024, " ГиБ", "0.0");
                else if (gpu.SharedMb.HasValue) memory = "Общая память  " + Metric(gpu.SharedMb / 1024, " ГиБ", "0.0");
            }
            Label(g, memory, 24, y + 76, 272, 12, muted, false, false);
            Bar(g, y + 101, gpu == null || stale ? null : gpu.Load, color);
        }
        protected override void OnPaint(PaintEventArgs e)
        {
            base.OnPaint(e);
            Graphics g = e.Graphics;
            g.ScaleTransform(scale, scale);
            g.SmoothingMode = SmoothingMode.AntiAlias;
            bool stale = latest.Time != DateTime.MinValue && (DateTime.Now - latest.Time).TotalSeconds > Math.Max(10, interval / 1000 + 6);
            using (var brush = new SolidBrush(stale ? Color.Orange : green)) g.FillEllipse(17, 19, 6, 6);
            Label(g, "PC  /  МОНИТОРИНГ", 31, 12, 232, 12, foreground, true, false);
            Label(g, "×", 283, 8, 25, 22, muted, false, true);
            Card(g, 44, 87);
            Label(g, "CPU", 24, 54, 120, 12, cyan, true, false);
            Label(g, Metric(stale ? null : latest.CpuLoad, "%", "0"), 186, 50, 110, 22, foreground, true, true);
            Label(g, latest.CpuName, 24, 79, 272, 13, foreground, false, false);
            Label(g, latest.Threads + " логических процессоров", 24, 99, 272, 11, muted, false, false);
            Bar(g, 119, stale ? null : latest.CpuLoad, cyan);
            GpuCard(g, 0, 139, purple, stale);
            GpuCard(g, 1, 260, green, stale);
            Card(g, 381, 75);
            double? ramPercent = latest.RamTotal > 0 ? 100 * latest.RamUsed / latest.RamTotal : null;
            Label(g, "RAM", 24, 391, 120, 12, cyan, true, false);
            Label(g, Metric(stale ? null : ramPercent, "%", "0"), 186, 387, 110, 22, foreground, true, true);
            Label(g, stale ? "Нет свежих данных" : Metric(latest.RamUsed, "", "0.0") + " / " + Metric(latest.RamTotal, " ГиБ занято", "0.0"), 24, 421, 272, 13, muted, false, false);
            Bar(g, 444, stale ? null : ramPercent, cyan);
            Label(g, "ПКМ · настройки", 16, 464, 155, 10, muted, false, false);
            string status = latest.Time == DateTime.MinValue ? "ОПРОС…" : stale ? "НЕТ СВЕЖИХ ДАННЫХ" : latest.Time.ToString("HH:mm:ss");
            Label(g, status, 155, 464, 149, 10, stale ? Color.Orange : muted, false, true);
        }
        protected override void OnMouseClick(MouseEventArgs e)
        {
            base.OnMouseClick(e);
            if (e.Button == MouseButtons.Left && e.X / scale > 280 && e.Y / scale < 38) Close();
        }
    }
    public static class Entry
    {
        [STAThread]
        public static void Run()
        {
            bool created;
            using (var mutex = new Mutex(true, @"Local\CornerMonitorWidget_v1", out created))
            {
                if (!created) { MessageBox.Show("Виджет уже запущен. Его меню доступно через значок рядом с часами.", "Corner Monitor"); return; }
                try
                {
                    Native.SetProcessDPIAware();
                    Application.EnableVisualStyles();
                    Application.SetCompatibleTextRenderingDefault(false);
                    using (var widget = new Widget()) Application.Run(widget);
                }
                finally { mutex.ReleaseMutex(); }
            }
        }
    }
}
