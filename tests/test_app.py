"""The desktop shell (stitch_analyzer/app.py) and the bundled page. pywebview is replaced by a stub, so
these run with the standard library only."""

import base64
import enum
import json
import os
import re
import socket
import sys
import tempfile
import types
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class _FileDialog(enum.IntEnum):
    OPEN = 10
    FOLDER = 20
    SAVE = 30


sys.modules.setdefault("webview", types.SimpleNamespace(FileDialog=_FileDialog))

from stitch_analyzer import __version__, app  # noqa: E402


class FakeWindow:
    def __init__(self, answer):
        self.answer = answer
        self.calls = []

    def create_file_dialog(self, dialog_type, **kwargs):
        self.calls.append((dialog_type, kwargs))
        return self.answer


def b64(data):
    return base64.b64encode(data).decode()


class SaveFileTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def api_answering(self, answer):
        api = app.Api()
        window = FakeWindow(answer)
        api.attach(window)
        return api, window

    def test_writes_the_bytes_where_chosen(self):
        target = os.path.join(self.tmp.name, "LOGO.dsb")
        api, window = self.api_answering(target)
        data = bytes(range(256)) * 3
        self.assertEqual(api.save_file("LOGO.dsb", b64(data)), {"saved": target})
        with open(target, "rb") as fh:
            self.assertEqual(fh.read(), data)
        kind, kwargs = window.calls[0]
        self.assertEqual(kind, _FileDialog.SAVE)
        self.assertEqual(kwargs["save_filename"], "LOGO.dsb")
        self.assertEqual(kwargs["file_types"], ("Barudan DSB (*.dsb)", "All files (*.*)"))

    def test_dialog_answering_with_a_list(self):
        target = os.path.join(self.tmp.name, "a.svg")
        api, _ = self.api_answering((target,))
        self.assertEqual(api.save_file("a.svg", b64(b"<svg/>")), {"saved": target})

    def test_remembers_the_folder_for_the_next_save(self):
        target = os.path.join(self.tmp.name, "one.dst")
        api, window = self.api_answering(target)
        api.save_file("one.dst", b64(b"x"))
        api.save_file("two.dst", b64(b"y"))
        self.assertEqual(window.calls[0][1]["directory"], "")
        self.assertEqual(window.calls[1][1]["directory"], self.tmp.name)

    def test_cancelled(self):
        for answer in (None, (), ""):
            api, _ = self.api_answering(answer)
            self.assertEqual(api.save_file("x.dsz", b64(b"x")), {"cancelled": True})

    def test_bad_data_is_refused_before_asking(self):
        api, window = self.api_answering(os.path.join(self.tmp.name, "x.dst"))
        self.assertEqual(api.save_file("x.dst", "not base64!"), {"error": "the file data was not valid"})
        self.assertEqual(window.calls, [])

    def test_unwritable_place_is_an_error(self):
        api, _ = self.api_answering(os.path.join(self.tmp.name, "missing", "x.dst"))
        self.assertIn("error", api.save_file("x.dst", b64(b"x")))

    def test_suggested_name_is_only_a_name(self):
        api, window = self.api_answering(None)
        api.save_file("../../etc/x.png", b64(b"x"))
        self.assertEqual(window.calls[0][1]["save_filename"], "x.png")

    def test_unknown_extension_has_no_filter(self):
        api, window = self.api_answering(None)
        api.save_file("notes.txt", b64(b"x"))
        self.assertEqual(window.calls[0][1]["file_types"], ())


class PlacesTests(unittest.TestCase):
    def test_app_dir_per_platform(self):
        with mock.patch.object(sys, "platform", "darwin"):
            self.assertTrue(app.app_dir().endswith(os.path.join("Library", "Application Support",
                                                                "opendecodesk-stitch-analyzer")))
        with mock.patch.object(sys, "platform", "win32"), mock.patch.object(os, "name", "nt"), \
                mock.patch.dict(os.environ, {"APPDATA": "C:\\Users\\a\\AppData\\Roaming"}):
            self.assertEqual(app.app_dir(), os.path.join("C:\\Users\\a\\AppData\\Roaming",
                                                         "opendecodesk-stitch-analyzer"))
        with mock.patch.object(sys, "platform", "linux"), mock.patch.object(os, "name", "posix"), \
                mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": "/x/config"}):
            self.assertEqual(app.app_dir(), os.path.join("/x/config", "opendecodesk-stitch-analyzer"))

    def test_web_dir_from_source_has_the_page(self):
        web = app.web_dir()
        for name in ("index.html", "formats.js", "readers.js", os.path.join("fonts", "plex.css")):
            self.assertTrue(os.path.isfile(os.path.join(web, name)), name)

    def test_web_dir_when_frozen(self):
        with mock.patch.object(sys, "frozen", True, create=True), \
                mock.patch.object(sys, "_MEIPASS", "/bundle", create=True):
            self.assertEqual(app.web_dir(), os.path.join("/bundle", "web"))

    @staticmethod
    def listener(port):
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        if os.name != "nt":
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind(("127.0.0.1", port))
        s.listen()
        return s

    def test_port_falls_back_when_taken(self):
        if not app.port_is_free(app.HTTP_PORT):
            self.skipTest("the app's port is in use on this computer")
        self.assertEqual(app.pick_port(), app.HTTP_PORT)
        with self.listener(app.HTTP_PORT):
            with self.assertLogs("stitch_analyzer", "WARNING"):
                port = app.pick_port()
        self.assertNotEqual(port, app.HTTP_PORT)
        self.assertTrue(app.port_is_free(port))

    @unittest.skipIf(os.name == "nt", "TIME_WAIT doesn't block binding on Windows")
    def test_port_still_closing_from_the_last_run_counts_as_free(self):
        port = app.free_port()
        with self.listener(port) as srv:
            client = socket.create_connection(("127.0.0.1", port))
            conn, _ = srv.accept()
            conn.close()  # the server side closes first, so its end waits in TIME_WAIT, as after a run
            client.close()
        self.assertTrue(app.port_is_free(port))


class UpdateTests(unittest.TestCase):
    def api(self, updater):
        api = app.Api(updater=updater)
        window = mock.Mock()
        api.attach(window)
        return api, window

    def test_offers_a_newer_release_installs_it_and_closes(self):
        updater = mock.Mock()
        updater.check.return_value = {"version": "2026.12.05.01", "url": "…"}

        def install(info, progress):
            progress("Downloading version 2026.12.05.01… 50%")
            return "/Applications/New.app", True

        updater.install.side_effect = install
        api, window = self.api(updater)
        self.assertEqual(api.check_update(), {"version": "2026.12.05.01"})
        updater.check.assert_called_with(__version__)
        self.assertEqual(api.install_update(), {"path": "/Applications/New.app", "replaced": True})
        self.assertIn("setUpdateProgress(", window.evaluate_js.call_args[0][0])
        self.assertEqual(api.relaunch, "/Applications/New.app")
        window.destroy.assert_not_called()
        api.finish_update()
        window.destroy.assert_called_once()

    def test_nothing_newer_or_no_internet(self):
        updater = mock.Mock()
        updater.check.return_value = None
        api, _ = self.api(updater)
        self.assertIsNone(api.check_update())
        self.assertIn("error", api.install_update())
        updater.check.side_effect = OSError("no internet")
        self.assertIsNone(api.check_update())

    def test_a_failed_update_leaves_the_window_open(self):
        updater = mock.Mock()
        updater.check.return_value = {"version": "2026.12.05.01"}
        updater.install.side_effect = RuntimeError("The download didn't match")
        api, window = self.api(updater)
        api.check_update()
        error = api.install_update()["error"]
        self.assertIn("The download didn't match", error)
        self.assertIn("antivirus", error, "says what may be blocking it")
        self.assertIn("/releases/latest", error)
        self.assertIsNone(api.relaunch)
        api.finish_update()
        window.destroy.assert_not_called()

    def test_the_page_has_the_button_and_asks_once_loaded(self):
        with open(os.path.join(ROOT, "stitch_analyzer", "web", "index.html"), encoding="utf-8") as fh:
            page = fh.read()
        self.assertIn('id="updateBtn"', page)
        self.assertIn("Click Here to Update to", page)
        self.assertIn("pywebviewready", page)
        self.assertIn("#C2410C", page)
        # The startup check can be turned off, and is on unless it was.
        self.assertIn('id="updateCheck"', page)
        self.assertIn("Check for updates at startup", page)
        self.assertIn("localStorage.getItem(UPDATE_CHECK_KEY) !== 'off'", page)
        self.assertIn("if (updateCheck.checked) checkForUpdate();", page)


class SelfTestResultTests(unittest.TestCase):
    def answer(self, **kw):
        got = {"formats": True, "readers": True, "page": True, "bridge": True, "updater": True,
               "version": __version__}
        got.update(kw)
        return json.dumps(got)

    def test_all_there(self):
        self.assertEqual(app.self_test_result(self.answer()), (True, "ok"))

    def test_problems_are_named(self):
        ok, msg = app.self_test_result(self.answer(bridge=False, version="2020.01.01.01"))
        self.assertFalse(ok)
        self.assertIn("bridge", msg)
        self.assertIn("2020.01.01.01", msg)

    def test_the_version_is_plain(self):
        self.assertFalse(app.self_test_result(self.answer(version=f"v{__version__}"))[0])

    def test_garbage(self):
        self.assertFalse(app.self_test_result("nope")[0])
        self.assertFalse(app.self_test_result(None)[0])


def read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as fh:
        return fh.read()


class VersionTests(unittest.TestCase):
    def test_source_says_dev(self):
        # The real version is stamped in by CI for a release (scripts/release_version.py).
        self.assertEqual(__version__, "dev")

    def test_window_title_has_the_version(self):
        self.assertEqual(app.WINDOW_TITLE, f"OpenDecoDesk Stitch Analyzer {__version__}")

    def test_header_shows_the_brand_and_the_version_once(self):
        html = read("stitch_analyzer", "web", "index.html")
        header = re.search(r'<header class="app-header">(.*?)</header>', html, re.S).group(1)
        self.assertIn('<svg class="brand-mark" viewBox="0 0 32 32"', header)
        self.assertIn('stroke="#E8743B"', header)  # the orange D of the OpenDecoDesk mark
        self.assertIn('<span class="brand-name"><strong>OpenDecoDesk</strong> Stitch Analyzer</span>', header)
        self.assertEqual(re.findall(r'<span class="version-stamp">([^<]*)</span>', html), [__version__])
        self.assertIn(f"<title>OpenDecoDesk Stitch Analyzer {__version__}</title>", html)

    def test_the_page_and_its_files_have_the_version_in_their_addresses(self):
        # The address is the same on every run (fixed port), so this is what keeps a new version from
        # showing an earlier one's page out of the window's cache.
        self.assertEqual(app.page_url(), os.path.join(app.web_dir(), "index.html") + f"?v={__version__}")
        html = read("stitch_analyzer", "web", "index.html")
        self.assertIn(f'<link rel="stylesheet" href="fonts/plex.css?v={__version__}">', html)
        self.assertIn(f'<script src="formats.js?v={__version__}"></script>', html)
        self.assertIn(f'<script src="readers.js?v={__version__}"></script>', html)

    def test_files_are_sent_with_no_store(self):
        class Response:
            def __init__(self):
                self.headers = {"Last-Modified": "Tue, 27 Oct 2026 01:18:58 GMT"}

            def set_header(self, name, value):
                self.headers[name] = value

        bottle = types.ModuleType("bottle")
        bottle.static_file = lambda filename, root: Response()
        with mock.patch.dict(sys.modules, {"bottle": bottle}):
            app.no_store_files()
            app.no_store_files()  # twice is harmless: not wrapped again
            response = bottle.static_file("index.html", root="/web")
            self.assertEqual(response.headers["Cache-Control"], "no-store")
            self.assertTrue(bottle.static_file.no_store)
            self.assertEqual(bottle.static_file.__closure__[0].cell_contents.__name__, "<lambda>")

    def test_spec_takes_the_version_from_the_source(self):
        spec = read("opendecodesk-stitch-analyzer.spec")
        self.assertIn('"CFBundleShortVersionString": SHORT_VERSION', spec)
        self.assertIn('"CFBundleVersion": BUNDLE_VERSION', spec)
        self.assertNotRegex(spec, r"\d+\.\d+\.\d+")


class BundleTests(unittest.TestCase):
    def test_works_offline(self):
        allowed = {"http://www.w3.org/2000/svg"}
        for parts in (("index.html",), ("formats.js",), ("readers.js",), ("fonts", "plex.css")):
            urls = set(re.findall(r"https?://[^\s\"'`)<>]+", read("stitch_analyzer", "web", *parts)))
            self.assertEqual(urls - allowed, set(), os.path.join(*parts))

    def test_fonts_named_in_the_css_are_bundled(self):
        css = read("stitch_analyzer", "web", "fonts", "plex.css")
        names = re.findall(r"url\(([^)]+)\)", css)
        self.assertEqual(len(names), 7)
        for name in names:
            self.assertTrue(os.path.isfile(os.path.join(ROOT, "stitch_analyzer", "web", "fonts", name)), name)

    def test_page_loads_the_format_code_first(self):
        html = read("stitch_analyzer", "web", "index.html")
        formats = html.index(f'<script src="formats.js?v={__version__}"></script>')
        readers = html.index(f'<script src="readers.js?v={__version__}"></script>')
        self.assertLess(formats, readers)
        self.assertLess(readers, html.index("<script>"))


if __name__ == "__main__":
    unittest.main()
