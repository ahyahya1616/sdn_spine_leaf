"""Constantes globales, table des hôtes et fonctions utilitaires de nommage."""

from pathlib import Path

# Paramètres imposés par le cahier des charges
APP = "org.lab.atelier6"
PRIORITY = 40000
TABLE_ID = 0
CAPACITY_MBPS = 10.0
TIE_TOLERANCE_MBPS = 0.05
DEFAULT_INTERVAL_SEC = 12.0
VERIFY_TIMEOUT_SEC = 6.0

ROOT_DIR = Path(__file__).resolve().parent.parent
LOG_FILE = ROOT_DIR / "decisions.log"

SPINE_1 = "of:0000000000000001"
SPINE_2 = "of:0000000000000002"

# Association hôte <-> Leaf imposée par la topologie (autoStaticArp)
HOSTS = {
    "h1": {
        "ip": "10.0.0.1",
        "mac": "00:00:00:00:00:01",
        "leaf": "of:0000000000000003",
        "access_port": 1,
    },
    "h2": {
        "ip": "10.0.0.2",
        "mac": "00:00:00:00:00:02",
        "leaf": "of:0000000000000004",
        "access_port": 1,
    },
    "h3": {
        "ip": "10.0.0.3",
        "mac": "00:00:00:00:00:03",
        "leaf": "of:0000000000000005",
        "access_port": 1,
    },
}

DEVICE_SHORT_NAMES = {
    "of:0000000000000001": "s1",
    "of:0000000000000002": "s2",
    "of:0000000000000003": "s3",
    "of:0000000000000004": "s4",
    "of:0000000000000005": "s5",
}

DEVICE_LABELS = {
    "of:0000000000000001": "s1 (Spine 1)",
    "of:0000000000000002": "s2 (Spine 2)",
    "of:0000000000000003": "s3 (Leaf 1 / h1)",
    "of:0000000000000004": "s4 (Leaf 2 / h2)",
    "of:0000000000000005": "s5 (Leaf 3 / h3)",
}


def device(n: int) -> str:
    """Construit l'identifiant DPID ONOS (ex. 1 -> 'of:0000000000000001')."""
    return f"of:{n:016x}"


def short_name(dev_id: str) -> str:
    """Retourne le nom court d'un commutateur (ex. 's1')."""
    return DEVICE_SHORT_NAMES.get(dev_id, dev_id)


def device_label(dev_id: str) -> str:
    """Retourne le libellé complet d'un commutateur (ex. 's1 (Spine 1)')."""
    return DEVICE_LABELS.get(dev_id, dev_id)


def resolve_host(name_or_ip: str) -> str:
    """Accepte 'h1' ou '10.0.0.1' et retourne le nom canonique ('h1')."""
    token = name_or_ip.strip().lower()
    if token in HOSTS:
        return token
    for host_name, info in HOSTS.items():
        if info["ip"] == token:
            return host_name
    valid = ", ".join(f"{k} ({v['ip']})" for k, v in HOSTS.items())
    raise ValueError(f"Hôte inconnu '{name_or_ip}'. Hôtes valides : {valid}")


def host_from_ip(ip_cidr: str) -> str:
    """Retourne le nom d'hôte correspondant à '10.0.0.1/32' ou '10.0.0.1'."""
    ip = ip_cidr.split("/")[0]
    for host_name, info in HOSTS.items():
        if info["ip"] == ip:
            return host_name
    return ip_cidr


def to_int_port(port_val):
    """Convertit un numéro de port ONOS ('2' ou 2) en entier, ou None si non numérique."""
    if isinstance(port_val, bool) or port_val is None:
        return None
    if isinstance(port_val, int):
        return port_val
    text = str(port_val).strip()
    return int(text) if text.isdigit() else None
