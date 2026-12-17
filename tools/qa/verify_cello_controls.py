"""Compare the native instrument picker and hosted cello section on the same bow-control sweep."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess

import numpy as np
import soundfile as sf


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read(path):
    samples, rate = sf.read(path, always_2d=True)
    if rate != 48000 or samples.shape != (144000, 2) or not np.isfinite(samples).all():
        raise ValueError(f"Invalid stereo render: {path}")
    if not 0.001 < np.max(np.abs(samples)) < 1:
        raise ValueError(f"Silent or overloaded render: {path}")
    return samples


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("pulp", "app", "clap", "output"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--note", type=int, choices=range(128), metavar="MIDI",
                        help="test a specific MIDI note instead of the default A2")
    args = parser.parse_args()
    note = 45 if args.note is None else args.note
    binary = args.app / "Contents/MacOS/BowedString"
    files = [binary, args.clap / "Contents/MacOS/BowedString", args.pulp]
    hashes = {str(path): digest(path) for path in files}
    args.output.mkdir(parents=True, exist_ok=False)
    native = args.output / "native"
    native_command = [str(binary), "--render-cello-controls", str(native)]
    if args.note is not None:
        native_command.append(str(note))
    subprocess.run(native_command, check=True, timeout=120)
    results = {}
    for control, parameter in (("position", 5), ("pressure", 4)):
        for value in (15, 30, 50, 70, 85):
            key = f"{control}-{value}"
            wave = args.output / f"{key}.wav"
            command = [
                str(args.pulp), "audio", "render", "--plugin", str(args.clap), "--format", "clap",
                "--id", "com.pulp.bowed-string.cello-section", "--out", str(wave),
                "--in-channels", "0", "--sample-rate", "48000", "--duration-ms", "3000",
                "--wav-format", "float32", "--midi", f"note:{note},100,0,72000",
                "--initial-param", "9=70.07874", "--initial-param", f"{parameter}={value}",
            ]
            with wave.with_suffix(".log").open("w") as log:
                subprocess.run(command, check=True, timeout=45, stdout=log, stderr=subprocess.STDOUT)
            ref = read(wave)
            take = read(native / wave.name)
            energy = np.sum(ref**2, axis=0)
            if np.any(energy == 0):
                raise ValueError(f"Silent hosted channel: {key}")
            errors = np.sqrt(np.sum((take - ref)**2, axis=0) / energy)
            results[key] = dict(relative_error=errors.tolist(), native=digest(native / wave.name),
                                hosted=digest(wave), command=command)
            print(key, errors, flush=True)
    if hashes != {str(path): digest(path) for path in files}:
        raise ValueError("Binaries changed during measurement")
    for control in ("position", "pressure"):
        for source in ("native", "hosted"):
            renders = {item[source] for key, item in results.items() if key.startswith(control)}
            if len(renders) != 5:
                raise ValueError(f"Repeated {source} render during {control} sweep")
    if any(not np.all(np.asarray(item["relative_error"]) < 0.01) for item in results.values()):
        raise ValueError("Native and hosted audio differ by at least 1% RMS")
    (args.output / "receipt.json").write_text(json.dumps(dict(note=note, hashes=hashes, native_command=native_command, takes=results), indent=2))


if __name__ == "__main__":
    main()
