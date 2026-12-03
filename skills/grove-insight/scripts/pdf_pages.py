#!/usr/bin/env python3
"""PDF の指定ページ(1 始まり)を PNG にする。macOS の swift + PDFKit を使う。

使い方:
    python3 pdf_pages.py <pdf> <outdir> <page...> [--width 1400]

出力: <outdir>/page-<NNN>.png。範囲外のページは飛ばして標準エラーに書く。
"""
import argparse
import os
import subprocess
import sys
import tempfile

SWIFT = r"""
import Foundation
import PDFKit
import CoreGraphics
import ImageIO
import UniformTypeIdentifiers

let a = CommandLine.arguments
guard a.count >= 5, let doc = PDFDocument(url: URL(fileURLWithPath: a[1])) else {
    FileHandle.standardError.write("cannot open pdf\n".data(using: .utf8)!); exit(2)
}
let outdir = a[2]
let targetW = Double(a[3]) ?? 1400
print("pages \(doc.pageCount)")
for s in a[4...] {
    guard let n = Int(s), n >= 1, n <= doc.pageCount, let page = doc.page(at: n - 1) else {
        FileHandle.standardError.write("skip page \(s) (pages: \(doc.pageCount))\n".data(using: .utf8)!); continue
    }
    let box = page.bounds(for: .mediaBox)
    let rot = ((page.rotation % 360) + 360) % 360
    let pw = (rot == 90 || rot == 270) ? box.height : box.width
    let ph = (rot == 90 || rot == 270) ? box.width : box.height
    let scale = targetW / Double(pw)
    let W = Int((Double(pw) * scale).rounded()), H = Int((Double(ph) * scale).rounded())
    guard let ctx = CGContext(data: nil, width: W, height: H, bitsPerComponent: 8, bytesPerRow: 0,
                              space: CGColorSpace(name: CGColorSpace.sRGB)!,
                              bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue) else { exit(3) }
    ctx.setFillColor(CGColor(red: 1, green: 1, blue: 1, alpha: 1))
    ctx.fill(CGRect(x: 0, y: 0, width: W, height: H))
    ctx.interpolationQuality = .high
    ctx.scaleBy(x: CGFloat(scale), y: CGFloat(scale))
    page.draw(with: .mediaBox, to: ctx)
    guard let img = ctx.makeImage() else { exit(4) }
    let path = String(format: "%@/page-%03d.png", outdir, n)
    guard let dest = CGImageDestinationCreateWithURL(URL(fileURLWithPath: path) as CFURL,
                                                     UTType.png.identifier as CFString, 1, nil) else { exit(5) }
    CGImageDestinationAddImage(dest, img, nil)
    if !CGImageDestinationFinalize(dest) { exit(6) }
    print("\(path) \(W)x\(H)")
}
"""


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("pdf")
    ap.add_argument("outdir")
    ap.add_argument("pages", nargs="+", type=int)
    ap.add_argument("--width", type=int, default=1400)
    ap.add_argument("--timeout", type=int, default=300)
    a = ap.parse_args()
    if sys.platform != "darwin":
        sys.exit("macOS(swift + PDFKit)が要る")
    pdf = os.path.abspath(os.path.expanduser(a.pdf))
    if not os.path.exists(pdf):
        sys.exit(f"無い: {pdf}")
    out = os.path.abspath(os.path.expanduser(a.outdir))
    os.makedirs(out, exist_ok=True)
    fd, sw = tempfile.mkstemp(suffix=".swift", prefix="pdf_pages_")
    try:
        with os.fdopen(fd, "w") as f:
            f.write(SWIFT)
        r = subprocess.run(["swift", sw, pdf, out, str(a.width)] + [str(p) for p in a.pages],
                           stdin=subprocess.DEVNULL, timeout=a.timeout)
    finally:
        os.unlink(sw)
    sys.exit(r.returncode)


if __name__ == "__main__":
    main()
