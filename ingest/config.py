"""Static configuration: bounding box, airports, endpoints and data paths."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

REPO_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = REPO_ROOT / "data"
RAW_DIR = DATA_DIR / "raw"
STATES_DIR = RAW_DIR / "states"
AIRPORT_FLIGHTS_DIR = RAW_DIR / "airport_flights"
REFERENCE_DIR = DATA_DIR / "reference"
CACHE_DIR = REPO_ROOT / ".cache"

API_BASE_URL = "https://opensky-network.org/api"
TOKEN_URL = (
    "https://auth.opensky-network.org/auth/realms/opensky-network/protocol/openid-connect/token"
)

AIRPORTS: tuple[str, ...] = ("LHBP", "LHDC")


@dataclass(frozen=True)
class BoundingBox:
    """A WGS-84 latitude/longitude box."""

    lamin: float
    lamax: float
    lomin: float
    lomax: float

    @property
    def area_sq_deg(self) -> float:
        """Area in square degrees, which is what OpenSky bills /states/all by."""
        return (self.lamax - self.lamin) * (self.lomax - self.lomin)

    def as_params(self) -> dict[str, float]:
        """Return the box as OpenSky query parameters."""
        return {"lamin": self.lamin, "lamax": self.lamax, "lomin": self.lomin, "lomax": self.lomax}


# 2.9 x 6.8 = 19.7 sq deg -> 1 credit per /states/all call (<= 25 sq deg tier).
HUNGARY_BBOX = BoundingBox(lamin=45.7, lamax=48.6, lomin=16.1, lomax=22.9)


@dataclass(frozen=True)
class Credentials:
    """OpenSky OAuth2 client credentials."""

    client_id: str
    client_secret: str


def load_credentials() -> Credentials | None:
    """Read OpenSky credentials from the environment (or a local .env file).

    Returns:
        The credentials, or None if either value is missing.
    """
    load_dotenv(REPO_ROOT / ".env")
    client_id = os.environ.get("OPENSKY_CLIENT_ID", "").strip()
    client_secret = os.environ.get("OPENSKY_CLIENT_SECRET", "").strip()
    if not client_id or not client_secret:
        return None
    return Credentials(client_id=client_id, client_secret=client_secret)
