#!/usr/bin/env python3
"""Tests for the MoVE v19 toolchain. Synthetic bytes only."""

from __future__ import annotations

import contextlib
import io
import json
import pathlib
import struct
import sys
import tempfile
import unittest

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import mrf_v19  # noqa: E402


def _wave_hash() -> int:
    return mrf_v19.joaat("wave")


class SmokeTests(unittest.TestCase):
    def test_emit_smoke_is_two_state_wave_graph(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / "vise_animgraph_smoke.mrf"
            mrf_v19.emit_smoke(path)
            data = path.read_bytes()
            ir = mrf_v19.parse_mrf(data)
            self.assertEqual(ir["version"], 19)
            self.assertEqual(ir["name"], "vise_anim_smoke")
            self.assertEqual(ir["name_hash"], mrf_v19.hx(mrf_v19.joaat("vise_anim_smoke")))
            self.assertEqual(len(ir["definitions"]), 1)
            sig = ir["definitions"][0]
            self.assertEqual(sig["name"], "wave")
            self.assertEqual(sig["hash"], mrf_v19.hx(_wave_hash()))
            self.assertEqual(sig["type"], 7)
            self.assertEqual(sig["kind"], "request")
            machines = [node for node in ir["nodes"] if node.get("kind") == "statemachine"]
            self.assertEqual(len(machines), 1)
            machine = machines[0]
            self.assertEqual(machine["child_count"], 2)
            self.assertEqual(machine["initial"]["name"], "static_pose")
            self.assertEqual([state["name"] for state in machine["states"]], ["static_pose", "wave_test"])
            self.assertEqual(mrf_v19.compile_mrf(ir), data)

    def test_cli_emit_smoke(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / "smoke.mrf"
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = mrf_v19.main(["--emit-smoke", str(path)])
            self.assertEqual(rc, 0)
            self.assertTrue(path.is_file())
            self.assertIn("wrote", buf.getvalue())
            ir = mrf_v19.parse_mrf(path.read_bytes())
            self.assertEqual(ir["definitions"][0]["kind"], "request")


class RoundTripTests(unittest.TestCase):
    def test_decompile_compile_bytes_match(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            src = root / "smoke.mrf"
            spec = root / "smoke.json"
            out = root / "back.mrf"
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(mrf_v19.main(["--emit-smoke", str(src)]), 0)
            original = src.read_bytes()
            err = io.StringIO()
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
                rc = mrf_v19.main(["decompile", str(src), "-o", str(spec)])
            self.assertEqual(rc, 0, err.getvalue())
            ir = json.loads(spec.read_text(encoding="utf-8"))
            self.assertEqual(ir["nodes"][0]["kind"], "statemachine")
            with contextlib.redirect_stdout(io.StringIO()):
                rc = mrf_v19.main(["compile", str(spec), "-o", str(out)])
            self.assertEqual(rc, 0)
            self.assertEqual(out.read_bytes(), original)

    def test_positional_inspect_is_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = pathlib.Path(tmp) / "smoke.mrf"
            mrf_v19.emit_smoke(src)
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = mrf_v19.main([str(src), "--json"])
            self.assertEqual(rc, 0)
            ir = json.loads(buf.getvalue())
            self.assertEqual(ir["name"], "vise_anim_smoke")
            self.assertEqual(mrf_v19.compile_mrf(ir), src.read_bytes())


class RejectTests(unittest.TestCase):
    def _smoke(self) -> bytes:
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / "smoke.mrf"
            mrf_v19.emit_smoke(path)
            return path.read_bytes()

    def test_bad_magic_and_version(self):
        good = self._smoke()
        bad_magic = b"RSC8" + good[4:]
        with self.assertRaises(mrf_v19.MRFError) as mag:
            mrf_v19.parse_mrf(bad_magic)
        self.assertIn("RSC8", str(mag.exception))
        wrong = bytearray(good)
        wrong[:4] = b"XXXX"
        with self.assertRaises(mrf_v19.MRFError) as mag:
            mrf_v19.parse_mrf(bytes(wrong))
        self.assertIn("magic", str(mag.exception))
        for version in (18, 20, 0):
            broken = bytearray(good)
            struct.pack_into("<I", broken, 4, version)
            with self.assertRaises(mrf_v19.MRFError) as ver:
                mrf_v19.parse_mrf(bytes(broken))
            self.assertIn("version", str(ver.exception))

    def test_truncated_and_cli_rejection(self):
        good = self._smoke()
        with self.assertRaises(mrf_v19.MRFError):
            mrf_v19.parse_mrf(good[:10])
        with self.assertRaises(mrf_v19.MRFError):
            mrf_v19.parse_mrf(good + b"\x00")
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / "bad.mrf"
            path.write_bytes(b"not a move graph!!" + b"\x00" * 16)
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                rc = mrf_v19.main(["inspect", str(path)])
            self.assertEqual(rc, 1)
            self.assertIn("magic", err.getvalue())
            path.write_bytes(good[:16])
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                rc = mrf_v19.main(["decompile", str(path)])
            self.assertEqual(rc, 1)
            self.assertIn("invalid", err.getvalue())


class InspectTests(unittest.TestCase):
    def test_signal_table_and_state_machine(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / "smoke.mrf"
            mrf_v19.emit_smoke(path)
            data = path.read_bytes()
            ir = mrf_v19._parse_for_file(data)
            self.assertEqual(ir["arr_a"], [mrf_v19.hx(_wave_hash())])
            self.assertEqual(ir["arr_b"], [])
            self.assertEqual(ir["field34"], 0)
            self.assertEqual(ir["definitions"][0]["type"], 7)
            machine = ir["nodes"][0]
            self.assertEqual(machine["type"], 1)
            self.assertEqual(machine["type_name"], "StateMachine")
            self.assertEqual(machine["child_count"], 2)
            self.assertEqual(machine["initial"]["hash"], mrf_v19.hx(mrf_v19.joaat("static_pose")))
            self.assertEqual(machine["states"][1]["name_hash"], mrf_v19.hx(mrf_v19.joaat("wave_test")))
            containers = [node for node in ir["nodes"] if node.get("kind") == "container"]
            self.assertEqual(
                [node["name"] for node in containers],
                ["static_pose", "wave_test"],
            )
            self.assertEqual(mrf_v19.compile_mrf(ir), data)


if __name__ == "__main__":
    unittest.main()
