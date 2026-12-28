import AppKit

/// 菜单栏摄像头图标: 按用户提供的 security-camera 参考图重绘为单色模板图标,
/// 用透明镂空代替白色, 深浅色模式下由 macOS 自动反色 (2026-12-27)。
/// 监听中: 摄像头 + 右上角状态点; 监听关闭: 摄像头 + 斜杠。
enum MenuBarIcon {
    static func image(listening: Bool) -> NSImage {
        let points: CGFloat = 18
        let scale = 3   // 3x 渲染, Retina 下保持锐利
        let px = Int(points * CGFloat(scale))
        guard let rep = NSBitmapImageRep(
            bitmapDataPlanes: nil, pixelsWide: px, pixelsHigh: px,
            bitsPerSample: 8, samplesPerPixel: 4, hasAlpha: true,
            isPlanar: false, colorSpaceName: .deviceRGB,
            bytesPerRow: 0, bitsPerPixel: 0
        ) else { return NSImage() }

        let img = NSImage(size: NSSize(width: points, height: points))
        img.addRepresentation(rep)
        img.isTemplate = true

        NSGraphicsContext.saveGraphicsState()
        guard let ctx = NSGraphicsContext(bitmapImageRep: rep)?.cgContext else {
            NSGraphicsContext.restoreGraphicsState()
            return img
        }
        NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: rep)
        ctx.scaleBy(x: CGFloat(scale), y: CGFloat(scale))

        // 参考图 512x512 坐标 -> 18x18 菜单栏坐标 (等比缩放并居中)
        let s: CGFloat = 16.0 / 512.0
        let ox: CGFloat = 1.0
        let oy: CGFloat = 1.0
        func X(_ v: CGFloat) -> CGFloat { ox + v * s }
        func Y(_ v: CGFloat) -> CGFloat { points - (oy + v * s) }

        let black = CGColor(red: 0, green: 0, blue: 0, alpha: 1)
        func fill(_ path: CGPath, color: CGColor = black) {
            ctx.setFillColor(color)
            ctx.addPath(path)
            ctx.fillPath()
        }
        func clear(_ path: CGPath) {
            ctx.saveGState()
            ctx.setBlendMode(.clear)
            ctx.addPath(path)
            ctx.fillPath()
            ctx.restoreGState()
        }

        // 1) 外壳: 竖直胶囊粗轮廓 (外 r=148, 内 r=116, 内部镂空)
        func stadium(radius r: CGFloat) -> CGPath {
            let p = CGMutablePath()
            p.addArc(center: CGPoint(x: X(256), y: Y(148)), radius: r * s,
                     startAngle: 0, endAngle: .pi, clockwise: false)
            p.addLine(to: CGPoint(x: X(256) - r * s, y: Y(228)))
            p.addArc(center: CGPoint(x: X(256), y: Y(228)), radius: r * s,
                     startAngle: .pi, endAngle: 0, clockwise: false)
            p.closeSubpath()
            return p
        }
        let shell = CGMutablePath()
        shell.addPath(stadium(radius: 148))
        shell.addPath(stadium(radius: 116))
        ctx.setFillColor(black)
        ctx.addPath(shell)
        ctx.fillPath(using: .evenOdd)

        // 2) 镜头: 同心圆环 (外 r=88, 内 r=56) + 中心实心方块
        let lensCenter = CGPoint(x: X(256), y: Y(136))
        let lensOuter = CGPath(ellipseIn: CGRect(x: lensCenter.x - 88 * s,
                                                 y: lensCenter.y - 88 * s,
                                                 width: 176 * s, height: 176 * s),
                               transform: nil)
        let lensInner = CGPath(ellipseIn: CGRect(x: lensCenter.x - 56 * s,
                                                 y: lensCenter.y - 56 * s,
                                                 width: 112 * s, height: 112 * s),
                               transform: nil)
        let ring = CGMutablePath()
        ring.addPath(lensOuter)
        ring.addPath(lensInner)
        ctx.setFillColor(black)
        ctx.addPath(ring)
        ctx.fillPath(using: .evenOdd)
        fill(CGPath(rect: CGRect(x: X(240), y: Y(168),
                                 width: 32 * s, height: 32 * s), transform: nil))

        // 3) 支架两腿 + 底座 + 底座横缝(透明)
        fill(CGPath(rect: CGRect(x: X(184), y: Y(424),
                                 width: 32 * s, height: 48 * s), transform: nil))
        fill(CGPath(rect: CGRect(x: X(296), y: Y(424),
                                 width: 32 * s, height: 48 * s), transform: nil))
        let base = CGPath(rect: CGRect(x: X(128), y: Y(512),
                                       width: 256 * s, height: 88 * s), transform: nil)
        fill(base)
        clear(CGPath(rect: CGRect(x: X(128), y: Y(488),
                                  width: 256 * s, height: 16 * s), transform: nil))

        // 4) 状态区分: 监听中右上角实心状态点; 已关闭则加斜杠
        if listening {
            fill(CGPath(ellipseIn: CGRect(x: 14.2, y: 14.2, width: 2.6, height: 2.6),
                        transform: nil))
        } else {
            let slash = CGMutablePath()
            slash.move(to: CGPoint(x: 2.2, y: 2.2))
            slash.addLine(to: CGPoint(x: 15.8, y: 15.8))
            ctx.saveGState()
            ctx.setBlendMode(.clear)
            ctx.addPath(slash)
            ctx.setLineWidth(3.4)
            ctx.setLineCap(.round)
            ctx.strokePath()
            ctx.restoreGState()
            ctx.setStrokeColor(black)
            ctx.addPath(slash)
            ctx.setLineWidth(1.6)
            ctx.setLineCap(.round)
            ctx.strokePath()
        }

        NSGraphicsContext.restoreGraphicsState()
        return img
    }
}
