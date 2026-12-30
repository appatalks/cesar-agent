"""Unit tests for the frozen canonical inference request module."""

import hashlib
from pathlib import Path
import sys
import unittest

SCRIPTS = Path(__file__).resolve().parents[1] / "skills/cesar-hybrid/scripts"
sys.path.insert(0, str(SCRIPTS))
from fleet_request import InferenceRequest, freeze, verify  # noqa: E402

MODEL = "claude-test"


def payload(**overrides):
    base = {
        "model": MODEL,
        "messages": [{"role": "user", "content": "hello"}],
        "max_tokens": 64,
        "temperature": 0.5,
        "stream": False,
    }
    base.update(overrides)
    return base


class TestFreeze(unittest.TestCase):
    def test_extreme_temperature_is_bounded_without_numeric_overflow(self):
        with self.assertRaises(ValueError):
            freeze(payload(temperature=10**1000), model=MODEL)

    def test_deep_json_is_rejected_as_invalid_not_a_parser_crash(self):
        body = b"[" * 1100 + b"0" + b"]" * 1100
        with self.assertRaises(ValueError):
            verify(body, digest="0" * 64, model=MODEL)

    def test_snapshot_detached_from_mutable_input(self):
        data = payload()
        request = freeze(data, model=MODEL)
        data["messages"][0]["content"] = "mutated"
        data["model"] = "other"
        self.assertEqual(
            request.body,
            b'{"max_tokens":64,"messages":[{"content":"hello","role":"user"}],"model":"%s","stream":false,"temperature":0.5}'
            % MODEL.encode(),
        )
        self.assertIsInstance(request, InferenceRequest)

    def test_canonical_order_and_stable_digest(self):
        first = freeze(payload(), model=MODEL)
        second = freeze(
            {
                "stream": False,
                "temperature": 0.5,
                "max_tokens": 64,
                "messages": [{"role": "user", "content": "hello"}],
                "model": MODEL,
            },
            model=MODEL,
        )
        self.assertEqual(first.body, second.body)
        self.assertEqual(first.digest, second.digest)
        self.assertEqual(first.digest, hashlib.sha256(first.body).hexdigest())
        text = first.body.decode()
        self.assertTrue(text.index('"max_tokens"') < text.index('"messages"'))

    def test_roundtrip_verify_accepts_freeze_output(self):
        request = freeze(payload(), model=MODEL)
        verified = verify(request.body, digest=request.digest, model=MODEL)
        self.assertEqual(verified, request)

    def test_bounded_utf8_and_message_and_token_limits(self):
        with self.assertRaises(ValueError):
            freeze(
                payload(messages=[{"role": "user", "content": "x" * 16400}]),
                model=MODEL,
            )
        many = [{"role": "user", "content": str(i)} for i in range(32)]
        freeze(payload(messages=many), model=MODEL)
        with self.assertRaises(ValueError):
            freeze(
                payload(messages=many + [{"role": "user", "content": "z"}]), model=MODEL
            )
        with self.assertRaises(ValueError):
            freeze(payload(messages=[]), model=MODEL)
        for tokens in (0, 129, True, 64.0):
            with self.assertRaises(ValueError):
                freeze(payload(max_tokens=tokens), model=MODEL)

    def test_wrong_types_bool_and_nonfinite_rejected(self):
        with self.assertRaises(TypeError):
            freeze([payload()], model=MODEL)
        with self.assertRaises(ValueError):
            freeze(payload(stream="false"), model=MODEL)
        with self.assertRaises(ValueError):
            freeze(payload(temperature=True), model=MODEL)
        with self.assertRaises(ValueError):
            freeze(payload(temperature=float("nan")), model=MODEL)
        with self.assertRaises(ValueError):
            freeze(payload(temperature=3), model=MODEL)
        with self.assertRaises(ValueError):
            freeze(payload(temperature=-0.5), model=MODEL)
        with self.assertRaises(ValueError):
            freeze(payload(max_tokens=True), model=MODEL)

    def test_unknown_and_missing_fields_and_bad_messages_rejected(self):
        with self.assertRaises(ValueError):
            freeze(payload(extra=1), model=MODEL)
        data = payload()
        del data["temperature"]
        with self.assertRaises(ValueError):
            freeze(data, model=MODEL)
        with self.assertRaises(ValueError):
            freeze(payload(messages=[{"role": "tool", "content": "x"}]), model=MODEL)
        with self.assertRaises(ValueError):
            freeze(
                payload(messages=[{"role": "user", "content": "x", "name": "n"}]),
                model=MODEL,
            )
        with self.assertRaises(ValueError):
            freeze(payload(model=MODEL * 2), model=MODEL)
        with self.assertRaises(ValueError):
            freeze(payload(), model="different-model")

    def test_tampered_body_digest_model_rejected(self):
        request = freeze(payload(), model=MODEL)
        body = request.body
        tampered = body.replace(b"hello", b"HELLO")
        self.assertNotEqual(tampered, body)
        with self.assertRaises(ValueError):
            verify(tampered, digest=request.digest, model=MODEL)
        with self.assertRaises(ValueError):
            verify(body, digest="0" * 64, model=MODEL)
        with self.assertRaises(ValueError):
            verify(body, digest=request.digest, model="other-model")
        with self.assertRaises(TypeError):
            verify(body.decode("utf-8"), digest=request.digest, model=MODEL)
        with self.assertRaises(ValueError):
            verify(body, digest=request.digest.upper(), model=MODEL)


class TestVerify(unittest.TestCase):
    def test_duplicate_keys_and_noncanonical_rejected(self):
        request = freeze(payload(), model=MODEL)
        duplicate = (
            b'{"model":"%s","model":"%s","messages":[{"role":"user","content":"hello"}],"max_tokens":64,"temperature":0.5,"stream":false}'
            % (
                MODEL.encode(),
                MODEL.encode(),
            )
        )
        with self.assertRaises(ValueError):
            verify(duplicate, digest=hashlib.sha256(duplicate).hexdigest(), model=MODEL)
        noncanonical = (
            b'{ "stream": false, "model": "%s", "messages": [{"role": "user", "content": "hello"}], "max_tokens": 64, "temperature": 0.5 }'
            % MODEL.encode()
        )
        with self.assertRaises(ValueError):
            verify(
                noncanonical,
                digest=hashlib.sha256(noncanonical).hexdigest(),
                model=MODEL,
            )
        with self.assertRaises(ValueError):
            verify(request.body + b" ", digest=request.digest, model=MODEL)
        with self.assertRaises(TypeError):
            verify(b"x" * 16385, digest=request.digest, model=MODEL)
        with self.assertRaises(ValueError):
            verify(
                b'{"model":"m","messages":[{"role":"user","content":"\\u00e9"}],"max_tokens":1,"temperature":0.0,"stream":false}',
                digest="a" * 64,
                model="m",
            )

    def test_nonfinite_numbers_in_body_rejected(self):
        for token in (b"NaN", b"Infinity", b"-Infinity"):
            body = (
                b'{"model":"m","messages":[{"role":"user","content":"x"}],"max_tokens":1,"temperature":%s,"stream":false}'
                % token
            )
            with self.assertRaises(ValueError):
                verify(body, digest=hashlib.sha256(body).hexdigest(), model="m")


if __name__ == "__main__":
    unittest.main()
