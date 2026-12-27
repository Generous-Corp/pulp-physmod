"""Signing evidence regressions. Everything here is a temporary, offline fixture."""
import csv
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import wave

import package_verified_build as package
import release_sidecars as check
import test_live_presentation as live
import test_reaper_pressure as reaper


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data))


def table(path, rows):
    with path.open("w") as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)


class SigningEvidenceTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.qa = check.digest(b"qa")
        self.source = dict(source="studio", tree="studio-tree", sdk="producer-sdk", sdk_version="1.320.0",
                           sdk_provenance_sha256="sdk-proof", vellum="producer-vellum",
                           runtime_sha256={f"lib-{i}": check.digest(bytes([i])) for i in range(3)})
        self.app = check.digest(b"app")
        self.clap = dict(format="CLAP", instrument="BowedString", bundle="/build/CLAP/BowedString.clap",
                         executable_inode=35, executable_bytes=4,
                         bundle_manifest={check.BINARY: ["file", check.digest(b"clap")]})
        self.gates = {"native-imported-editor-BowedString": {"bundle_manifest": {
                          check.BINARY: ["file", self.app]}}, "plugin-artifacts": {"present": [self.clap]}}
        self.paths = [self.root / name for name in ("trace/receipt.json", "forge/build/hosted.json",
                                                   "host/reaper-viewport.json")]

    def verify(self):
        return check.verify_signing_sidecars(*self.paths, qa_sha256=self.qa, gates=self.gates,
                                              provenance=self.source, version="1.0.6")

    def test_each_missing_option_stops_before_signing_or_creating_evidence(self):
        qa, evidence = self.root / "qa.json", self.root / "results"
        write(qa, dict(status="pass", build=str(self.root)))
        args = ["package", str(self.root), str(qa), str(self.root / "out.pkg"),
                "--sign-app", "unused", "--sign-installer", "unused", "--runtime-evidence", str(evidence)]
        for missing in ("live", "forge", "reaper"):
            inputs = [arg for label in ("live", "forge", "reaper") if label != missing
                      for arg in ("--" + label + "-receipt", str(qa))]
            with self.subTest(missing=missing), patch.object(sys, "argv", args + inputs), \
                    patch.object(package, "build_signed_installer") as signer, \
                    patch.object(package, "notarize_and_staple_package") as notary:
                with self.assertRaisesRegex(ValueError, "Signing requires"):
                    package.main()
                signer.assert_not_called()
                notary.assert_not_called()
                self.assertFalse(evidence.exists())

    def test_public_packager_forwards_all_three_paths_as_single_arguments(self):
        script = Path(__file__).resolve().parents[1] / "package.sh"
        printer = self.root / "python3"
        printer.write_text("#!/bin/sh\nprintf '%s\\n' \"$@\"\n")
        printer.chmod(0o755)
        env = dict(os.environ, PATH=str(self.root) + os.pathsep + os.environ["PATH"])
        args = ["--live-receipt", "live files", "--forge-receipt", "forge files",
                "--reaper-receipt", "reaper files"]
        result = subprocess.check_output(["bash", script, "--verified-build", "build",
                                          "--receipt", "qa", "--out", "package", *args], env=env, text=True)
        self.assertEqual(result.splitlines()[1:], ["build", "qa", "package", *args])

    def test_past_development_rehearsal_and_wrong_studio_are_ineligible(self):
        path = self.paths[0]
        for changed in ({"status": "fail"}, {"status": "rehearsal-pass"}, {"release_eligible": False},
                        {"combination": "Local development comparison only."}, {"signing_allowed": False},
                        {"scope": "Diagnostic only"}, {"source": "older-studio"}):
            with self.subTest(changed=changed), self.assertRaisesRegex(ValueError, "stale signing"):
                write(path, {"source": "studio", "status": "pass", **changed})
                check.read_receipt(path, "studio")

    def live_capture(self):
        parent = self.paths[0].parent
        result = dict(source="studio", status="pass", qa_sha256=self.qa, sdk=self.source["sdk"],
                      presentation="offscreen+live", device="null", app_sha256=self.app,
                      perfetto_sha256=check.digest(b"processor"), gesture_reference=dict(
                          nativeSteps=96, browser=["Cello", "CelloPMS"], browserStepsPerDesign=96,
                          tracker_sha256=check.digest(b"tracker"), vellum=self.source["vellum"],
                          scenario_sha256=check.sha(Path(__file__).with_name("verify_gesture_reference.mjs"))))
        for name in ("bow", "knob", "live_bow", "live_drag"):
            held, visible = name.endswith("bow"), name.startswith("live")
            sample = live.PresentationTests() if held else live.LiveDragTests()
            sample.setUp()
            folder = parent / name.replace("_", "-")
            folder.mkdir(parents=True)
            rows = sample.rows if held else sample.rows()
            if visible:
                table(folder / "drawables.csv", sample.clocks)
            else:
                sample.events[-1]["args"].update(live=False, presentations=0)
                rows = [r for r in rows if r["name"] != "presentationInterval"]
                if held:
                    rows.append(live.event("bowInputToChangedPng", 3, 1000, 100))
                    rows.extend(live.event("sustainedBowCapture", 5, i * 1000, 1) for i in range(15))
                    for i in range(12):
                        (folder / f"hold-{i}.png").write_bytes(bytes([i]))
                    for frame in ("before-bow", "released", "settled"):
                        (folder / f"{frame}.png").write_bytes(b"resting")
            if not held:
                (folder / "pressure.csv").write_text(sample.pressure)
            write(folder / "drag.json", sample.events)
            table(folder / "perfetto.csv", rows)
            result[name] = check.inspect_capture(folder, held, live=visible)
        write(self.paths[0], result)
        return result

    def test_both_live_and_offscreen_gestures_are_required_for_this_build(self):
        result = self.live_capture()
        folder = self.paths[0].parent
        for changed in (dict(device="default"), dict(app_sha256="other"), dict(qa_sha256="wrong"),
                        dict(presentation="offscreen"), dict(sdk="old"), dict(live_bow={}), dict(live_drag={}),
                        dict(gesture_reference=dict(result["gesture_reference"], nativeSteps=95))):
            with self.subTest(changed=changed), self.assertRaises(ValueError):
                check.verify_live(folder, result | changed, self.qa, self.app, self.source)
        (folder / "bow/hold-5.png").write_bytes(b"altered")
        with self.assertRaisesRegex(ValueError, "Changed trace"):
            check.verify_live(folder, result, self.qa, self.app, self.source)

    def test_callback_only_diagnostics_cannot_reuse_successful_live_summary(self):
        result = self.live_capture()
        root = self.paths[0].parent
        sample = live.LiveDragTests()
        sample.setUp()
        sample.frames([])
        write(root / "live-drag/drag.json", sample.events)
        table(root / "live-drag/drawables.csv", sample.clocks)
        table(root / "live-drag/perfetto.csv", sample.rows())
        with self.assertRaisesRegex(ValueError, "Missing Metal"):
            check.verify_live(root, result, self.qa, self.app, self.source)

    def forge_capture(self):
        path = self.paths[1]
        root = path.parent.parent
        path.parent.mkdir(parents=True)
        bundle = self.clap["bundle"]
        host = dict(path="/forge/host", sha256=check.digest(b"host"), bytes=4, uuid="host")
        provider = dict(path="/sdk/provider", sha256=check.digest(b"provider"), uuid="provider")
        plugin = dict(path=bundle + "/" + check.BINARY, sha256=self.clap["bundle_manifest"][check.BINARY][1],
                      bytes=4, inode=35, uuid="clap")
        libraries = [dict(path=bundle + "/Contents/Frameworks/" + name, sha256=value, uuid=name)
                     for name, value in self.source["runtime_sha256"].items()]
        images = [host, provider, plugin, *libraries]
        consumer = dict(schema="forge.consumer-qualification.v1", status="pass", release_eligible=False,
                        forge=dict(head=check.FORGE, tree=check.FORGE_TREE), host=host, sdk=check.FORGE_SDK,
                        artifacts={host["path"]: host["sha256"]}, catalog=dict(fixture=True, ranking=True),
                        bundles=18, ctest={}, evidence={}, warning_early_returns=[])
        for label, count in (("focused", 3), ("legacy", 10), ("full", 2090), ("targeted", 11)):
            xml = root / (label + ".xml")
            xml.write_text(f'<testsuite tests="{count}">' + '<testcase status="run"/>' * count + '</testsuite>')
            consumer["evidence"][xml.name] = dict(sha256=check.sha(xml))
            consumer["ctest"][label] = dict(registered=count, passed=count, failed=0, skipped=0,
                                             xml_sha256=check.sha(xml))
        write(root / "consumer.json", consumer)
        digest = check.manifest_digest(self.clap["bundle_manifest"])
        studio = dict(source=dict(head="studio", tree="studio-tree"), full_sha256=self.qa,
                      image=plugin, ctests=41, gates=46, build_manifest_sha256=digest)
        identity = dict(studio=studio, consumer=dict(source=consumer["forge"], images=[host, provider]),
                        plugin_images=[plugin, *libraries])
        result = dict(schema="forge.explicit-candidate.v2", status="pass", stage="build", release_eligible=True,
                      source="studio", version="1.0.6", forge=check.FORGE, host_sdk=check.FORGE_SDK,
                      host_vellum=dict(source="55940e93598fe529a70da8b17015fce3d34944d4",
                                       libraries={"provider": provider}),
                      host=host, plugin=plugin, identity=identity, pid=41, rehearsal=False,
                      forge_reference_sha256=check.sha(root / "consumer.json"), signed_bundle_verified=False,
                      unchanged_after=True, input_sha256=self.qa, bundle_manifest_sha256=digest, bundle_files=1,
                      fixture=bundle, producer_sdk=dict(source=self.source["sdk"], version=self.source["sdk_version"],
                                                        provenance_sha256=self.source["sdk_provenance_sha256"]),
                      producer_vellum=dict(source=self.source["vellum"]),
                      images_in_process=[f'dyld[41]: <{i["uuid"]}> {i["path"]}' for i in images],
                      environment=dict(PULP_AUDIO_DEVICE="null", PULP_TEST_OFFSCREEN="1", PULP_HEADLESS="1",
                                       VELLUM_TEST_OFFSCREEN="1", DYLD_PRINT_LIBRARIES="1"))
        self.assertNotEqual(result["source"], result["forge"])
        self.assertNotEqual(result["producer_sdk"]["source"], result["host_sdk"]["source"])
        self.forge_xml(result)
        write(path, result)
        return result

    def forge_xml(self, report):
        xml = ['<Catch2TestRun name="forge-test-sequencer-product" rng-seed="100310" filters="[hosted-clap]">']
        expression_digests = []
        for name, count, keys in (
                ("Forge lane events drive a hosted BowedString CLAP", 3883, ["squared_delta", "shell_delta"] * 3),
                ("a saved three-axis gesture and moving pitch release the same hosted note", 1318, ["tail_delta"])):
            xml.append(f'<TestCase name="{name}">')
            names = ["path", *keys] + ["fixture"] * (count - len(keys) - 1)
            expression_digests.append(check.manifest_digest(names))
            for key in names:
                value = f'"{report["fixture"]}"' if key == "path" else "0.1 > 0.0001"
                xml.append(f'<Expression success="true"><Original>{key}</Original>'
                           f'<Expanded>{value}</Expanded></Expression>')
            xml.append('<OverallResult success="true" skips="0"/></TestCase>')
        for name, count in (("OverallResults", 5201), ("OverallResultsCases", 2)):
            xml.append(f'<{name} successes="{count}" failures="0" expectedFailures="0" skips="0"/>')
        data = ("".join(xml) + "</Catch2TestRun>").encode()
        (self.paths[1].parent / "assertions.xml").write_bytes(data)
        report.update(xml_sha256=check.digest(data), checks=dict(
            cases=2, assertions=5201, failed=0, skipped=0, axis_order=["bow-pressure", "bow-position", "bow-speed"],
            equal_stereo_routes=["direct", "offline", "modular", "sequencer"], direct_rms_delta=[.1] * 3,
            sequencer_rms_delta=[.1] * 3, released_vs_held_tail_rms_delta=.1))
        # Match synthetic expressions only in this isolated temporary fixture.
        swap = patch.object(check, "FORGE_EXPRESSIONS", expression_digests)
        swap.start()
        self.addCleanup(swap.stop)

    def test_forge_requires_the_current_producer_and_the_independent_frozen_consumer(self):
        result = self.forge_capture()
        def verify(record):
            check.verify_forge(self.paths[1].parent, record, self.qa, self.clap, self.source, "1.0.6")

        verify(result)
        for changed in (dict(forge="old"), dict(source=check.FORGE), dict(host_sdk=result["producer_sdk"]),
                        dict(producer_sdk=result["host_sdk"]), dict(input_sha256="stale"), dict(pid=99),
                        dict(stage="installed"), dict(rehearsal=True), dict(release_eligible=False),
                        dict(fixture="/other"), dict(bundle_manifest_sha256="old"), dict(images_in_process=[]),
                        dict(plugin=dict(result["plugin"], sha256="different"))):
            with self.subTest(changed=changed), self.assertRaises(ValueError):
                verify(result | changed)
        xml = self.paths[1].parent / "assertions.xml"
        data = xml.read_bytes()
        for old, new in ((b'success="true"', b'success="false"'), (b"fixture", b"other"),
                         (b'skips="0"', b'skips="1"'), (b"0.1 >", b"0.0 >")):
            with self.subTest(old=old), self.assertRaises(ValueError):
                xml.write_bytes(data.replace(old, new, 1))
                verify(dict(result, xml_sha256=check.sha(xml)))
        xml.write_bytes(data)
        (xml.parent.parent / "full.xml").write_bytes(b"<testsuite/>")
        with self.assertRaisesRegex(ValueError, "Incomplete Forge"):
            verify(result)

    def reaper_capture(self):
        path = self.paths[2]
        root = path.parent
        pair = root / "guest/pair"
        output, inputs = pair / "frame/output", pair / "frame/in"
        sample = reaper.PressureTests()
        sample.setUp()
        self.addCleanup(sample.doCleanups)
        sample.desktop(.2).save(sample.directory / "first.png")
        after = sample.desktop(.546)
        after.paste("orange", (120, 1120, 140, 1140))
        after.save(sample.directory / "first-after.png")
        pressure = sample.verify()
        shutil.copytree(sample.directory, output)
        shutil.copy(sample.reference, root)
        shutil.copy(sample.frozen, pair / "frozen.rpp")
        gesture = root / "vm-private/paired.py"
        gesture.parent.mkdir()
        gesture.write_text("fixture")
        binary = inputs / "BowedString.clap" / check.BINARY
        binary.parent.mkdir(parents=True)
        binary.write_bytes(b"clap")
        member = "BowedString.clap/" + check.BINARY
        (inputs / "bundle.sha256").write_text(f"{check.sha(binary)}  {member}\n")
        for name in ("guest-before.txt", "guest-after.txt", "source-identity.txt"):
            (output / name).write_text(member + ": OK\n")
        (output / "guest-identity.txt").write_text(check.sha(binary))
        (output / "reaper-host.sha256").write_text(check.REAPER_HOST)
        (output / "audio-endpoints.txt").write_text("coreaudioindevnew=<none>\ncoreaudiooutdevnew=<none>\n")
        (output / "reaper.pid").write_text("237")
        (output / "guest-stat.txt").write_text(f"19 4 /guest/{member}\n")
        (output / "guest-loaded-plugin.txt").write_text(f"REAPER 237 admin txt REG 1,0 4 19 /guest/{member}\n")
        before = output / "pre-gesture"
        before.mkdir()
        shutil.copy(output / "first.png", before / "ready.png")
        frames = [dict(needle=.2, max_tile_delta=0), dict(needle=.2, max_tile_delta=0,
                                                        ready_sha256=check.sha(before / "ready.png"))]
        ready = dict(success=True, host_actions=[], editor_input_events=0, gesture=check.sha(gesture),
                     oracle=check.sha(Path(check.pressure.__file__)), reference_sha256=sample.reference_hash,
                     samples=frames)
        write(before / "readiness.json", ready)
        pcm = bytearray(120000 * 6)
        pcm[16800 * 6:57600 * 6] = b"\x00\x00\x10" * (2 * (57600 - 16800))
        pcm[12000 * 6 + 2] = 32
        with wave.open(str(output / "guest-bowed-a3.wav"), "wb") as audio:
            audio.setparams((2, 3, 48000, 0, "NONE", "not compressed"))
            audio.writeframes(pcm)
        hashes = {p.name: check.sha(p) for p in output.iterdir() if p.is_file()}
        editor = dict(line.split("=", 1) for line in sample.status.read_text().splitlines())
        case = dict(binary=check.sha(binary), host_sha256=check.REAPER_HOST, files=hashes, pid="237",
                    inode="19", size="4", manifest_sha256=check.sha(inputs / "bundle.sha256"), editor=editor,
                    render=dict(leading=0, sustain=.125, peak=.25, tail=0, pcm_sha256=check.digest(pcm)))
        report = dict(source="studio", status="pass", project=sample.sha, gesture=check.sha(gesture),
                      pcm_matches=True, cases=dict(frame=case), first_press=pressure,
                      visual_change=pressure["changed_pixels"], readiness=dict(
                          record=check.sha(before / "readiness.json"), editor_input_events=0,
                          late_frames=frames, host_actions=[], oracle=ready["oracle"]))
        write(path, report)
        swap = patch.multiple(check, PCM=check.digest(pcm), REFERENCE=sample.reference_hash,
                              PROJECT=sample.sha, GESTURE=check.sha(gesture))
        swap.start()
        self.addCleanup(swap.stop)
        return report

    def test_all_three_receipts_bind_the_runtime_provenance_to_the_tested_bytes(self):
        self.live_capture()
        self.forge_capture()
        self.reaper_capture()
        with patch.object(package.subprocess, "run", side_effect=AssertionError("No launch during review")):
            self.assertEqual(self.verify(), dict(qa_sha256=self.qa, live_sha256=check.sha(self.paths[0]),
                                                 forge_sha256=check.sha(self.paths[1]),
                                                 reaper_sha256=check.sha(self.paths[2])))
        for path in self.paths:
            data = path.read_bytes()
            path.unlink()
            with self.subTest(missing=path.name), self.assertRaisesRegex(ValueError, "Incomplete"):
                self.verify()
            path.write_bytes(data)

    def test_reaper_rechecks_loaded_binary_first_press_and_null_audio(self):
        result = self.reaper_capture()
        root = self.paths[2].parent
        output = root / "guest/pair/frame/output"
        case = result["cases"]["frame"]
        for changed in (dict(binary="other"), dict(pid="1"), dict(inode="2"),
                        dict(render=dict(case["render"], pcm_sha256="other"))):
            with self.subTest(changed=changed), patch.dict(case, changed), self.assertRaises(ValueError):
                check.verify_reaper(root, result, self.clap)
        for name, data in (("audio-endpoints.txt", b"coreaudiooutdevnew=speaker"),
                           ("drag-release.txt", b"missing"), ("guest-before.txt", b"incomplete"),
                           ("first-after.png", (output / "first.png").read_bytes())):
            target = output / name
            old = target.read_bytes()
            target.write_bytes(data)
            with self.subTest(name=name), patch.dict(case["files"], {name: check.sha(target)}), \
                    self.assertRaises(ValueError):
                check.verify_reaper(root, result, self.clap)
            target.write_bytes(old)


if __name__ == "__main__":
    unittest.main()
