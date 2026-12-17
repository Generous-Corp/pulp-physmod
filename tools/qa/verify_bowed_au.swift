// Offline smoke test for BowedString AUv2 without opening an audio device.
// swift tools/qa/verify_bowed_au.swift [--preview|--section [component-path]|--solo component-path]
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
let section = arguments.first == "--section"
let solo = arguments.first == "--solo"
guard arguments.isEmpty || arguments == ["--preview"] ||
      (section && arguments.count <= 2) || (solo && arguments.count == 2) else {
    fail("Usage: swift verify_bowed_au.swift [--preview|--section [component-path]|--solo component-path]")
}
let noteOption = ProcessInfo.processInfo.environment["PHYSMOD_AU_NOTE"] ?? "57"
guard let note = UInt8(noteOption), note <= 127 else {
    fail("PHYSMOD_AU_NOTE must be a MIDI note from 0 through 127")
}
let bowPosition = ProcessInfo.processInfo.environment["PHYSMOD_AU_BOW_POSITION"].map { value -> Float in
    guard let position = Float(value), (0...100).contains(position) else {
        fail("PHYSMOD_AU_BOW_POSITION must be a percentage from 0 through 100")
    }
    return position
}
let preview = arguments == ["--preview"]
let executable = section ? "CelloSectionPreview" : "BowedString"
let expectedName = preview ? "BowedString Preview" : executable
let requestedBinary: URL? = arguments.count == 2
    ? URL(fileURLWithPath: arguments[1]).appendingPathComponent("Contents/MacOS/\(executable)")
        .resolvingSymlinksInPath()
    : nil
var descriptor = AudioComponentDescription(
    componentType: kAudioUnitType_MusicDevice,
    componentSubType: code(section ? "PCsp" : (preview ? "PBpv" : "PBoS")),
    componentManufacturer: code("Pulp"), componentFlags: 0, componentFlagsMask: 0)

if let binary = requestedBinary {
    let componentURL = binary.deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
    guard let bundle = Bundle(url: componentURL),
          let components = bundle.object(forInfoDictionaryKey: "AudioComponents") as? [[String: Any]],
          components.count == 1, let info = components.first,
          info["type"] as? String == "aumu", info["subtype"] as? String == (section ? "PCsp" : "PBoS"),
          info["manufacturer"] as? String == "Pulp",
          let name = info["name"] as? String,
          let version = info["version"] as? UInt32,
          let factoryName = info["factoryFunction"] as? String else {
        fail("Invalid \(expectedName) component metadata: \(componentURL.path)")
    }
    guard let image = dlopen(binary.path, RTLD_NOW | RTLD_LOCAL) else {
        fail("Could not load requested AU: \(String(cString: dlerror()))")
    }
    guard let symbol = dlsym(image, factoryName) else { fail("Missing AU factory: \(factoryName)") }
    // Register an alternate subtype for this process so the installed preview
    // cannot be selected through the same four-character registration code.
    descriptor.componentSubType = code(section ? "PCqa" : "PBqa")
    let factory = unsafeBitCast(symbol, to: AudioComponentFactoryFunction.self)
    _ = AudioComponentRegister(&descriptor, name as CFString, version, factory)
}

func render(_ synth: AVAudioUnitMIDIInstrument) throws {
    guard synth.name == expectedName, synth.manufacturerName == "Pulp" else {
        fail("Unexpected instrument: \(synth.manufacturerName) \(synth.name)")
    }
    let images = (0..<_dyld_image_count()).compactMap { index -> String? in
        guard let name = _dyld_get_image_name(index) else { return nil }
        return String(cString: name)
    }.filter { $0.hasSuffix("/\(expectedName).component/Contents/MacOS/\(executable)") }
    guard images.count == 1 else { fail("Cannot identify a unique loaded AU binary: \(images)") }
    if let binary = requestedBinary,
       URL(fileURLWithPath: images[0]).resolvingSymlinksInPath() != binary {
        fail("Loaded AU differs from requested binary: \(images[0])")
    }
    print("Loaded \(images[0])")
    let engine = AVAudioEngine()
    let format = AVAudioFormat(standardFormatWithSampleRate: 48000, channels: 2)!
    engine.attach(synth)
    engine.connect(synth, to: engine.mainMixerNode, format: format)
    try engine.enableManualRenderingMode(.offline, format: format, maximumFrameCount: 512)
    try engine.start()
    defer { engine.stop() }

    if let position = bowPosition {
        let id: AudioUnitParameterID = 5 // Bow Position
        let scope = kAudioUnitScope_Global
        let setStatus = AudioUnitSetParameter(synth.audioUnit, id, scope, 0, position, 0)
        var applied: AudioUnitParameterValue = 0
        let getStatus = AudioUnitGetParameter(synth.audioUnit, id, scope, 0, &applied)
        guard setStatus == noErr, getStatus == noErr, abs(applied - position) < 0.001 else {
            fail("Bow Position did not apply: set \(setStatus), read \(getStatus), value \(applied)")
        }
        print("Bow Position: \(applied)%")
    }

    let buffer = AVAudioPCMBuffer(pcmFormat: format, frameCapacity: 512)!
    let output = try ProcessInfo.processInfo.environment["PHYSMOD_AU_WAV"].map { path in
        guard !FileManager.default.fileExists(atPath: path) else { fail("Output already exists") }
        var settings = format.settings
        settings[AVLinearPCMIsNonInterleaved] = false
        return try AVAudioFile(forWriting: URL(fileURLWithPath: path), settings: settings)
    }
    var peaks = [Float](repeating: 0, count: 4)
    var sustainEnergy = 0.0
    // Off-bridge notes can ring longer. Keep the quiet-tail threshold and
    // measure the last 40 blocks of a longer render when position is set.
    let totalBlocks = bowPosition == nil ? 340 : 440
    for block in 0..<totalBlocks {
        if block == 10 { synth.startNote(note, withVelocity: 100, onChannel: 0) }
        if block == 150 { synth.stopNote(note, onChannel: 0) }
        guard try engine.renderOffline(512, to: buffer) == .success, buffer.frameLength == 512 else {
            fail("Incomplete block \(block)")
        }
        try output?.write(from: buffer)
        let phase = block < 10 ? 0 : block < 150 ? 1 : block < totalBlocks - 40 ? 2 : 3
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
    print("\(synth.name) v\(synth.version) 48 kHz MIDI \(note): sustain RMS \(rms), pre/note/release/tail peaks \(peaks)")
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
