"""Journalisation horodatée des décisions dans decisions.log."""

from datetime import datetime

from sdn_te.config import LOG_FILE


def log_decision(lines):
    """Ajoute une entrée horodatée au fichier journal des décisions."""
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with open(LOG_FILE, "a", encoding="utf-8") as fh:
        fh.write(f"[{timestamp}] " + "\n".join(lines) + "\n")
        fh.write("-" * 72 + "\n")
