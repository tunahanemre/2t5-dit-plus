// dit-slate-ocr: native macOS Vision OCR for the DIT slate reader. Free, offline, no network.
// Adapted from an internal OCR script: same Vision request, but it
//   * reads images from STDIN (length-prefixed), so no temporary file is ever written or has to be deleted,
//   * returns every WORD with its box (the slate reader needs positions, not only text),
//   * can read the frame rotated (upside-down tail slates), and keeps language correction OFF (scene "12A" must not become a word).
// Protocol. stdin: repeated records of [4-byte big-endian length][image bytes: JPEG / PNG]. stdout: one JSON line per record:
//   {"i":0,"w":W,"h":H,"obs":[{"t":"SCENE","c":0.92,"x":0.1,"y":0.2,"w":0.1,"h":0.05,"l":0}, ...]}
// Boxes are fractions of the frame in the UPRIGHT reading orientation, origin top-left. "l" numbers the Vision text line the word belongs to.
// usage: dit-slate-ocr [--orient up|down|left|right] [--langs en-US,tr-TR] [--fast]
import Foundation
import Vision
import CoreGraphics
import ImageIO

// Slate reader v2: `--rects` finds the rectangles (clapperboard candidates) of each image instead of reading text:
//   {"i":0,"w":W,"h":H,"rects":[{"q":[tlx,tly,trx,try,brx,bry,blx,bly],"c":0.9}, ...]}   corners as fractions, origin top-left
// `--minh F` sets the smallest text height (fraction of the image) Vision looks for; crops of one cell are read with a small value.
var orient: CGImagePropertyOrientation = .up
var langs = ["en-US", "tr-TR"]
var level: VNRequestTextRecognitionLevel = .accurate
var rectsMode = false
var minH: Float = 0.012
var it = CommandLine.arguments.dropFirst().makeIterator()
while let a = it.next() {
    switch a {
    case "--rects": rectsMode = true
    case "--minh": minH = Float(it.next() ?? "0.012") ?? 0.012
    case "--orient":
        switch it.next() ?? "up" {
        case "down": orient = .down
        case "left": orient = .left
        case "right": orient = .right
        default: orient = .up
        }
    case "--langs": langs = (it.next() ?? "en-US").split(separator: ",").map(String.init)
    case "--fast": level = .fast
    default: break
    }
}

func readExact(_ n: Int) -> Data? {
    var buf = Data(); buf.reserveCapacity(n)
    while buf.count < n {
        let d = FileHandle.standardInput.readData(ofLength: n - buf.count)
        if d.isEmpty { return nil }
        buf.append(d)
    }
    return buf
}

func esc(_ s: String) -> String {
    var o = ""
    for u in s.unicodeScalars {
        switch u {
        case "\"": o += "\\\""
        case "\\": o += "\\\\"
        case "\n": o += "\\n"
        case "\r": o += "\\r"
        case "\t": o += "\\t"
        default: if u.value < 0x20 { o += String(format: "\\u%04x", u.value) } else { o.unicodeScalars.append(u) }
        }
    }
    return o
}

var idx = 0
while let head = readExact(4) {
    let n = Int(head[0]) << 24 | Int(head[1]) << 16 | Int(head[2]) << 8 | Int(head[3])
    guard n > 0, n < 64_000_000, let body = readExact(n) else { break }
    defer { idx += 1 }
    guard let src = CGImageSourceCreateWithData(body as CFData, nil), let cg = CGImageSourceCreateImageAtIndex(src, 0, nil) else {
        print("{\"i\":\(idx),\"err\":\"decode\"}"); fflush(stdout); continue
    }
    if rectsMode {
        let rq = VNDetectRectanglesRequest()
        rq.minimumAspectRatio = 0.25
        rq.maximumAspectRatio = 1.0
        rq.minimumSize = 0.12
        rq.minimumConfidence = 0.35
        rq.maximumObservations = 8
        rq.quadratureTolerance = 30
        var rs = [String]()
        do {
            try VNImageRequestHandler(cgImage: cg, orientation: orient, options: [:]).perform([rq])
            for r in (rq.results ?? []) {
                func p(_ q: CGPoint) -> String { String(format: "%.4f,%.4f", q.x, 1.0 - q.y) }
                rs.append(String(format: "{\"q\":[%@,%@,%@,%@],\"c\":%.3f}", p(r.topLeft), p(r.topRight), p(r.bottomRight), p(r.bottomLeft), r.confidence))
            }
        } catch {}
        print("{\"i\":\(idx),\"w\":\(cg.width),\"h\":\(cg.height),\"rects\":[\(rs.joined(separator: ","))]}")
        fflush(stdout)
        continue
    }
    let req = VNRecognizeTextRequest()
    req.recognitionLevel = level
    req.usesLanguageCorrection = false
    req.recognitionLanguages = langs
    req.minimumTextHeight = minH
    var out = [String]()
    do {
        try VNImageRequestHandler(cgImage: cg, orientation: orient, options: [:]).perform([req])
        var line = 0
        for r in (req.results ?? []) {
            guard let c = r.topCandidates(1).first else { continue }
            let s = c.string
            // words = runs between spaces; a run is cut further at | , ; (handwriting: "73/,365|A" is three values written close together)
            var pieces = [Range<String.Index>]()
            var start: String.Index? = nil
            var i = s.startIndex
            while i < s.endIndex {
                let ch = s[i]
                if ch == " " || ch == "|" || ch == "," || ch == ";" {
                    if let st = start { pieces.append(st..<i); start = nil }
                } else if start == nil { start = i }
                i = s.index(after: i)
            }
            if let st = start { pieces.append(st..<s.endIndex) }
            // handwriting lines come back with ONE box for several pieces: then the pieces' box is shared out by character position over the pieces' own span
            var boxes = pieces.map { rg -> CGRect in (try? c.boundingBox(for: rg))?.boundingBox ?? r.boundingBox }
            var same = false
            if pieces.count > 1 {
                for a in 0..<boxes.count { for b in (a + 1)..<boxes.count where abs(boxes[a].minX - boxes[b].minX) < 0.0005 && abs(boxes[a].width - boxes[b].width) < 0.0005 { same = true } }
            }
            if same {
                let span = boxes.reduce(boxes[0]) { $0.union($1) }
                let total = Double(max(s.count, 1))
                for (k, rg) in pieces.enumerated() {
                    let lo = Double(s.distance(from: s.startIndex, to: rg.lowerBound)), hi = Double(s.distance(from: s.startIndex, to: rg.upperBound))
                    boxes[k] = CGRect(x: span.minX + span.width * lo / total, y: span.minY, width: span.width * (hi - lo) / total, height: span.height)
                }
            }
            for (k, rg) in pieces.enumerated() {
                let bb = boxes[k]
                out.append(String(format: "{\"t\":\"%@\",\"c\":%.3f,\"x\":%.4f,\"y\":%.4f,\"w\":%.4f,\"h\":%.4f,\"l\":%d}",
                                  esc(String(s[rg])), c.confidence, bb.minX, 1.0 - bb.maxY, bb.width, bb.height, line))
            }
            line += 1
        }
    } catch {
        print("{\"i\":\(idx),\"err\":\"ocr\"}"); fflush(stdout); continue
    }
    print("{\"i\":\(idx),\"w\":\(cg.width),\"h\":\(cg.height),\"obs\":[\(out.joined(separator: ","))]}")
    fflush(stdout)
}
