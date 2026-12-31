"""Admission atomique. Une clé ou deux documents concordants ne prouvent pas l’origine."""

from . import fleet, source, store, unbound
from .codec import Refusal, digest, read, read_bytes, require, without


def prepare(path, *, batch=None, question=None, support=None, comparison=None,
            original=None, review=None):
    if batch is not None:
        require(original is None and review is None, "invalid_fleet_options")
        return fleet.project(fleet.select(read_bytes(path), batch),
                             read(question) if question else None,
                             read_bytes(support) if support else None,
                             read(comparison) if comparison else None)
    require(not (question or support) and (not comparison or original), "invalid_bundle_options")
    doc, proof = unbound.prepare(read(path))
    if original:
        restrictions = proof["restrictions"]
        proof.update(source.execution(doc, read(original)))
        proof["restrictions"].extend(restrictions)
        if comparison:
            source.attach_comparison(doc, proof, read(comparison))
    if review:
        require("transmission_sha256" not in proof, "incomplete_question")
        source.attach_review(doc, proof, read(review))
    return doc, proof


def _reference(doc):
    origin = doc["origin"]
    return origin["producer"], origin["source_batch_id"], origin["origin_batch_sha256"]


def _inventory_hash(doc, *, detailed=False):
    # Le sens d’une comparaison et la pertinence des cas relèvent de la question locale.
    cases = [[c["case_id"], c["case_fingerprint_sha256"], c["split"]] for c in doc["cases"]]
    profiles = [[p["profile_id"], without(p["requested"], "role"),
                 p["context_files_sha256"]] for p in doc["profiles"]]
    if doc["origin"]["producer"] == "get" and not detailed:
        profiles = [[p["profile_id"], p["requested"]["profile_sha256"]] for p in doc["profiles"]]
    return digest([sorted(cases), sorted(profiles), doc["protocol"]["planned_repetitions"]])


def _compare_supplements(db, doc, proof):
    if "transmission_sha256" in proof:
        return
    originals = db.execute("SELECT * FROM receipts WHERE original=? AND state='original'", (_reference(doc)[2],))
    for row in originals:
        earlier, evidence = store.unpack(row)
        if doc["origin"]["producer"] == "fleet":
            if proof["kind"] == "fleet":
                limits = {"limited", "excluded"}.intersection(evidence["restrictions"])
                require(limits.issubset(proof["restrictions"]), "restriction_conflict")
            continue
        if "transmission_sha256" in evidence:
            continue
        # Le gel engage la source entière. Une autre date ou un autre identifiant
        # de question ne permet pas de choisir le plafond après lecture des résultats.
        require(earlier["protocol"]["protocol_sha256"] == doc["protocol"]["protocol_sha256"],
                "protocol_conflict")
        indexed = {t["trial_logical_key"]: digest(t) for t in earlier["trials"]}
        require(_inventory_hash(earlier, detailed=True) == _inventory_hash(doc, detailed=True)
                and all(indexed.get(t["trial_logical_key"]) == digest(t) for t in doc["trials"]),
                "projection_conflict")
        return


def _unbound_match(doc, proof, original, original_proof):
    """Le transport sans question doit encore justifier tous les faits qu’il contient."""
    def inventory(d):
        return sorted([p["profile_id"], p["requested"]["profile_sha256"], p["context_files_sha256"]]
                      for p in d["profiles"])

    def cases(d):
        return sorted([c["case_id"], c["split"], c["case_fingerprint_sha256"]] for c in d["cases"])

    require(inventory(doc) == inventory(original) and cases(doc) == cases(original)
            and doc["protocol"]["planned_repetitions"] == original["protocol"]["planned_repetitions"],
            "projection_conflict")
    index = {t["trial_logical_key"]: t for t in original["trials"]}
    for trial in doc["trials"]:
        key = trial["trial_logical_key"]
        saved = index[key]
        ignore = ("outcome", "after_reconnect_outcome", "evidence_sha256")
        require(proof["results"][key] == original_proof["traces"][key]["result"]
                and digest(without(saved, *ignore)) == digest(without(trial, *ignore)), "projection_conflict")


def _compare(db, doc, proof):
    producer, batch, h = _reference(doc)
    by_hash = db.execute("SELECT producer, batch FROM origins WHERE original=?", (h,)).fetchone()
    if by_hash is not None and tuple(by_hash) != (producer, batch):
        raise Refusal("origin_conflict")
    prior = db.execute("SELECT * FROM origins WHERE producer=? AND batch=?", (producer, batch)).fetchone()
    if prior is None:
        return None
    original = db.execute("SELECT * FROM observations WHERE producer=? AND batch=?", (producer, batch))
    indexed = {r["logical_key"]: r for r in original}
    errors = set()
    if prior["original"] != h:
        errors.add("batch_conflict")
    partial = producer == "fleet" and "transmission_sha256" in proof
    if not partial and prior["inventory"] != _inventory_hash(doc):
        errors.add("projection_conflict")
    for t in doc["trials"]:
        saved = indexed.get(t["trial_logical_key"])
        if saved is None:
            errors.add("origin_conflict")
        elif saved["raw"] != t["raw_trial_sha256"]:
            errors.add("trial_conflict")
        elif not partial and saved["projection"] != store.projection(producer, t):
            errors.add("projection_conflict")
    if errors:
        raise Refusal(",".join(sorted(errors)))
    _compare_supplements(db, doc, proof)
    if partial:
        row = db.execute("SELECT * FROM receipts WHERE original=? AND state='original' LIMIT 1", (h,)).fetchone()
        require(row is not None, "invalid_origin")
        original, original_proof = store.unpack(row)
        _unbound_match(doc, proof, original, original_proof)
    return prior


def _overlap(db, doc, proof):
    # Une durée arbitrairement différente ne prouve pas une autre exécution.
    if db.execute("SELECT 1 FROM origins WHERE execution=?", (proof["execution"],)).fetchone():
        return True
    all_seen = bool(doc["trials"])
    for t in doc["trials"]:
        if db.execute("SELECT 1 FROM observations WHERE raw=?", (t["raw_trial_sha256"],)).fetchone():
            return True
        content, occurrence = store.markers(proof, t)
        if db.execute("SELECT 1 FROM observations WHERE occurrence=?", (occurrence,)).fetchone():
            return True
        if all_seen and not db.execute("SELECT 1 FROM observations WHERE content=?", (content,)).fetchone():
            all_seen = False
        if proof["kind"] == "get" and db.execute("SELECT 1 FROM observations WHERE evidence=?",
                                                 (t["evidence_sha256"],)).fetchone():
            return True
    # Plusieurs essais distincts peuvent produire la même trace. On isole une
    # reprise intégrale sans imposer d’unicité mondiale sur les contenus.
    return all_seen


def _register(db, doc, proof):
    producer, batch, h = _reference(doc)
    db.execute("INSERT INTO origins VALUES (?,?,?,?,?)",
               (producer, batch, h, proof["execution"], _inventory_hash(doc)))
    for t in doc["trials"]:
        db.execute("INSERT INTO observations VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                   (t["trial_logical_key"], t["raw_trial_sha256"], store.projection(producer, t), t["evidence_sha256"],
                    producer, batch, t["case_id"], t["profile_id"], t["source_repetition"],
                    *store.markers(proof, t)))


def _dossier(doc):
    p = doc["protocol"]
    return "d-" + digest([*_reference(doc), p["question_id"], p["target_object_id"],
                           p["dimension"], p["change_kind"]])[:24]


def _projection(doc, original):
    require(doc["protocol"] == original["protocol"] and doc["cases"] == original["cases"]
            and doc["profiles"] == original["profiles"]
            and doc["origin"]["producer_version"] == original["origin"]["producer_version"],
            "projection_conflict")


def _reconcile(db, doc, dossier):
    """Les déclarations antérieures ne possèdent jamais la clé d’un essai vérifié."""
    producer, batch, h = _reference(doc)
    rows = db.execute("SELECT * FROM receipts WHERE state='pending' AND "
                      "(original=? OR (producer=? AND batch=?))", (h, producer, batch)).fetchall()
    for row in rows:
        possible, claim = store.unpack(row)
        try:
            _compare(db, possible, claim)
            if "transmission_sha256" not in claim:
                if _dossier(possible) != dossier:
                    continue
                _projection(possible, doc)
        except Refusal:
            db.execute("UPDATE receipts SET state='rejected' WHERE receipt=?", (row["receipt"],))
        else:
            db.execute("UPDATE receipts SET state='linked', dossier=? WHERE receipt=?",
                       (dossier, row["receipt"]))


def _latest(db, dossier):
    row = db.execute("SELECT original_receipt FROM revisions WHERE dossier=? ORDER BY revision DESC LIMIT 1",
                     (dossier,)).fetchone()
    if row is None:
        return None
    return db.execute("SELECT * FROM receipts WHERE receipt=?", (row[0],)).fetchone()


def admit(home, prepared):
    doc, proof = prepared
    with store.connection(home, write=True) as db:
        known = db.execute("SELECT state, dossier FROM receipts WHERE receipt=?",
                           (store.token(doc, proof),)).fetchone()
        if known is not None:
            require(known["state"] != "rejected", "rejected_declaration")
            return store.load(db, known["dossier"])
        dossier = _dossier(doc)
        aggregate = doc["granularity"] == "aggregate_only"
        prior = None if aggregate else _compare(db, doc, proof)
        unassigned = "transmission_sha256" in proof and proof["kind"] == "declaration"
        if prior and unassigned:
            matches = db.execute("SELECT DISTINCT dossier FROM receipts WHERE original=? AND state='original'",
                                 (_reference(doc)[2],)).fetchall()
            if len(matches) != 1:
                return _declare(db, doc, proof, "pending")
            dossier = matches[0]["dossier"]
        previous = _latest(db, dossier)
        if proof["kind"] in ("fleet", "get"):
            if not prior and not _overlap(db, doc, proof):
                _register(db, doc, proof)
            elif not prior:
                return _declare(db, doc, proof, "pending")
            else:
                store.verify_observations(db, doc, proof)
            if previous:
                older, _ = store.unpack(previous)
                # Une autre expertise peut réviser une note. Elle ne modifie pas un fait source.
                require(older["origin"] == doc["origin"] or
                        without(older["origin"], "relayed_by") == without(doc["origin"], "relayed_by"),
                        "origin_conflict")
            base = store.receipt(db, doc, proof, dossier, "original")
            _reconcile(db, doc, dossier)
            return store.snapshot(db, dossier, base)
        if aggregate:
            return _declare(db, doc, proof, "aggregate")
        if prior and previous:
            original, _ = store.unpack(previous)
            if not unassigned:
                _projection(doc, original)
            store.receipt(db, doc, proof, dossier, "linked")
            latest = store.load(db, dossier)
            # Une seconde présentation du même contenu ne change pas la preuve.
            if store.bundle_digest(doc, proof) in latest["report"]["inputs"]["bundle_digests"]:
                return latest
            return store.snapshot(db, dossier, previous["receipt"], invalidate=latest["invalidated"])
        return _declare(db, doc, proof, "pending")


def _declare(db, doc, proof, state):
    dossier = "p-" + store.token(doc, proof)[:24]
    identifier = store.receipt(db, doc, proof, dossier, state)
    return store.snapshot(db, dossier, identifier)


def invalidate(home, dossier):
    with store.connection(home, write=True) as db:
        latest = store.load(db, dossier)
        if latest["invalidated"]:
            return latest
        return store.snapshot(db, latest["dossier"], latest["source_receipt"], invalidate=True)
