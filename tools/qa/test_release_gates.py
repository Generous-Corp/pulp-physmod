"""Reproduce the pre-signing failures without building or signing an installer."""
import unittest

from package_verified_build import require_native_editors


class NativeEditorGateTests(unittest.TestCase):
    def test_native_clap_receipt_must_match_for_every_probed_family(self):
        for name in ("BowedString", "Trumpet", "Woodwind"):
            with self.subTest(name=name):
                manifest = {"Contents/MacOS/" + name: ["file", "checked"]}
                plugins = [{"instrument": name, "format": "CLAP", "bundle_manifest": manifest}]
                key = "native-clap-editor-" + name
                gate = {"status": "pass", "bundle_manifest": manifest}
                require_native_editors({key: gate}, plugins, ())
                for bad in ({}, {"wind-clap-editor-" + name: gate},
                            {key: dict(gate, status="fail")}, {key: dict(gate, bundle_manifest={})}):
                    with self.assertRaisesRegex(ValueError, "native CLAP editor"):
                        require_native_editors(bad, plugins, ())

    def test_au_cannot_stand_in_for_hosted_clap(self):
        manifest = {"Contents/MacOS/BowedString": ["file", "checked"]}
        plugins = [{"instrument": "BowedString", "format": kind, "bundle_manifest": manifest}
                   for kind in ("AU", "CLAP")]
        gates = {"bowed-string-au-editor": {"status": "pass", "bundle_manifest": manifest}}
        with self.assertRaisesRegex(ValueError, "native CLAP editor"):
            require_native_editors(gates, plugins, ())
