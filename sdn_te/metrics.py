"""Collecte et calcul des débits par port à partir de GET /statistics/ports."""

import time

from sdn_te.config import short_name, to_int_port


def index_port_stats(snapshot):
    """Indexe un échantillon ONOS en {(device, port_int): (bytesSent, durationSec)}."""
    entries = snapshot.get("statistics", []) if isinstance(snapshot, dict) else list(snapshot)
    indexed = {}
    for dev_entry in entries:
        dev_id = dev_entry.get("device")
        if not dev_id:
            continue
        for port_entry in dev_entry.get("ports", []):
            port_num = to_int_port(port_entry.get("port"))
            if port_num is None:
                continue
            indexed[(dev_id, port_num)] = (
                port_entry.get("bytesSent"),
                port_entry.get("durationSec"),
            )
    return indexed


def measure_rates(first, second, required_ports=None):
    """
    Calcule le débit sortant (Mbit/s) de chaque (device, port) entre deux échantillons :
      débit_mbps = ((bytesSent_2 - bytesSent_1) * 8) / ((durationSec_2 - durationSec_1) * 1_000_000)

    Refuse les mesures manquantes, les compteurs réinitialisés et les échantillons non renouvelés.
    """
    idx1 = index_port_stats(first)
    idx2 = index_port_stats(second)

    ports_to_check = (
        sorted(set(required_ports))
        if required_ports is not None
        else sorted(set(idx1.keys()) | set(idx2.keys()))
    )
    if not ports_to_check:
        raise ValueError("Aucune statistique de port disponible dans les échantillons.")

    rates = {}
    for key in ports_to_check:
        dev_id, port_num = key
        if key not in idx1 or key not in idx2:
            raise ValueError(
                f"Mesure indispensable manquante pour {short_name(dev_id)}:{port_num} ({dev_id})."
            )

        b1, t1 = idx1[key]
        b2, t2 = idx2[key]
        if b1 is None or t1 is None or b2 is None or t2 is None:
            raise ValueError(
                f"Compteurs bytesSent/durationSec incomplets pour {short_name(dev_id)}:{port_num}."
            )

        delta_t = t2 - t1
        delta_b = b2 - b1

        if delta_t == 0:
            raise ValueError(
                f"Échantillon non renouvelé pour {short_name(dev_id)}:{port_num} "
                f"(durationSec bloqué à {t2} s). Augmenter l'intervalle d'échantillonnage."
            )
        if delta_t < 0:
            raise ValueError(
                f"Compteur durationSec réinitialisé pour {short_name(dev_id)}:{port_num} "
                f"({t1} s -> {t2} s)."
            )
        if delta_b < 0:
            raise ValueError(
                f"Compteur bytesSent réinitialisé pour {short_name(dev_id)}:{port_num} "
                f"({b1} -> {b2} octets)."
            )

        rates[key] = (delta_b * 8.0) / (delta_t * 1_000_000.0)
    return rates


def sample_port_rates(api, interval: float, required_ports):
    """Effectue deux appels GET /statistics/ports espacés de `interval` secondes."""
    if interval <= 0:
        raise ValueError("L'intervalle d'échantillonnage doit être strictement positif.")
    first = api.get("statistics/ports")
    time.sleep(interval)
    second = api.get("statistics/ports")
    return measure_rates(first, second, required_ports=required_ports)
