"""End-to-end demo: load the Lamna ontology into a throwaway home, then query it.

Usage::

    python -m examples.lamna_healthcare.run

The script creates a temporary home, loads the 649 objects / 647 links, compiles
and executes six read-only Cypher queries through :mod:`byo.ontology.query`, and
exits 1 on any count mismatch or if the abnormal-vitals query returns no rows.
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

from byo.db import connect
from byo.ontology.query import QueryResult, compile_query, execute
from byo.ontology.store import OntologyStore
from examples.lamna_healthcare.generate import EXPECTED_LINK_COUNT, EXPECTED_OBJECT_COUNT
from examples.lamna_healthcare.load import load

Q1 = """
MATCH (p:Patients)-[:admittedTo]->(r:Rooms)-[:inDepartment]->(d:Departments)
      -[:inHospital]->(h:Hospitals)
RETURN p.PatientId AS patient, p.FirstName AS first, p.LastName AS last,
       r.RoomNumber AS room, d.DepartmentName AS department, h.HospitalName AS hospital
ORDER BY patient
"""

Q2_ROOMS = "MATCH (r:Rooms) RETURN COUNT(*) AS rooms"
Q2_PATIENTS = "MATCH (p:Patients) RETURN COUNT(*) AS patients"

Q3 = """
MATCH (v:VitalSignReadings)-[:recordedBy]->(e:VitalSignEquipment)
      -[:assignedToPatient]->(p:Patients)
WHERE v.HeartRate > 100
RETURN p.FirstName AS first, p.LastName AS last, e.EquipmentId AS equipment,
       v.RecordedAt AS at, v.HeartRate AS hr, v.OxygenSaturation AS spo2
ORDER BY at DESC LIMIT 20
"""

Q4 = """
MATCH (p:Patients)-[:admittedTo]->(r:Rooms)-[:inDepartment]->(d:Departments)
WHERE d.DepartmentName = 'Intensive Care Unit'
RETURN p.FirstName AS first, p.LastName AS last, r.RoomNumber AS room
ORDER BY room
"""

Q5 = """
MATCH (e:VitalSignEquipment)
WHERE e.Status = 'Available'
RETURN e.EquipmentId AS equipment, e.EquipmentType AS type
ORDER BY equipment
"""

Q6 = """
MATCH (r:Rooms)-[:inDepartment]->(d:Departments)
RETURN d.DepartmentName AS department, r.RoomNumber AS room, r.BedCount AS beds
ORDER BY department, room
"""

EXPECTED_STATS = {
    "object_types": 6,
    "link_types": 5,
    "objects": EXPECTED_OBJECT_COUNT,
    "links": EXPECTED_LINK_COUNT,
}


def _table(columns: tuple[str, ...], rows: tuple[tuple[object, ...], ...]) -> None:
    """Print a fixed-width table with a trailing row count."""
    cells = [tuple(str(value) for value in row) for row in rows]
    widths = [
        max([len(str(column)), *(len(row[index]) for row in cells)])
        for index, column in enumerate(columns)
    ]
    header = "  ".join(str(column).ljust(widths[index]) for index, column in enumerate(columns))
    print(header)
    print("-" * len(header))
    for row in cells:
        print("  ".join(value.ljust(widths[index]) for index, value in enumerate(row)))
    print(f"({len(rows)} rows)")
    print()


def _execute(conn, store: OntologyStore, text: str) -> QueryResult:
    """Compile and run one query against the store's own vocabulary."""
    return execute(conn, compile_query(text, vocabulary=store.vocabulary()))


def _show(conn, store: OntologyStore, title: str, text: str) -> QueryResult:
    """Run one query and print its result as a titled table."""
    result = _execute(conn, store, text)
    print(title)
    _table(tuple(result.columns), tuple(tuple(row) for row in result.rows))
    return result


def run() -> int:
    with tempfile.TemporaryDirectory(prefix="lamna-healthcare-") as tmp:
        home = Path(tmp)
        stats = load(home)
        if stats != EXPECTED_STATS:
            print(
                f"FAIL lamna healthcare ontology: store has {stats}, expected {EXPECTED_STATS}",
                file=sys.stderr,
            )
            return 1
        conn = connect(home)
        try:
            store = OntologyStore(conn)
            _show(conn, store, "Q1 patient placement (3 hops)", Q1)
            rooms = _execute(conn, store, Q2_ROOMS)
            patients = _execute(conn, store, Q2_PATIENTS)
            print("Q2 total objects")
            _table(("rooms", "patients"), ((rooms.rows[0][0], patients.rows[0][0]),))
            abnormal = _show(conn, store, "Q3 abnormal vitals (HR > 100)", Q3)
            _show(conn, store, "Q4 ICU roster", Q4)
            _show(conn, store, "Q5 available equipment", Q5)
            _show(conn, store, "Q6 department bed capacity", Q6)
        finally:
            conn.close()
    if not abnormal.rows:
        print("FAIL lamna healthcare ontology: Q3 returned no abnormal readings", file=sys.stderr)
        return 1
    print(
        f"OK lamna healthcare ontology: {stats['objects']} objects, "
        f"{stats['links']} links, 6 queries"
    )
    return 0


def main() -> int:
    try:
        return run()
    except Exception as exc:  # noqa: BLE001 - one clear FAIL line for the demo
        print(f"FAIL lamna healthcare ontology: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
