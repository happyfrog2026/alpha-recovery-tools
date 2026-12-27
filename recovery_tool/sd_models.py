"""Reviewed stock SD resources and partition geometry; no device access.

Resource hashes identify the bundled initrd, never the retained live kernel.
The newly registered models still require physical recovery validation.
"""
from __future__ import annotations

from dataclasses import dataclass

from .stock_common import require


@dataclass(frozen=True)
class SDModel:
    id: str
    name: str
    platform: str
    updater_size: int
    settings_size: int
    initrd_asset: tuple[str, int, str]
    source_version: str
    hardware_tested: bool = False
    card_slot: str | None = "1"
    sdm2_updater_start: int = 128
    sdm2_settings_start: int = 49152
    sdm2_type: int = 5
    sdm2_unit_bytes: int = 512
    recovery_transport: str = "sd"


_A1_INITRD = ("stock-a1-135-initrd.img", 9_097_216,
               "3614783c3ebfa0ce248fe1588b7c0ef6f17d95f7e7e3842895081fcf074fdde1")
_FX3_INITRD = ("stock-fx3-205-initrd.img", 9_097_216,
               "d5c4795c962750d2d9b6c4a387d927d05bdf59d4427054e857ba6146790ae790")
_A1M2_INITRD = ("stock-a1m2-400-initrd.img", 9_523_200,
               "1dbcf15375e067794d75f32d142e1f48cbfc356f279d7986a2e9f9e566cb1fe8")
_MODELS = {model.id: model for model in (
    SDModel("ILCE-7M4", "Sony α7 IV", "arm64", 25_100_288, 20_971_520,
            ("sony-602-initrd.img", 9_097_216,
             "2aea454ee676c2019ea44026cb15421756ef0631ef45ce5311d168c0f8b318e5"),
            "6.02", hardware_tested=True),
    SDModel("ILCE-7RM5", "Sony α7R V", "arm64", 25_100_288, 20_971_520,
            ("sony-r5-400-initrd.img", 9_097_216,
             "d08fd6f7606aef23f31f244fbda3cb335c55172d2b8d7ef84746e77139694528"),
            "4.00", hardware_tested=True),
    # The original M3 table stores byte addresses/counts (type 1), unlike the
    # sector addresses/counts (type 5) in the ARM64 models' SDM2 tables.
    SDModel("ILCE-7M3", "Sony α7 III", "arm32", 8_323_072, 20_971_520,
            ("m3-usb/initrd.img", 4_354_048,
             "f2fb4bfd8645feda88fc0ef54ad2032fd3e55ae54f0349359c93725aa7938f8d"),
            "2.10", hardware_tested=True, sdm2_updater_start=0x10000, sdm2_settings_start=0x800000,
            sdm2_type=1, sdm2_unit_bytes=1, recovery_transport="usb", card_slot=None),
    SDModel("ILCE-1", "Sony α1", "arm64", 25_100_288, 20_971_520,
            _A1_INITRD, "1.35"),
    SDModel("ILCE-7SM3", "Sony α7S III", "arm64", 25_100_288, 20_971_520,
            _A1_INITRD, "2.15"),
    SDModel("ILME-FX3", "Sony FX3", "arm64", 25_100_288, 20_971_520,
            _FX3_INITRD, "2.05"),
    SDModel("ILME-FX30", "Sony FX30", "arm64", 25_100_288, 20_971_520,
            ("stock-fx30-105-initrd.img", 9_097_216,
             "2175a3b972b2b402469195ea567c7c61c9af2a6028594eeb7738bf3f43836089"),
            "1.05"),
    SDModel("ILME-FX6", "Sony FX6", "arm64", 25_100_288, 20_971_520,
            ("stock-fx6-602-initrd.img", 6_914_048,
             "5032fc777296e3e1f1b3bb6c7f2f249f18ee135f3c2424f83b7b6fff1e5831c0"),
            "6.02", card_slot="B"),
    # A1 II's own v4.00 updater P1 initrd, extracted from nflasha1 in its
    # hardware-verified full eMMC backup.
    SDModel("ILCE-1M2", "Sony α1 II", "arm64", 25_100_288, 20_971_520,
            _A1M2_INITRD, "4.00"),
    # Experimental guided recovery for the remaining 4th-gen Multi bodies.
    # Their official packages do not publish an updater P1 initrd yet; these
    # alias the closest reviewed CXD90057 initrd pending hardware validation.
    SDModel("ILCE-9M3", "Sony α9 III", "arm64", 25_100_288, 20_971_520,
            _A1_INITRD, "4.00"),
    SDModel("ILME-FX2", "Sony FX2", "arm64", 25_100_288, 20_971_520,
            _FX3_INITRD, "1.01"),
    SDModel("ILME-FX3A", "Sony FX3A", "arm64", 25_100_288, 20_971_520,
            _FX3_INITRD, "2.02"),
)}

SUPPORTED_GUIDED_MODELS = tuple(_MODELS)
# CXD90057 (and other ARM64 guided) bodies share the fastboot raw-eMMC payload.
ARM64_STORAGE_IDS = tuple(model.id for model in _MODELS.values() if model.platform == "arm64")


@dataclass(frozen=True)
class StorageModel:
    """E-mount CXD90045 raw-eMMC storage model (paired ARM32 route)."""
    id: str
    name: str
    experimental: bool = False


# E-mount CXD90045 bodies with a Multi/Micro USB terminal. A7C and ZV-E10
# are excluded (no Multi terminal). Verified: A7 III, A7R IVA, A7R III.
# Everything else is an explicitly experimental profile with the same code path.
CXD90045_STORAGE_MODELS = (
    StorageModel("ILCE-7M3", "Sony α7 III"),
    StorageModel("ILCE-7RM4A", "Sony α7R IVA"),
    StorageModel("ILCE-7RM3", "Sony α7R III"),
    StorageModel("ILCE-7RM4", "Sony α7R IV", experimental=True),
    StorageModel("ILCE-7RM3A", "Sony α7R IIIA", experimental=True),
    StorageModel("ILCE-6600", "Sony α6600", experimental=True),
    StorageModel("ILCE-6400A", "Sony α6400A", experimental=True),
    StorageModel("ILCE-6400", "Sony α6400", experimental=True),
    StorageModel("ILCE-6100A", "Sony α6100A", experimental=True),
    StorageModel("ILCE-6100", "Sony α6100", experimental=True),
    StorageModel("ILCE-9M2", "Sony α9 II", experimental=True),
    StorageModel("ILCE-9", "Sony α9", experimental=True),
    StorageModel("ZV-1A", "Sony ZV-1A", experimental=True),
    StorageModel("ZV-1", "Sony ZV-1", experimental=True),
)
CXD90045_STORAGE_IDS = tuple(model.id for model in CXD90045_STORAGE_MODELS)
VERIFIED_CXD90045_MODELS = tuple(model.id for model in CXD90045_STORAGE_MODELS
                                 if not model.experimental)
EXPERIMENTAL_STORAGE_MODELS = tuple(model.id for model in CXD90045_STORAGE_MODELS
                                    if model.experimental)
# Full storage backup/restore models: all guided SD models plus CXD90045 raw models.
SUPPORTED_STORAGE_MODELS = tuple(dict.fromkeys((*_MODELS, *CXD90045_STORAGE_IDS)))


def is_cxd90045_storage_model(model: str) -> bool:
    return model in CXD90045_STORAGE_IDS


def storage_models() -> list[dict]:
    return [{"id": model.id, "name": model.name, "experimental": model.experimental}
            for model in CXD90045_STORAGE_MODELS]


def get_sd_model(model: str) -> SDModel:
    require(isinstance(model, str) and model in _MODELS, "UPDATER_PROFILE",
            f"Unsupported SD recovery model: {model}")
    return _MODELS[model]


def guided_models() -> list[dict]:
    return [{"id": model.id, "name": model.name, "platform": model.platform,
             "source_version": model.source_version, "hardware_tested": model.hardware_tested,
             "card_slot": model.card_slot, "recovery_transport": model.recovery_transport}
            for model in _MODELS.values()]
