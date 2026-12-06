"""Deterministic synthetic data for the Lamna Healthcare ontology example.

Everything here is fixed by the module-level tables and ``random.Random(SEED)``:
no clock reads, no network, no filesystem. The volumes are the ontology lab's
volumes: 2 hospitals, 5 departments, 18 rooms, 24 patients, 24 monitors and 24
readings per monitor (576 readings) for 649 objects; 5 + 18 + 24 + 24 + 576 = 647
links.
"""

from __future__ import annotations

import random
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from examples.lamna_healthcare.model import LINK_BY_NAME, TYPE_BY_NAME

SEED = 20251103
READINGS_PER_EQUIPMENT = 24
READING_INTERVAL_MINUTES = 5
MONITORING_START = datetime(2025, 11, 3, 8, 0, tzinfo=UTC)
MONITORING_START_DATE = "2025-11-03"

EXPECTED_OBJECT_COUNT = 649
EXPECTED_LINK_COUNT = 647

# Patients 1, 2, 3 and 5 deteriorate over the two-hour window so that Q3
# (HeartRate > 100) returns rows for more than one patient.
ABNORMAL_PROFILES: dict[int, str] = {
    1: "tachycardia",
    2: "hypoxia",
    3: "fever",
    5: "hypoxia",
}

# (HospitalId, HospitalName, City, State, BedCapacity, TeachingHospital)
_HOSPITAL_ROWS = (
    (1, "Lamna Healthcare Regional Medical Center", "Seattle", "WA", 520, True),
    (2, "Lamna Healthcare North Campus", "Bellevue", "WA", 260, False),
)

# (DepartmentId, DepartmentName, Floor, HospitalId)
_DEPARTMENT_ROWS = (
    (1, "Intensive Care Unit", 3, 1),
    (2, "Emergency Department", 1, 1),
    (3, "Surgical Services", 2, 1),
    (4, "Cardiology", 4, 2),
    (5, "Oncology", 5, 2),
)

# (RoomId, RoomNumber, RoomType, BedCount, DepartmentId)
_ROOM_ROWS = (
    (1, "ICU-301", "ICU", 2, 1),
    (2, "ICU-302", "ICU", 2, 1),
    (3, "ICU-303", "ICU", 1, 1),
    (4, "ICU-304", "ICU", 1, 1),
    (5, "ER-101", "Emergency", 2, 2),
    (6, "ER-102", "Emergency", 2, 2),
    (7, "ER-103", "Emergency", 1, 2),
    (8, "SUR-201", "Surgical", 2, 3),
    (9, "SUR-202", "Surgical", 2, 3),
    (10, "SUR-203", "Surgical", 2, 3),
    (11, "SUR-204", "Surgical", 1, 3),
    (12, "CAR-401", "Cardiology", 2, 4),
    (13, "CAR-402", "Cardiology", 2, 4),
    (14, "CAR-403", "Cardiology", 1, 4),
    (15, "CAR-404", "Cardiology", 2, 4),
    (16, "ONC-501", "Oncology", 2, 5),
    (17, "ONC-502", "Oncology", 2, 5),
    (18, "ONC-503", "Oncology", 1, 5),
)

# (PatientId, FirstName, LastName, DateOfBirth, AdmissionDate, Gender,
#  PrimaryDiagnosis, CurrentRoomId)
_PATIENT_ROWS = (
    (1, "Kerry", "Allen", "1958-02-14", "2025-10-30", "Female", "Sepsis", 1),
    (2, "Casey", "Morgan", "1971-07-09", "2025-10-31", "Male", "Respiratory failure", 2),
    (3, "Elijah", "Thompson", "1949-11-23", "2025-11-01", "Male", "Post-operative recovery", 3),
    (4, "Nora", "Whitfield", "1983-04-02", "2025-11-02", "Female", "Severe pancreatitis", 4),
    (5, "Priya", "Desai", "1990-06-18", "2025-11-02", "Female", "Chest pain", 5),
    (6, "Maya", "Robinson", "1965-01-27", "2025-10-28", "Female", "Breast cancer", 16),
    (7, "Daniel", "Okafor", "1978-09-15", "2025-10-29", "Male", "Acute myocardial infarction", 6),
    (8, "Sofia", "Ramirez", "1986-12-03", "2025-11-01", "Female", "Pneumonia", 7),
    (9, "Marcus", "Chen", "1962-03-21", "2025-10-27", "Male", "Appendicitis", 8),
    (10, "Hannah", "Fischer", "1994-08-30", "2025-10-31", "Female", "Hip replacement", 9),
    (11, "Omar", "Haddad", "1955-05-12", "2025-11-01", "Male", "Cholecystitis", 10),
    (12, "Grace", "Kim", "1988-10-07", "2025-10-30", "Female", "Colon resection", 11),
    (13, "Victor", "Alvarez", "1946-01-19", "2025-10-26", "Male", "Bowel obstruction", 8),
    (14, "Lily", "Nguyen", "1992-04-25", "2025-11-02", "Female", "Heart failure", 12),
    (15, "Thomas", "Becker", "1959-06-08", "2025-10-29", "Male", "Unstable angina", 13),
    (16, "Aisha", "Bello", "1981-02-11", "2025-10-31", "Female", "Lymphoma", 14),
    (17, "Ethan", "Brooks", "1968-07-04", "2025-11-01", "Male", "Pulmonary embolism", 15),
    (18, "Mei", "Lin", "1975-11-30", "2025-10-28", "Female", "COPD exacerbation", 12),
    (19, "Jacob", "Miller", "1952-09-22", "2025-10-30", "Male", "Lung cancer", 13),
    (20, "Isabella", "Rossi", "1997-03-16", "2025-11-02", "Female", "Leukemia", 16),
    (21, "Noah", "Patel", "1985-05-05", "2025-10-29", "Male", "Arrhythmia", 15),
    (22, "Amara", "Johnson", "1973-12-14", "2025-10-31", "Female", "Ovarian cancer", 18),
    (23, "Lucas", "Meyer", "1961-08-27", "2025-10-27", "Male", "Renal cell carcinoma", 17),
    (24, "Chloe", "Dubois", "1999-01-09", "2025-11-02", "Female", "Gastric cancer", 17),
)

# Five monitors are back on the charger and two are under maintenance at the end
# of the two-hour window; the assignment links still record who they watched.
_EQUIPMENT_STATUS = (
    "In Use",
    "Available",
    "In Use",
    "In Use",
    "Available",
    "In Use",
    "In Use",
    "Available",
    "In Use",
    "In Use",
    "Available",
    "In Use",
    "In Use",
    "Available",
    "In Use",
    "In Use",
    "Maintenance",
    "In Use",
    "In Use",
    "Maintenance",
    "In Use",
    "In Use",
    "In Use",
    "In Use",
)
_EQUIPMENT_TYPES = ("Patient Monitor", "Telemetry Monitor", "Pulse Oximeter")


@dataclass(frozen=True)
class Dataset:
    """Objects grouped by object type plus links by endpoint type and key."""

    objects: dict[str, tuple[dict[str, Any], ...]]
    links: tuple[dict[str, Any], ...]

    @property
    def object_total(self) -> int:
        return sum(len(rows) for rows in self.objects.values())

    @property
    def link_total(self) -> int:
        return len(self.links)


def _link(
    link_type: str,
    from_type: str,
    from_key: Any,
    to_type: str,
    to_key: Any,
) -> dict[str, Any]:
    definition = LINK_BY_NAME[link_type]
    if (from_type, to_type) != (definition.source, definition.target):
        raise ValueError(
            f"link '{link_type}' expects {definition.source} -> {definition.target}, "
            f"got {from_type} -> {to_type}"
        )
    return {
        "type": link_type,
        "from": {"type": from_type, "key": from_key},
        "to": {"type": to_type, "key": to_key},
        "props": {},
    }


def _hospitals() -> list[dict[str, Any]]:
    return [
        {
            "HospitalId": hospital_id,
            "HospitalName": name,
            "City": city,
            "State": state,
            "BedCapacity": beds,
            "TeachingHospital": teaching,
        }
        for hospital_id, name, city, state, beds, teaching in _HOSPITAL_ROWS
    ]


def _departments() -> list[dict[str, Any]]:
    return [
        {
            "DepartmentId": department_id,
            "DepartmentName": name,
            "Floor": floor,
            "HospitalId": hospital_id,
        }
        for department_id, name, floor, hospital_id in _DEPARTMENT_ROWS
    ]


def _rooms() -> list[dict[str, Any]]:
    return [
        {
            "RoomId": room_id,
            "RoomNumber": number,
            "RoomType": room_type,
            "BedCount": beds,
            "DepartmentId": department_id,
        }
        for room_id, number, room_type, beds, department_id in _ROOM_ROWS
    ]


def _patients() -> list[dict[str, Any]]:
    return [
        {
            "PatientId": patient_id,
            "FirstName": first,
            "LastName": last,
            "DateOfBirth": birth,
            "AdmissionDate": admitted,
            "Gender": gender,
            "PrimaryDiagnosis": diagnosis,
            "CurrentRoomId": room_id,
        }
        for patient_id, first, last, birth, admitted, gender, diagnosis, room_id in _PATIENT_ROWS
    ]


def _equipment() -> list[dict[str, Any]]:
    return [
        {
            "EquipmentId": f"VSM-{index:03d}",
            "EquipmentType": _EQUIPMENT_TYPES[(index - 1) % len(_EQUIPMENT_TYPES)],
            "MonitoringStartDate": MONITORING_START_DATE,
            "PatientId": index,
            "Status": _EQUIPMENT_STATUS[index - 1],
        }
        for index in range(1, len(_PATIENT_ROWS) + 1)
    ]


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _vitals(patient_id: int, step: int, rng: random.Random) -> dict[str, Any]:
    """One clinically plausible sample; abnormal patients drift late in the window."""
    fraction = step / (READINGS_PER_EQUIPMENT - 1)
    profile = ABNORMAL_PROFILES.get(patient_id, "stable")
    if profile == "tachycardia":
        heart_rate = min(105, round(96 + 8 * fraction + rng.uniform(-2, 2)))
        oxygen = rng.randint(93, 97)
        respiratory = rng.randint(16, 22)
        temperature = round(rng.uniform(36.8, 37.6), 1)
    elif profile == "hypoxia":
        heart_rate = min(105, round(94 + 5 * fraction + rng.uniform(-2, 2)))
        oxygen = max(88, round(95 - 7 * fraction + rng.uniform(-1, 1)))
        respiratory = rng.randint(16, 20)
        temperature = round(rng.uniform(36.5, 37.5), 1)
    elif profile == "fever":
        heart_rate = min(105, round(96 + 7 * fraction + rng.uniform(-2, 2)))
        oxygen = rng.randint(94, 98)
        respiratory = min(24, round(18 + 4 * fraction + rng.uniform(-1, 1)))
        temperature = round(min(39.5, 36.9 + 2.1 * fraction + rng.uniform(-0.15, 0.15)), 1)
    else:
        heart_rate = rng.randint(62, 92)
        oxygen = rng.randint(95, 99)
        respiratory = rng.randint(12, 18)
        temperature = round(rng.uniform(36.3, 37.3), 1)
    return {
        "HeartRate": int(_clamp(heart_rate, 55, 105)),
        "OxygenSaturation": int(_clamp(oxygen, 88, 100)),
        "RespiratoryRate": int(_clamp(respiratory, 10, 24)),
        "TemperatureC": round(_clamp(temperature, 36.0, 39.5), 1),
    }


def _readings(equipment: list[dict[str, Any]], rng: random.Random) -> list[dict[str, Any]]:
    readings: list[dict[str, Any]] = []
    reading_id = 1
    for item in equipment:
        patient_id = int(item["PatientId"])
        for step in range(READINGS_PER_EQUIPMENT):
            recorded_at = MONITORING_START + timedelta(minutes=READING_INTERVAL_MINUTES * step)
            readings.append(
                {
                    "ReadingId": reading_id,
                    "RecordedAt": recorded_at.strftime("%Y-%m-%dT%H:%M:%SZ"),
                    **_vitals(patient_id, step, rng),
                    "EquipmentId": item["EquipmentId"],
                }
            )
            reading_id += 1
    return readings


def _links(
    departments: list[dict[str, Any]],
    rooms: list[dict[str, Any]],
    patients: list[dict[str, Any]],
    equipment: list[dict[str, Any]],
    readings: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    links: list[dict[str, Any]] = []
    for department in departments:
        links.append(
            _link(
                "inHospital",
                "Departments",
                department["DepartmentId"],
                "Hospitals",
                department["HospitalId"],
            )
        )
    for room in rooms:
        links.append(
            _link(
                "inDepartment",
                "Rooms",
                room["RoomId"],
                "Departments",
                room["DepartmentId"],
            )
        )
    for patient in patients:
        links.append(
            _link(
                "admittedTo",
                "Patients",
                patient["PatientId"],
                "Rooms",
                patient["CurrentRoomId"],
            )
        )
    for monitor in equipment:
        links.append(
            _link(
                "assignedToPatient",
                "VitalSignEquipment",
                monitor["EquipmentId"],
                "Patients",
                monitor["PatientId"],
            )
        )
    for reading in readings:
        links.append(
            _link(
                "recordedBy",
                "VitalSignReadings",
                reading["ReadingId"],
                "VitalSignEquipment",
                reading["EquipmentId"],
            )
        )
    return links


def generate() -> Dataset:
    """Build the whole dataset; identical bytes on every run."""
    hospitals = _hospitals()
    departments = _departments()
    rooms = _rooms()
    patients = _patients()
    equipment = _equipment()
    readings = _readings(equipment, random.Random(SEED))
    dataset = Dataset(
        objects={
            "Hospitals": tuple(hospitals),
            "Departments": tuple(departments),
            "Rooms": tuple(rooms),
            "Patients": tuple(patients),
            "VitalSignEquipment": tuple(equipment),
            "VitalSignReadings": tuple(readings),
        },
        links=tuple(_links(departments, rooms, patients, equipment, readings)),
    )
    if set(dataset.objects) != set(TYPE_BY_NAME):
        raise RuntimeError("generated objects do not cover every declared object type")
    if dataset.object_total != EXPECTED_OBJECT_COUNT:
        raise RuntimeError(
            f"generated {dataset.object_total} objects, expected {EXPECTED_OBJECT_COUNT}"
        )
    if dataset.link_total != EXPECTED_LINK_COUNT:
        raise RuntimeError(
            f"generated {dataset.link_total} links, expected {EXPECTED_LINK_COUNT}"
        )
    return dataset
