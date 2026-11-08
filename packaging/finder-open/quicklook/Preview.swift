// Quick Look PREVIEW extension of 2T5 DIT+ Player (experiment, see README.md): the space bar on a RAW file shows a frame (a poster at 10 % of the clip).
// A playing preview is NOT done: a data-based preview is a picture or a document; a playable one needs a view-based extension that streams from the service, which is not built.
import Foundation
import QuickLookUI
import UniformTypeIdentifiers
import AppKit

func realHome() -> String {
    if let pw = getpwuid(getuid()), let d = pw.pointee.pw_dir { return String(cString: d) }
    return NSHomeDirectory()
}

func serviceToken() -> String? {
    let p = realHome() + "/Library/Application Support/2T5 DIT+/standalone.token"
    return (try? String(contentsOfFile: p, encoding: .utf8))?.trimmingCharacters(in: .whitespacesAndNewlines)
}

class PreviewProvider: QLPreviewProvider, QLPreviewingController {
    func providePreview(for request: QLFilePreviewRequest) async throws -> QLPreviewReply {
        guard let tok = serviceToken(), !tok.isEmpty else { throw NSError(domain: "2T5DITPlayer", code: 1, userInfo: [NSLocalizedDescriptionKey: "2T5 DIT+ is not set up on this Mac"]) }
        let pp = realHome() + "/Library/Application Support/2T5 DIT+/standalone.port"
        let port = Int((try? String(contentsOfFile: pp, encoding: .utf8))?.trimmingCharacters(in: .whitespacesAndNewlines) ?? "") ?? 2560
        var c = URLComponents(string: "http://127.0.0.1:\(port)/api/standalone/peek")!
        c.queryItems = [URLQueryItem(name: "path", value: request.fileURL.path), URLQueryItem(name: "w", value: "1280")]
        var req = URLRequest(url: c.url!, timeoutInterval: 40)
        req.setValue(tok, forHTTPHeaderField: "X-DIT-Standalone")
        let (data, resp) = try await URLSession.shared.data(for: req)
        guard (resp as? HTTPURLResponse)?.statusCode == 200, let img = NSImage(data: data) else {
            throw NSError(domain: "2T5DITPlayer", code: 2, userInfo: [NSLocalizedDescriptionKey: "the DIT+ service gave no picture"])
        }
        return QLPreviewReply(dataOfContentType: .jpeg, contentSize: img.size) { _ in data }
    }
}
