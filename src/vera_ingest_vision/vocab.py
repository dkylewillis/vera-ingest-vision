"""Closed vocabularies for plan-sheet regions and tags."""

from __future__ import annotations

REGION_TYPES = (
    "title_block",
    "sheet_index",
    "general_notes",
    "legend",
    "schedule",
    "table",
    "detail",
    "plan_view",
    "profile",
    "section",
    "cross_section",
    "key_map",
    "revision_block",
    "stamp",
    "other",
)

DRAWING_REGION_TYPES = frozenset({"detail", "plan_view", "profile", "section", "cross_section"})

SHEET_TYPES = (
    "cover",
    "index",
    "general_notes",
    "existing_conditions",
    "survey",
    "demolition",
    "site_layout",
    "grading",
    "drainage",
    "utility",
    "sanitary_sewer",
    "water",
    "storm_profile",
    "road_profile",
    "erosion_control",
    "landscape",
    "tree_protection",
    "lighting",
    "signage_striping",
    "traffic_control",
    "structural",
    "details",
    "cross_sections",
    "hydrology",
    "other",
)

DETAIL_TYPES = (
    "flume",
    "headwall",
    "endwall",
    "inlet_catch_basin",
    "junction_box",
    "manhole",
    "outlet_control_structure",
    "riprap_apron",
    "level_spreader",
    "curb_gutter",
    "curb_cut",
    "valley_gutter",
    "pavement_section",
    "sidewalk",
    "ada_ramp",
    "retaining_wall",
    "pipe_bedding",
    "trench",
    "cleanout",
    "thrust_block",
    "hydrant_assembly",
    "valve",
    "backflow",
    "septic_component",
    "construction_exit",
    "silt_fence",
    "inlet_protection",
    "check_dam",
    "sediment_basin",
    "skimmer",
    "fence_gate",
    "bollard",
    "dumpster_enclosure",
    "sign_striping",
    "planting",
    "other",
)

FEATURE_TYPES = (
    "building",
    "parking_lot",
    "drive_aisle",
    "roadway",
    "sidewalk",
    "curb_gutter",
    "retaining_wall",
    "detention_pond",
    "retention_pond",
    "underground_detention",
    "water_quality_bmp",
    "bioretention",
    "septic_field",
    "sanitary_sewer",
    "force_main",
    "lift_station",
    "water_main",
    "fire_hydrant",
    "storm_pipe",
    "inlet",
    "headwall",
    "flume",
    "riprap",
    "swale_ditch",
    "culvert",
    "stream_buffer",
    "wetland",
    "floodplain",
    "dumpster_pad",
    "fence",
    "other",
)

# Title words that should pull a query toward a controlled type.
DETAIL_SYNONYMS: dict[str, tuple[str, ...]] = {
    "flume": ("flume", "concrete flume", "paved rundown", "spillway chute"),
    "headwall": ("headwall", "head wall", "endwall"),
    "riprap_apron": ("riprap apron", "rip rap", "outlet protection", "stone apron"),
    "manhole": ("manhole", "doghouse manhole", "ssmH"),
    "retaining_wall": ("retaining wall", "ret wall"),
    "inlet_catch_basin": ("catch basin", "inlet", "yard inlet"),
    "curb_gutter": ("curb and gutter", "curb & gutter"),
}

# Longer phrases are tried first. A curb-inlet detail is inlet protection,
# not curb and gutter, because "curb inlet" is the longer match.
TITLE_TYPE_PHRASES: tuple[tuple[str, str], ...] = (
    ("pigs in blanket", "inlet_protection"),
    ("inlet protection", "inlet_protection"),
    ("curb inlet", "inlet_protection"),
    ("inlet filter", "inlet_protection"),
    ("curb and gutter", "curb_gutter"),
    ("curb & gutter", "curb_gutter"),
    ("curb detail", "curb_gutter"),
    ("doghouse manhole", "manhole"),
    ("pipe burial", "pipe_bedding"),
    ("pipe bedding", "pipe_bedding"),
    ("pavement marking", "sign_striping"),
    ("pavement section", "pavement_section"),
    ("stop bar", "sign_striping"),
    ("silt fence", "silt_fence"),
    ("thrust block", "thrust_block"),
    ("blocking detail", "thrust_block"),
    ("construction exit", "construction_exit"),
    ("concrete flume", "flume"),
    ("paved rundown", "flume"),
    ("spillway chute", "flume"),
    ("retaining wall", "retaining_wall"),
    ("ret wall", "retaining_wall"),
    ("catch basin", "inlet_catch_basin"),
    ("yard inlet", "inlet_catch_basin"),
    ("head wall", "headwall"),
    ("tree planting", "planting"),
    ("ground cover", "planting"),
    ("sod planting", "planting"),
    ("riprap apron", "riprap_apron"),
    ("outlet protection", "riprap_apron"),
    ("stone apron", "riprap_apron"),
    ("rip rap", "riprap_apron"),
    ("clean out", "cleanout"),
    ("cleanout", "cleanout"),
    ("sidewalk", "sidewalk"),
    ("manhole", "manhole"),
    ("headwall", "headwall"),
    ("endwall", "endwall"),
    ("flume", "flume"),
    ("hydrant", "hydrant_assembly"),
    ("backflow", "backflow"),
    ("planting", "planting"),
    ("shrub", "planting"),
    ("riprap", "riprap_apron"),
)

SHEET_TITLE_HINTS: tuple[tuple[str, str], ...] = (
    ("detail", "details"),
    ("erosion", "erosion_control"),
    ("espc", "erosion_control"),
    ("swppp", "erosion_control"),
    ("grading", "grading"),
    ("drain", "drainage"),
    ("storm", "drainage"),
    ("utility", "utility"),
    ("sewer", "sanitary_sewer"),
    ("water", "water"),
    ("landscape", "landscape"),
    ("demolition", "demolition"),
    ("cover", "cover"),
    ("index", "index"),
    ("note", "general_notes"),
    ("profile", "road_profile"),
    ("section", "cross_sections"),
    ("structural", "structural"),
)


def _phrase(text: str) -> str:
    folded = (
        text.lower().replace("&", " and ").replace("-", " ").replace("—", " ").replace("/", " ")
    )
    return " ".join(folded.split())


def detail_type_from_title(title: str) -> str:
    """Controlled detail type named by ``title``, or ``""`` when none matches."""
    haystack = _phrase(title)
    if not haystack:
        return ""
    for phrase, detail_type in sorted(
        TITLE_TYPE_PHRASES, key=lambda item: len(_phrase(item[0])), reverse=True
    ):
        if _phrase(phrase) in haystack:
            return detail_type
    return ""


def coerce_enum(value: str, allowed: tuple[str, ...]) -> tuple[str, str]:
    """Return ``(enum_value, free_label)``. Unknown values become ``other``."""
    normalized = (value or "").strip().lower().replace(" ", "_").replace("-", "_")
    if normalized in allowed:
        return normalized, ""
    label = (value or "").strip()
    if not label or normalized in {"", "other"}:
        return "other", ""
    return "other", label
