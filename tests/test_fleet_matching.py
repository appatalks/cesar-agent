"""Tests for skills/cesar-hybrid/scripts/fleet_matching.py."""

import sys
import unittest
from itertools import combinations, product
from pathlib import Path

sys.path.insert(
    0, str(Path(__file__).resolve().parents[1] / "skills" / "cesar-hybrid" / "scripts")
)

from fleet_matching import match


def brute_max_cardinality(choices):
    """Max number of jobs matchable to distinct devices, by exhaustive search."""
    best = 0

    def rec(i, used, count):
        nonlocal best
        if i == len(choices):
            best = max(best, count)
            return
        if count + (len(choices) - i) <= best:
            return
        for key in choices[i]:
            if key not in used:
                rec(i + 1, used | {key}, count + 1)
        rec(i + 1, used, count)

    rec(0, frozenset(), 0)
    return best


def assert_valid_assignment(testcase, choices, result):
    testcase.assertEqual(len(result), len(choices))
    seen = set()
    for row, key in zip(choices, result):
        if key is None:
            continue
        testcase.assertIn(key, row)
        testcase.assertNotIn(key, seen)
        seen.add(key)


class TestSpecExamples(unittest.TestCase):
    def test_displacement_when_later_job_constrained(self):
        self.assertEqual(match([["a", "b"], ["a"]], 2), ["b", "a"])

    def test_prefers_unused_device(self):
        self.assertEqual(match([["a", "b"], ["a", "b"]], 2), ["a", "b"])

    def test_limit_blocks_third_job(self):
        self.assertEqual(match([["a"], ["a"], ["b"]], 2), ["a", None, "b"])


class TestPriorities(unittest.TestCase):
    def test_later_job_moves_earlier_job_to_alternative(self):
        # j0:{a,c} j1:{a,b}: j1 should take free b rather than displace j0.
        result = match([["a", "c"], ["a", "b"]], 2)
        self.assertEqual(result, ["a", "b"])

    def test_displacement_chain(self):
        # j0:{a} j1:{a,b} j2:{a,b}: j1 takes b, j2 finds nothing.
        result = match([["a"], ["a", "b"], ["a", "b"]], 3)
        self.assertEqual(result, ["a", "b", None])
        assert_valid_assignment(self, [["a"], ["a", "b"], ["a", "b"]], result)

    def test_long_displacement_chain(self):
        # j1 displaces j0 off a; j2 then finds both devices held and fails.
        choices = [["a", "b"], ["a"], ["a", "b"]]
        result = match(choices, 3)
        self.assertEqual(result, ["b", "a", None])
        self.assertEqual(
            sum(r is not None for r in result), brute_max_cardinality(choices)
        )
        assert_valid_assignment(self, choices, result)

    def test_empty_choices_get_none(self):
        self.assertEqual(match([[], ["a"]], 2), [None, "a"])

    def test_limit_caps_assignment(self):
        choices = [["a", "b", "c"]] * 5
        result = match(choices, 2)
        self.assertEqual(
            [r is not None for r in result], [True, True, False, False, False]
        )
        assert_valid_assignment(self, choices, result)


class TestExhaustiveSmallGraphs(unittest.TestCase):
    """All 512 bipartite graphs on 3 jobs x 3 devices vs brute force."""

    def test_all_512_graphs(self):
        devices = ["a", "b", "c"]
        subsets = [
            set(c) for r in range(len(devices) + 1) for c in combinations(devices, r)
        ]
        for row0, row1, row2 in product(subsets, repeat=3):
            choices = [sorted(row0), sorted(row1), sorted(row2)]
            expected = brute_max_cardinality(choices)
            result = match(choices, 64)
            assert_valid_assignment(self, choices, result)
            self.assertEqual(
                sum(r is not None for r in result),
                expected,
                f"cardinality mismatch for {choices}",
            )
            limited = match(choices, 2)
            assert_valid_assignment(self, choices, limited)
            self.assertEqual(
                sum(r is not None for r in limited),
                min(2, expected),
                f"limited cardinality mismatch for {choices}",
            )


class TestValidation(unittest.TestCase):
    def test_invalid_limit(self):
        for bad in (0, 65, -1, True, False, 2.0, "2", None):
            with self.subTest(limit=bad), self.assertRaises(ValueError):
                match([["a"]], bad)

    def test_invalid_choices_container(self):
        for bad in (None, "ab", (("a",),), 3):
            with self.subTest(choices=bad), self.assertRaises(ValueError):
                match(bad, 1)

    def test_invalid_rows(self):
        for bad in ("a", None, ("a",), 5, {"a": 1}):
            with self.subTest(row=bad), self.assertRaises(ValueError):
                match([bad], 1)

    def test_invalid_keys(self):
        for bad in ([["a", ""]], [["a", 1]], [["a", None]], [["a", b"a"]]):
            with self.subTest(row=bad), self.assertRaises(ValueError):
                match(bad, 1)

    def test_too_many_jobs(self):
        with self.assertRaises(ValueError):
            match([["a"]] * 65, 64)

    def test_too_many_keys_per_job(self):
        with self.assertRaises(ValueError):
            match([["k"] * 33], 1)

    def test_boundary_sizes_accepted(self):
        self.assertEqual(match([["a"]] * 64, 64), ["a"] + [None] * 63)
        self.assertEqual(match([["k"] * 32], 1), ["k"])

    def test_duplicates_inside_one_list(self):
        self.assertEqual(match([["a", "a"]], 1), ["a"])
        self.assertEqual(match([["a", "a"], ["a", "a"]], 2), ["a", None])

    def test_no_input_mutation(self):
        choices = [["a", "b"], ["a"], ["b", "c"]]
        snapshot = [list(row) for row in choices]
        match(choices, 3)
        self.assertEqual(choices, snapshot)


if __name__ == "__main__":
    unittest.main()
