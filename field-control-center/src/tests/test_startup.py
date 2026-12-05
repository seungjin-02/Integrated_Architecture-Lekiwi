import importlib
import os
from http import HTTPStatus
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'lekiwi_web_operator'), str(ROOT / 'prepared-native')]
from lekiwi_web_operator.http_server import OperatorRequestHandler
from xlerobot_web_operator.native_source import verify_prepared
from xlerobot_web_operator.run_native import main

class ControlCenterSmoke(unittest.TestCase):
    def test_launcher_and_routes_without_ros_or_recording(self):
        native = importlib.import_module('lekiwi_web_operator.__main__')
        source = verify_prepared(ROOT / 'prepared-native')
        self.assertEqual(source, ROOT / 'prepared-native')
        with TemporaryDirectory() as directory:
            def check_routes(robot, args, stop, *, request_handler):
                self.assertTrue(args.read_only)
                handler = object.__new__(request_handler)
                server = SimpleNamespace()
                with patch.object(OperatorRequestHandler, "__init__", return_value=None):
                    request_handler.__init__(handler, None, None, server)
                handler.server = server
                with patch.object(handler, '_send') as send:
                    for path in ('/', '/mobile/', '/mobile/mobile.js', '/mobile/mobile.css'):
                        handler._serve_static(path)
                        self.assertEqual(send.call_args.args[0], HTTPStatus.OK, path)
                    handler._serve_static('/monitor/')
                    self.assertEqual(send.call_args.args[0], HTTPStatus.NOT_FOUND)
                for path in ('/api/events', '/api/recordings', '/api/alerts', '/api/sessions'):
                    self.assertEqual(handler._get_api(path, {})[0], HTTPStatus.NOT_FOUND, path)
                response = handler._get_api('/api/mobile/diagnostics', {})
                self.assertEqual(response[0], HTTPStatus.OK)
                self.assertIn('devices', json.loads(response[2]))
                self.assertIs(request_handler.do_POST, OperatorRequestHandler.do_POST)
                return 0

            env = {key: value for key, value in os.environ.items()
                   if key not in ('XLEROBOT_EVENT_TOKEN', 'XLEROBOT_EVENT_LOG_PAUSED')}
            env['LEKIWI_MAP_DIR'] = directory
            with patch.dict(os.environ, env, clear=True), patch.object(native, 'RobotService'), patch.object(native, '_serve', check_routes):
                self.assertEqual(main([
                    '--native-source', str(source),
                    '--web-config', str(ROOT / 'runtime/mobile.example.json'),
                    '--library', str(Path(directory) / 'library.json'),
                    '--', '--read-only'
                ]), 0)
        self.assertNotIn('observability', sys.modules)

if __name__ == '__main__':
    unittest.main()

