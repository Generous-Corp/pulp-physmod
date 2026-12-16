// Offline smoke test for the installed BowedString AUv2. No audio device is opened.
// swift tools/qa/verify_bowed_au.swift [--preview]
import AVFoundation
import Foundation
import MachO

func fail(_ message: String) -> Never {
    FileHandle.standardError.write(Data((message + "\n").utf8))
    exit(1)
}

func code(_ value: String) -> UInt32 {
    value.utf8.reduce(0) { ($0 << 8) | UInt32($1) }
}

let arguments = Array(CommandLine.arguments.dropFirst())
guard arguments.isEmpty || arguments == ["--preview"] else {
    fail("Usage: swift verify_bowed_au.swift [--preview]")
}
let preview = !arguments.isEmpty
let expectedName = preview ? "BowedString Preview" : "BowedString"
let descriptor = AudioComponentDescription(
    componentType: kAudioUnitType_MusicDevice,
    componentSubType: code(preview ? "PBpv" : "PBoS"),
    componentManufacturer: code("Pulp"), componentFlags: 0, componentFlagsMask: 0)

func render(_ synth: AVAudioUnitMIDIInstrument) throws {
    guard synth.name == expectedName, synth.manufacturerName == "Pulp" else {
        fail("Unexpected instrument: \(synth.manufacturerName) \(synth.name)")
    }
    let images = (0..<_dyld_image_count()).compactMap { index -> String? in
        guard let name = _dyld_get_image_name(index) else { return nil }
        return String(cString: name)
    }.filter { $0.hasSuffix("/\(expectedName).component/Contents/MacOS/BowedString") }
    guard images.count == 1 else { fail("Cannot identify a unique loaded AU binary: \(images)") }
    print("Loaded \(images[0])")
    let engine = AVAudioEngine()
    let format = AVAudioFormat(standardFormatWithSampleRate: 48000, channels: 2)!
    engine.attach(synth)
    engine.connect(synth, to: engine.mainMixerNode, format: format)
    try engine.enableManualRenderingMode(.offline, format: format, maximumFrameCount: 512)
    try engine.start()
    defer { engine.stop() }

    let buffer = AVAudioPCMBuffer(pcmFormat: format, frameCapacity: 512)!
    var peaks = [Float](repeating: 0, count: 4)
    var sustainEnergy = 0.0
    for block in 0..<340 {
        if block == 10 { synth.startNote(57, withVelocity: 100, onChannel: 0) }
        if block == 150 { synth.stopNote(57, onChannel: 0) }
        guard try engine.renderOffline(512, to: buffer) == .success, buffer.frameLength == 512 else {
            fail("Incomplete block \(block)")
        }
        let phase = block < 10 ? 0 : block < 150 ? 1 : block < 300 ? 2 : 3
        for channel in 0..<2 {
            for frame in 0..<512 {
                let sample = buffer.floatChannelData![channel][frame]
                guard sample.isFinite else { fail("Nonfinite sample in block \(block)") }
                peaks[phase] = max(peaks[phase], abs(sample))
                if (50..<150).contains(block) { sustainEnergy += Double(sample) * Double(sample) }
            }
        }
    }
    let rms = sqrt(sustainEnergy / (100 * 512 * 2))
    print("\(synth.name) v\(synth.version) 48 kHz A3: sustain RMS \(rms), pre/note/release/tail peaks \(peaks)")
    guard peaks[0] < 0.001, rms > 0.001, peaks.max()! < 1, peaks[3] < 0.001 else {
        fail("Expected quiet start, sustained note without clipping and quiet tail")
    }
}

AVAudioUnit.instantiate(with: descriptor, options: [.loadInProcess]) { unit, error in
    guard let synth = unit as? AVAudioUnitMIDIInstrument else {
        fail(error?.localizedDescription ?? "Missing \(expectedName) AU")
    }
    do { try render(synth) } catch { fail(error.localizedDescription) }
    exit(0)
}
DispatchQueue.global().asyncAfter(deadline: .now() + 30) { fail("AU render timed out") }
dispatchMain()
