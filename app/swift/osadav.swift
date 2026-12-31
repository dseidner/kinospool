// osadav: tiny AVFoundation helper for the OSAD editor.
//
// Decodes video frames with Apple's own HDR->SDR conversion (the same path
// AVAssetExportSession / avconvert / "share as SDR" use: AVAssetReaderTrackOutput
// with AVVideoColorPropertiesKey = BT.709, which honours HLG + Dolby Vision
// metadata and converts Display P3 / BT.2020 to BT.709). Frames are written as
// raw 8-bit NV12 (video range, BT.709) to stdout in *stored* orientation;
// rotation, clean aperture, crop and scaling are applied downstream by ffmpeg.
//
//   osadav info   <src>                                  -> JSON
//   osadav decode <src> --start S [--frames N]          -> NV12 @ 30 fps CFR (N=0: until end)
//          ... --smooth 1   makes up the frames the source skipped, instead of repeating the one before (Smoother)
//   osadav decode <src> --times t1,t2,...               -> one NV12 frame per time
//   osadav suggest <src> [--every 0.2]                   -> JSON features for pick suggestions
import Foundation
import AVFoundation
import VideoToolbox
import Vision

func eprint(_ s: String) { FileHandle.standardError.write((s + "\n").data(using: .utf8)!) }
func fail(_ s: String) -> Never { eprint("osadav: " + s); exit(1) }

// macOS has a VP9 decoder that a program must ask for (Google Photos hands out VP9).
VTRegisterSupplementalVideoDecoderIfAvailable(kCMVideoCodecType_VP9)

let argv = CommandLine.arguments
guard argv.count >= 3 else { fail("usage: osadav info|decode <src> [options]") }
let cmd = argv[1], srcPath = argv[2]
let opts: [String: String] = {
    var options = [String: String]()
    for i in stride(from: 3, to: argv.count, by: 2) {
        options[argv[i]] = i + 1 < argv.count ? argv[i + 1] : ""
    }
    return options
}()

struct Src {
    let asset: AVURLAsset
    let track: AVAssetTrack
    let width: Int, height: Int          // stored (coded) dimensions
    let clap: (w: Double, h: Double, hoff: Double, voff: Double)?
    let transform: CGAffineTransform
    let duration: Double
    let fps: Float
}

func openSrc(_ path: String) async throws -> Src {
    let asset = AVURLAsset(url: URL(fileURLWithPath: path), options: [AVURLAssetPreferPreciseDurationAndTimingKey: true])
    var best: (AVAssetTrack, Int, Int, CMFormatDescription?)? = nil
    for t in try await asset.loadTracks(withMediaType: .video) {
        let fds = try await t.load(.formatDescriptions)
        guard let fd = fds.first else { continue }
        let d = CMVideoFormatDescriptionGetDimensions(fd)
        if best == nil || Int(d.width) * Int(d.height) > best!.1 * best!.2 { best = (t, Int(d.width), Int(d.height), fd) }
    }
    guard let (track, w, h, fd) = best else { fail("no video track") }
    var clap: (Double, Double, Double, Double)? = nil
    if let fd = fd, let ext = CMFormatDescriptionGetExtension(fd, extensionKey: kCMFormatDescriptionExtension_CleanAperture) as? [String: Any] {
        func num(_ k: CFString) -> Double { (ext[k as String] as? NSNumber)?.doubleValue ?? 0 }
        let cw = num(kCMFormatDescriptionKey_CleanApertureWidth), ch = num(kCMFormatDescriptionKey_CleanApertureHeight)
        if cw > 0 && ch > 0 { clap = (cw, ch, num(kCMFormatDescriptionKey_CleanApertureHorizontalOffset), num(kCMFormatDescriptionKey_CleanApertureVerticalOffset)) }
    }
    return Src(asset: asset, track: track, width: w, height: h, clap: clap,
               transform: try await track.load(.preferredTransform),
               duration: try await asset.load(.duration).seconds,
               fps: try await track.load(.nominalFrameRate))
}

typealias Sample = CMReadySampleBuffer<CMSampleBuffer.DynamicContent>
typealias SampleProvider = AVAssetReaderOutput.Provider<Sample>

func imageBuffer(_ sample: Sample) -> CVPixelBuffer? {
    sample.withUnsafeSampleBuffer { CMSampleBufferGetImageBuffer($0) }
}

// Asking for a provider also adds the output to this reader.
func startReader(_ reader: AVAssetReader, _ output: AVAssetReaderTrackOutput) throws -> SampleProvider {
    output.alwaysCopiesSampleData = false
    guard reader.canAdd(output) else { fail("cannot add output") }
    let provider = reader.outputProvider(for: output)
    try reader.start()
    return provider
}

func makeReader(_ s: Src, from t: Double, dur: Double?) throws -> (AVAssetReader, SampleProvider) {
    let r = try AVAssetReader(asset: s.asset)
    let st = CMTime(seconds: max(0, t), preferredTimescale: 90000)
    r.timeRange = CMTimeRange(start: st, duration: dur.map { CMTime(seconds: $0, preferredTimescale: 90000) } ?? .positiveInfinity)
    let o = AVAssetReaderTrackOutput(track: s.track, outputSettings: [
        kCVPixelBufferPixelFormatTypeKey as String: kCVPixelFormatType_420YpCbCr8BiPlanarVideoRange,
        AVVideoColorPropertiesKey: [
            AVVideoColorPrimariesKey: AVVideoColorPrimaries_ITU_R_709_2,
            AVVideoTransferFunctionKey: AVVideoTransferFunction_ITU_R_709_2,
            AVVideoYCbCrMatrixKey: AVVideoYCbCrMatrix_ITU_R_709_2,
        ],
    ])
    return (r, try startReader(r, o))
}

final class FrameWriter {
    let w: Int, h: Int
    var buf: [UInt8]
    var count = 0
    init(w: Int, h: Int) { self.w = w; self.h = h; buf = [UInt8](repeating: 16, count: w * h * 3 / 2)
        for i in (w * h)..<buf.count { buf[i] = 128 } }
    func load(_ pb: CVPixelBuffer) {
        CVPixelBufferLockBaseAddress(pb, .readOnly)
        defer { CVPixelBufferUnlockBaseAddress(pb, .readOnly) }
        let pw = CVPixelBufferGetWidth(pb)
        buf.withUnsafeMutableBytes { dst in
            var off = 0
            for plane in 0..<2 {
                let base = CVPixelBufferGetBaseAddressOfPlane(pb, plane)!
                let bpr = CVPixelBufferGetBytesPerRowOfPlane(pb, plane)
                let ph = CVPixelBufferGetHeightOfPlane(pb, plane)
                let rows = plane == 0 ? h : h / 2
                let n = min(w, pw)
                for y in 0..<rows {
                    if y < ph { memcpy(dst.baseAddress! + off, base + y * bpr, n) }
                    off += w
                }
            }
        }
    }
    func emit() { buf.withUnsafeBytes { _ = fwrite($0.baseAddress!, 1, $0.count, stdout) }; count += 1 }
}

func runInfo() async throws {
    let s = try await openSrc(srcPath)
    let t = s.transform
    let rot = Int((atan2(Double(t.b), Double(t.a)) * 180 / .pi).rounded())
    var clapJ = "null"
    if let c = s.clap { clapJ = "{\"w\":\(c.w),\"h\":\(c.h),\"hoff\":\(c.hoff),\"voff\":\(c.voff)}" }
    print("{\"width\":\(s.width),\"height\":\(s.height),\"clap\":\(clapJ),\"transformRotation\":\(rot),\"duration\":\(s.duration),\"fps\":\(s.fps)}")
}

/// Optional GPU downscale (stored orientation) via VTPixelTransferSession.
final class Scaler {
    let w: Int, h: Int
    var session: VTPixelTransferSession?
    var dst: CVPixelBuffer?
    init(w: Int, h: Int) {
        self.w = w; self.h = h
        VTPixelTransferSessionCreate(allocator: nil, pixelTransferSessionOut: &session)
        VTSessionSetProperty(session!, key: kVTPixelTransferPropertyKey_ScalingMode, value: kVTScalingMode_Normal)
        CVPixelBufferCreate(nil, w, h, kCVPixelFormatType_420YpCbCr8BiPlanarVideoRange,
                            [kCVPixelBufferIOSurfacePropertiesKey: [:]] as CFDictionary, &dst)
        for (k, v) in [(kCVImageBufferColorPrimariesKey, kCVImageBufferColorPrimaries_ITU_R_709_2),
                       (kCVImageBufferTransferFunctionKey, kCVImageBufferTransferFunction_ITU_R_709_2),
                       (kCVImageBufferYCbCrMatrixKey, kCVImageBufferYCbCrMatrix_ITU_R_709_2)] {
            CVBufferSetAttachment(dst!, k, v, .shouldPropagate)
        }
    }
    func scale(_ pb: CVPixelBuffer) -> CVPixelBuffer {
        let st = VTPixelTransferSessionTransferImage(session!, from: pb, to: dst!)
        if st != 0 { fail("VTPixelTransfer failed \(st)") }
        return dst!
    }
}

// ---------------------------------------------------------------- smooth
// A Live Photo skips frames: most are one 1/30 s apart, many two. Decoding at a constant 30 fps repeats the frame before
// each gap; with --smooth the missing frame is made from the real ones on both sides by macOS's own frame-rate
// converter (VTFrameProcessor). Unsupported frame sizes still use the repeated frame.
let maxGap = 0.105    // seconds between two real frames; over a longer gap the frame before is held
let onTime = 0.004    // a real frame this close to an output frame's time is that output frame

/// The presentation times the decoded frames will have, without decoding them.
func frameTimes(_ s: Src, from t: Double, dur: Double?) async throws -> [Double] {
    let r = try AVAssetReader(asset: s.asset)
    r.timeRange = CMTimeRange(start: CMTime(seconds: max(0, t), preferredTimescale: 90000),
                              duration: dur.map { CMTime(seconds: $0, preferredTimescale: 90000) } ?? .positiveInfinity)
    let o = AVAssetReaderTrackOutput(track: s.track, outputSettings: nil)
    let samples = try startReader(r, o)
    defer { r.cancelReading() }
    var out = [Double]()
    while let sb = try await samples.next() {
        if sb.withUnsafeSampleBuffer({ CMSampleBufferGetNumSamples($0) }) > 0 { out.append(sb.presentationTimeStamp.seconds) }
    }
    return out.sorted()
}

/// How far (at most half a frame) to move the output times so that as many as possible fall on a real frame: a clip
/// whose frames all sit 12 ms off the 1/30 s grid needs only its gaps filled, not every frame made anew.
func gridShift(_ pts: [Double], start: Double, frames: Int) -> Double {
    func hits(_ d: Double) -> Int {
        var n = 0, i = 0
        for k in 0..<frames {
            let t = start + Double(k) / 30.0 + d
            while i + 1 < pts.count && abs(pts[i + 1] - t) <= abs(pts[i] - t) { i += 1 }
            if abs(pts[i] - t) < onTime { n += 1 }
        }
        return n
    }
    if pts.isEmpty { return 0 }
    var best = 0.0, most = hits(0)
    for ms in 1...16 { for d in [Double(ms) / 1000, -Double(ms) / 1000] {   // nearest first: a tie keeps the smaller move
        let n = hits(d)
        if n > most { best = d; most = n }
    } }
    return best
}

final class Smoother {
    let w: Int, h: Int
    let proc = VTFrameProcessor()
    let srcPool: CVPixelBufferPool, dstPool: CVPixelBufferPool, outPool: CVPixelBufferPool
    var toRGB: VTPixelTransferSession?, toYUV: VTPixelTransferSession?
    // The converter returns frames taller than wide much too dark (seen on macOS 27.3), as an iPhone's front camera
    // stores them. They go through it lying on their side: sidePool holds them so, cw and ccw turn them there and back.
    var sidePool: CVPixelBufferPool?, cw: VTPixelRotationSession?, ccw: VTPixelRotationSession?

    static func pool(_ attrs: [String: Any], _ w: Int, _ h: Int) -> CVPixelBufferPool {
        var a = attrs, p: CVPixelBufferPool?
        a[kCVPixelBufferWidthKey as String] = w
        a[kCVPixelBufferHeightKey as String] = h
        CVPixelBufferPoolCreate(nil, nil, a as CFDictionary, &p)
        guard let p else { fail("no pixel buffer pool for \(w)x\(h)") }
        return p
    }
    /// nil when this Mac has no frame-rate converter for this size.
    init?(w: Int, h: Int) throws {
        let cw = max(w, h), ch = min(w, h)   // the size the converter works at
        guard VTFrameRateConversionConfiguration.isSupported,
              let cfg = VTFrameRateConversionConfiguration(frameWidth: cw, frameHeight: ch, usePrecomputedFlow: false,
                  qualityPrioritization: .quality, revision: VTFrameRateConversionConfiguration.defaultRevision) else { return nil }
        self.w = w; self.h = h
        srcPool = Self.pool(cfg.sourcePixelBufferAttributes, cw, ch)
        dstPool = Self.pool(cfg.destinationPixelBufferAttributes, cw, ch)
        let nv12: [String: Any] = [kCVPixelBufferPixelFormatTypeKey as String: kCVPixelFormatType_420YpCbCr8BiPlanarVideoRange,
                                   kCVPixelBufferIOSurfacePropertiesKey as String: [:] as [String: Any]]
        outPool = Self.pool(nv12, w, h)
        if h > w {
            sidePool = Self.pool(nv12, cw, ch)
            self.cw = Self.rotation(kVTRotation_CW90)
            ccw = Self.rotation(kVTRotation_CCW90)
        }
        VTPixelTransferSessionCreate(allocator: nil, pixelTransferSessionOut: &toRGB)
        VTPixelTransferSessionCreate(allocator: nil, pixelTransferSessionOut: &toYUV)
        try proc.startSession(configuration: cfg)
    }
    deinit { proc.endSession() }

    static func rotation(_ angle: CFString) -> VTPixelRotationSession {
        var s: VTPixelRotationSession?
        VTPixelRotationSessionCreate(nil, &s)
        guard let s, VTSessionSetProperty(s, key: kVTPixelRotationPropertyKey_Rotation, value: angle) == 0 else { fail("cannot turn frames") }
        return s
    }
    func turned(_ pb: CVPixelBuffer, _ session: VTPixelRotationSession, _ p: CVPixelBufferPool) -> CVPixelBuffer {
        let b = buffer(p), st = VTPixelRotationSessionRotateImage(session, pb, b)
        if st != 0 { fail("VTPixelRotation failed \(st)") }
        return b
    }
    /// A frame as the converter takes it, and the converter's picture as an upright NV12 frame.
    func forConverter(_ pb: CVPixelBuffer) -> CVPixelBuffer {
        guard let sidePool, let cw else { return converted(pb, toRGB, srcPool) }
        return converted(turned(pb, cw, sidePool), toRGB, srcPool)
    }
    func fromConverter(_ pb: CVPixelBuffer) -> CVPixelBuffer {
        guard let sidePool, let ccw else { return converted(pb, toYUV, outPool) }
        return turned(converted(pb, toYUV, sidePool), ccw, outPool)
    }

    func buffer(_ p: CVPixelBufferPool) -> CVPixelBuffer {
        var b: CVPixelBuffer?
        CVPixelBufferPoolCreatePixelBuffer(nil, p, &b)
        guard let b else { fail("no pixel buffer") }
        for (k, v) in [(kCVImageBufferColorPrimariesKey, kCVImageBufferColorPrimaries_ITU_R_709_2),
                       (kCVImageBufferTransferFunctionKey, kCVImageBufferTransferFunction_ITU_R_709_2),
                       (kCVImageBufferYCbCrMatrixKey, kCVImageBufferYCbCrMatrix_ITU_R_709_2)] {
            CVBufferSetAttachment(b, k, v, .shouldPropagate)
        }
        return b
    }
    func converted(_ pb: CVPixelBuffer, _ session: VTPixelTransferSession?, _ p: CVPixelBufferPool) -> CVPixelBuffer {
        let b = buffer(p), st = VTPixelTransferSessionTransferImage(session!, from: pb, to: b)
        if st != 0 { fail("VTPixelTransfer failed \(st)") }
        return b
    }
    /// The picture `phase` (0 to 1) of the way from a to b, as NV12.
    func between(_ a: CVPixelBuffer, _ ta: Double, _ b: CVPixelBuffer, _ tb: Double, phase: Double) async throws -> CVPixelBuffer {
        func tm(_ s: Double) -> CMTime { CMTime(seconds: s, preferredTimescale: 90000) }
        let dst = buffer(dstPool)
        guard let fa = VTFrameProcessorFrame(buffer: forConverter(a), presentationTimeStamp: tm(ta)),
              let fb = VTFrameProcessorFrame(buffer: forConverter(b), presentationTimeStamp: tm(tb)),
              let fd = VTFrameProcessorFrame(buffer: dst, presentationTimeStamp: tm(ta + phase * (tb - ta))),
              let par = VTFrameRateConversionParameters(sourceFrame: fa, nextFrame: fb, opticalFlow: nil, interpolationPhase: [Float(phase)],
                                                        submissionMode: .random, destinationFrames: [fd]) else { fail("bad frame-rate conversion parameters") }
        // the completion handler, not `try await process(parameters:)`: that name also returns a sequence that does nothing until it is read
        let err: Error? = await withCheckedContinuation { c in proc.process(parameters: par) { _, e in c.resume(returning: e) } }
        if let err { throw err }
        return fromConverter(dst)
    }
}

/// `frames` output frames at 30 fps with the skipped ones made up. false (and nothing written) when this Mac cannot.
func decodeSmooth(_ s: Src, start: Double, frames: Int, scaler: Scaler?, fw: FrameWriter) async throws -> Bool {
    guard let sm = try Smoother(w: fw.w, h: fw.h) else { return false }
    let from = max(0, start - 0.25), dur = Double(frames) / 30.0 + 0.6
    let shift = gridShift(try await frameTimes(s, from: from, dur: dur), start: start, frames: frames)
    let (r, samples) = try makeReader(s, from: from, dur: dur)
    typealias Frame = (pb: CVPixelBuffer, t: Double)
    func next() async throws -> Frame? {
        while let sb = try await samples.next() {
            guard let pb = imageBuffer(sb) else { continue }
            let t = sb.presentationTimeStamp.seconds
            guard let sc = scaler else { return (pb, t) }
            let own = sm.buffer(sm.outPool)   // the scaler has one buffer; here two frames are held at a time
            let st = VTPixelTransferSessionTransferImage(sc.session!, from: pb, to: own)
            if st != 0 { fail("VTPixelTransfer failed \(st)") }
            return (own, t)
        }
        return nil
    }
    guard var a = try await next() else { fail("no frames decoded (status \(r.status.rawValue) \(String(describing: r.error)))") }
    var b = try await next(), made = 0
    for k in 0..<frames {
        let t = start + Double(k) / 30.0 + shift
        while let n = b, n.t <= t + onTime { a = n; b = try await next() }
        if let n = b, t - a.t >= onTime, n.t - a.t <= maxGap {
            fw.load(try await sm.between(a.pb, a.t, n.pb, n.t, phase: (t - a.t) / (n.t - a.t)))
            made += 1
        } else { fw.load(a.pb) }
        fw.emit()
    }
    if r.status == .failed { fail("decode failed: \(String(describing: r.error))") }
    r.cancelReading()
    eprint("osadav: made \(made) of \(frames) frames (shift \(Int((shift * 1000).rounded())) ms)")
    return true
}

func runDecode() async throws {
    let s = try await openSrc(srcPath)
    var outW = s.width, outH = s.height
    var scaler: Scaler? = nil
    if let sw = opts["--scale-width"], let swv = Int(sw), swv > 0, swv < s.width {
        outW = swv / 2 * 2
        outH = Int((Double(s.height) * Double(outW) / Double(s.width) / 2).rounded()) * 2
        scaler = Scaler(w: outW, h: outH)
    }
    let fw = FrameWriter(w: outW, h: outH)
    func ld(_ pb: CVPixelBuffer) { fw.load(scaler?.scale(pb) ?? pb) }
    var have = false
    if let ts = opts["--times"] {
        // One frame per requested time: the frame being displayed at that time.
        for t in ts.split(separator: ",").compactMap({ Double($0) }) {
            let tt = min(max(0, t), max(0, s.duration - 0.02))
            let (r, samples) = try makeReader(s, from: max(0, tt - 0.2), dur: 0.45)
            var got = false
            while let sb = try await samples.next() {
                guard let pb = imageBuffer(sb) else { continue }
                let pts = sb.presentationTimeStamp.seconds
                if pts <= tt + 0.004 || !got { ld(pb); got = true; have = true }
                if pts > tt + 0.004 { break }
            }
            r.cancelReading()
            fw.emit()
        }
    } else {
        let start = Double(opts["--start"] ?? "0") ?? 0
        let frames = Int(opts["--frames"] ?? "0") ?? 0
        if opts["--smooth"] == "1" && frames > 0 {
            if try await decodeSmooth(s, start: start, frames: frames, scaler: scaler, fw: fw) {
                fflush(stdout)
                return
            }
            eprint("osadav: no frame-rate converter on this Mac; frames are repeated")
        }
        // Constant 30 fps resampling: output frame k shows the source frame
        // displayed at start + k/30 (latest pts <= that time). Handles VFR.
        let (r, samples) = try makeReader(s, from: max(0, start - 0.25), dur: frames > 0 ? Double(frames) / 30.0 + 0.6 : nil)
        let eps = 0.004
        var k = 0
        var pending: Sample? = nil
        func target(_ k: Int) -> Double { start + Double(k) / 30.0 }
        loop: while frames == 0 || k < frames {
            if pending == nil { pending = try await samples.next() }
            guard let sb = pending else { break }
            pending = nil
            let pts = sb.presentationTimeStamp.seconds
            if pts <= target(k) + eps || !have {
                // This frame is (so far) the latest at or before target k.
                if let pb = imageBuffer(sb) { ld(pb); have = true }
                if pts <= target(k) + eps { continue loop }
            }
            // sb is after target k: emit current frame for all targets before sb.
            while (frames == 0 || k < frames) && target(k) + eps < pts { fw.emit(); k += 1 }
            pending = sb
        }
        if !have { fail("no frames decoded (status \(r.status.rawValue) \(String(describing: r.error)))") }
        // Source ended: hold the last frame. For "until end" mode emit one final frame.
        if frames == 0 { fw.emit(); k += 1 }
        while frames > 0 && k < frames { fw.emit(); k += 1 }
        r.cancelReading()
    }
    if !have { fail("no frames decoded") }
    fflush(stdout)
    eprint("osadav: wrote \(fw.count) frames \(outW)x\(outH)")
}

// ---------------------------------------------------------------- suggest
// Analyses a clip for pick suggestions. One decode pass (Apple HDR->SDR, scaled
// to ~640 px), Vision on a frame every `--every` seconds (faces with head angle
// and capture quality, attention saliency, aesthetics), a coarse luma-difference
// motion score, audio RMS per 1/30 s, and the Live Photo key-photo time.
// All boxes are normalised to the *upright* frame, origin top-left.
// Scoring happens in Python (osad/suggest.py) so it can change without re-analysis.

struct SBox: Encodable { var x: Double, y: Double, w: Double, h: Double, q: Double, yaw: Double?, pitch: Double? }
struct SFeat: Encodable {
    var t: Double
    var faces: [SBox] = []
    var salient: [SBox] = []
    var aes: Double? = nil
    var utility: Bool? = nil
    var motion: Double = 0
}
struct SOut: Encodable {
    var version = 1
    var duration = 0.0
    var every = 0.2
    var stillTime: Double? = nil
    var samples: [SFeat] = []
    var audioRms: [Float] = []
    var seconds: [String: Double] = [:]
}

func stillImageTime(_ asset: AVURLAsset) async -> Double? {
    guard let tracks = try? await asset.loadTracks(withMediaType: .metadata) else { return nil }
    for t in tracks {
        guard let r = try? AVAssetReader(asset: asset) else { continue }
        let o = AVAssetReaderTrackOutput(track: t, outputSettings: nil)
        guard r.canAdd(o) else { continue }
        let metadata = r.outputMetadataProvider(for: o)
        do { try r.start() } catch { continue }
        while let g = try? await metadata.next() {
            for it in g.items where (it.identifier?.rawValue ?? "").hasSuffix("still-image-time") {
                r.cancelReading()
                return g.timeRange.start.seconds
            }
        }
        r.cancelReading()
    }
    return nil
}

func runSuggest() async throws {
    let t0 = CFAbsoluteTimeGetCurrent()
    let s = try await openSrc(srcPath)
    let every = Double(opts["--every"] ?? "0.2") ?? 0.2
    var out = SOut(); out.duration = s.duration; out.every = every
    out.stillTime = await stillImageTime(s.asset)
    let deg = Int((atan2(Double(s.transform.b), Double(s.transform.a)) * 180 / .pi).rounded())
    let orient: CGImagePropertyOrientation = deg == 90 ? .right : deg == -90 ? .left : (abs(deg) == 180 ? .down : .up)

    let r = try AVAssetReader(asset: s.asset)
    let sc = 640.0 / Double(max(s.width, s.height))
    let o = AVAssetReaderTrackOutput(track: s.track, outputSettings: [
        kCVPixelBufferPixelFormatTypeKey as String: kCVPixelFormatType_420YpCbCr8BiPlanarVideoRange,
        kCVPixelBufferWidthKey as String: Int((Double(s.width) * sc / 2).rounded()) * 2,
        kCVPixelBufferHeightKey as String: Int((Double(s.height) * sc / 2).rounded()) * 2,
        AVVideoColorPropertiesKey: [
            AVVideoColorPrimariesKey: AVVideoColorPrimaries_ITU_R_709_2,
            AVVideoTransferFunctionKey: AVVideoTransferFunction_ITU_R_709_2,
            AVVideoYCbCrMatrixKey: AVVideoYCbCrMatrix_ITU_R_709_2,
        ],
    ])
    let samples = try startReader(r, o)
    var next = 0.0
    var prev: [UInt8]? = nil
    var tVision = 0.0
    while let sb = try await samples.next() {
        guard let pb = imageBuffer(sb) else { continue }
        let pts = sb.presentationTimeStamp.seconds
        if pts + 0.001 < next { continue }
        next = pts + every - 0.001
        var f = SFeat(t: pts)
        CVPixelBufferLockBaseAddress(pb, .readOnly)
        let base = CVPixelBufferGetBaseAddressOfPlane(pb, 0)!.assumingMemoryBound(to: UInt8.self)
        let bpr = CVPixelBufferGetBytesPerRowOfPlane(pb, 0)
        let w = CVPixelBufferGetWidthOfPlane(pb, 0), h = CVPixelBufferGetHeightOfPlane(pb, 0)
        var luma = [UInt8](); luma.reserveCapacity((w / 8 + 1) * (h / 8 + 1))
        for y in Swift.stride(from: 0, to: h, by: 8) { for x in Swift.stride(from: 0, to: w, by: 8) { luma.append(base[y * bpr + x]) } }
        CVPixelBufferUnlockBaseAddress(pb, .readOnly)
        if let p = prev, p.count == luma.count {
            var d = 0; for k in 0..<luma.count { d += abs(Int(luma[k]) - Int(p[k])) }
            f.motion = Double(d) / Double(luma.count) / 255.0
        }
        prev = luma

        let tv = CFAbsoluteTimeGetCurrent()
        let handler = VNImageRequestHandler(cvPixelBuffer: pb, orientation: orient, options: [:])
        let rect = VNDetectFaceRectanglesRequest()
        let sal = VNGenerateAttentionBasedSaliencyImageRequest()
        let aes = VNCalculateImageAestheticsScoresRequest()
        try handler.perform([rect, sal, aes])
        let faces = rect.results ?? []
        if !faces.isEmpty {
            let fq = VNDetectFaceCaptureQualityRequest()
            fq.inputFaceObservations = faces
            try handler.perform([fq])
            for ob in fq.results ?? faces {
                let b = ob.boundingBox
                f.faces.append(SBox(x: b.midX, y: 1 - b.midY, w: b.width, h: b.height, q: Double(ob.faceCaptureQuality ?? 0),
                                    yaw: ob.yaw?.doubleValue, pitch: ob.pitch?.doubleValue))
            }
        }
        for ob in sal.results?.first?.salientObjects ?? [] {
            let b = ob.boundingBox
            f.salient.append(SBox(x: b.midX, y: 1 - b.midY, w: b.width, h: b.height, q: Double(ob.confidence), yaw: nil, pitch: nil))
        }
        if let a = aes.results?.first { f.aes = Double(a.overallScore); f.utility = a.isUtility }
        tVision += CFAbsoluteTimeGetCurrent() - tv
        out.samples.append(f)
    }
    if r.status == .failed { fail("decode failed: \(String(describing: r.error))") }
    out.seconds["vision"] = tVision

    let ta = CFAbsoluteTimeGetCurrent()
    if let at = try await s.asset.loadTracks(withMediaType: .audio).first {
        let ar = try AVAssetReader(asset: s.asset)
        let ao = AVAssetReaderTrackOutput(track: at, outputSettings: [
            AVFormatIDKey: kAudioFormatLinearPCM, AVLinearPCMBitDepthKey: 32, AVLinearPCMIsFloatKey: true,
            AVLinearPCMIsNonInterleaved: false, AVLinearPCMIsBigEndianKey: false,
            AVSampleRateKey: 48000, AVNumberOfChannelsKey: 1,
        ])
        if ar.canAdd(ao) {
            let audio = ar.outputProvider(for: ao)
            try ar.start()
            defer { ar.cancelReading() }
            var acc: Float = 0; var n = 0
            while let sb = try await audio.next() {
                guard let bb = sb.withUnsafeSampleBuffer({ CMSampleBufferGetDataBuffer($0) }) else { continue }
                defer { withExtendedLifetime(bb) {} }   // the PCM pointer borrows its storage
                var len = 0; var ptr: UnsafeMutablePointer<Int8>? = nil
                guard CMBlockBufferGetDataPointer(bb, atOffset: 0, lengthAtOffsetOut: nil, totalLengthOut: &len, dataPointerOut: &ptr) == 0, let p = ptr else { continue }
                p.withMemoryRebound(to: Float.self, capacity: len / 4) { fp in
                    for k in 0..<(len / 4) {
                        acc += fp[k] * fp[k]; n += 1
                        if n == 1600 { out.audioRms.append((acc / 1600).squareRoot()); acc = 0; n = 0 }
                    }
                }
            }
        }
    }
    out.seconds["audio"] = CFAbsoluteTimeGetCurrent() - ta
    out.seconds["total"] = CFAbsoluteTimeGetCurrent() - t0
    FileHandle.standardOutput.write(try JSONEncoder().encode(out))
}

do {
    switch cmd {
    case "trash-project":
        let folder = URL(fileURLWithPath: srcPath, isDirectory: true)
        guard folder.deletingLastPathComponent().lastPathComponent == "projects",
              FileManager.default.fileExists(atPath: folder.appendingPathComponent("project.json").path)
        else { fail("Expected a project folder") }
        do { try FileManager.default.trashItem(at: folder, resultingItemURL: nil) } catch { fail(error.localizedDescription) }
    case "decode": try await runDecode()
    case "info": try await runInfo()
    case "suggest": try await runSuggest()
    default: fail("unknown command \(cmd)")
    }
} catch { fail("\(error)") }
