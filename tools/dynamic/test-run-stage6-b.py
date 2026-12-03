"""Check stage 6 executable selection with simulated child processes."""

import importlib.util
import io
import json
import sys
import tempfile
import unittest
from contextlib import chdir, redirect_stdout
from pathlib import Path
from subprocess import CompletedProcess
from unittest.mock import patch


SPEC = importlib.util.spec_from_file_location(
    "stage6_driver", Path(__file__).with_name("run-stage6-b.py"),
)
driver = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(driver)

PROGRAMS = ("job_runner.exe", "vector_build.exe", "write_probe.exe")


class Stage6BinaryDirectoryTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.output = self.root / "sweep"

    def make_binaries(self, folder, programs=PROGRAMS):
        folder.mkdir(parents=True)
        for program in programs:
            (folder / program).touch()

    def assert_launch_paths(self, directory, options):
        self.make_binaries(directory)
        timings = {"p50": 0, "p95": 0, "p99": 0}
        probe = {
            "confirmed_writes": 1, "first_sequence": 1, "last_sequence": 1,
            "published_sequence": 1, "immediately_visible": 1, "visibility_mismatches": 0,
            "survived_reopen": 1, "sequence_after_reopen": 1, "wal_bytes_written": 136,
            "live_vectors": 2, "write_acknowledge_ns": timings, "visible_read_ns": timings,
            "query_ns": timings, "open_ns": 0, "reopen_ns": 0, "delta_resident_bytes": 0,
        }
        reopen = {"recovered_sequence": 1, "recovered_live": 2, "open_ns": 0}
        children = [CompletedProcess([], 0, text, "")
                    for text in ("fixture\n", "build\n", json.dumps(probe), json.dumps(reopen))]
        with (
            patch.object(driver, "ROOT", self.root),
            redirect_stdout(io.StringIO()),
            patch.object(driver.subprocess, "run", side_effect=children) as launched,
        ):
            self.assertEqual(driver.main(
                ["--output", str(self.output), "--write-counts", "1", *options]), 0)

        run = self.output / "writes-00001"
        fixture, build, write, recovery = [call.args[0] for call in launched.call_args_list]
        self.assertEqual(fixture[:3], [sys.executable, "-m", "evaluation.static_fixture"])
        self.assertEqual(build, [
            str(directory / "job_runner.exe"), "512", "300", str(run / "build-job.json"),
            str(directory / "vector_build.exe"), "--config", str(run / "build.json"),
            "--report", str(run / "build-report.json"),
        ])
        self.assertEqual(write, [
            str(directory / "write_probe.exe"), "--index", str(run / "index"),
            "--dimension", "16", "--writes", "1", "--queries", "10",
            "--k", "10", "--seed", "20261125",
        ])
        self.assertEqual(recovery, [
            str(directory / "write_probe.exe"), "--index", str(run / "index"),
            "--dimension", "16", "--reopen-only",
        ])
        self.assertTrue(all(call.kwargs["cwd"] == self.root for call in launched.call_args_list))
        self.assertEqual((run / "build.log").read_text(encoding="utf-8"), "build\n")

    def test_default_uses_repository_release_directory(self):
        self.assert_launch_paths(self.root / "build/windows/Release", [])

    def test_relative_custom_directory_with_spaces(self):
        caller = self.root / "caller"
        caller.mkdir()
        directory = caller / "Custom Build" / "Release"
        with chdir(caller):
            self.assert_launch_paths(directory, ["--binary-dir", "Custom Build/Release"])

    def test_missing_binary_reports_directory_before_creating_output(self):
        directory = self.root / "Incomplete Build"
        self.make_binaries(directory, ("job_runner.exe", "vector_build.exe"))
        (directory / "write_probe.exe").mkdir()
        with patch.object(driver.subprocess, "run") as launched:
            with self.assertRaises(SystemExit) as error:
                driver.main(["--output", str(self.output), "--binary-dir", str(directory)])

        self.assertIn(str(directory), str(error.exception))
        self.assertIn("write_probe.exe", str(error.exception))
        self.assertFalse(self.output.exists())
        launched.assert_not_called()


if __name__ == "__main__":
    unittest.main()
