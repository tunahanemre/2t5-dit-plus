// Quick Look THUMBNAIL extension of 2T5 DIT+ Player (experiment, see README.md in this folder).
// Finder icons for .braw / .r3d / .ari / .arx show a real frame. The picture comes from the local DIT+ service (GET /api/standalone/peek): the service decodes, this extension only draws.
// Sandboxed: the only things it may do are read the token file of the service (a narrow entitlement) and talk to 127.0.0.1.
import Foundation
import QuickLookThumbnailing
import AppKit

func realHome() -> String {
    if let pw = getpwuid(getuid()), let d = pw.pointee.pw_dir { return String(cString: d) }
    return NSHomeDirectory()
}

func serviceToken() -> String? {
    let p = realHome() + "/Library/Application Support/2T5 DIT+/standalone.token"
    return (try? String(contentsOfFile: p, encoding: .utf8))?.trimmingCharacters(in: .whitespacesAndNewlines)
}

func servicePort() -> Int {
    let p = realHome() + "/Library/Application Support/2T5 DIT+/standalone.port"
    return Int((try? String(contentsOfFile: p, encoding: .utf8))?.trimmingCharacters(in: .whitespacesAndNewlines) ?? "") ?? 2560
}

func peekJPEG(path: String, width: Int, completion: @escaping (Data?) -> Void) {
    guard let tok = serviceToken(), !tok.isEmpty else { return completion(nil) }
    var c = URLComponents(string: "http://127.0.0.1:\(servicePort())/api/standalone/peek")!
    c.queryItems = [URLQueryItem(name: "path", value: path), URLQueryItem(name: "w", value: String(width))]
    var req = URLRequest(url: c.url!, timeoutInterval: 25)
    req.setValue(tok, forHTTPHeaderField: "X-DIT-Standalone")
    URLSession.shared.dataTask(with: req) { data, resp, _ in
        if let h = resp as? HTTPURLResponse, h.statusCode == 200, let d = data, !d.isEmpty { completion(d) } else { completion(nil) }
    }.resume()
}

class ThumbnailProvider: QLThumbnailProvider {
    override func provideThumbnail(for request: QLFileThumbnailRequest, _ handler: @escaping (QLThumbnailReply?, Error?) -> Void) {
        let w = Int(request.maximumSize.width * request.scale)
        peekJPEG(path: request.fileURL.path, width: max(64, min(w, 1024))) { data in
            guard let data = data, let img = NSImage(data: data) else {
                return handler(nil, NSError(domain: "2T5DITPlayer", code: 1, userInfo: [NSLocalizedDescriptionKey: "the DIT+ service gave no picture"]))
            }
            let s = img.size
            let k = min(request.maximumSize.width / s.width, request.maximumSize.height / s.height)
            let size = CGSize(width: s.width * k, height: s.height * k)
            handler(QLThumbnailReply(contextSize: size, currentContextDrawing: { () -> Bool in
                img.draw(in: CGRect(origin: .zero, size: size))
                return true
            }), nil)
        }
    }
}
