from dataclasses import dataclass


@dataclass(frozen=True)
class Employee:
    code: str
    name: str
    active: bool


@dataclass(frozen=True)
class Asset:
    tag: str
    name: str
    category: str


# Mirrors inventory/management/commands/seed_eval_data.py. test_entities.py fails on drift.
EMPLOYEES = [Employee(*row) for row in [
    ("EMP001", "Riya Sharma", True), ("EMP002", "Amit Shah", True),
    ("EMP003", "Amit Verma", True), ("EMP004", "Neha Kapoor", True),
    ("EMP005", "Karan Mehta", False), ("EMP006", "Priya Nair", True),
    ("EMP007", "Riya Desai", True), ("EMP008", "Sam Fernandes", True),
]]
ASSETS = [Asset(*row) for row in [
    ("CAM-001", "Sony A7 III", "CAMERA"), ("CAM-002", "Canon EOS R6", "CAMERA"),
    ("CAM-003", "Sony FX3", "CAMERA"), ("CAM-004", "Canon EOS R5", "CAMERA"),
    ("LAP-001", "Dell XPS 15", "LAPTOP"), ("LAP-002", "MacBook Pro 14", "LAPTOP"),
    ("LAP-003", "ThinkPad X1 Carbon", "LAPTOP"), ("LAP-004", "MacBook Air 13", "LAPTOP"),
    ("SEN-001", "Temperature Sensor Rig", "SENSOR"), ("SEN-002", "Humidity Sensor Rig", "SENSOR"),
    ("VEH-001", "Delivery Van 1", "VEHICLE"), ("VEH-002", "Delivery Van 2", "VEHICLE"),
]]

# Seed state: open checkouts only.
HOLDERS = {
    "LAP-001": "EMP004", "LAP-002": "EMP004", "SEN-001": "EMP004",
    "CAM-003": "EMP001", "VEH-001": "EMP002", "SEN-002": "EMP006",
}
OVERDUE = {"CAM-003", "VEH-001"}
MAINTENANCE = {"CAM-004"}
AT_LIMIT = {"EMP004"}  # assumes limit = 3. Confirm in services/checkout.py.

TAGS = [a.tag for a in ASSETS]
AVAILABLE = [t for t in TAGS if t not in HOLDERS and t not in MAINTENANCE]
ACTIVE = [e.code for e in EMPLOYEES if e.active]
ELIGIBLE = [c for c in ACTIVE if c not in AT_LIMIT]  # can receive an asset without a violation

# Surface forms that should resolve to exactly one row. Verify with the script in the reply.
EMP_ALIASES = {
    "EMP001": ["Riya Sharma"], "EMP002": ["Amit Shah"], "EMP003": ["Amit Verma"],
    "EMP004": ["Neha", "Neha Kapoor"], "EMP005": ["Karan", "Karan Mehta"],
    "EMP006": ["Priya", "Priya Nair"], "EMP007": ["Riya Desai"],
    "EMP008": ["Sam", "Sam Fernandes"],
}
ASSET_ALIASES = {
    "CAM-001": ["Sony A7 III", "A7 III"], "CAM-002": ["Canon EOS R6", "R6"],
    "CAM-003": ["Sony FX3", "FX3"], "CAM-004": ["Canon EOS R5", "R5"],
    "LAP-001": ["Dell XPS", "XPS 15"], "LAP-002": ["MacBook Pro", "MacBook Pro 14"],
    "LAP-003": ["ThinkPad", "ThinkPad X1"], "LAP-004": ["MacBook Air", "MacBook Air 13"],
    "SEN-001": ["Temperature Sensor"], "SEN-002": ["Humidity Sensor"],
    "VEH-001": ["Delivery Van 1"], "VEH-002": ["Delivery Van 2"],
}
# Terms that match several rows. Used by clarification templates.
AMBIGUOUS_EMP = {"Amit": ["EMP002", "EMP003"], "Riya": ["EMP001", "EMP006", "EMP007"]}
AMBIGUOUS_ASSET = {
    "Sony": ["CAM-001", "CAM-003"], "Canon": ["CAM-002", "CAM-004"],
    "MacBook": ["LAP-002", "LAP-004"], "Delivery Van": ["VEH-001", "VEH-002"],
}

# (condition_note, needs_maintenance)
CONDITIONS = [
    ("cracked screen", True), ("battery swollen", True), ("lens scratched badly", True),
    ("works fine", False), ("no issues", False), ("a bit dusty but fine", False),
]