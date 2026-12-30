"""Exact-version source transformation for an isolated, operator-approved copy.

Pure function only. Does not find services, edit files, restart or deploy.
The installer must provide a private serve/cesar_native.py binding to one pinned
Gate, ledger and GPU. Never patch an arbitrary or partially modified runtime.
"""

import ast
import hashlib

SOURCE_SHA256 = "3559e37576da8673cf409883c93104aff7f7448d03d005bec919cb1482bc6474"


def patch_source(body):
    if hashlib.sha256(body).hexdigest() != SOURCE_SHA256:
        raise ValueError("unreviewed Strata server revision")
    text = body.decode()
    replacements = [
        (
            "sys.path.insert(0, str(ROOT))   # run as a script (run-<model>.bat) as well as a module\n",
            "sys.path.insert(0, str(ROOT))   # run as a script (run-<model>.bat) as well as a module\nfrom serve.cesar_native import GATE as cesar_gate\n",
        ),
        (
            "        def do_GET(self):\n",
            '        def do_GET(self):\n            with cesar_gate.request(self, "GET") as allowed:\n                if allowed:\n                    return self._cesar_get()\n\n        def _cesar_get(self):\n',
        ),
        (
            "        def do_POST(self):\n",
            '        def do_POST(self):\n            with cesar_gate.request(self, "POST") as allowed:\n                if allowed:\n                    return self._cesar_post()\n\n        def _cesar_post(self):\n',
        ),
        (
            "    def ensure_loaded(self):\n",
            '    def ensure_loaded(self):\n        try:\n            cesar_gate.ensure_load_allowed()\n        except Exception as exc:\n            raise GpuBusy("CESAR media window blocks automatic reload", retry_after=15) from exc\n        return self._cesar_ensure_loaded()\n\n    def _cesar_ensure_loaded(self):\n',
        ),
        (
            "def main(argv=None, *, lifecycle_event=None, interrupt_exit_code: int = 0) -> int:\n",
            "def main(argv=None, *, lifecycle_event=None, interrupt_exit_code: int = 0) -> int:\n    cesar_gate.startup()\n    try:\n        return _cesar_main(argv, lifecycle_event=lifecycle_event, interrupt_exit_code=interrupt_exit_code)\n    finally:\n        cesar_gate.ready()\n\ndef _cesar_main(argv=None, *, lifecycle_event=None, interrupt_exit_code: int = 0) -> int:\n",
        ),
        (
            "    httpd = serve(svc, host=a.host, port=a.port)\n",
            "    httpd = serve(svc, host=a.host, port=a.port)\n    cesar_gate.ready()\n",
        ),
    ]
    for before, after in replacements:
        if text.count(before) != 1:
            raise ValueError("ambiguous patch point")
        text = text.replace(before, after, 1)
    ast.parse(text)
    return text.encode()
