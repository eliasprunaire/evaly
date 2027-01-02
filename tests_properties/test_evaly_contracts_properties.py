"""Tests de propriétés Hypothesis sur l'idempotence et l'atomicité des contrats Evaly v1."""

from __future__ import annotations

from contextlib import closing
from copy import deepcopy
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest

from hypothesis import given, settings
from hypothesis import strategies as st

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from evaly_personal import contracts, imports, store
from evaly_personal.codec import Refusal, canonical, decode, digest, key, read

EXAMPLES = ROOT / "evaly_personal" / "examples"


def _table_counts(home: Path) -> dict[str, int]:
    db_path = home / store.DATABASE
    with closing(sqlite3.connect(db_path.as_uri() + "?mode=ro", uri=True)) as db:
        return {
            table: db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
            for table in ("origins", "observations", "receipts", "revisions")
        }


def _permute_keys(value, rng):
    if isinstance(value, dict):
        items = list(value.items())
        rng.shuffle(items)
        return {k: _permute_keys(v, rng) for k, v in items}
    if isinstance(value, list):
        return [_permute_keys(item, rng) for item in value]
    return value


def _native_prepared():
    return imports.prepare(
        EXAMPLES / "fleet.jsonl",
        batch="atelier",
        question=EXAMPLES / "question.json",
        support=EXAMPLES / "protocol.txt",
    )


def _relay_prepared():
    return imports.prepare(EXAMPLES / "relay.json")


def _study_prepared():
    return imports.prepare(
        EXAMPLES / "study.json",
        original=EXAMPLES / "execution.json",
        review=EXAMPLES / "review.json",
    )


JSON_ID = st.from_regex(r"[a-z][a-z0-9_-]{0,15}", fullmatch=True)
JSON_SCALAR = st.one_of(
    st.none(),
    st.booleans(),
    st.integers(min_value=-100_000, max_value=100_000),
    st.text(alphabet="abcdef0123456789-_ ", max_size=24),
)
JSON_TREE = st.recursive(
    JSON_SCALAR,
    lambda children: st.one_of(
        st.lists(children, max_size=5),
        st.dictionaries(JSON_ID, children, max_size=5),
    ),
    max_leaves=16,
)


class EvalyContractsProperties(unittest.TestCase):
    @given(
        st.lists(st.sampled_from(["native", "relay"]), min_size=2, max_size=10).filter(
            lambda seq: "native" in seq and "relay" in seq
        )
    )
    @settings(max_examples=40, deadline=None)
    def test_admit_native_and_relay_idempotent_under_arbitrary_order_and_repetitions(self, sequence):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp).resolve() / "store"
            native = _native_prepared()
            relay = _relay_prepared()
            last = None
            converged = None
            seen_both = set()
            for step in sequence:
                prepared = native if step == "native" else relay
                last = imports.admit(home, prepared)
                seen_both.add(step)
                if len(seen_both) == 2:
                    if converged is None:
                        converged = last
                    else:
                        self.assertEqual(converged["dossier"], last["dossier"])
                        self.assertEqual(converged["revision"], last["revision"])
                        self.assertEqual(
                            converged["report"]["report_sha256"],
                            last["report"]["report_sha256"],
                        )
                        self.assertEqual(
                            converged["report"]["computed_at"],
                            last["report"]["computed_at"],
                        )
                        self.assertEqual(
                            converged["report"]["inputs"]["bundle_digests"],
                            last["report"]["inputs"]["bundle_digests"],
                        )
            assert converged is not None and last is not None
            with store.connection(home) as db:
                inv = store.inventory(db)
            self.assertEqual(30, inv["observations"])
            self.assertEqual(0, inv["rejected"])
            self.assertEqual(1, len(inv["dossiers"]))
            self.assertEqual("d-20aa262ddd4c4c4cb03d5459", converged["dossier"])
            self.assertEqual("Preuves insuffisantes", converged["report"]["decision"]["rule_verdict"])

    @given(st.integers(1, 4), st.integers(1, 4), st.integers(1, 4))
    @settings(max_examples=40, deadline=None)
    def test_get_study_admit_and_invalidate_idempotence_and_monotonicity(self, k_before, k_inv, k_after):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp).resolve() / "store"
            study = _study_prepared()
            first = imports.admit(home, study)
            dossier = first["dossier"]
            for _ in range(k_before - 1):
                again = imports.admit(home, study)
                self.assertEqual(1, again["revision"])
                self.assertEqual(first["report"]["report_sha256"], again["report"]["report_sha256"])
                self.assertFalse(again["invalidated"])
            invalidated = imports.invalidate(home, dossier)
            self.assertEqual(2, invalidated["revision"])
            self.assertTrue(invalidated["invalidated"])
            for _ in range(k_inv - 1):
                inv_again = imports.invalidate(home, dossier)
                self.assertEqual(2, inv_again["revision"])
                self.assertTrue(inv_again["invalidated"])
                self.assertEqual(
                    invalidated["report"]["report_sha256"],
                    inv_again["report"]["report_sha256"],
                )
            for _ in range(k_after):
                post = imports.admit(home, study)
                self.assertEqual(2, post["revision"])
                self.assertTrue(post["invalidated"])
                self.assertEqual(
                    invalidated["report"]["report_sha256"],
                    post["report"]["report_sha256"],
                )

    @given(
        st.integers(0, 29),
        st.sampled_from(
            ["raw_trial_sha256", "evidence_sha256", "tool_calls", "origin_batch_sha256", "source_repetition", "split"]
        ),
    )
    @settings(max_examples=40, deadline=None)
    def test_mutated_relay_rejected_atomically_without_store_drift(self, trial_idx, field):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_root = Path(tmp).resolve()
            home = tmp_root / "store"
            native = _native_prepared()
            base = imports.admit(home, native)
            dossier = base["dossier"]
            with store.connection(home) as db:
                before_inv = store.inventory(db)
                before_show = store.load(db, dossier)
                before_hist = store.history(db, dossier)
            before_counts = _table_counts(home)

            mutated = deepcopy(read(EXAMPLES / "relay.json"))
            row = mutated["trials"][trial_idx]
            if field == "raw_trial_sha256":
                row["raw_trial_sha256"] = "0" * 64 if row["raw_trial_sha256"] != "0" * 64 else "f" * 64
            elif field == "evidence_sha256":
                row["evidence_sha256"] = "0" * 64 if row["evidence_sha256"] != "0" * 64 else "b" * 64
            elif field == "tool_calls":
                row["outcome"]["tool_calls"] += 1
            elif field == "origin_batch_sha256":
                mutated["origin"]["origin_batch_sha256"] = "e" * 64
                mutated["origin"]["relayed_by"][0]["relay_sha256"] = "e" * 64
            elif field == "source_repetition":
                row["source_repetition"] += 10
                row["trial_logical_key"] = digest([
                    "sf-trial-key/v1",
                    mutated["origin"]["producer"],
                    mutated["origin"]["source_batch_id"],
                    row["case_id"],
                    row["profile_id"],
                    row["source_repetition"],
                ])
            else:
                row["split"] = "holdout" if row["split"] == "dev" else "dev"

            relay_path = tmp_root / "mutated-relay.json"
            relay_path.write_bytes(canonical(mutated))
            with self.assertRaises(Refusal):
                imports.admit(home, imports.prepare(relay_path))

            with store.connection(home) as db:
                after_inv = store.inventory(db)
                after_show = store.load(db, dossier)
                after_hist = store.history(db, dossier)
            self.assertEqual(before_inv, after_inv)
            self.assertEqual(before_show, after_show)
            self.assertEqual(before_hist, after_hist)
            self.assertEqual(before_counts, _table_counts(home))

    @given(JSON_TREE, st.randoms(), JSON_ID, st.integers(1, 999))
    @settings(max_examples=40, deadline=None)
    def test_canonical_and_handoff_contract_idempotent_under_key_permutation(self, tree, rng, tag, n):
        encoded = canonical(tree)
        self.assertEqual(encoded, canonical(decode(encoded)))
        permuted = _permute_keys(tree, rng)
        self.assertEqual(encoded, canonical(permuted))
        self.assertEqual(digest(tree), digest(permuted))

        incident = deepcopy(read(EXAMPLES / "incident.json"))
        incident["handoff_id"] = f"{tag}-{n}"
        incident["incident"]["incident_id"] = f"inc-{n}"
        incident["incident"]["source_evidence_sha256"] = digest([tag, n])
        check_1 = contracts.check(incident)
        check_2 = contracts.check(_permute_keys(incident, rng))
        self.assertEqual(check_1, check_2)
        self.assertEqual(digest(incident), check_1["sha256"])

    @given(
        st.tuples(JSON_ID, JSON_ID, JSON_ID, JSON_ID, st.integers(0, 1000)),
        st.tuples(JSON_ID, JSON_ID, JSON_ID, JSON_ID, st.integers(0, 1000)),
    )
    @settings(max_examples=40, deadline=None)
    def test_trial_logical_key_deterministic_and_injective(self, left, right):
        k_left = key(*left)
        self.assertEqual(k_left, key(*left))
        self.assertEqual(64, len(k_left))
        self.assertTrue(all(ch in "0123456789abcdef" for ch in k_left))
        if left != right:
            self.assertNotEqual(k_left, key(*right))


if __name__ == "__main__":
    unittest.main()
