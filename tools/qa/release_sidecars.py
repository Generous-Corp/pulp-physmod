"""Revalidate external BowedString evidence at the Developer ID signing boundary.

Read data only. Never run a host, launch an editor or execute a supplied verifier.
The Forge SDK belongs to the frozen test host, independently of the producer SDK.
"""
import hashlib
import json
import math
from pathlib import Path
import re
import wave
import xml.etree.ElementTree as ET

from physical_studio_qa import payload_manifest
from verify_bow_trace import inspect_capture, sha
import verify_reaper_pressure as pressure

BINARY = "Contents/MacOS/BowedString"
FORGE = "9c5af4ee9008f7d9770d0c91a22309c7d77d9cab"
FORGE_TREE = "6be431244e0d1d6c2010b999ba7435c4a4d52787"
FORGE_SDK = dict(version="1.310.0", source="0a620974adf1b33d8e677037a4c44d44fe77bcb7",
                 archive_sha256="2b2a6a2736352b437e6ba497c8cb02293e112028486798ec37b5af17d890d627",
                 provenance_sha256="8de9a8fc463466cb5c3c7fb572d424c5151508bb6dfa41ed60e7821986301764")
# Ordered Catch2 Original expressions from the qualified host. Pin the actual
# modular and sequencer assertions separately from their measured values.
FORGE_EXPRESSIONS = (
    "5c17072bce4ce3f792ce0524b40ca5ee32953c6bb8bc8fe4f1712ac505709ce0",
    "84a8c34ee2e78228f0b7e39e794a94f69b30c36b65ff6e5285c4541f2cf5bfeb",
)

# Frozen first-press replay, REAPER 7.86/macOS-arm64, single A3 note.
REAPER_HOST = "9bb04baf6b8468eebe97d5c27d58ef37aefbeec9af4db89e2e5bad5680b946b0"
PROJECT = "dc580cebb6ba8bcb7a1b35e3a07b65ced0e0f5d0ae43d60ab3f1fc0dd1705d26"
GESTURE = "c53a9dffd8ddc3700ddfd810aab006497df5fb40bb2591b16c8c492b867168be"
REFERENCE = "babc258f37b0b314c1d976ccc17b8c85f693fb20b2752ee1aa5c95c666b02642"
PCM = "c4befbbc804828d143c564e6a635f0a0a3aca84215c1ce0b5646d04c55e8c2c0"


def digest(data):
    return hashlib.sha256(data).hexdigest()


def manifest_digest(data):
    return digest(json.dumps(data, sort_keys=True, separators=(",", ":")).encode())


def require(condition, message):
    if not condition:
        raise ValueError(message)


def read_receipt(path, source):
    raw = path.read_bytes()
    report = json.loads(raw)
    # A diagnostic or ineligible run is never a pass, even when its
    # individual measurements passed.
    labels = " ".join(report.get(key, "") for key in ("scope", "combination"))
    require(report.get("status") == "pass"
            and report.get("signing_allowed", True) is True
            and report.get("release_eligible", True) is True
            and not re.search(r"development|ineligible|diagnostic|not for release", labels, re.I)
            and report["source"] == source,
            f"Failed, development-only or stale signing evidence: {path.name}")
    return report, digest(raw)


def verify_live(root, report, qa_sha256, app_sha256, provenance):
    gesture = report["gesture_reference"]
    require(report["qa_sha256"] == qa_sha256 and report["app_sha256"] == app_sha256
            and report["sdk"] == provenance["sdk"] and report["device"] == "null"
            and report["presentation"] == "offscreen+live"
            and re.fullmatch("[0-9a-f]{64}", report["perfetto_sha256"]),
            "Expected live bow and drag from the verified silent build")
    require(gesture["vellum"] == provenance["vellum"] and gesture["nativeSteps"] == 96
            and gesture["browser"] == ["Cello", "CelloPMS"] and gesture["browserStepsPerDesign"] == 96
            and gesture["scenario_sha256"] == sha(Path(__file__).with_name("verify_gesture_reference.mjs"))
            and re.fullmatch("[0-9a-f]{64}", gesture["tracker_sha256"]),
            "Wrong browser, native or Vellum gesture evidence")
    for name in ("bow", "knob", "live_bow", "live_drag"):
        folder = root / name.replace("_", "-")
        require(report[name] == inspect_capture(folder, name.endswith("bow"), live=name.startswith("live_")),
                f"Changed trace files or timing for {name}")
    require(report["live_drag"]["sha256"]["pressure.csv"] == report["knob"]["sha256"]["pressure.csv"],
            "Live and offscreen pressure sweeps differ")


def verify_forge_xml(data, fixture, checks):
    root = ET.fromstring(data)
    require(root.tag == "Catch2TestRun" and root.get("name") == "forge-test-sequencer-product"
            and root.get("rng-seed") == "100310" and root.get("filters") == "[hosted-clap]",
            "Wrong Forge host, filter or seed")
    for tag, count in (("OverallResults", 5201), ("OverallResultsCases", 2)):
        result, = root.findall(tag)
        require(result.attrib == dict(successes=str(count), failures="0", expectedFailures="0", skips="0"),
                "Incomplete Forge " + tag)
    axis, combined = root.findall("TestCase")
    values = {}
    for case, name, count, expected in (
            (axis, "Forge lane events drive a hosted BowedString CLAP", 3883, FORGE_EXPRESSIONS[0]),
            (combined, "a saved three-axis gesture and moving pitch release the same hosted note", 1318,
             FORGE_EXPRESSIONS[1])):
        result, = case.findall("OverallResult")
        rows = list(case.iter("Expression"))
        require(case.get("name") == name and result.get("success") == "true" and result.get("skips") == "0"
                and len(rows) == count and all(row.get("success") == "true" for row in rows),
                "Missing, skipped or failed Forge assertions")
        expressions = [" ".join(row.findtext("Original", "").split()) for row in rows]
        require(manifest_digest(expressions) == expected, "Forge assertion sequence changed")
        paths = []
        for row in rows:
            original, expanded = (row.findtext(k, "").strip() for k in ("Original", "Expanded"))
            require(expanded, "Missing Forge assertion result")
            if original == "path":
                paths.append(expanded)
            for key in ("squared_delta", "shell_delta", "tail_delta"):
                if key in original:
                    value = float(expanded.partition(" > ")[0])
                    require(math.isfinite(value) and value > 1e-4, "Missing Forge audio response")
                    values.setdefault(key, []).append(value)
        require(paths == [f'"{fixture}"'], "Forge XML tested another CLAP")
    require(len(values["squared_delta"]) == len(values["shell_delta"]) == 3
            and len(values["tail_delta"]) == 1
            and checks == dict(cases=2, assertions=5201, failed=0, skipped=0,
                               axis_order=["bow-pressure", "bow-position", "bow-speed"],
                               equal_stereo_routes=["direct", "offline", "modular", "sequencer"],
                               direct_rms_delta=values["squared_delta"], sequencer_rms_delta=values["shell_delta"],
                               released_vs_held_tail_rms_delta=values["tail_delta"][0]),
            "Forge receipt disagrees with hosted assertions")


def verify_consumer(directory, report):
    # The consumer receipt qualifies only Forge. The outer production report
    # separately qualifies this particular Studio build inside that host.
    raw = (directory / "consumer.json").read_bytes()
    record = json.loads(raw)
    host = report["host"]
    consumer = report["identity"]["consumer"]
    require(digest(raw) == report["forge_reference_sha256"] and record["status"] == "pass"
            and record["schema"] == "forge.consumer-qualification.v1" and record["release_eligible"] is False
            and record["forge"]["head"] == report["forge"] == consumer["source"]["head"] == FORGE
            and record["forge"]["tree"] == consumer["source"]["tree"] == FORGE_TREE
            and record["sdk"] == report["host_sdk"] == FORGE_SDK
            and report["host_vellum"]["source"] == "55940e93598fe529a70da8b17015fce3d34944d4"
            and record["warning_early_returns"] == [] and record["catalog"] == dict(fixture=True, ranking=True)
            and record["bundles"] == 18 and record["artifacts"][host["path"]] == host["sha256"]
            and all(host[key] == record["host"][key] for key in ("path", "sha256", "bytes")),
            "Wrong Forge host, consumer qualification or SDK")
    for label, count in (("focused", 3), ("legacy", 10), ("full", 2090), ("targeted", 11)):
        name = label + ".xml"
        xml = (directory / name).read_bytes()
        suite = ET.fromstring(xml)
        cases = suite.findall("testcase")
        require(record["ctest"][label] == dict(registered=count, passed=count, failed=0, skipped=0,
                                                xml_sha256=digest(xml))
                and record["evidence"][name]["sha256"] == digest(xml)
                and suite.tag == "testsuite" and suite.get("tests") == str(count) and len(cases) == count
                and all(case.get("status") == "run" for case in cases)
                and all(suite.get(key, "0") == "0" for key in ("disabled", "skipped", "errors", "failures"))
                and all(suite.find(".//" + tag) is None for tag in ("failure", "error", "skipped", "disabled")),
                "Incomplete Forge consumer suite: " + label)


def verify_loaded_images(report, clap, provenance):
    state = report["identity"]
    host, provider = state["consumer"]["images"]
    plugin, *libraries = state["plugin_images"]
    manifest = clap["bundle_manifest"]
    require(host == report["host"] and plugin == report["plugin"] == state["studio"]["image"]
            and provider["sha256"] == report["host_vellum"]["libraries"][Path(provider["path"]).name]["sha256"]
            and plugin["path"] == str(Path(clap["bundle"]) / BINARY)
            and plugin["sha256"] == manifest[BINARY][1] and plugin["inode"] == clap["executable_inode"]
            and plugin["bytes"] == clap["executable_bytes"], "Forge did not load the verified CLAP")
    expected = {str(Path(clap["bundle"]) / "Contents/Frameworks" / name): checksum
                for name, checksum in provenance["runtime_sha256"].items()}
    require(len(libraries) == 3 and {item["path"]: item["sha256"] for item in libraries} == expected,
            "Forge loaded another Vellum runtime")
    images = [host, provider, plugin, *libraries]
    pid = report["pid"]
    require(type(pid) is int and pid > 0 and len({item["path"] for item in images}) == 6
            and sorted(report["images_in_process"]) == sorted(
                f'dyld[{pid}]: <{item["uuid"]}> {item["path"]}' for item in images),
            "Missing or mismatched Forge process images")


def verify_forge(root, report, qa_sha256, clap, provenance, version):
    studio, producer = report["identity"]["studio"], report["producer_sdk"]
    # In this schema top-level source is the producer. The Forge head and tree
    # live under identity.consumer.source and the separate consumer receipt.
    require(report["schema"] == "forge.explicit-candidate.v2" and report["stage"] == "build"
            and report["release_eligible"] is True and report["rehearsal"] is False
            and report["signed_bundle_verified"] is False and report["unchanged_after"] is True
            and report["input_sha256"] == studio["full_sha256"] == qa_sha256
            and report["source"] == studio["source"]["head"] == provenance["source"]
            and studio["source"]["tree"] == provenance["tree"] and report["version"] == version
            and studio["ctests"] == 41 and studio["gates"] >= 46
            and producer["source"] == provenance["sdk"] and producer["version"] == provenance["sdk_version"]
            and producer["provenance_sha256"] == provenance["sdk_provenance_sha256"]
            and report["producer_vellum"]["source"] == provenance["vellum"],
            "Wrong Forge build-stage receipt, Studio QA or producer SDK")
    env = report["environment"]
    require(env["PULP_AUDIO_DEVICE"] == "null" and env["PULP_TEST_OFFSCREEN"] == env["PULP_HEADLESS"] == "1"
            and env["VELLUM_TEST_OFFSCREEN"] == env["DYLD_PRINT_LIBRARIES"] == "1",
            "Forge test did not use silent offscreen settings and loaded-image verification")
    manifest = clap["bundle_manifest"]
    require(report["fixture"] == clap["bundle"] and report["bundle_files"] == len(manifest)
            and report["bundle_manifest_sha256"] == studio["build_manifest_sha256"] == manifest_digest(manifest),
            "Forge used another CLAP bundle")
    verify_consumer(root.parent, report)
    verify_loaded_images(report, clap, provenance)
    xml = (root / "assertions.xml").read_bytes()
    require(report["xml_sha256"] == digest(xml), "Changed Forge assertions")
    verify_forge_xml(xml, report["fixture"], report["checks"])


def verify_reaper_audio(path, render):
    with wave.open(str(path), "rb") as audio:
        require((audio.getframerate(), audio.getnchannels(), audio.getsampwidth(), audio.getnframes())
                == (48000, 2, 3, 120000), "Wrong REAPER audio format")
        pcm = audio.readframes(120000)
    require(digest(pcm) == render["pcm_sha256"] == PCM, "REAPER PCM differs from the frozen replay")
    samples = [int.from_bytes(pcm[i:i + 3], "little", signed=True) / 8388608 for i in range(0, len(pcm), 3)]

    def rms(start, end):
        return math.sqrt(sum(x * x for x in samples[2 * start:2 * end]) / (2 * (end - start)))

    actual = dict(peak=max(map(abs, samples)), leading=rms(0, 9600),
                  sustain=rms(16800, 57600), tail=rms(108000, 120000))
    require(all(math.isclose(value, render[key], rel_tol=1e-10) for key, value in actual.items())
            and .001 < actual["sustain"] < actual["peak"] < 1
            and actual["leading"] < .00001 and actual["tail"] < actual["sustain"] * .1,
            "Missing REAPER note onset, sustain or release")


def verify_reaper(root, report, clap):
    pair = root / "guest/pair"
    output, inputs = pair / "frame/output", pair / "frame/in"
    case = report["cases"]["frame"]
    manifest = clap["bundle_manifest"]
    require(report["project"] == PROJECT == sha(pair / "frozen.rpp")
            and report["gesture"] == GESTURE == sha(root / "vm-private/paired.py")
            and report["pcm_matches"] is True and case["binary"] == manifest[BINARY][1]
            and case["host_sha256"] == REAPER_HOST == (output / "reaper-host.sha256").read_text().split()[0]
            and case["files"] == {p.name: sha(p) for p in output.iterdir() if p.is_file()},
            "Wrong or altered REAPER replay, host or files")
    require(payload_manifest(inputs / "BowedString.clap") == manifest
            and case["manifest_sha256"] == sha(inputs / "bundle.sha256")
            and (output / "guest-identity.txt").read_text().split()[0] == case["binary"],
            "REAPER did not receive the verified CLAP")
    lines = (inputs / "bundle.sha256").read_text().splitlines()
    require(sorted(lines) == sorted(f"{entry[1]}  BowedString.clap/{name}" for name, entry in manifest.items()),
            "Wrong REAPER input manifest")
    expected = [line.split("  ", 1)[1] + ": OK" for line in lines]
    for filename in ("guest-before.txt", "guest-after.txt", "source-identity.txt"):
        require((output / filename).read_text().splitlines() == expected, "REAPER bundle changed during replay")
    inode, size, path = (output / "guest-stat.txt").read_text().strip().split(maxsplit=2)
    loaded = (output / "guest-loaded-plugin.txt").read_text().strip().split(maxsplit=8)
    require(loaded[0] == "REAPER" and loaded[1] == case["pid"] == (output / "reaper.pid").read_text().strip()
            and loaded[6:] == [size, inode, path] and path.endswith("/BowedString.clap/" + BINARY)
            and inode == case["inode"] and size == case["size"] == str(clap["executable_bytes"]),
            "REAPER loaded module identity mismatch")
    require((output / "audio-endpoints.txt").read_text().strip().splitlines()
            == ["coreaudioindevnew=<none>", "coreaudiooutdevnew=<none>"], "REAPER used a physical audio device")

    pre = output / "pre-gesture"
    ready = json.loads((pre / "readiness.json").read_bytes())
    frames = ready["samples"][-2:]
    require(ready["success"] is True and ready["editor_input_events"] == 0
            and ready["gesture"] == GESTURE and ready["reference_sha256"] == REFERENCE
            and ready["oracle"] == sha(Path(pressure.__file__))
            and len(ready["host_actions"]) <= 1
            and all(a["host_only"] == "Still Evaluating" for a in ready["host_actions"])
            and len(frames) == 2 and all("refused" not in row and abs(row["needle"] - .2) <= .02
                                         and 0 <= row["max_tile_delta"] <= 15 for row in frames)
            and frames[-1]["ready_sha256"] == sha(pre / "ready.png")
            and report["readiness"] == dict(record=sha(pre / "readiness.json"), late_frames=frames,
                                             host_actions=ready["host_actions"], oracle=ready["oracle"],
                                             editor_input_events=0), "Invalid REAPER pre-gesture state")
    result = pressure.verify_pressure(output, upward_pixels=108, backing_scale=2, project_sha256=PROJECT,
                                      reference_path=root / "reference.png", reference_sha256=REFERENCE)
    editor = dict(line.split("=", 1) for line in (output / "guest-editor-status.txt").read_text().splitlines())
    require(case["editor"] == editor and report["first_press"] == result
            and report["visual_change"] == result["changed_pixels"], "REAPER first pressure edit changed")
    verify_reaper_audio(output / "guest-bowed-a3.wav", case["render"])


def verify_signing_sidecars(live_path, forge_path, reaper_path, *, qa_sha256, gates, provenance, version):
    """Bind all three independent reports to the just-validated QA and bundle inventory."""
    try:
        app = gates["native-imported-editor-BowedString"]["bundle_manifest"]
        clap, = [item for item in gates["plugin-artifacts"]["present"]
                 if item["format"] == "CLAP" and item["instrument"] == "BowedString"]
        live, live_sha = read_receipt(live_path, provenance["source"])
        forge, forge_sha = read_receipt(forge_path, provenance["source"])
        reaper, reaper_sha = read_receipt(reaper_path, provenance["source"])
        verify_live(live_path.parent, live, qa_sha256, app[BINARY][1], provenance)
        verify_forge(forge_path.parent, forge, qa_sha256, clap, provenance, version)
        verify_reaper(reaper_path.parent, reaper, clap)
        require([sha(p) for p in (live_path, forge_path, reaper_path)] == [live_sha, forge_sha, reaper_sha],
                "Signing receipts changed during verification")
        return dict(qa_sha256=qa_sha256, live_sha256=live_sha, forge_sha256=forge_sha, reaper_sha256=reaper_sha)
    except (OSError, EOFError, KeyError, TypeError, AttributeError, IndexError, ET.ParseError, wave.Error) as error:
        raise ValueError(f"Incomplete live or host signing evidence: {error}") from error
