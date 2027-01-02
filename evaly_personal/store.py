"""Le registre personnel vit hors du dépôt. Une révision conserve son rapport et ses pièces."""

from contextlib import contextmanager, closing
from pathlib import Path
import os
import sqlite3

from benchmark.storage import _private, _root_path

from . import contracts, verdict
from .codec import Refusal, canonical, decode, digest, require, timestamp

DATABASE = "personal.sqlite3"
SCHEMA = (
    """CREATE TABLE origins (
        producer TEXT NOT NULL, batch TEXT NOT NULL, original TEXT NOT NULL UNIQUE,
        execution TEXT NOT NULL UNIQUE, inventory TEXT NOT NULL,
        PRIMARY KEY(producer, batch))""",
    """CREATE TABLE observations (
        logical_key TEXT PRIMARY KEY NOT NULL, raw TEXT NOT NULL, projection TEXT NOT NULL,
        evidence TEXT NOT NULL, producer TEXT NOT NULL, batch TEXT NOT NULL, case_id TEXT NOT NULL,
        profile TEXT NOT NULL, repetition INTEGER NOT NULL, content TEXT NOT NULL, occurrence TEXT NOT NULL,
        UNIQUE(producer,batch,case_id,profile,repetition),
        FOREIGN KEY(producer,batch) REFERENCES origins(producer,batch))""",
    "CREATE INDEX by_raw ON observations(raw)",
    "CREATE INDEX by_evidence ON observations(evidence)",
    "CREATE INDEX by_content ON observations(content)",
    "CREATE INDEX by_occurrence ON observations(occurrence)",
    """CREATE TABLE invalidations (
        dossier TEXT NOT NULL, reference TEXT NOT NULL, PRIMARY KEY(dossier, reference))""",
    """CREATE TABLE receipts (
        receipt TEXT PRIMARY KEY NOT NULL, bundle TEXT NOT NULL, producer TEXT NOT NULL,
        batch TEXT NOT NULL, original TEXT NOT NULL, dossier TEXT NOT NULL,
        state TEXT NOT NULL CHECK(state IN ('original','linked','pending','rejected','aggregate')),
        document BLOB NOT NULL, proof BLOB NOT NULL, received_at TEXT NOT NULL)""",
    "CREATE INDEX by_original ON receipts(original,state)",
    "CREATE INDEX by_dossier ON receipts(dossier,state)",
    """CREATE TABLE revisions (
        dossier TEXT NOT NULL, revision INTEGER NOT NULL, original_receipt TEXT NOT NULL,
        payload BLOB NOT NULL, seal TEXT NOT NULL,
        PRIMARY KEY(dossier,revision), FOREIGN KEY(original_receipt) REFERENCES receipts(receipt))""",
)


def _identity(path):
    info = path.lstat()
    _private(info)
    for suffix in ("-journal", "-wal", "-shm"):
        try:
            _private(path.with_name(path.name + suffix).lstat())
        except FileNotFoundError:
            pass
    return info.st_dev, info.st_ino


def _schema(db, write):
    version = db.execute("PRAGMA user_version").fetchone()[0]
    rows = db.execute("SELECT sql FROM sqlite_schema WHERE sql IS NOT NULL").fetchall()
    if write and not rows and version == 0:
        for query in SCHEMA:
            db.execute(query)
        db.execute("PRAGMA user_version=1")
    else:
        require(version == 1 and sorted(r[0] for r in rows) == sorted(SCHEMA), "invalid_storage")
    require(db.execute("PRAGMA journal_mode").fetchone()[0] == "delete", "invalid_storage")


@contextmanager
def connection(home, *, write=False):
    root = _root_path(Path(home))
    if write:
        root.mkdir(mode=0o700, exist_ok=True)
    _private(root.lstat(), directory=True)
    path = root / DATABASE
    if write:
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
        except FileExistsError:
            pass
        else:
            os.close(fd)
    before = _identity(path)
    uri = path.as_uri() + ("?mode=rw" if write else "?mode=ro")
    with closing(sqlite3.connect(uri, uri=True, isolation_level=None, timeout=10)) as db:
        require(before == _identity(path), "invalid_storage")
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA temp_store=MEMORY")
        db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        try:
            _schema(db, write)
            yield db
            require(before == _identity(path), "invalid_storage")
            db.execute("COMMIT")
        except BaseException:
            if db.in_transaction:
                db.execute("ROLLBACK")
            raise


def unpack(row):
    doc, proof = decode(row["document"]), decode(row["proof"])
    require(bundle_digest(doc, proof) == row["bundle"] and token(doc, proof) == row["receipt"], "invalid_receipt")
    contracts.bundle(doc)
    return doc, proof


def bundle_digest(doc, proof):
    return proof.get("transmission_sha256") or digest(doc)


def token(doc, proof):
    return digest([digest(doc), digest(proof)])


def receipt(db, doc, proof, dossier, state):
    origin = doc["origin"]
    identifier = token(doc, proof)
    db.execute("INSERT INTO receipts VALUES (?,?,?,?,?,?,?,?,?,?)",
               (identifier, bundle_digest(doc, proof), origin["producer"], origin["source_batch_id"],
                origin["origin_batch_sha256"], dossier, state, canonical(doc), canonical(proof), timestamp()))
    return identifier


def _revision(db, dossier):
    return db.execute("SELECT max(revision) FROM revisions WHERE dossier=?", (dossier,)).fetchone()[0] or 0


def _current(db, dossier):
    """Un reçu provisoire rattaché à l’original doit rouvrir l’avis courant."""
    if dossier.startswith("p-"):
        link = db.execute("SELECT r.dossier FROM receipts r JOIN revisions v ON r.receipt=v.original_receipt "
                          "WHERE v.dossier=? AND r.state='linked'", (dossier,)).fetchone()
        if link:
            return link["dossier"]
    return dossier


def _invalidated(db, dossier, proof, revoke):
    # Changer le transport, le barème ou une date ne rétablit pas une pièce invalidée.
    reference = proof.get("review", {}).get("reference_sha256") or "no-review"
    known = db.execute("SELECT 1 FROM invalidations WHERE dossier=? AND reference=?",
                       (dossier, reference)).fetchone()
    if revoke and not known:
        db.execute("INSERT INTO invalidations VALUES (?,?)", (dossier, reference))
    return bool(known or revoke)


def snapshot(db, dossier, original_receipt, *, invalidate=False):
    base = db.execute("SELECT * FROM receipts WHERE receipt=? AND dossier=?",
                      (original_receipt, dossier)).fetchone()
    require(base is not None, "invalid_receipt")
    doc, proof = unpack(base)
    is_original = base["state"] == "original"
    unresolved = not is_original
    aggregate = base["state"] == "aggregate"
    digests = {base["bundle"]}
    duplicated = 0
    if is_original:
        linked = db.execute("SELECT * FROM receipts WHERE dossier=? AND state='linked'", (dossier,))
        for row in linked:
            relay, _ = unpack(row)
            if row["bundle"] not in digests:
                duplicated += len(relay["trials"])
                digests.add(row["bundle"])
    invalidate = _invalidated(db, dossier, proof, invalidate)
    if invalidate:
        proof["restrictions"].append("invalidated")
    inputs = dict(bundle_digests=sorted(digests), dedup_summary=dict(
        duplicates_merged=duplicated, conflicts=0, unresolved_overlap_detected=unresolved,
        has_aggregate_only=aggregate))
    # Une copie potentielle peut être au format natif sans constituer un nouvel original.
    decision_proof = proof if is_original else {**proof, "kind": "declaration"}
    report, summary, comparisons = verdict.decide(doc, decision_proof, inputs, timestamp())
    summary["producer_decision"] = (doc["aggregate_summary"]["decision"]
                                    if aggregate and doc["origin"]["producer"] == "get"
                                    else proof.get("producer_decision"))
    summary["retention"] = dict(raw_archive=False, raw_answers=False, raw_commands=False,
                                local_until_authorized_removal=True, automatic_transfer=False)
    n = _revision(db, dossier) + 1
    declared = doc["aggregate_summary"]["declared_cells"] if aggregate else len(doc["trials"])
    blocker = verdict.export_blocker(report)
    payload = dict(dossier=dossier, revision=n, report=report, summary=summary, pairs=comparisons,
                   verified=len(doc["trials"]) if is_original else 0,
                   declared=declared if unresolved else 0,
                   assessment=digest(proof), source_receipt=original_receipt,
                   invalidated=invalidate, exportable=blocker is None, export_blocker=blocker)
    db.execute("INSERT INTO revisions VALUES (?,?,?,?,?)",
               (dossier, n, original_receipt, canonical(payload), digest(payload)))
    return payload


def load(db, dossier, revision=None):
    if revision is None:
        dossier = _current(db, dossier)
    n = revision or _revision(db, dossier)
    record = db.execute("SELECT * FROM revisions WHERE dossier=? AND revision=?", (dossier, n)).fetchone()
    require(record is not None, "unknown_dossier")
    payload = decode(record["payload"])
    require(record["seal"] == digest(payload) and payload["dossier"] == dossier
            and payload["revision"] == n and payload["source_receipt"] == record["original_receipt"],
            "invalid_snapshot")
    row = db.execute("SELECT * FROM receipts WHERE receipt=?", (payload["source_receipt"],)).fetchone()
    if row is None or row["state"] == "rejected":
        raise Refusal("rejected_declaration")
    doc, proof = unpack(row)
    if payload["invalidated"]:
        proof["restrictions"].append("invalidated")
    require(digest(proof) == payload["assessment"], "invalid_assessment")
    report = payload["report"]
    verdict.validate(report)
    require(payload["export_blocker"] == verdict.export_blocker(report)
            and payload["exportable"] is (payload["export_blocker"] is None), "invalid_snapshot")
    require(row["bundle"] in report["inputs"]["bundle_digests"], "invalid_receipt")
    require(payload["verified"] == (len(doc["trials"]) if row["state"] == "original" else 0),
            "invalid_receipt")
    if row["state"] == "original":
        verify_observations(db, doc, proof)
        # L’avis cite exactement les pièces disponibles à la date du calcul.
        for h in report["inputs"]["bundle_digests"]:
            if h == row["bundle"]:
                continue
            linked = db.execute("SELECT * FROM receipts WHERE dossier=? AND bundle=? AND state='linked'",
                                (dossier, h)).fetchone()
            require(linked is not None, "invalid_receipt")
            unpack(linked)
    return payload


def markers(proof, trial):
    if proof["kind"] == "fleet":
        trace = proof["traces"][trial["trial_logical_key"]]
        return trace["content"], trace["occurrence"]
    return trial["evidence_sha256"], trial["evidence_sha256"]


def projection(producer, t):
    if producer == "fleet":
        return digest(t)
    # Une étude GET ne contient ni le prix ni la notation diagnostique ajoutée au dossier.
    # Les observations portent ses faits natifs. Le reçu engage aussi tous les compléments.
    outcome = t["outcome"]
    return digest([t[k] for k in ("trial_logical_key", "raw_trial_sha256", "source_line_index", "split",
                                  "status", "critical", "evidence_sha256")]
                  + ([outcome[k] for k in ("score", "claimed", "truth")] if outcome else []))


def verify_observations(db, doc, proof):
    origin = doc["origin"]
    saved = db.execute("SELECT * FROM origins WHERE producer=? AND batch=?",
                       (origin["producer"], origin["source_batch_id"])).fetchone()
    require(saved is not None and saved["original"] == origin["origin_batch_sha256"]
            and saved["execution"] == proof["execution"],
            "invalid_origin")
    items = db.execute("SELECT * FROM observations WHERE producer=? AND batch=?",
                       (origin["producer"], origin["source_batch_id"])).fetchall()
    rows = {r["trial_logical_key"]: r for r in doc["trials"]}
    require(len(items) == len(rows), "invalid_observations")
    for item in items:
        r = rows.get(item["logical_key"])
        require(r is not None and item["raw"] == r["raw_trial_sha256"]
                and (item["content"], item["occurrence"]) == markers(proof, r)
                and item["projection"] == projection(origin["producer"], r)
                and item["evidence"] == r["evidence_sha256"]
                and (item["case_id"], item["profile"], item["repetition"]) ==
                (r["case_id"], r["profile_id"], r["source_repetition"]), "invalid_observations")


def _cell_state(item, causes, *, is_variant):
    if item is None or item["status"] != "ok":
        return "incomplete"
    if is_variant and causes:
        return "regression"
    outcome = item["outcome"] or {}
    if (item["critical"] is True
            or (outcome.get("target_errors") or 0) > 0
            or outcome.get("completed") is False
            or outcome.get("clean") is False):
        return "error"
    return "ok"


def _public_pairs(pairs):
    result = []
    for p in pairs:
        b, v = p["baseline"], p["variant"]
        result.append(dict(
            pair=p["pair"],
            scenario=p["scenario"],
            split=p["split"],
            repetition=p["repetition"],
            target=p["target"],
            witness=p["witness"],
            baseline_status=b["status"] if b else "missing",
            variant_status=v["status"] if v else "missing",
            baseline_target_errors=b["outcome"]["target_errors"] if (b and b["outcome"]) else None,
            variant_target_errors=v["outcome"]["target_errors"] if (v and v["outcome"]) else None,
            baseline_cell=_cell_state(b, p["causes"], is_variant=False),
            variant_cell=_cell_state(v, p["causes"], is_variant=True),
            gain=p["gain"],
            causes=list(p["causes"]),
        ))
    return result


def public_receipt(payload):
    receipt = {k: payload[k] for k in ("dossier", "revision", "verified", "declared", "summary", "report",
                                       "exportable", "export_blocker")}
    receipt["pairs"] = _public_pairs(payload["pairs"])
    return receipt


def history(db, dossier):
    dossier = _current(db, dossier)
    rows = db.execute("SELECT revision FROM revisions WHERE dossier=? ORDER BY revision DESC", (dossier,))
    result = []
    for row in rows:
        item = load(db, dossier, row["revision"])
        report = item["report"]
        result.append(dict(revision=item["revision"], computed_at=report["computed_at"],
                           verdict=report["decision"]["rule_verdict"], report_sha256=report["report_sha256"]))
    require(result, "unknown_dossier")
    return result


def inventory(db):
    result = []
    for row in db.execute("SELECT DISTINCT dossier FROM receipts WHERE state IN "
                          "('original','pending','aggregate') ORDER BY dossier"):
        payload = load(db, row["dossier"])
        report = payload["report"]
        result.append(dict(dossier=row["dossier"], revision=payload["revision"],
                           verified=payload["verified"], declared=payload["declared"],
                           decision=report["decision"]["rule_verdict"], computed_at=report["computed_at"]))
    return dict(observations=db.execute("SELECT count(*) FROM observations").fetchone()[0],
                rejected=db.execute("SELECT count(*) FROM receipts WHERE state='rejected'").fetchone()[0],
                dossiers=result)
