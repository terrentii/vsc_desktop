"""P2P-чат один на один: работает, пока оба на связи."""

from .errors import (
    DecentralizedError,
    PAKEError,
    PeerUnavailable,
    RendezvousError,
    TransportError,
)
from .handshake import HandshakeResult, handshake
from .rendezvous import Rendezvous, RendezvousClient
from .rendezvous_server import RendezvousServer
from .service import P2PService
from .session import Session, open_session
from .transport import (
    InMemoryTransport,
    RelayTransport,
    Transport,
)

__all__ = [
    "DecentralizedError",
    "PAKEError",
    "PeerUnavailable",
    "RendezvousError",
    "TransportError",
    "HandshakeResult",
    "handshake",
    "Rendezvous",
    "RendezvousClient",
    "RendezvousServer",
    "Transport",
    "InMemoryTransport",
    "RelayTransport",
    "Session",
    "open_session",
    "P2PService",
]
