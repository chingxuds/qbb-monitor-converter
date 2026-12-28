using System.Drawing;
using System.Drawing.Drawing2D;
using WinForms = System.Windows.Forms;

namespace QBBMonitor.Win;

/// <summary>托盘摄像头图标: 监听中右上角绿色状态点, 关闭时加斜杠。</summary>
public static class TrayIcon
{
    public static Icon Create(bool listening)
    {
        const int S = 32;
        using var bmp = new Bitmap(S, S, System.Drawing.Imaging.PixelFormat.Format32bppArgb);
        using var g = Graphics.FromImage(bmp);
        g.SmoothingMode = SmoothingMode.AntiAlias;
        g.Clear(Color.Transparent);

        // 摄像头机身
        using var body = new SolidBrush(Color.FromArgb(30, 41, 59));
        g.FillPath(body, RoundedRect(4, 9, 20, 15, 3));
        // 镜头突出梯形
        g.FillPolygon(body, new[]
        {
            new PointF(24, 12), new PointF(30, 9),
            new PointF(30, 24), new PointF(24, 21)
        });
        // 镜头圆
        using var lens = new SolidBrush(Color.FromArgb(148, 163, 184));
        g.FillEllipse(lens, 9, 13, 9, 9);
        using var pupil = new SolidBrush(Color.FromArgb(15, 23, 42));
        g.FillEllipse(pupil, 11.5f, 15.5f, 4, 4);
        // 支架
        using var pen = new Pen(Color.FromArgb(30, 41, 59), 2.2f);
        g.DrawLine(pen, 11, 24, 8, 28);
        g.DrawLine(pen, 17, 24, 20, 28);
        g.DrawLine(pen, 6, 28, 22, 28);

        if (listening)
        {
            using var dot = new SolidBrush(Color.FromArgb(22, 163, 74));
            g.FillEllipse(dot, 21, 2, 10, 10);
            using var border = new Pen(Color.White, 1.5f);
            g.DrawEllipse(border, 21, 2, 10, 10);
        }
        else
        {
            using var slash = new Pen(Color.FromArgb(220, 38, 38), 3f);
            g.DrawLine(slash, 3, 29, 29, 3);
        }
        return Icon.FromHandle(bmp.GetHicon());
    }

    private static GraphicsPath RoundedRect(float x, float y, float w, float h, float r)
    {
        var p = new GraphicsPath();
        p.AddArc(x, y, r * 2, r * 2, 180, 90);
        p.AddArc(x + w - r * 2, y, r * 2, r * 2, 270, 90);
        p.AddArc(x + w - r * 2, y + h - r * 2, r * 2, r * 2, 0, 90);
        p.AddArc(x, y + h - r * 2, r * 2, r * 2, 90, 90);
        p.CloseFigure();
        return p;
    }
}
