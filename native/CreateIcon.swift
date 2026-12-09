import AppKit
import CoreText

guard CommandLine.arguments.count == 2 else {
    fputs("Usage: create-icon OUTPUT.iconset\n", stderr)
    exit(1)
}
// Outline the letters once so exports do not depend on rasterized text at small sizes.
let font = CTFontCreateWithName("HelveticaNeue-Bold" as CFString, 460, nil)
let characters: [UniChar] = Array("AI".utf16)
var glyphs = [CGGlyph](repeating: 0, count: characters.count)
CTFontGetGlyphsForCharacters(font, characters, &glyphs, characters.count)
var advances = [CGSize](repeating: .zero, count: glyphs.count)
CTFontGetAdvancesForGlyphs(font, .horizontal, glyphs, &advances, glyphs.count)
let lettering = CGMutablePath()
var position: CGFloat = 0
for (index, glyph) in glyphs.enumerated() {
    if let path = CTFontCreatePathForGlyph(font, glyph, nil) {
        lettering.addPath(path, transform: CGAffineTransform(translationX: position, y: 0))
    }
    position += advances[index].width
}
let bounds = lettering.boundingBoxOfPath
let directory = URL(fileURLWithPath: CommandLine.arguments[1])
try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
for points in [16, 32, 128, 256, 512] {
    for scale in [1, 2] {
        let size = points * scale
        // Explicit pixel dimensions keep iconset sizes correct on Retina displays.
        let bitmap = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: size, pixelsHigh: size,
                                      bitsPerSample: 8, samplesPerPixel: 4, hasAlpha: true,
                                      isPlanar: false, colorSpaceName: .deviceRGB,
                                      bytesPerRow: 0, bitsPerPixel: 0)!
        NSGraphicsContext.saveGraphicsState()
        let context = NSGraphicsContext(bitmapImageRep: bitmap)!
        NSGraphicsContext.current = context
        let drawing = context.cgContext
        drawing.clear(CGRect(x: 0, y: 0, width: size, height: size))
        drawing.scaleBy(x: CGFloat(size) / 1024, y: CGFloat(size) / 1024)
        drawing.setStrokeColor(NSColor.black.cgColor)
        drawing.setLineWidth(52)
        drawing.strokeEllipse(in: CGRect(x: 74, y: 74, width: 876, height: 876))
        drawing.setFillColor(NSColor.black.cgColor)
        drawing.translateBy(x: 512 - bounds.midX, y: 512 - bounds.midY)
        drawing.addPath(lettering)
        drawing.fillPath()
        NSGraphicsContext.restoreGraphicsState()
        let suffix = scale == 2 ? "@2x" : ""
        let file = directory.appendingPathComponent("icon_\(points)x\(points)\(suffix).png")
        try bitmap.representation(using: .png, properties: [:])!.write(to: file)
    }
}
