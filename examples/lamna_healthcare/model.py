"""Declarative model of the Lamna Healthcare ontology example.

The model mirrors the ontology of the Microsoft Fabric IQ lab "Lamna Healthcare"
(see the README for the source URL) but is expressed only with the constructs the
local store supports: object types with one key and scalar properties, and link
types with a direction and a cardinality. Every label in this module is English:
the store persists ``display_name`` and ``description`` for types, and the
``byo-ontology/1`` document built from it carries nothing else about labels.

This module is data only. ``generate.py`` produces objects, ``build.py``
serialises them as ``byo-ontology/1`` and ``load.py`` writes them through
:class:`byo.ontology.store.OntologyStore`.
"""

from __future__ import annotations

from dataclasses import dataclass

_VALUE_TYPES = ("string", "number", "boolean", "date")
_CARDINALITIES = ("one_to_one", "one_to_many", "many_to_one", "many_to_many")


@dataclass(frozen=True)
class PropertyDef:
    """One scalar property of an object type."""

    name: str
    value_type: str
    required: bool = True


@dataclass(frozen=True)
class ObjectTypeDef:
    """One ontology object type; the key property must appear in ``properties``."""

    api_name: str
    key: str
    display_name: str
    description: str
    properties: tuple[PropertyDef, ...]


@dataclass(frozen=True)
class LinkTypeDef:
    """One directed link type between two object types.

    ``cardinality`` is the value handed to the local store and is read
    source-to-target, matching Fabric and openKMS: ``many_to_one`` means many
    sources point at one target, so the Fabric ``many-to-one`` relationships
    below use it unchanged. See the README section "关于基数（cardinality）".
    """

    api_name: str
    display_name: str
    description: str
    source: str
    target: str
    cardinality: str


def _prop(
    name: str,
    value_type: str,
    *,
    required: bool = True,
) -> PropertyDef:
    return PropertyDef(
        name=name,
        value_type=value_type,
        required=required,
    )


OBJECT_TYPES: tuple[ObjectTypeDef, ...] = (
    ObjectTypeDef(
        api_name="Hospitals",
        key="HospitalId",
        display_name="Hospital",
        description="A Lamna Healthcare hospital campus.",
        properties=(
            _prop("HospitalId", "number"),
            _prop("HospitalName", "string"),
            _prop("City", "string"),
            _prop("State", "string"),
            _prop("BedCapacity", "number"),
            _prop("TeachingHospital", "boolean"),
        ),
    ),
    ObjectTypeDef(
        api_name="Departments",
        key="DepartmentId",
        display_name="Department",
        description="A clinical department inside one hospital campus.",
        properties=(
            _prop("DepartmentId", "number"),
            _prop("DepartmentName", "string"),
            _prop("Floor", "number"),
            _prop("HospitalId", "number"),
        ),
    ),
    ObjectTypeDef(
        api_name="Rooms",
        key="RoomId",
        display_name="Room",
        description="A patient room or bed bay inside one department.",
        properties=(
            _prop("RoomId", "number"),
            _prop("RoomNumber", "string"),
            _prop("RoomType", "string"),
            _prop("BedCount", "number"),
            _prop("DepartmentId", "number"),
        ),
    ),
    ObjectTypeDef(
        api_name="Patients",
        key="PatientId",
        display_name="Patient",
        description="A patient admitted to a Lamna Healthcare hospital.",
        properties=(
            _prop("PatientId", "number"),
            _prop("FirstName", "string"),
            _prop("LastName", "string"),
            _prop("DateOfBirth", "date"),
            _prop("AdmissionDate", "date"),
            _prop("Gender", "string"),
            _prop("PrimaryDiagnosis", "string"),
            _prop("CurrentRoomId", "number"),
        ),
    ),
    ObjectTypeDef(
        api_name="VitalSignEquipment",
        key="EquipmentId",
        display_name="Vital sign equipment",
        description="A bedside monitor that records vital signs.",
        properties=(
            _prop("EquipmentId", "string"),
            _prop("EquipmentType", "string"),
            _prop("MonitoringStartDate", "date"),
            _prop("PatientId", "number"),
            _prop("Status", "string"),
        ),
    ),
    ObjectTypeDef(
        api_name="VitalSignReadings",
        key="ReadingId",
        display_name="Vital sign reading",
        description=(
            "One timestamped vital-sign sample. The local store has no time-series "
            "binding, so every eventhouse row becomes an object."
        ),
        properties=(
            _prop("ReadingId", "number"),
            _prop("RecordedAt", "string"),
            _prop("HeartRate", "number"),
            _prop("OxygenSaturation", "number"),
            _prop("RespiratoryRate", "number"),
            _prop("TemperatureC", "number"),
            _prop("EquipmentId", "string"),
        ),
    ),
)

LINK_TYPES: tuple[LinkTypeDef, ...] = (
    LinkTypeDef(
        api_name="inHospital",
        display_name="in hospital",
        description="A department belongs to a hospital campus.",
        source="Departments",
        target="Hospitals",
        cardinality="many_to_one",
    ),
    LinkTypeDef(
        api_name="inDepartment",
        display_name="in department",
        description="A room belongs to a department.",
        source="Rooms",
        target="Departments",
        cardinality="many_to_one",
    ),
    LinkTypeDef(
        api_name="admittedTo",
        display_name="admitted to",
        description="A patient occupies a room.",
        source="Patients",
        target="Rooms",
        cardinality="many_to_one",
    ),
    LinkTypeDef(
        api_name="assignedToPatient",
        display_name="assigned to patient",
        description="A monitor is assigned to the patient it watches.",
        source="VitalSignEquipment",
        target="Patients",
        cardinality="many_to_one",
    ),
    LinkTypeDef(
        api_name="recordedBy",
        display_name="recorded by",
        description="A vital-sign reading was recorded by one monitor.",
        source="VitalSignReadings",
        target="VitalSignEquipment",
        cardinality="many_to_one",
    ),
)

TYPE_BY_NAME: dict[str, ObjectTypeDef] = {item.api_name: item for item in OBJECT_TYPES}
LINK_BY_NAME: dict[str, LinkTypeDef] = {item.api_name: item for item in LINK_TYPES}


def _validate() -> None:
    """Fail fast on a misspelled key, value type, cardinality or endpoint."""
    if len(TYPE_BY_NAME) != len(OBJECT_TYPES):
        raise ValueError("object type api_names must be unique")
    if len(LINK_BY_NAME) != len(LINK_TYPES):
        raise ValueError("link type api_names must be unique")
    for type_def in OBJECT_TYPES:
        names = [prop.name for prop in type_def.properties]
        if len(set(names)) != len(names):
            raise ValueError(f"type '{type_def.api_name}' declares a property twice")
        if type_def.key not in names:
            raise ValueError(f"type '{type_def.api_name}' key '{type_def.key}' is not a property")
        for prop in type_def.properties:
            if prop.value_type not in _VALUE_TYPES:
                raise ValueError(
                    f"property '{type_def.api_name}.{prop.name}' has value_type "
                    f"{prop.value_type!r}"
                )
    for link_def in LINK_TYPES:
        if link_def.source not in TYPE_BY_NAME or link_def.target not in TYPE_BY_NAME:
            raise ValueError(f"link type '{link_def.api_name}' has an unknown endpoint")
        if link_def.cardinality not in _CARDINALITIES:
            raise ValueError(
                f"link type '{link_def.api_name}' has cardinality {link_def.cardinality!r}"
            )


_validate()
