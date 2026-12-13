"""The adversarial smoke must verify HTTP status as well as error text."""
import ast
from contextlib import redirect_stdout
from io import BytesIO, StringIO
import json
from pathlib import Path
import unittest
from urllib.error import HTTPError


SOURCE = Path(__file__).with_name('smoke_three_service_adversarial.py')
TREE = ast.parse(SOURCE.read_text(encoding='utf-8'), filename=str(SOURCE))
FUNCTION = next(item for item in TREE.body if isinstance(item, ast.FunctionDef) and item.name == 'rejected')


def exercise(status, body):
    def action(*_args, **_kwargs):
        raise HTTPError('http://127.0.0.1/', status, 'failure', {}, BytesIO(json.dumps(body).encode()))
    namespace = {'action': action, 'HTTPError': HTTPError, 'json': json}
    exec(compile(ast.Module(body=[FUNCTION], type_ignores=[]), str(SOURCE), 'exec'), namespace)
    with redirect_stdout(StringIO()):
        return namespace['rejected']('preview', {}, 'expected reason')


class AdversarialRejectionTests(unittest.TestCase):
    def test_expected_status_and_message(self):
        self.assertEqual(exercise(400, {'error': 'expected reason'}), {'error': 'expected reason'})

    def test_same_message_with_wrong_status_is_not_accepted(self):
        for code in (401, 403, 409, 500):
            with self.subTest(code=code), self.assertRaisesRegex(AssertionError, f'unexpected HTTP {code}'):
                exercise(code, {'error': 'expected reason'})

    def test_wrong_or_malformed_error_is_not_accepted(self):
        for body in ({'error': 'different'}, {'error': None}, {'message': 'expected reason'}, ['expected reason']):
            with self.subTest(body=body), self.assertRaisesRegex(AssertionError, 'unexpected HTTP 400'):
                exercise(400, body)

    def test_three_rejections_use_the_shared_status_checked_helper(self):
        calls = [node for node in ast.walk(TREE) if isinstance(node, ast.Call)
                 and isinstance(node.func, ast.Name) and node.func.id == 'rejected']
        self.assertEqual(len(calls), 3)


if __name__ == '__main__': unittest.main()
