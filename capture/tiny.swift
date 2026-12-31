// Speech to text with tinyasr, for languages that macOS does not know. Nothing leaves this Mac.
// tinyasr is a separate, optional download. It comes as WebAssembly, which runs here inside JavaScriptCore: it can
// calculate, but it can reach no file, no network and no other program.
//   tiny serve FOLDER         FOLDER holds tinyasr.wasm, silero_vad.onnx, tinylid.bin and the models.
//                             One request per line on stdin, one answer per line on stdout:
//       {"languages": {"tr": ["tr-az.tzf", "tr"]}, "names": "Ada Lovelace", "bytes": N} and N bytes of 16 kHz 16-bit mono sound
//       -> {"language": "tr", "text": "...", "probabilities": {"tr": 1}}
//   With several languages it finds the one that is spoken; "use" names the one to write instead.
// Signed with a hardened runtime it needs the right to compile code (allow-jit), or it is about ten times slower.
import Foundation
import JavaScriptCore

let glue = """
var x, lid = 0, codes = [], models = {}, vad;
const heap = () => new Uint8Array(x.memory.buffer);
function put(bytes) { const p = x.tinyasr_alloc(bytes.length); heap().set(bytes, p); return [p, bytes.length]; }
function drop(a) { if (a) x.tinyasr_dealloc(a[0], a[1]); }
function read(p) {
  if (!p) return null;
  const h = heap(), parts = []; let end = p;
  while (h[end]) end++;
  for (let i = p; i < end; i += 4096) parts.push(String.fromCharCode.apply(null, h.subarray(i, Math.min(end, i + 4096))));
  return decodeURIComponent(escape(parts.join('')));
}
function text(s) { return put(Uint8Array.from(unescape(encodeURIComponent(s)) + '\\0', c => c.charCodeAt(0))); }
function failing(work) {
  const e = put(new Uint8Array(512));
  try { const r = work(e[0], e[1]); if (!r) throw new Error('tinyasr: ' + (read(e[0]) || 'it did not start')); return r; } finally { drop(e); }
}
function start(program, voice, detector) {
  x = new WebAssembly.Instance(new WebAssembly.Module(new Uint8Array(program)), { env: { now: () => Date.now() / 1000 } }).exports;
  vad = put(new Uint8Array(voice));
  const d = put(new Uint8Array(detector));
  lid = x.tinylid_load(d[0], d[1]); drop(d);
  if (!lid || x.tinylid_set_vad(lid, vad[0], vad[1])) throw new Error('tinyasr: the language detector did not load');
  for (let i = 0; i < x.tinylid_num_languages(lid); i++) codes.push(read(x.tinylid_language(lid, i)));
}
function has(file) { return file in models; }
function load(file, bytes) {
  const b = put(new Uint8Array(bytes));
  try { models[file] = failing((e, n) => x.tinyasr_load(b[0], b[1], vad[0], vad[1], e, n)); } finally { drop(b); }
}
function sound(pcm) {
  const from = new Int16Array(pcm), p = x.tinyasr_alloc(Math.max(4, from.length * 4)), to = new Float32Array(x.memory.buffer, p, from.length);
  for (let i = 0; i < from.length; i++) to[i] = from[i] / 32768;
  return [p, from.length * 4];
}
// How likely each of the languages is. Only the speech counts, not the silence and noise around it.
function spoken(s, languages) {
  const n = s[1] / 4, voice = put(new Uint8Array(Math.max(4, s[1]))), probs = put(new Uint8Array(codes.length * 4)), out = {};
  try {
    const m = Number(x.tinylid_speech(lid, s[0], n, voice[0]));
    if (m < 1600 || x.tinylid_predict(lid, voice[0], m, 16000, 0, probs[0])) return out;
    const p = new Float32Array(x.memory.buffer, probs[0], codes.length); let sum = 0;
    for (const l in languages) {
      const base = languages[l][1].split(/[-_]/)[0];
      out[l] = codes.reduce((t, c, i) => t + (c === languages[l][1] || c.split(/[-_]/)[0] === base ? p[i] : 0), 0);
      sum += out[l];
    }
    for (const l in out) out[l] = sum > 0 ? out[l] / sum : 0;
    return out;
  } finally { drop(voice); drop(probs); }
}
function write(s, file, code, names) {
  const c = text(code), hint = names ? text(names) : null; let f = 0, said = '';
  const drain = () => {
    for (let r; (r = x.tinyasr_file_next(f));)
      for (const w of JSON.parse(read(r))) said += (said && !w.join ? ' ' : '') + w.text;
  };
  try {
    f = failing((e, n) => x.tinyasr_file_new(models[file], c[0], 0, e, n));
    if (hint) x.tinyasr_file_set_context(f, hint[0], 0, 0, 0);
    x.tinyasr_file_push(f, s[0], s[1] / 4); drain();
    x.tinyasr_file_finish(f); drain();
    return said.replace(/\\s+/g, ' ').trim();
  } finally { if (f) x.tinyasr_file_free(f); drop(c); drop(hint); }
}
function choose(pcm, request) {
  const all = Object.keys(request.languages), s = sound(pcm);
  try {
    const p = all.length > 1 && !request.use ? spoken(s, request.languages) : {};
    return { language: request.use || all.reduce((a, b) => (p[b] || 0) > (p[a] || 0) ? b : a), probabilities: p };
  } finally { drop(s); }
}
function answer(pcm, request, chosen) {
  const s = sound(pcm), [file, code] = request.languages[chosen.language];
  try { return JSON.stringify({ ...chosen, text: write(s, file, code, request.names) }); } finally { drop(s); }
}
"""

func fail(_ text: String, _ code: Int32 = 1) -> Never {
    FileHandle.standardError.write(Data((text + "\n").utf8))
    exit(code)
}

func read(_ n: Int) -> Data? {  // with readLine's own buffer, so not through FileHandle
    var d = Data(count: n)
    return d.withUnsafeMutableBytes({ n == 0 ? 0 : fread($0.baseAddress!, 1, n, stdin) }) == n ? d : nil
}

struct Problem: Error { let text: String }

final class Tiny {
    let js: JSContext
    let folder: URL

    init(_ folder: URL) throws {
        guard let js = JSContext() else { throw Problem(text: "macOS could not start JavaScriptCore") }
        (self.js, self.folder) = (js, folder)
        js.exceptionHandler = { c, e in c?.exception = e }
        js.evaluateScript(glue)
        if let e = js.exception { throw Problem(text: e.toString()) }
        try call("start", [bytes("tinyasr.wasm"), bytes("silero_vad.onnx"), bytes("tinylid.bin")])
    }

    func bytes(_ name: String) throws -> JSValue {
        guard !name.contains("/"), let d = try? Data(contentsOf: folder.appending(path: name)) else { throw Problem(text: "\(name) is missing. Choose the speech model again in Settings") }
        return try buffer(d)
    }

    func buffer(_ d: Data) throws -> JSValue {
        let p = UnsafeMutableRawPointer.allocate(byteCount: max(1, d.count), alignment: 16)
        d.copyBytes(to: p.assumingMemoryBound(to: UInt8.self), count: d.count)
        guard let o = JSObjectMakeArrayBufferWithBytesNoCopy(js.jsGlobalContextRef, p, d.count, { p, _ in p?.deallocate() }, nil, nil) else { throw Problem(text: "out of memory") }
        return JSValue(jsValueRef: o, in: js)
    }

    @discardableResult func call(_ name: String, _ arguments: [Any]) throws -> JSValue {
        let r = js.objectForKeyedSubscript(name).call(withArguments: arguments)
        if let e = js.exception {
            js.exception = nil
            throw Problem(text: e.toString())
        }
        return r!
    }

    func answer(_ request: [String: Any], _ pcm: Data) throws -> String {
        guard let languages = request["languages"] as? [String: [String]], !languages.isEmpty else { throw Problem(text: "no language") }
        let sound = try buffer(pcm)
        let chosen = try call("choose", [sound, request])
        guard let file = languages[chosen.forProperty("language").toString()]?.first else { throw Problem(text: "unknown language") }
        if try !call("has", [file]).toBool() { try call("load", [file, bytes(file)]) }
        return try call("answer", [sound, request, chosen]).toString()
    }
}

setvbuf(stdout, nil, _IOLBF, 0)
let args = CommandLine.arguments.dropFirst()
guard args.first == "serve", args.count == 2 else { fail("usage: tiny serve FOLDER", 2) }
do {
    let tiny = try Tiny(URL(filePath: args.last!))
    while let line = readLine() {
        autoreleasepool {
            guard let request = try? JSONSerialization.jsonObject(with: Data(line.utf8)) as? [String: Any],
                  let n = request["bytes"] as? Int, let pcm = read(n) else { fail("not a request") }
            do { print(try tiny.answer(request, pcm)) } catch {
                let text = (error as? Problem)?.text ?? error.localizedDescription
                print(String(data: try! JSONSerialization.data(withJSONObject: ["error": text]), encoding: .utf8)!)
            }
        }
    }
} catch { fail((error as? Problem)?.text ?? error.localizedDescription) }
