"""Tests for the strict fleet ACE-Step protocol response validators."""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from urllib.parse import quote

sys.path.insert(
    0, str(Path(__file__).resolve().parents[1] / "skills" / "cesar-hybrid" / "scripts")
)

import fleet_ace_protocol as protocol  # noqa: E402


def _poll_body(
    status: int, result=None, task_id: str = "task-123", extra=None
) -> bytes:
    entry = {"task_id": task_id, "status": status}
    if result is not None:
        entry["result"] = result
    if extra:
        entry.update(extra)
    return json.dumps({"code": 200, "data": [entry]}).encode()


class ParseSubmissionTests(unittest.TestCase):
    def test_parse_submission_positive_ignores_extra_metadata(self) -> None:
        body = json.dumps(
            {"code": 200, "data": {"task_id": "task-123", "queue": 7}}
        ).encode()
        self.assertEqual(protocol.parse_submission(body), "task-123")

    def test_parse_submission_negative_payloads(self) -> None:
        bad = [
            b'{"code":500,"data":{"task_id":"task-123"}}',
            b'{"code":true,"data":{"task_id":"task-123"}}',
            b'{"code":200,"data":{"task_id":"/task-123"}}',
            b'{"code":200,"data":{"task_id":"task-123","task_id":"task-9"}}',
            b'{"code":200,"data":{"task_id":NaN}}',
            b"[]",
            b'{"code":200,"data":{"task_id":"t\xc3\xa9m"}}',
        ]
        for body in bad:
            with self.assertRaises(ValueError):
                protocol.parse_submission(body)


class ParsePollStatusTests(unittest.TestCase):
    def test_parse_poll_pending(self) -> None:
        self.assertEqual(
            protocol.parse_poll(_poll_body(0), task_id="task-123", batch_size=2),
            ("pending", ()),
        )

    def test_parse_poll_failed_ignores_raw_error(self) -> None:
        body = _poll_body(2, extra={"error": "GPU OOM: raw\n\x00 detail"})
        self.assertEqual(
            protocol.parse_poll(body, task_id="task-123", batch_size=1),
            ("failed", ()),
        )

    def test_parse_poll_requires_one_matching_task(self) -> None:
        dup = json.dumps(
            {
                "code": 200,
                "data": [
                    {"task_id": "task-123", "status": 0},
                    {
                        "task_id": "task-123",
                        "status": 1,
                        "result": [{"file": "/v1/audio?path=/a.wav"}],
                    },
                ],
            }
        ).encode()
        with self.assertRaises(ValueError):
            protocol.parse_poll(dup, task_id="task-123", batch_size=1)
        other = json.dumps(
            {"code": 200, "data": [{"task_id": "task-9", "status": 0}]}
        ).encode()
        with self.assertRaises(ValueError):
            protocol.parse_poll(other, task_id="task-123", batch_size=1)


class ParsePollCompletedTests(unittest.TestCase):
    def test_parse_poll_completed_list_preserves_order(self) -> None:
        result = [
            {"file": "/v1/audio?path=/tmp/a.wav"},
            {"file": "/v1/audio?path=/x/y_b/c.wav", "size": 12},
        ]
        self.assertEqual(
            protocol.parse_poll(
                _poll_body(1, result), task_id="task-123", batch_size=2
            ),
            ("completed", ("/v1/audio?path=/tmp/a.wav", "/v1/audio?path=/x/y_b/c.wav")),
        )

    def test_vendor_url_encoded_absolute_paths_are_accepted(self):
        paths = [
            "/tmp/ACE-Step-1.5/out/first.wav",
            "/tmp/ACE-Step-1.5/out/second file.wav",
        ]
        refs = ["/v1/audio?path=" + quote(path, safe="") for path in paths]
        result = [{"file": ref} for ref in refs]
        self.assertEqual(
            protocol.parse_poll(
                _poll_body(1, result), task_id="task-123", batch_size=2
            ),
            ("completed", tuple(refs)),
        )

    def test_encoded_and_plain_aliases_do_not_make_two_artifacts(self):
        result = [
            {"file": "/v1/audio?path=/tmp/a.wav"},
            {"file": "/v1/audio?path=%2Ftmp%2Fa.wav"},
        ]
        with self.assertRaises(ValueError):
            protocol.parse_poll(_poll_body(1, result), task_id="task-123", batch_size=2)

    def test_bad_encoded_urls_never_pass(self):
        for ref in (
            "/v1/audio?path=%2Ftmp%2F..%2Fa.wav",
            "/v1/audio?path=%2Ftmp%2F%252e%252e%2Fa.wav",
            "/v1/audio?path=%2ftmp%2fa.wav",
            "/v1/audio?path=%2Ftmp%2Fa.wav%26x%3D1",
            "/v1/audio?path=%2Ftmp%2Fa.wav&x=1",
            "/v1/audio?path=%2Ftmp%2F%FF.wav",
            "/v1/audio?path=//evil/a.wav",
        ):
            with self.subTest(ref=ref), self.assertRaises(ValueError):
                protocol.parse_poll(
                    _poll_body(1, [{"file": ref}]), task_id="task-123", batch_size=1
                )

    def test_parse_poll_completed_stringified_result(self) -> None:
        result = json.dumps(
            [
                {"file": "/v1/audio?path=/tmp/a.wav"},
                {"file": "/v1/audio?path=/tmp/b.wav"},
            ]
        )
        self.assertEqual(
            protocol.parse_poll(
                _poll_body(1, result), task_id="task-123", batch_size=2
            ),
            ("completed", ("/v1/audio?path=/tmp/a.wav", "/v1/audio?path=/tmp/b.wav")),
        )

    def test_parse_poll_completed_rejects_bad_results(self) -> None:
        good = {"file": "/v1/audio?path=/a.wav"}
        long_ref = {"file": "/v1/audio?path=" + "/" + "z" * 500 + ".wav"}
        bad_results = [
            [{"file": "/v1/audio?path=/a.wav"}],  # wrong batch count
            [good, good],  # repeated file
            [good, {"file": "http://h/v1/audio?path=/b.wav"}],  # absolute URL
            [good, {"file": "/v1/audio?path=/b.wav?extra=1"}],  # extra query
            [good, {"file": "/v1/audio?path=/b.wav#frag"}],  # fragment
            [good, {"file": "/v1/audio?path=/b%20c.wav"}],  # percent escape
            [good, {"file": "/v1/audio?path=../b.wav"}],  # traversal component
            [good, long_ref],  # over 512 chars
            [good, {"file": "/v1/audio?path=/b.mp3"}],  # wrong extension
        ]
        for result in bad_results:
            with self.assertRaises(ValueError):
                protocol.parse_poll(
                    _poll_body(1, result), task_id="task-123", batch_size=2
                )


class StrictBodyTests(unittest.TestCase):
    def test_nested_response_uses_the_same_json_limits(self):
        for result in (
            "[" * 1500 + "]" * 1500,
            '[{"file":"/v1/audio?path=/a.wav","extra":1e999}]',
            '[{"file":"/v1/audio?path=/a.wav","extra":' + "[" * 20 + "]" * 20 + "}]",
        ):
            with self.assertRaises(ValueError):
                protocol.parse_poll(
                    _poll_body(1, result), task_id="task-123", batch_size=1
                )

    def test_unrequested_task_alongside_selected_task_is_invalid(self):
        body = json.dumps(
            {
                "code": 200,
                "data": [
                    {"task_id": "task-123", "status": 0},
                    {"task_id": "other", "status": 0},
                ],
            }
        ).encode()
        with self.assertRaises(ValueError):
            protocol.parse_poll(body, task_id="task-123", batch_size=1)

    def test_parse_poll_rejects_strictness_violations(self) -> None:
        body = _poll_body(0)
        for task_id, batch_size in [
            ("task-123", 0),
            ("task-123", 5),
            ("task-123", True),
            ("-bad id", 1),
            ("task-123", 1.0),
        ]:
            with self.assertRaises(ValueError):
                protocol.parse_poll(body, task_id=task_id, batch_size=batch_size)
        bad_bodies = [
            json.dumps(
                {"code": 200, "data": [{"task_id": "task-123", "status": False}]}
            ).encode(),  # bool status
            json.dumps({"code": 200, "data": {"task_id": "task-123"}}).encode(),
            json.dumps(
                {
                    "code": 200,
                    "data": [
                        {"task_id": "task-123", "status": 1, "result": "not json"}
                    ],
                }
            ).encode(),
            b'{"code":200,"code":200,"data":[]}',  # duplicate top key
            b'{"code":200,"data":' + b"[" * 20 + b"]" * 20 + b"}",  # deep nesting
            b'{"code":200,"data":[{"task_id":"task-1","status":0}],"pad":"'
            + b"x" * 70000
            + b'"}',
            b'{"code":200,"data":[{"task_id":"task-123","status":0}]\xff}',
        ]
        for bad_body in bad_bodies:
            with self.assertRaises(ValueError):
                protocol.parse_poll(bad_body, task_id="task-123", batch_size=1)


if __name__ == "__main__":
    unittest.main()
